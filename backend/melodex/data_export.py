"""„Pobierz moje dane”: wszystko, co sklep trzyma o jednym koncie, w jednym pliku ZIP. Kontrakt: docs/API.md, „Pobranie swoich danych”.

W środku jest komplet jako JSON oraz to, co najczęściej się przegląda, jako arkusze CSV. Każda tabela z danymi osoby musi trafić do `collect` albo do
`SKIPPED` z powodem; pilnuje tego test_data_export.py. Cudzych danych tu nie ma: współtwórcy list, autorzy odpowiedzi i zgłaszający są pominięci,
a utwór, którego ta osoba teraz nie widzi, nie zdradza tytułu.
"""
from __future__ import annotations

import csv
import io
import json
import sqlite3
import zipfile

from . import access, accounts, content, db, groups, list_trash, live_rules
from .text import fold

FEATURE = "my-data"
HIDDEN = "Utwór obecnie niedostępny"
SKIPPED = {
    "password_resets": "jednorazowy link do hasła: sam skrót i termin, a pokazanie go osłabiłoby konto",
    "comment_reports": "co ta osoba zgłosiła u innych: dotyczy cudzych komentarzy, a wpis znika po rozpatrzeniu",
}


def enabled(conn: sqlite3.Connection) -> bool:
    return bool(db.get_setting(conn, "accounts", {}).get("data_export", True))


def features(conn: sqlite3.Connection, user: sqlite3.Row | None) -> list[str]:
    return [FEATURE] if user is not None and enabled(conn) else []


def _tracks(table: str, columns: str, where: str) -> str:
    """Wiersze z tabeli, która trzyma id utworu, z tytułem widocznym dla tej osoby (visibility.py zawęża `tracks` i wypełnia `unseen`)."""
    hidden = "x.track_id IN (SELECT track_id FROM unseen)"
    return (f"SELECT CASE WHEN {hidden} THEN '{HIDDEN}' ELSE COALESCE(t.title, g.title) END AS tytul, "
            f"CASE WHEN {hidden} THEN NULL ELSE COALESCE(t.artist, g.artist) END AS wykonawca, {columns} FROM {table} x "
            f"LEFT JOIN tracks t ON t.id = x.track_id LEFT JOIN gone_tracks g ON g.id = x.track_id WHERE {where}")


def _name(conn: sqlite3.Connection, track_id: int) -> str:
    r = conn.execute(_tracks("(SELECT ? AS track_id)", "1", "1"), (track_id,)).fetchone()
    return " – ".join(filter(None, (r["wykonawca"], r["tytul"]))) or HIDDEN


def collect(conn: sqlite3.Connection, user: sqlite3.Row) -> dict:
    me = user["id"]
    rows = lambda sql, *params: [dict(r) for r in conn.execute(sql, params or (me,))]  # noqa: E731
    one = lambda sql: next(iter(rows(sql)), None)  # noqa: E731

    def own_list(r: sqlite3.Row) -> dict:
        rule = live_rules.of_list(conn, r["id"])
        return {"nazwa": r["name"], "opis": r["description"], "widocznosc": r["visibility"], "utworzona": r["created_at"], "zmieniona": r["updated_at"],
                "wspoltworcow": conn.execute("SELECT COUNT(*) FROM list_members WHERE list_id = ?", (r["id"],)).fetchone()[0], "warunki": rule,
                "utwory": [] if rule else rows(_tracks("list_items", "x.added_at AS dodano, x.note AS notatka, x.semitones AS poltony", "x.list_id = ? ORDER BY x.position, x.id"), r["id"])}

    def binned(r: sqlite3.Row) -> dict:
        return {"nazwa": r["name"], "usunieta": r["deleted_at"], "utwory": [_name(conn, i["track_id"]) for i in list_trash.unpack(json.loads(r["data"])["items"])]}

    def talk(r: sqlite3.Row) -> dict:
        return {"temat": r["subject"], "utwor": r["track"], "zaczeta": r["created_at"], "zamknieta": bool(r["closed"]),
                "wiadomosci": rows("SELECT CASE WHEN staff THEN 'obsługa' ELSE 'ja' END AS kto, at AS kiedy, text AS tresc FROM support_messages WHERE thread_id = ? ORDER BY id", r["id"])}

    prefs = one("SELECT sections AS uklad, genres AS gatunki, tiles AS kafle, start, updated_at AS zmieniono FROM user_prefs WHERE user_id = ?")
    if prefs:
        prefs = {**prefs, "uklad": json.loads(prefs["uklad"]) if prefs["uklad"] else None, "gatunki": json.loads(prefs["gatunki"])}
    muted = one("SELECT off FROM inbox_prefs WHERE user_id = ?")
    return {
        "konto": {"nazwa": user["name"], "email": user["email"], "rola": user["role"], "pomocnik": bool(user["helper"]), "utworzone": user["created_at"], "ostatnio_aktywne": user["last_active"],
                  "pelny_dostep": access.full(user), "pelny_dostep_do": user["access_until"], "limit_pobran": access.limit_of(user), "grupa": groups.shown_name(conn, user),
                  "w_grupie_od": user["group_since"], "zapisywanie_historii": bool(user["history_on"]), "usuwanie_tresci": content.names(user["clean"]) or []},
        "zdjecie": conn.execute("SELECT 1 FROM avatars WHERE user_id = ?", (me,)).fetchone() is not None,
        "ulubione": rows(_tracks("favorites", "x.added_at AS dodano", "x.user_id = ? ORDER BY x.id DESC")),
        "listy": [own_list(r) for r in conn.execute("SELECT * FROM lists WHERE owner_id = ? ORDER BY id", (me,)).fetchall()],
        "listy_wspoltworzone": rows("SELECT l.name AS nazwa, m.joined_at AS od FROM list_members m JOIN lists l ON l.id = m.list_id WHERE m.user_id = ? ORDER BY m.joined_at"),
        "dodane_do_cudzych_list": rows(_tracks("list_items", "x.added_at AS dodano, (SELECT name FROM lists WHERE id = x.list_id) AS lista",
                                               "x.added_by = ? AND x.list_id NOT IN (SELECT id FROM lists WHERE owner_id = x.added_by) ORDER BY x.id")),
        "kosz_list": [binned(r) for r in conn.execute("SELECT * FROM deleted_lists WHERE owner_id = ? ORDER BY id", (me,)).fetchall()],
        "historia": rows(_tracks("history", "CASE x.kind WHEN 'play' THEN 'odtworzenie' ELSE 'pobranie' END AS rodzaj, x.at AS kiedy, x.seconds AS sekund", "x.user_id = ? ORDER BY x.id DESC")),
        "oceny": rows(_tracks("ratings", "x.value AS ocena", "x.user_id = ?")),
        "tonacje": rows(_tracks("user_keys", "x.semitones AS poltony", "x.user_id = ?")),
        "fragmenty": rows(_tracks("loops", "x.name AS nazwa, x.start_sec AS od_sekundy, x.end_sec AS do_sekundy, x.tempo AS tempo_procent, x.created_at AS kiedy", "x.user_id = ? ORDER BY x.track_id, x.start_sec")),
        "uklady": [{**r, "czesci": json.loads(r["czesci"])} for r in rows(_tracks("arrangements", "x.name AS nazwa, x.parts AS czesci, x.ending AS wyciszenie_na_koncu, x.semitones AS poltony, x.created_at AS kiedy", "x.user_id = ? ORDER BY x.track_id, x.id"))],
        "podzial_na_glosy": [{**r, "imiona": json.loads(r["imiona"]), "wersy": json.loads(r["wersy"])} for r in rows(_tracks("duets", "x.names AS imiona, x.parts AS wersy, x.updated_at AS kiedy", "x.user_id = ? ORDER BY x.track_id"))],
        "wiele_urzadzen_naraz": one("SELECT devices AS najwiecej_urzadzen, addresses AS z_ilu_adresow, since AS od, last_at AS ostatnio, days AS dni FROM account_sharing WHERE user_id = ?"),
        "glos": one("SELECT low AS najnizszy_midi, high AS najwyzszy_midi, at AS kiedy FROM user_voice WHERE user_id = ?"),
        "komentarze": [{"kiedy": c["created_at"], "utwor": _name(conn, c["track_id"]) if c["track_id"] else None, "lista": c["list_name"], "tresc": c["text"]} for c in conn.execute(
            "SELECT c.*, (SELECT name FROM lists WHERE id = c.list_id) AS list_name FROM comments c WHERE c.user_id = ? ORDER BY c.id", (me,)).fetchall()],
        "komentarze_w_koszu": [{"kiedy": c["created_at"], "tresc": c["text"]} for c in (json.loads(r["data"]) for r in conn.execute("SELECT data FROM deleted_list_comments WHERE user_id = ? ORDER BY id", (me,)))],
        "zgloszenia_utworow": rows("SELECT r.title AS tytul, r.artist AS wykonawca, r.status, v.note AS dopisek, v.created_at AS kiedy FROM request_votes v JOIN requests r ON r.id = v.request_id WHERE v.user_id = ? ORDER BY v.created_at"),
        "zgloszone_pomylki": rows("SELECT track AS utwor, kind AS rodzaj, at_sec AS sekunda, note AS opis, created_at AS kiedy, done_at AS zalatwione FROM track_reports WHERE user_id = ? ORDER BY id"),
        "rozmowy_z_obsluga": [talk(r) for r in conn.execute("SELECT * FROM support_threads WHERE user_id = ? ORDER BY id", (me,)).fetchall()],
        "obserwowani_wykonawcy": rows("SELECT artist AS wykonawca, since AS od FROM follows WHERE user_id = ? ORDER BY artist"),
        "obserwowane_wyszukiwania": rows("SELECT q AS tekst, category_name AS kategoria, since AS od FROM watches WHERE user_id = ? ORDER BY id"),
        "powiadomienia": [{**r, "tresc": json.loads(r["tresc"])} for r in rows("SELECT kind AS rodzaj, at AS kiedy, read AS przeczytane, data AS tresc FROM inbox WHERE user_id = ? AND NOT gone ORDER BY id DESC")],
        "wylaczone_powiadomienia": json.loads(muted["off"]) if muted else [],
        "email_z_nowosciami": one("SELECT every AS co_ile, since AS od FROM digest_subs WHERE user_id = ?"),
        "wyglad": prefs,
        "prosba_o_dostep": one("SELECT status, note AS tresc, answer AS odpowiedz, created_at AS kiedy, decided_at AS rozpatrzona FROM access_requests WHERE user_id = ?"),
        "uzyte_kody": rows("SELECT c.code AS kod, u.at AS kiedy FROM access_code_uses u JOIN access_codes c ON c.id = u.code_id WHERE u.user_id = ? ORDER BY u.at"),
        "limit_pobran_wykorzystany": rows("SELECT item AS plik, at AS kiedy FROM download_log WHERE user_id = ? ORDER BY at"),
        "wersje_demo_dzisiaj": rows(_tracks("demo_orders", "x.day AS dzien, x.kind AS rodzaj, x.semitones AS poltony", "x.user_id = ?")),
        "zgody": rows("""SELECT c.title AS dokument, c.version AS wersja, c.at AS kiedy, (SELECT body FROM page_versions v WHERE v.page_id = c.page_id AND v.version = c.version) AS tresc
                         FROM consents c WHERE c.user_id = ? ORDER BY c.at"""),
        "zalogowane_urzadzenia": [{"urzadzenie": accounts.device(s["user_agent"]), "adres_ip": s["ip"], "zalogowane": s["created_at"], "ostatnio": s["last_seen"]}
                                  for s in conn.execute("SELECT user_agent, ip, created_at, last_seen FROM sessions WHERE user_id = ? ORDER BY id", (me,))],
    }


def _sheet(head: list[str], lines: list[list]) -> bytes:
    out = io.StringIO()
    # Komórka zaczynająca się jak formuła dostaje apostrof: treść komentarza nie może się w arkuszu wykonać.
    safe = lambda v: "" if v is None else f"'{v}" if isinstance(v, str) and v[:1] in "=+-@\t\r" and v else v  # noqa: E731
    csv.writer(out, delimiter=";", quoting=csv.QUOTE_ALL, lineterminator="\r\n").writerows([head, *([safe(v) for v in line] for line in lines)])
    return b"\xef\xbb\xbf" + out.getvalue().encode("utf-8", "replace")


README = """Twoje dane ze sklepu {shop}, stan na {at} (czas UTC).

dane.json: wszystko, co sklep ma o Twoim koncie, w formacie, który odczytają też inne programy.
Pliki CSV: to samo w częściach, do otwarcia w arkuszu. Są tylko dla tego, co masz na koncie.

Pliku nie udostępniaj: są w nim Twój e-mail, historia słuchania i rozmowy z obsługą.
"""


def build(conn: sqlite3.Connection, user: sqlite3.Row, shop: str) -> bytes:
    data, at = collect(conn, user), accounts.utcnow()
    pick = lambda items, *keys: [[i[k] for k in keys] for i in items]  # noqa: E731
    sheets = {
        "ulubione.csv": (["Tytuł", "Wykonawca", "Dodano"], pick(data["ulubione"], "tytul", "wykonawca", "dodano")),
        "listy.csv": (["Lista", "Tytuł", "Wykonawca", "Dodano", "Notatka", "Półtony"], [[x["nazwa"], *line] for x in data["listy"] for line in pick(x["utwory"], "tytul", "wykonawca", "dodano", "notatka", "poltony")]),
        "historia.csv": (["Kiedy", "Co", "Tytuł", "Wykonawca", "Sekund"], pick(data["historia"], "kiedy", "rodzaj", "tytul", "wykonawca", "sekund")),
        "oceny.csv": (["Tytuł", "Wykonawca", "Ocena"], pick(data["oceny"], "tytul", "wykonawca", "ocena")),
        "komentarze.csv": (["Kiedy", "Utwór", "Lista", "Treść"], pick(data["komentarze"], "kiedy", "utwor", "lista", "tresc")),
        "zgloszenia.csv": (["Kiedy", "Tytuł", "Wykonawca", "Dopisek"], pick(data["zgloszenia_utworow"], "kiedy", "tytul", "wykonawca", "dopisek")),
        "rozmowy.csv": (["Temat", "Kiedy", "Kto", "Treść"], [[t["temat"], *line] for t in data["rozmowy_z_obsluga"] for line in pick(t["wiadomosci"], "kiedy", "kto", "tresc")]),
        "zgody.csv": (["Dokument", "Wersja", "Kiedy"], pick(data["zgody"], "dokument", "wersja", "kiedy")),
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("czytaj.txt", "\ufeff" + README.format(shop=shop, at=at.replace("T", " ").rstrip("Z")).replace("\n", "\r\n"))
        z.writestr("dane.json", json.dumps({"sklep": shop, "stan_na": at, **data}, ensure_ascii=False, indent=2))
        for name, (head, lines) in sheets.items():
            if lines:
                z.writestr(name, _sheet(head, lines))
        if picture := conn.execute("SELECT data FROM avatars WHERE user_id = ?", (user["id"],)).fetchone():
            z.writestr("zdjecie.webp", picture["data"])
    return out.getvalue()


def filename(user: sqlite3.Row) -> str:
    slug = "".join(c if c.isascii() and c.isalnum() else "-" for c in fold(user["name"])).strip("-")
    return f"moje-dane-{slug or 'konto'}-{accounts.utcnow()[:10]}.zip"
