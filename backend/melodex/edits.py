"""Poprawki opisów utworów. Trafiają do bazy, a poprawiony opis dostaje pobierana kopia (tagcopy.py). Kontrakt: docs/API.md.
Plik z muzyką zmienia dopiero zapis zatwierdzony przez administratora (filewrites.py); `written` znaczy, że poprawka jest już w pliku.

`track_edits` pamięta poprawione pola, a przy każdym wartość z pliku (`file_value`). Kolumny w `tracks` to opis obowiązujący,
więc reszta Melodexa nie musi wiedzieć o poprawkach. Kto zapisuje do `tracks` wartości z pliku (skaner, gatunki z Navidrome),
woła potem overlay().
"""
from __future__ import annotations

import io
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import Counter
from contextlib import suppress
from pathlib import Path

from PIL import Image, ImageOps

from . import artists, db, search, tagcopy
from .accounts import clean, iso, utcnow
from .media import _atomic_write
from .metadata import UNKNOWN_ARTIST
from .text import fold, main_artist, song_key

log = logging.getLogger(__name__)

FIELDS = ("title", "artist", "album", "year", "genre", "track_no")
COVER = "cover"
LIMITS = {"title": 300, "artist": 300, "album": 300, "genre": 100}
LABELS = {"title": "Tytuł", "artist": "Wykonawca", "album": "Album", "genre": "Gatunek"}

COVER_BYTES, COVER_PIXELS, COVER_SIDE = 10 * 1024 * 1024, 24_000_000, 1400
SHARED = "w"  # początek nazwy okładki wspólnej dla wielu utworów
UNUSED_AFTER = 3600   # młodszy plik okładki może należeć do zapisu, który jeszcze trwa
_VARIANT = re.compile(r"\d+_e(.+)_\d+\.jpg")
_decoding = threading.Lock()   # rozkodowany obraz zajmuje do 100 MB, więc najwyżej jeden naraz


# --- pola ------------------------------------------------------------------------

def _columns(field: str, value) -> dict:
    """Kolumny `tracks`, które wynikają z poprawionego pola."""
    if field == "title":
        return {"title": value, "sort_title": fold(value), "song_key": song_key(value)}
    if field == "artist":
        return {"artist": value, "sort_artist": fold(value), "main_artist": main_artist(value), "own_artist": None}
    if field == COVER:
        return {"cover_edit": value, "has_cover": 1}
    return {field: value}


def _own(row: sqlite3.Row, field: str):
    """Wartość pola bez wspólnej pisowni wykonawcy (artists.py)."""
    return row["own_artist"] if field == "artist" and row["own_artist"] else row[field]


def _original(row: sqlite3.Row, field: str, file_value) -> dict:
    """Kolumny `tracks` po powrocie do wartości z pliku. Gatunek z Navidrome jest ważniejszy niż ten z pliku."""
    if field == "genre":
        return {"genre": _file_genre(row)}
    if field == COVER:
        return {"cover_edit": None, "has_cover": int(file_value or 0)}
    return _columns(field, file_value)


def _file_genre(row: sqlite3.Row) -> str | None:
    return row["nav_genre"] or row["file_genre"]


def _write(conn: sqlite3.Connection, track_id: int, columns: dict) -> None:
    if columns:
        conn.execute(f"UPDATE main.tracks SET {', '.join(f'{c} = :{c}' for c in columns)} WHERE id = :id", {**columns, "id": track_id})


def _rows(conn: sqlite3.Connection, track_id: int) -> dict[str, sqlite3.Row]:
    return {r["field"]: r for r in conn.execute("SELECT * FROM track_edits WHERE track_id = ?", (track_id,))}


def overlay(conn: sqlite3.Connection, track_id: int, *, scanned: bool = False, changed: bool = False) -> None:
    """Nakłada poprawki po zapisie do `tracks`. `scanned`: wiersz ma właśnie komplet wartości z pliku, więc zapamiętujemy je.
    `changed`: ktoś zmienił plik. Poprawka, która już w nim była, ustępuje wtedy temu, co plik mówi teraz."""
    edits = _rows(conn, track_id)
    if not edits:
        return
    if scanned:
        row = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
        for f in [f for f, e in edits.items() if changed and e["written"]
                  and (f in (COVER, "genre") or e["file_value"] == e["value"] or row[f] != e["file_value"])]:
            conn.execute("DELETE FROM track_edits WHERE track_id = ? AND field = ?", (track_id, f))
            del edits[f]
            if f == COVER:
                _write(conn, track_id, {"cover_edit": None})
        conn.executemany("UPDATE track_edits SET file_value = ? WHERE track_id = ? AND field = ?",
                         [(row["has_cover"] if f == COVER else row[f], track_id, f) for f in edits if f != "genre"])
    columns: dict = {}
    for field, edit in edits.items():
        if field == "artist" and not scanned:
            continue   # po skanie bez zmian: ma już pisownię po scaleniu
        columns |= _columns(field, edit["value"])
    _write(conn, track_id, columns)


def normalize(field: str, value) -> tuple[object, str | None]:
    """(wartość do zapisania, błąd). Pusty tekst to brak wartości; tytuł i wykonawca są wymagane."""
    if field == "year":
        return value, None if value is None or 1000 <= value <= 2999 else "Rok musi mieć cztery cyfry, od 1000 do 2999"
    if field == "track_no":
        return value, None if value is None or 1 <= value <= 9999 else "Numer utworu to liczba od 1 do 9999"
    text = clean(value or "")
    if text is None:
        return None, f"{LABELS[field]}: usuń znaki sterujące"
    if len(text) > LIMITS[field]:
        return None, f"{LABELS[field]} może mieć najwyżej {LIMITS[field]} znaków"
    if not text and field in ("title", "artist"):
        return None, f"{LABELS[field]} nie może być pusty"
    return text or None, None


def _same(file_value, value) -> bool:
    return value == (clean(file_value) or None if isinstance(file_value, str) else file_value)


def save(conn: sqlite3.Connection, track_id: int, changes: dict, reset: set[str] = frozenset()) -> str | None:
    """Zapisuje znormalizowane `changes` i cofa pola z `reset`. KeyError, gdy nie ma utworu. Zwraca okładkę, która wyszła z użycia.

    Wartość taka sama jak w pliku nie jest poprawką: pole znowu idzie za plikiem.
    """
    with db.transaction(conn):
        names: set[str] = set()
        unused = _apply(conn, track_id, changes, reset, names=names)
        _unify(conn, names)
        return unused


def _unify(conn: sqlite3.Connection, names: set[str]) -> None:
    """Wspólna pisownia wykonawców, których dotknęły poprawki; raz na nazwę, nie raz na utwór."""
    if len(names) > 20:   # każda nazwa to przejście po całej bibliotece, więc taniej raz po wszystkich
        artists.unify(conn)
        return
    for name in {fold(n): n for n in sorted(names)}.values():
        artists.unify(conn, name)


def _apply(conn: sqlite3.Connection, track_id: int, changes: dict, reset: set[str] = frozenset(), at: dict = {}, *,
           names: set[str], restore: bool = False) -> str | None:
    """save() w transakcji wołającego. `at`: czas poprawki dla pola, domyślnie teraz. `restore`: wraca dawna poprawka, także równa wartości z pliku.
    `names`: tu dopisuje wykonawców, dla których trzeba potem wywołać _unify()."""
    row = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
    if row is None:
        raise KeyError(track_id)
    edits, now, columns = _rows(conn, track_id), utcnow(), {}
    for field in {**changes, **dict.fromkeys(reset)}:
        old = edits.get(field)
        if field == "genre":
            file_value = _file_genre(row)
        elif old:
            file_value = old["file_value"]
        else:
            file_value = row["has_cover"] if field == COVER else _own(row, field)
        if field in reset or (field != COVER and not restore and _same(file_value, changes[field])):
            if old:
                conn.execute("DELETE FROM track_edits WHERE track_id = ? AND field = ?", (track_id, field))
                columns |= _original(row, field, file_value)
        elif old is None or old["value"] != changes[field]:
            conn.execute("INSERT OR REPLACE INTO track_edits(track_id, field, value, file_value, at) VALUES(?, ?, ?, ?, ?)",
                         (track_id, field, changes[field], None if field == "genre" else file_value, at.get(field, now)))
            columns |= _columns(field, changes[field])
    if not columns:
        return None
    _write(conn, track_id, columns)
    if "main_artist" in columns:
        old = row["main_artist"] or row["artist"]
        _follow(conn, old, columns["main_artist"])
        names |= {old, columns["main_artist"]}
    search.index_track(conn, track_id)
    return row["cover_edit"] if "cover_edit" in columns else None


def _follow(conn: sqlite3.Connection, old: str, new: str) -> None:
    """Gdy poprawka usunęła ostatni utwór pod starą nazwą, obserwujący dostają nową. Stara zostaje, na wypadek cofnięcia."""
    if old == new or UNKNOWN_ARTIST in (old, new) \
            or conn.execute("SELECT 1 FROM tracks WHERE COALESCE(main_artist, artist) = ? LIMIT 1", (old,)).fetchone():
        return
    conn.execute("INSERT OR IGNORE INTO follows(user_id, artist, since, seen) SELECT user_id, ?, since, seen FROM follows WHERE artist = ?", (new, old))


# --- wiele utworów naraz ------------------------------------------------------------

BULK_MAX = 500          # tyle utworów da się naraz zaznaczyć (web/js/components/select.js)
BULK_FIELDS = ("artist", "album", "year", "genre", COVER)
UNDO_FOR = 24 * 3600    # tak długo czekają okładki potrzebne do cofnięcia
COVER_UNDO = ("albums_undo",)   # History.setting tych zatwierdzeń, które zmieniają też okładki
_UNDO = "edits_undo"    # {"id", "at", "values": {pole: wartość}, "before": {id utworu: {pole: null | [value, at]}}}


class Gone(Exception):
    """Któregoś z utworów nie ma już w bibliotece albo zniknęła przesłana okładka."""


def bulk_tracks(conn: sqlite3.Connection, ids: list[int]) -> list[sqlite3.Row]:
    ids = list(dict.fromkeys(ids))
    rows = conn.execute(f"SELECT * FROM tracks WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()
    if len(rows) != len(ids):
        raise Gone("Części zaznaczonych utworów nie ma już w bibliotece. Odśwież stronę i zaznacz je jeszcze raz")
    return rows


def _changing(row: sqlite3.Row, values: dict) -> dict:
    return {f: v for f, v in values.items() if row["cover_edit" if f == COVER else f] != v}


def preview(rows: list[sqlite3.Row], values: dict) -> dict:
    """Obecne wartości wspólnych pól i to, ilu utworom coś zmieni zapis `values`."""
    fields = {}
    for f in BULK_FIELDS[:-1]:
        found = Counter(r[f] for r in rows)
        fields[f] = {"mixed": len(found) > 1, "value": rows[0][f] if len(found) == 1 else None, "distinct": len(found),
                     "examples": [v for v, _ in found.most_common(3)], "changes": sum(f in _changing(r, values) for r in rows)}
    same = len(rows) == 1 or len({r["cover_edit"] for r in rows}) == 1 and rows[0]["cover_edit"] is not None  # okładek z plików nie porównujemy
    some = any(r["has_cover"] for r in rows)
    return {"total": len(rows), "changed": sum(bool(_changing(r, values)) for r in rows), "fields": fields,
            "cover": {"mixed": some and not same, "track_id": rows[0]["id"] if same and some else None, "changes": sum(COVER in _changing(r, values) for r in rows)}}


def save_many(conn: sqlite3.Connection, folder: Path, ids: list[int], values: dict) -> tuple[int, str | None, set]:
    """Ustawia wspólne `values` wszystkim albo żadnemu. (ilu utworom coś zmienił, identyfikator do cofnięcia, okładki po poprzednim cofaniu)."""
    with db.transaction(conn):
        rows = bulk_tracks(conn, ids)
        if COVER in values:
            try:
                os.utime(cover_path(folder, values[COVER]))  # sweep() nie usunie młodego pliku
            except OSError:
                raise Gone("Okładka czekała zbyt długo na zapis. Wybierz ją jeszcze raz")
        before, now, names = {}, utcnow(), set()
        for row in rows:
            if not (due := _changing(row, values)):
                continue
            old = _rows(conn, row["id"])
            before[str(row["id"])] = {f: [old[f]["value"], old[f]["at"]] if f in old else None for f in due}
            _apply(conn, row["id"], due, at=dict.fromkeys(due, now), names=names)
        if not before:
            return 0, None, {values.get(COVER)}
        _unify(conn, names)
        stale = _undo_covers(conn)
        token = secrets.token_hex(8)
        db.set_setting(conn, _UNDO, {"id": token, "at": now, "values": values, "before": before})
        return len(before), token, stale


def last_bulk(conn: sqlite3.Connection) -> dict | None:
    """Ostatnia wspólna zmiana, dopóki można ją cofnąć."""
    last = db.get_setting(conn, _UNDO)
    return last if last and last["at"] > iso(time.time() - UNDO_FOR) else None


def _undo_covers(conn: sqlite3.Connection) -> set:
    last = db.get_setting(conn, _UNDO)
    return {old[COVER][0] for old in last["before"].values() if old.get(COVER)} if last else set()


def save_each(conn: sqlite3.Connection, values: dict[int, dict]) -> tuple[str, dict]:
    """Każdemu utworowi jego własne wartości. (kiedy, stan sprzed zmiany dla restore_each()). Wołaj w transakcji."""
    before, now, names = {}, utcnow(), set()
    for track_id, due in values.items():
        old = _rows(conn, track_id)
        before[str(track_id)] = {f: [old[f]["value"], old[f]["at"]] if f in old else None for f in due}
        _apply(conn, track_id, due, at=dict.fromkeys(due, now), names=names)
    _unify(conn, names)
    return now, before


def restore_each(conn: sqlite3.Connection, at: str, before: dict, values: dict[str, dict]) -> tuple[int, int]:
    """Cofa save_each(). (ile utworów wróciło, ile pominięto, bo ktoś poprawił je później). Wołaj w transakcji."""
    return _restore(conn, at, before, values.__getitem__)


class History:
    """Zatwierdzenia propozycji, które da się cofnąć: `limit` ostatnich, każde przez dobę. save() i undo() wołaj w transakcji."""

    def __init__(self, setting: str, limit: int):
        self.setting, self.limit = setting, limit      # [{"id", "at", "values": {id utworu: {pole: wartość}}, "before": jak w save_each()}], najnowsze na końcu

    def batches(self, conn: sqlite3.Connection) -> list[dict]:
        since = iso(time.time() - UNDO_FOR)
        return [b for b in db.get_setting(conn, self.setting) or [] if b["at"] > since]

    def last(self, conn: sqlite3.Connection) -> dict | None:
        return (self.batches(conn) or [None])[-1]

    def save(self, conn: sqlite3.Connection, values: dict[int, dict]) -> str:
        at, before = save_each(conn, values)
        batch = {"id": secrets.token_hex(8), "at": at, "values": {str(i): v for i, v in values.items()}, "before": before}
        db.set_setting(conn, self.setting, [*self.batches(conn), batch][-self.limit:])
        return batch["id"]

    def undo(self, conn: sqlite3.Connection, token: str) -> tuple[int, int]:
        """Jak restore_each(). KeyError, gdy tego zatwierdzenia nie da się cofnąć."""
        batches = {b["id"]: b for b in self.batches(conn)}
        batch = batches.pop(token)
        out = restore_each(conn, batch["at"], batch["before"], batch["values"])
        db.set_setting(conn, self.setting, list(batches.values()))
        return out


def _restore(conn: sqlite3.Connection, at: str, saved: dict, values) -> tuple[int, int]:
    restored, skipped, names = 0, 0, set()
    for key, before in saved.items():
        track_id, wanted = int(key), values(key)
        row, now = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone(), _rows(conn, track_id)
        mine = {f: old for f, old in before.items() if row is not None and _changing({**dict(row), "artist": _own(row, "artist")}, {f: wanted[f]}) == {} and (f not in now or (now[f]["at"] == at and not now[f]["written"]))}
        skipped += len(mine) < len(before)
        if mine:
            back = {f: old[0] for f, old in mine.items() if old}
            _apply(conn, track_id, back, {f for f, old in mine.items() if not old}, at={f: old[1] for f, old in mine.items() if old}, names=names, restore=True)
            restored += 1
    _unify(conn, names)
    return restored, skipped


def undo_many(conn: sqlite3.Connection, token: str) -> tuple[int, int, set]:
    """Przywraca poprawki sprzed wspólnej zmiany. (ile utworów wróciło, ile pominięto, okładki do sprzątnięcia).

    Pole, które ktoś poprawił już po wspólnej zmianie, zostaje. KeyError, gdy tej zmiany nie da się cofnąć.
    """
    with db.transaction(conn):
        last = last_bulk(conn)
        if last is None or last["id"] != token:
            raise KeyError(token)
        values = last["values"]
        restored, skipped = _restore(conn, last["at"], last["before"], lambda _: values)
        conn.execute("DELETE FROM settings WHERE key = ?", (_UNDO,))
        return restored, skipped, {values.get(COVER)} | {old[COVER][0] for old in last["before"].values() if old.get(COVER)}


# --- pobierany plik --------------------------------------------------------------------

def in_file(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    """Utwór z tytułem i wykonawcą sprzed poprawek i wspólnej pisowni. Tak opisujemy tonacje i ścieżki na dysku, żeby po cofnięciu poprawek były dobre;
    poprawiony opis dostają dopiero przy pobieraniu."""
    old = _rows(conn, row["id"])
    return {**dict(row), **{f: old[f]["file_value"] if f in old else _own(row, f) for f in ("title", "artist")}}


def for_download(conn: sqlite3.Connection, row: sqlite3.Row, folder: Path, version: str | None = None) -> tagcopy.Changes | None:
    """Co wpisać do pobieranego pliku; None, gdy nie ma czego. `version`: dopisek do tytułu, np. „+2 półtony”.

    Bez `version` chodzi o plik z biblioteki, więc liczy się tylko to, czego jeszcze w nim nie ma. Inne wersje mogły powstać
    przed zapisem poprawek w pliku, dlatego dostają wszystkie.
    """
    found = {f: e for f, e in _rows(conn, row["id"]).items() if version or not e["written"]}
    values, names = {f: found[f]["value"] for f in FIELDS if f in found}, set()
    if row["own_artist"] and fold(main_artist(row["own_artist"])) != fold(row["main_artist"]):
        values["artist"] = row["artist"]    # inny wykonawca, a nie tylko inna pisownia: administrator połączył nazwy (artists.merge)
    stale = version is not None and row["disk_mtime"] is not None
    if not values and not found and not stale:
        return None
    if "title" in values or "artist" in values or stale:
        # Stary tag bywa w całości w tytule („Wykonawca - Tytuł”) albo mówi co innego niż katalog, więc oba pola idą razem.
        for f in ("title", "artist"):
            if f not in values and row[f] != UNKNOWN_ARTIST:
                values[f] = row[f]
                names.add(f)
    if version and "title" in values and not (stale and "title" in names):
        values["title"] = f"{values['title']} ({version})"
    return tagcopy.Changes(values, frozenset(names), cover_path(folder, found[COVER]["value"]) if COVER in found else None)


# --- odczyt ----------------------------------------------------------------------

SETTLED = "(e.written AND (e.field IN ('genre', 'cover') OR e.file_value IS e.value))"


def settled(field: str, edit: sqlite3.Row) -> bool:
    """Plik mówi już to samo, więc dla administratora nie jest to poprawka. Jak SETTLED."""
    return bool(edit["written"]) and (field in ("genre", COVER) or edit["file_value"] == edit["value"])


def describe(conn: sqlite3.Connection, track_id: int) -> dict | None:
    """Obowiązująca wartość każdego pola i ta z pliku. None, gdy nie ma utworu."""
    row = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
    if row is None:
        return None
    edits = {f: e for f, e in _rows(conn, track_id).items() if not settled(f, e)}
    file = {f: edits[f]["file_value"] if f in edits else _own(row, f) for f in FIELDS} | {"genre": _file_genre(row)}
    has_file_cover = bool(edits[COVER]["file_value"] if COVER in edits else row["has_cover"])
    return {"id": track_id, "fields": {f: {"value": row[f], "file": file[f], "edited": f in edits} for f in FIELDS},
            "genre_source": "navidrome" if row["nav_genre"] else "file",
            "cover": {"edited": COVER in edits, "file": has_file_cover,
                      "file_url": f"/api/tracks/{track_id}/edits/cover?v={int(row['disk_mtime'] or row['mtime'])}" if has_file_cover else None}}


def edited(conn: sqlite3.Connection, limit: int, offset: int) -> tuple[int, list[tuple[int, str, list[dict]]]]:
    """(liczba poprawionych utworów, [(id, kiedy, pola)]), ostatnio poprawione pierwsze. Bez tych, których plik zniknął."""
    total = conn.execute(f"SELECT COUNT(DISTINCT e.track_id) FROM track_edits e JOIN tracks t ON t.id = e.track_id WHERE NOT {SETTLED}").fetchone()[0]
    out = []
    for r in conn.execute("SELECT e.track_id, MAX(e.at) AS at FROM track_edits e JOIN tracks t ON t.id = e.track_id "
                          f"WHERE NOT {SETTLED} GROUP BY e.track_id ORDER BY at DESC, e.track_id DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall():
        d = describe(conn, r["track_id"])
        fields = [{"field": f, "value": v["value"], "file": v["file"]} for f, v in d["fields"].items() if v["edited"]]
        if d["cover"]["edited"]:
            fields.append({"field": COVER, "value": True, "file": d["cover"]["file"]})
        out.append((r["track_id"], r["at"], fields))
    return total, out


# --- okładki ---------------------------------------------------------------------

def make_cover(raw: bytes) -> bytes | None:
    """Obraz zapisany od nowa jako JPEG: bez danych EXIF i bez niczego, co tylko udaje obraz. None dla innego pliku."""
    try:
        with _decoding, Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as im:
            if im.width * im.height > COVER_PIXELS:  # wymiary są w nagłówku: niczego jeszcze nie rozkodowaliśmy
                return None
            im.draft("RGB", (COVER_SIDE, COVER_SIDE))  # duży JPEG od razu w mniejszej skali
            if im.mode not in ("RGB", "RGBA", "L"):  # np. paleta barw, której nie da się gładko zmniejszyć
                im = im.convert("RGBA")
            im.thumbnail((COVER_SIDE, COVER_SIDE), Image.LANCZOS)
            im = ImageOps.exif_transpose(im).convert("RGBA")
            flat = Image.new("RGB", im.size, "white")  # JPEG nie ma przezroczystości
            flat.paste(im, mask=im.getchannel("A"))
        out = io.BytesIO()
        flat.save(out, "JPEG", quality=92, optimize=True)
        return out.getvalue()
    except Exception:  # Pillow zgłasza przy uszkodzonych plikach bardzo różne wyjątki
        return None


def cover_path(folder: Path, name: str) -> Path:
    return folder / f"{name}.jpg"


def store_cover(folder: Path, track_id: int | None, data: bytes) -> str:
    """Nazwa zapisanej okładki. Każde przesłanie ma nową, więc służy też za wersję w adresie. Bez `track_id`: wspólna dla wielu utworów."""
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{SHARED if track_id is None else track_id}-{secrets.token_hex(8)}"
    _atomic_write(cover_path(folder, name), data)
    return name


def _used_covers(conn: sqlite3.Connection) -> set[str]:
    """Okładki z poprawek i paczek oraz te, które wrócą po „Cofnij”. Jeden plik może należeć do wielu utworów."""
    used = {r[0] for r in conn.execute("SELECT value FROM track_edits WHERE field = ? UNION SELECT cover FROM packs WHERE cover IS NOT NULL", (COVER,))}
    undo = [last_bulk(conn) or {"before": {}}, *(b for name in COVER_UNDO for b in History(name, 1).batches(conn))]
    return used | {old[COVER][0] for b in undo for old in b["before"].values() if old.get(COVER)}


def drop_cover(conn: sqlite3.Connection, folder: Path, cache: Path, *names: str | None) -> None:
    """Usuwa okładki, których nie używa już żaden utwór."""
    if not any(names):
        return
    with db.transaction(conn):  # nikt nie zacznie używać pliku między sprawdzeniem a usunięciem
        for name in {*names} - {None} - _used_covers(conn):
            for path in (cover_path(folder, name), *cache.glob(f"*_e{name}_*.jpg")):
                with suppress(OSError):  # dokończy sweep()
                    path.unlink(missing_ok=True)


def sweep(conn: sqlite3.Connection, folder: Path, cache: Path) -> int:
    """Usuwa okładki bez poprawki, np. po przerwanym zapisie albo po przywróceniu kopii bazy. Zwraca liczbę usuniętych plików."""
    found = [(p, p.stem) for p in folder.glob("*") if p.is_file()] if folder.is_dir() else []
    found += [(p, m[1]) for p in cache.glob("*_e*.jpg") if (m := _VARIANT.fullmatch(p.name))]
    # Lista plików przed odczytem bazy: okładka zapisana w tej chwili jest albo poza listą, albo za młoda.
    used = _used_covers(conn)
    limit, removed = time.time() - UNUSED_AFTER, 0
    for path, name in found:
        try:
            if name not in used and path.stat().st_mtime < limit:
                path.unlink()
                removed += 1
        except OSError as exc:
            log.warning("Nieużywana okładka %s: %s", path.name, exc)
    return removed
