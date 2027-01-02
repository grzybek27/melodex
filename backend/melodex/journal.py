"""Dziennik zmian: kto i kiedy zmienił coś w sklepie. Kontrakt: docs/API.md, „Dziennik zmian”.

Jedno miejsce zna wszystkie zmiany: trasa administratora lub pomocnika ma tu zdanie w ENTRIES albo powód w SKIPPED (pilnuje tego test_journal.py),
więc moduły z endpointami nie muszą o dzienniku wiedzieć. Opis powstaje przed zmianą, bo po usunięciu nie byłoby już nazwy, a do bazy trafia
dopiero po udanej odpowiedzi. Zmiany na kontach mają starszy, dokładniejszy dziennik (users.log); `page` pokazuje oba razem.
Nie ma tu haseł, treści wiadomości ani tego, czego ktoś słuchał.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from typing import Callable

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from . import db
from .accounts import utcnow
from .text import fold

log = logging.getLogger(__name__)

SETTING, SWITCH = "journal", "PUT /api/settings/journal"
KEEP = 5000
TARGET_MAX, DETAIL_MAX = 200, 300
AREAS = {"settings": "Ustawienia", "tracks": "Utwory", "shop": "Wygląd i treści", "accounts": "Konta i dostęp", "service": "Obsługa klientów", "system": "System"}
T, S = "/api/tracks/{track_id}", "/api/settings"

# Nazwy funkcji jak w Ustawieniach (processing-settings.js).
FEATURES = {
    "demo": "Odsłuch dem", "pitch": "Zmiana tonacji", "voice": "Tonacja do mojego głosu", "stems": "Separacja wokalu i podkładu", "instruments": "Bez perkusji i bez basu",
    "lyrics": "Rozpoznawanie tekstu", "content": "Oznaczanie treści", "bpm": "Tempo utworów", "matching": "Co pasuje do tego utworu", "labels": "Etykiety", "tempo": "Pętla i tempo",
    "loops": "Zapisane fragmenty", "metronome": "Metronom i odliczanie", "mixer": "Mikser", "karaoke": "Karaoke", "tv": "Karaoke na telewizorze", "duet": "Podział na głosy",
    "mixdown": "Pobieranie własnego miksu", "clean": "Odtwarzanie bez niepożądanych treści", "cleanmix": "Pobieranie bez niepożądanych treści", "clean_smooth": "Wygładzanie",
    "paste": "Lista ze spisu", "gapless": "Granie listy bez przerw", "arrange": "Własny układ utworu", "smart_order": "Najlepsza kolejność listy", "retempo": "Plik w innym tempie",
    "stage": "Lista na występ", "stage_text": "Teksty na liście na występ",
}
FIELDS = {"title": "tytuł", "artist": "wykonawca", "album": "album", "genre": "gatunek", "year": "rok", "cover": "okładka", "track_no": "numer"}


# --- opisy: (połączenie, parametry ścieżki, treść żądania) -> (czego dotyczy, szczegóły) -----------------

Describe = Callable[[sqlite3.Connection, dict, dict], tuple[str, str]]


def _plain(_conn, _params, body: dict) -> tuple[str, str]:
    """Sam przełącznik mówi, w którą stronę; przy innych ustawieniach wystarczy, których dotyczyła zmiana."""
    value = next(iter(body.values()), None) if len(body) == 1 else None
    return "", ("włączono" if value else "wyłączono") if isinstance(value, bool) and set(body) <= {"on", "enabled"} else ""


def _track_name(conn, track_id) -> str:
    r = conn.execute("SELECT title, artist FROM main.tracks WHERE id = ?", (track_id,)).fetchone() or conn.execute("SELECT title, artist FROM gone_tracks WHERE id = ?", (track_id,)).fetchone()
    return " – ".join(filter(None, (r["artist"], r["title"]))) if r else "utwór, którego już nie ma"


def _track(conn, params, _body) -> tuple[str, str]:
    return _track_name(conn, params["track_id"]), ""


def _edited(conn, params, body) -> tuple[str, str]:
    return _track(conn, params, body)[0], ", ".join(FIELDS[k] for k in dict.fromkeys((*body, *(body.get("reset") or []))) if k in FIELDS)


def _n(count: int, one: str, few: str, many: str) -> str:
    return f"{count} {one if count == 1 else few if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14) else many}"


def _count(*path: str) -> Describe:
    """Ile utworów objęła zmiana zbiorcza; jeden dostaje nazwę."""
    def describe(conn, _params, body):
        found = next((body[k] for k in path if isinstance(body.get(k), list)), [])
        if len(found) == 1:
            one = found[0].get("track_id", found[0].get("id")) if isinstance(found[0], dict) else found[0]
            if isinstance(one, int):
                return _track_name(conn, one), ""
        return (_n(len(found), "utwór", "utwory", "utworów"), "") if found else ("", "")
    return describe


def _bulk_edit(conn, params, body) -> tuple[str, str]:
    return _count("ids")(conn, params, body)[0], ", ".join(FIELDS[k] for k in body if k in FIELDS and body[k] is not None)


def _seen(conn, params, body) -> tuple[str, str]:
    what = {"hidden": "ukryte", "visible": "widoczne dla wszystkich", "premiere": "premiera", "groups": "tylko dla wybranych grup"}.get(body.get("state"), "")
    return _count("ids")(conn, params, body)[0], what


def _name(table: str, param: str, column: str = "name") -> Describe:
    def describe(conn, params, body):
        r = conn.execute(f"SELECT {column} FROM {table} WHERE id = ?", (params[param],)).fetchone()
        return (r[0] if r else ""), ""
    return describe


def _given(field: str) -> Describe:
    return lambda _conn, _params, body: (str(body.get(field) or ""), "")


def _param(name: str) -> Describe:
    return lambda _conn, params, _body: (str(params[name]), "")


def _wide(_conn, _params, body) -> tuple[str, str]:
    features = {k: v for k, v in (body.get("features") or {}).items() if isinstance(v, bool)}
    said = [f"{word}: {', '.join(FEATURES.get(k, k) for k, v in features.items() if v is value)}" for value, word in ((True, "włączono"), (False, "wyłączono")) if value in features.values()]
    return "", "; ".join(said + (["przygotowywanie na zapas"] if body.get("schedule") else []))


def _albums(_conn, _params, body) -> tuple[str, str]:
    return _n(len(body.get("items") or []), "album", "albumy", "albumów"), ""


def _sound(_conn, _params, body) -> tuple[str, str]:
    names = {"similar": "Podobne nagrania", "fake": "Fałszywa jakość"}
    return "", "; ".join(f"{'włączono' if body[k] else 'wyłączono'}: {name}" for k, name in names.items() if isinstance(body.get(k), bool))


def _request(conn, params, body) -> tuple[str, str]:
    r = conn.execute("SELECT title, artist FROM requests WHERE id = ?", (params["request_id"],)).fetchone()
    status = {"new": "nowe", "talks": "w trakcie", "added": "dodane", "rejected": "odrzucone"}.get(body.get("status"), "")
    return " – ".join(filter(None, (r["artist"], r["title"]))) if r else "", status


def _artists(_conn, _params, body) -> tuple[str, str]:
    return f"{body.get('name', '')} → {body.get('into', '')}", ""


def _dismissed(conn, params, _body) -> tuple[str, str]:
    r = conn.execute("SELECT u.name FROM comments c JOIN users u ON u.id = c.user_id WHERE c.id = ?", (params["comment_id"],)).fetchone()
    return r[0] if r else "", ""


def _link(conn, params, _body) -> tuple[str, str]:
    r = conn.execute("SELECT track_id, note FROM track_links WHERE id = ?", (params["link_id"],)).fetchone()
    return (_track_name(conn, r["track_id"]), r["note"]) if r else ("", "")


def _new_link(conn, _params, body) -> tuple[str, str]:
    return _track_name(conn, body.get("track_id")), str(body.get("note") or "")


def _person(conn, params, _body) -> tuple[str, str]:
    r = conn.execute("SELECT name FROM users WHERE id = ?", (params["user_id"],)).fetchone()
    return r[0] if r else "", ""


def _files(conn, _params, body) -> tuple[str, str]:
    before, on, asr = db.get_setting(conn, "files", {}), body.get("on"), body.get("asr")
    tools, kept = body.get("tools"), before.get("tools", True)
    said = [("włączono" if on else "wyłączono")] if on != bool(before.get("on")) else []
    return "", ", ".join(said + ([f"rozpoznane teksty: {'tak' if asr else 'nie'}"] if asr != bool(before.get("asr")) else []) + ([f"usuwanie i podmiana przy utworach: {'tak' if tools else 'nie'}"] if tools is not None and tools != kept else []))


def _approved(*path: str) -> Describe:
    """Zgoda na całą listę naraz przychodzi bez spisu utworów."""
    return lambda conn, params, body: _count(*path)(conn, params, body) if any(body.get(k) for k in path) else ("wszystkie z listy", "")


def _decided(conn, _params, body) -> tuple[str, str]:
    return _track_name(conn, (body.get("keep") or [0])[0]), f"zostaje: {len(body.get('keep') or [])}, do kosza: {len(body.get('drop') or [])}"


def _files_of(table: str) -> Describe:
    """Wpisy z historii zapisów albo z kosza: mają własne numery, a nie numery utworów."""
    def describe(conn, _params, body):
        ids = body.get("ids") or []
        r = conn.execute(f"SELECT artist, title FROM {table} WHERE id = ?", (ids[0],)).fetchone() if len(ids) == 1 else None
        return (" – ".join(filter(None, r)) if r else _n(len(ids), "utwór", "utwory", "utworów")), ""
    return describe


# trasa -> (dział, zdanie[, opis]); bez opisu sam przełącznik mówi „włączono” albo „wyłączono”
ENTRIES: dict[str, tuple] = {
    SWITCH: ("system", "Dziennik zmian"),
    f"PUT {S}": ("settings", "Foldery biblioteki i skanowanie"),
    f"PUT {S}/processing": ("settings", "Funkcje", _wide),
    f"POST {S}/processing/run": ("system", "Uruchomiono przygotowywanie na zapas"),
    f"DELETE {S}/processing/run": ("system", "Zatrzymano przygotowywanie na zapas"),
    f"PUT {S}/accounts": ("settings", "Zakładanie kont i nowe konta"),
    f"PUT {S}/navidrome": ("settings", "Połączenie z Navidrome"),
    f"DELETE {S}/navidrome": ("settings", "Odłączono Navidrome"),
    f"PUT {S}/speaker": ("settings", "Połączenie z nagłośnieniem"),
    f"DELETE {S}/speaker": ("settings", "Odłączono nagłośnienie"),
    f"PUT {S}/pitch": ("settings", "Zmiana tonacji: miejsce i folder"),
    f"PUT {S}/stems": ("settings", "Separacja"),
    f"PUT {S}/trends/settings": ("settings", "Statystyki"),
    f"PUT {S}/lyrics": ("settings", "Rozpoznawanie tekstu"),
    f"PUT {S}/demo": ("settings", "Dema"),
    f"PUT {S}/demo/variants": ("settings", "Inne wersje dema"),
    f"PUT {S}/link-preview": ("settings", "Podgląd linku do utworu"),
    f"PUT {S}/update": ("settings", "Automatyczne aktualizacje"),
    f"PUT {S}/backup": ("settings", "Kopie zapasowe"),
    f"PUT {S}/mail": ("settings", "Poczta"),
    f"DELETE {S}/mail": ("settings", "Odłączono pocztę"),
    f"PUT {S}/notices": ("settings", "Powiadomienia o problemach"),
    f"PUT {S}/inbox": ("settings", "Powiadomienia klientów"),
    f"PUT {S}/digest": ("settings", "E-mail z nowościami"),
    f"PUT {S}/ending": ("settings", "Kończące się dostępy"),
    f"PUT {S}/reports": ("settings", "Zgłaszanie pomyłek"),
    f"PUT {S}/missing": ("settings", "Czego szukają klienci"),
    f"PUT {S}/joining": ("settings", "Prośby o dostęp i kody"),
    f"PUT {S}/support": ("settings", "Wiadomości od klientów"),
    f"PUT {S}/broadcasts": ("settings", "Wiadomości do klientów"),
    f"PUT {S}/helpers": ("settings", "Pomocnicy"),
    f"PUT {S}/live-lists": ("settings", "Listy, które same się uzupełniają"),
    f"PUT {S}/list-trash": ("settings", "Kosz na listy"),
    f"PUT {S}/watches": ("settings", "Obserwowanie gatunków i wyszukiwań"),
    f"PUT {S}/personal": ("settings", "Personalizacja"),
    f"PUT {S}/visibility": ("settings", "Nowe utwory czekają na decyzję"),
    f"PUT {S}/genres": ("settings", "Podpowiedzi gatunku"),
    f"PUT {S}/gaps": ("settings", "Lista braków"),
    f"PUT {S}/albums": ("settings", "Porządek w albumach"),
    f"PUT {S}/uploads": ("settings", "Wgrywanie utworów"),
    f"PUT {S}/sound": ("settings", "Podobne nagrania i fałszywa jakość", _sound),
    f"PUT {S}/sharing": ("settings", "Ostrzeżenia o dzieleniu konta"),
    f"PUT {S}/track-links": ("settings", "Linki do pełnych utworów"),
    f"PUT {S}/content/words": ("settings", "Słownik niepożądanych treści"),
    f"PUT {S}/files": ("settings", "Zapisywanie poprawek w plikach", _files),
    f"PUT {S}/files/trash": ("settings", "Folder kosza na powtórki", lambda _conn, _params, body: (str(body.get("folder") or "domyślny"), "")),
    "PUT /api/requests/speaker": ("settings", "Odtwarzanie zgłoszeń przez nagłośnienie"),

    f"PUT {T}/key": ("tracks", "Poprawiono tonację", _track),
    f"PUT {T}/bpm": ("tracks", "Poprawiono tempo", _track),
    f"DELETE {T}/stems": ("tracks", "Usunięto rozdzielone ścieżki", _track),
    f"PUT {T}/lyrics": ("tracks", "Poprawiono tekst", _track),
    f"DELETE {T}/lyrics": ("tracks", "Usunięto tekst", _track),
    f"PUT {T}/demo": ("tracks", "Ustawiono demo", _track),
    f"DELETE {T}/demo": ("tracks", "Przywrócono automatyczne demo", _track),
    f"PATCH {T}/edits": ("tracks", "Poprawiono opis", _edited),
    f"DELETE {T}/edits": ("tracks", "Cofnięto poprawki opisu", _track),
    f"PUT {T}/cover": ("tracks", "Zmieniono okładkę", _track),
    f"DELETE {T}/cover": ("tracks", "Przywrócono okładkę", _track),
    f"PUT {T}/content": ("tracks", "Poprawiono oznaczenie treści", _track),
    f"PUT {T}/clean/places": ("tracks", "Poprawiono wyciszane miejsca", _track),
    f"POST {S}/clean/review": ("tracks", "Przejrzano wyciszenie"),
    "POST /api/edits": ("tracks", "Poprawiono opisy", _bulk_edit),
    "POST /api/edits/undo": ("tracks", "Cofnięto zbiorczą poprawkę opisów"),
    f"POST {S}/tidy": ("tracks", "Porządki w opisach", _count("items")),
    f"POST {S}/tidy/undo": ("tracks", "Cofnięto porządki w opisach"),
    f"POST {S}/genres": ("tracks", "Wpisano podpowiedziane gatunki", _count("items")),
    f"POST {S}/genres/undo": ("tracks", "Cofnięto podpowiedziane gatunki"),
    f"POST {S}/gaps/cover": ("tracks", "Zmieniono okładkę", lambda conn, _p, body: (_track_name(conn, body.get("id")), "")),
    f"POST {S}/albums": ("tracks", "Porządek w albumach", _albums),
    f"POST {S}/albums/undo": ("tracks", "Cofnięto porządek w albumach"),
    "POST /api/visibility": ("tracks", "Zmieniono widoczność", _seen),
    f"POST {S}/merges": ("tracks", "Scalono utwory", lambda conn, _p, body: (_track_name(conn, body.get("keep")), f"kopii: {len(body.get('copies') or [])}")),
    f"POST {S}/merges/identical": ("tracks", "Scalono wszystkie identyczne utwory"),
    f"DELETE {S}/merges/{{track_id}}": ("tracks", "Rozdzielono utwory", _track),
    f"POST {S}/artist-merges": ("tracks", "Połączono wykonawców", _artists),
    f"DELETE {S}/artist-merges": ("tracks", "Rozłączono wykonawców"),
    "POST /api/labels/tracks": ("tracks", "Zmieniono etykiety", _count("ids")),
    f"POST {S}/reports/done": ("tracks", "Rozpatrzono zgłoszone pomyłki"),
    "POST /api/uploads/{upload_id}/finish": ("tracks", "Wgrano utwór"),
    "DELETE /api/uploads/tracks/{track_id}": ("tracks", "Usunięto wgrany utwór", _track),
    f"PUT {S}/filenames": ("settings", "Nazwy plików z opisu"),
    f"POST {S}/filenames/rename": ("tracks", "Zlecono zmianę nazw plików", _approved("items")),
    f"POST {S}/filenames/history/undo": ("tracks", "Zlecono przywrócenie nazw plików", _files_of("file_renames")),
    f"DELETE {S}/filenames/history": ("tracks", "Usunięto listę zmienionych nazw plików"),
    f"POST {S}/files/write": ("tracks", "Zlecono zapis poprawek w plikach", _approved("items")),
    f"POST {S}/files/history/undo": ("tracks", "Zlecono cofnięcie zapisu w plikach", _files_of("file_writes")),
    f"DELETE {S}/files/history": ("tracks", "Usunięto dane do cofania zapisów w plikach"),
    f"POST {S}/files/trash": ("tracks", "Zlecono przeniesienie powtórek do kosza", _approved("ids")),
    f"POST {S}/files/trash/tracks": ("tracks", "Zlecono przeniesienie utworów do kosza", _count("tracks")),
    f"POST {S}/files/replace/{{key}}": ("tracks", "Zlecono podmianę pliku na lepszy", lambda conn, _params, body: (_track_name(conn, body.get("track_id")), "")),
    f"POST {S}/merges/decide": ("tracks", "Porównano kopie utworu", _decided),
    f"POST {S}/files/trash/restore": ("tracks", "Zlecono przywrócenie plików z kosza", _files_of("file_trash")),
    f"POST {S}/files/trash/delete": ("tracks", "Zlecono usunięcie plików z kosza na zawsze", _files_of("file_trash")),
    f"POST {S}/track-links": ("tracks", "Utworzono link do pełnego utworu", _new_link),
    f"DELETE {S}/track-links/{{link_id}}": ("tracks", "Usunięto link do pełnego utworu", _link),

    f"PUT {S}/home": ("shop", "Zmieniono stronę główną"),
    f"PUT {S}/track-page": ("shop", "Zmieniono układ strony utworu"),
    f"PUT {S}/notice": ("shop", "Ustawiono ogłoszenie"),
    f"DELETE {S}/notice": ("shop", "Usunięto ogłoszenie"),
    f"PUT {S}/brand": ("shop", "Zmieniono wygląd sklepu"),
    f"DELETE {S}/brand": ("shop", "Przywrócono domyślny wygląd"),
    f"PUT {S}/brand/logo": ("shop", "Zmieniono logo"),
    f"DELETE {S}/brand/logo": ("shop", "Usunięto logo"),
    f"PUT {S}/packs": ("shop", "Paczki utworów"),
    "POST /api/packs": ("shop", "Utworzono paczkę", _given("name")),
    "PATCH /api/packs/{pack_id}": ("shop", "Zmieniono paczkę", _name("packs", "pack_id")),
    "DELETE /api/packs/{pack_id}": ("shop", "Usunięto paczkę", _name("packs", "pack_id")),
    "POST /api/packs/{pack_id}/items": ("shop", "Dodano utwory do paczki", _name("packs", "pack_id")),
    "DELETE /api/packs/{pack_id}/items": ("shop", "Usunięto utwory z paczki", _name("packs", "pack_id")),
    "PUT /api/packs/{pack_id}/cover": ("shop", "Zmieniono okładkę paczki", _name("packs", "pack_id")),
    "DELETE /api/packs/{pack_id}/cover": ("shop", "Usunięto okładkę paczki", _name("packs", "pack_id")),
    f"PUT {S}/pages": ("shop", "Własne podstrony"),
    f"POST {S}/pages": ("shop", "Dodano podstronę", _given("title")),
    f"PUT {S}/pages/{{page_id}}": ("shop", "Zmieniono podstronę", _name("pages", "page_id", "title")),
    f"DELETE {S}/pages/{{page_id}}": ("shop", "Usunięto podstronę", _name("pages", "page_id", "title")),
    f"POST {S}/labels": ("shop", "Dodano etykietę", _given("name")),
    f"PATCH {S}/labels/{{label_id}}": ("shop", "Zmieniono nazwę etykiety", _name("labels", "label_id")),
    f"DELETE {S}/labels/{{label_id}}": ("shop", "Usunięto etykietę", _name("labels", "label_id")),

    f"PATCH {S}/joining/codes/{{code_id}}": ("accounts", "Włączono lub wyłączono kod dostępu", _name("access_codes", "code_id", "note")),
    f"DELETE {S}/joining/codes/{{code_id}}": ("accounts", "Usunięto kod dostępu", _name("access_codes", "code_id", "note")),
    f"POST {S}/sharing/{{user_id}}/fine": ("accounts", "Uznano za w porządku ostrzeżenie o dzieleniu konta", _person),

    f"POST {S}/broadcasts/sent": ("service", "Wysłano wiadomość do klientów", _given("title")),
    f"DELETE {S}/broadcasts/sent/{{broadcast_id}}": ("service", "Wycofano wiadomość do klientów", _name("broadcasts", "broadcast_id", "title")),
    f"POST {S}/support/threads/{{thread_id}}": ("service", "Odpowiedziano klientowi", _name("support_threads", "thread_id", "subject")),
    f"PATCH {S}/support/threads/{{thread_id}}": ("service", "Zamknięto lub otwarto rozmowę", _name("support_threads", "thread_id", "subject")),
    f"DELETE {S}/support/threads/{{thread_id}}": ("service", "Usunięto rozmowę", _name("support_threads", "thread_id", "subject")),
    "PATCH /api/requests/{request_id}": ("service", "Zmieniono zgłoszenie utworu", _request),
    "POST /api/requests/{request_id}/merge": ("service", "Połączono zgłoszenia utworu", _request),
    "POST /api/comments/{comment_id}/dismiss": ("service", "Zostawiono zgłoszony komentarz", _dismissed),
    f"DELETE {S}/missing": ("service", "Wyczyszczono listę wyszukiwań bez wyników"),

    "PUT /api/admin/password": ("system", "Zmieniono hasło administratora"),
    f"POST {S}/stats/reset": ("system", "Wyczyszczono statystyki"),
    f"POST {S}/stats/undo": ("system", "Przywrócono statystyki"),
    f"DELETE {S}/stems/cache": ("system", "Usunięto wszystkie rozdzielone ścieżki"),
    f"POST {S}/stems/results/batch": ("system", "Zmieniono wybrane rozdzielone ścieżki"),
    f"POST {S}/stems/models/{{model_id}}": ("system", "Pobrano model separacji", _param("model_id")),
    f"DELETE {S}/stems/models/{{model_id}}": ("system", "Usunięto model separacji", _param("model_id")),
    f"POST {S}/stems/service/restart": ("system", "Uruchomiono ponownie kontener separacji"),
    f"POST {S}/update/run": ("system", "Uruchomiono aktualizację"),
    f"POST {S}/backup": ("system", "Utworzono kopię zapasową"),
    f"POST {S}/backup/upload": ("system", "Wgrano kopię zapasową"),
    f"POST {S}/backup/{{name}}/link": ("system", "Pobrano kopię zapasową", _param("name")),
    f"POST {S}/backup/{{name}}/delete": ("system", "Usunięto kopię zapasową", _param("name")),
    f"POST {S}/backup/{{name}}/restore": ("system", "Przywrócono kopię zapasową", _param("name")),
}

_ACCOUNT_LOG = "ma dokładniejszy wpis z users.log"
_WORK = "zlecenie dla serwera, niczego nie zmienia w sklepie"
_ORDER = "sama kolejność; układa się ją wieloma ruchami"
SKIPPED: dict[str, str] = {
    **dict.fromkeys(("POST /api/users", "POST /api/users/bulk", "POST /api/users/import", "PATCH /api/users/{user_id}", "DELETE /api/users/{user_id}", "DELETE /api/users/{user_id}/sessions",
                     "POST /api/users/{user_id}/reset-link", f"POST {S}/ending/extend", f"POST {S}/groups", f"PUT {S}/groups/{{group_id}}", f"DELETE {S}/groups/{{group_id}}",
                     f"POST {S}/joining/codes", f"POST {S}/joining/requests/{{user_id}}", "DELETE /api/requests/{request_id}"), _ACCOUNT_LOG),
    **dict.fromkeys(("POST /api/users/import/check", "POST /api/edits/preview", "PUT /api/edits/cover", f"POST {S}/uploads/check", f"POST {S}/brand/logo", "POST /api/labels/of"), "podgląd albo sprawdzenie, niczego nie zmienia"),
    **dict.fromkeys(("POST /api/scan", f"POST {S}/navidrome/sync", f"POST {T}/lyrics", f"POST {S}/content/check", f"POST {S}/quality/check", f"DELETE {S}/quality/check", f"POST {S}/albums/compare", f"DELETE {S}/albums/compare", f"POST {S}/sound/check", f"DELETE {S}/sound/check", f"POST {S}/genres/run", f"DELETE {S}/genres/run",
                     f"POST {S}/mail/test", f"POST {S}/notices/test", f"POST {S}/digest/test", "POST /api/requests/speaker/{action}"), _WORK),
    **dict.fromkeys((f"PUT {S}/stems/queue", f"DELETE {S}/stems/queue", f"POST {S}/stems/queue/batch", f"POST {S}/stems/queue/{{kind}}/{{key}}/first", f"DELETE {S}/stems/queue/{{kind}}/{{key}}"), "kolejka przetwarzania, a nie stan sklepu"),
    **dict.fromkeys((f"PUT {S}/packs/order", "PUT /api/packs/{pack_id}/order", f"PUT {S}/pages/order", f"PUT {S}/labels/order"), _ORDER),
    **dict.fromkeys(("POST /api/uploads", "PUT /api/uploads/{upload_id}", "DELETE /api/uploads/{upload_id}"), "przesyłanie w częściach; wpis powstaje po zakończeniu"),
    **dict.fromkeys(("PUT /api/preview", "DELETE /api/preview", f"PUT {S}/first-steps", f"POST {S}/tidy/skips", f"DELETE {S}/tidy/skips", f"POST {S}/genres/skips", f"DELETE {S}/genres/skips", f"POST {S}/gaps/skips", f"DELETE {S}/gaps/skips/{{kind}}",
                     f"POST {S}/albums/skips", f"DELETE {S}/albums/skips", f"POST {S}/sound/skips", f"DELETE {S}/sound/skips", f"POST {S}/missing/delete"),
                    "widok administratora, klienci nic z tego nie mają"),
    f"POST {S}/files/check": "próbny zapis, po którym nic nie zostaje",
    **dict.fromkeys((f"POST {S}/files/replace", f"PUT {S}/files/replace/{{key}}", f"DELETE {S}/files/replace/{{key}}", f"POST {S}/files/replace/{{key}}/check"), "przesyłanie i sprawdzenie pliku; wpis powstaje po zatwierdzeniu"),
    f"DELETE {S}/quality/kept": "widok administratora, klienci nic z tego nie mają",
    f"DELETE {S}/files/job": "zatrzymuje zadanie; jego rozpoczęcie ma już wpis",
    f"DELETE {S}/track-links": "usuwa tylko linki, które i tak nie działają",
}


# --- zapis ------------------------------------------------------------------------

def enabled(conn: sqlite3.Connection) -> bool:
    return bool(db.get_setting(conn, SETTING, {}).get("on", True))


async def prepare(request: Request) -> None:
    """Przed zmianą: kto, co i czego dotyczy. Woła access.guard przy każdym żądaniu, które coś zmienia."""
    entry = ENTRIES.get(f"{request.method} {request.scope['route'].path}")
    if entry is None:
        return
    body = {}
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            body = await request.json()
        except ValueError:
            return                       # trasa sama odmówi
    request.scope["melodex.journal"] = await run_in_threadpool(_describe, request, entry, body if isinstance(body, dict) else {})


def _describe(request: Request, entry: tuple, body: dict) -> tuple | None:
    from .main import current_user  # main importuje access, a access ten moduł

    area, text, describe = (*entry, _plain)[:3]
    with db.closing(db.connect(request.app.state.settings.db_path)) as conn:
        switching = entry is ENTRIES[SWITCH]
        if not (enabled(conn) or switching):
            return None
        user = current_user(request, conn)
        try:
            target, detail = describe(conn, request.path_params, body)
        except Exception as exc:         # dziennik nie może zatrzymać zmiany; złe dane odrzuci sama trasa
            log.warning("Dziennik: brak opisu dla „%s”: %s", text, exc)
            target = detail = ""
    return user["name"] if user else "Administrator", bool(user and user["role"] != "admin"), area, text, str(target)[:TARGET_MAX], str(detail)[:DETAIL_MAX]


def _write(db_path, entry: tuple) -> None:
    try:
        with db.closing(db.connect(db_path)) as conn, db.transaction(conn):
            conn.execute("INSERT INTO journal(at, actor, helper, area, text, target, detail) VALUES(?, ?, ?, ?, ?, ?, ?)", (utcnow(), *entry))
            conn.execute("DELETE FROM journal WHERE id <= (SELECT MAX(id) FROM journal) - ?", (KEEP,))
    except sqlite3.Error as exc:         # zmiana już się udała
        log.warning("Dziennik: nie zapisano wpisu „%s”: %s", entry[3], exc)


class Middleware:
    """Zapisuje wpis, gdy odpowiedź mówi, że zmiana się udała: zanim strona ją dostanie, więc od razu widać go w dzienniku."""

    def __init__(self, app, db_path) -> None:
        self.app, self.db_path = app, db_path

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            return await self.app(scope, receive, send)

        async def sending(message):
            if message["type"] == "http.response.start" and message["status"] < 300 and (entry := scope.pop("melodex.journal", None)):
                await run_in_threadpool(_write, self.db_path, entry)
            await send(message)

        await self.app(scope, receive, sending)


# --- odczyt -----------------------------------------------------------------------

_ACCOUNT_AREA = "CASE WHEN action IN ('comment_deleted', 'request_deleted') THEN 'service' ELSE 'accounts' END"
_ALL = ("(SELECT 'j' || id AS id, at, actor, helper, area, text, NULL AS action, target, detail, 1 AS src, id AS n FROM journal "
        f"UNION ALL SELECT 'a' || id, at, actor, 0, {_ACCOUNT_AREA}, NULL, action, target, COALESCE(detail, ''), 0, id FROM account_log)")


def page(conn: sqlite3.Connection, area: str | None, actor: str | None, q: str, limit: int, offset: int) -> dict:
    """Oba dzienniki razem, od najnowszego. `q` szuka w tym, czego dotyczyła zmiana."""
    conn.create_function("fold", 1, lambda s: fold(s or ""), deterministic=True)
    where, params = ["1"], []
    if area:
        where.append("area = ?")
        params.append(area)
    if actor:
        where.append("actor = ?")
        params.append(actor)
    for word in q.split()[:10]:
        where.append("instr(fold(COALESCE(text, '') || ' ' || target || ' ' || detail), fold(?)) > 0")
        params.append(word)
    clause = " AND ".join(where)
    total = conn.execute(f"SELECT COUNT(*) FROM {_ALL} WHERE {clause}", params).fetchone()[0]
    rows = conn.execute(f"SELECT id, at, actor, helper, area, text, action, target, detail FROM {_ALL} WHERE {clause} ORDER BY at DESC, src DESC, n DESC LIMIT ? OFFSET ?", (*params, limit, offset)).fetchall()
    return {"on": enabled(conn), "total": total, "areas": [{"id": k, "name": v} for k, v in AREAS.items()],
            "actors": [r[0] for r in conn.execute(f"SELECT DISTINCT actor FROM {_ALL} ORDER BY fold(actor) LIMIT 200")],
            "items": [{**dict(r), "helper": bool(r["helper"])} for r in rows]}
