"""Lista braków: utwory bez okładki, albumu, roku, gatunku albo tekstu, do uzupełniania po kolei. Kontrakt: docs/API.md.

Ten moduł tylko liczy braki i podpowiada. Wpisane wartości zapisują te same trasy, co zwykłe poprawki, więc dalej dzieje się z nimi to samo.
Podpowiedzi biorą się wyłącznie z tej biblioteki: z innych plików tego utworu, z tego samego albumu, z folderu i od tego samego wykonawcy.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import Counter

from . import albums, db, genres
from .metadata import UNKNOWN_ARTIST
from .text import fold

SETTING = "gaps"
KINDS = ("cover", "album", "year", "genre", "lyrics")
HINTS = 3            # tyle podpowiedzi wystarczy, żeby się nie zastanawiać
COVER_HINTS = 6
KNOWN_ALBUMS = 100

_YEAR = re.compile(r"(?<!\d)(19[5-9]\d|20[0-4]\d)(?!\d)")
_YEAR_MARK = re.compile(r"^\s*[(\[]?(?:19|20)\d\d[)\]]?\s*[-–._]?\s+|\s*[(\[](?:19|20)\d\d[)\]]\s*$")   # „1998 - Album”, „Album (1998)”
# Pole celowo puste to decyzja administratora, a nie brak.
_CLEARED = "EXISTS (SELECT 1 FROM track_edits e WHERE e.track_id = t.id AND e.field = '{0}' AND e.value IS NULL)"
_SKIPPED = "EXISTS (SELECT 1 FROM gap_skips s WHERE s.track_id = t.id AND s.kind = ?)"


def enabled(conn: sqlite3.Connection) -> bool:
    return db.get_setting(conn, SETTING, {}).get("enabled", True)


def switch(conn: sqlite3.Connection, on: bool) -> None:
    db.set_setting(conn, SETTING, {"enabled": on})


def _where(conn: sqlite3.Connection, kind: str) -> tuple[str, list]:
    """Warunek „temu utworowi tego brakuje”, bez patrzenia na pominięte."""
    if kind == "cover":
        return "t.has_cover = 0", []
    if kind == "lyrics":       # pusty tekst w bazie: rozpoznawanie nie znalazło śpiewu, więc nie ma czego wpisywać
        return "t.has_lyrics = 0 AND NOT EXISTS (SELECT 1 FROM lyrics l WHERE l.track_id = t.id)", []
    if kind == "genre":
        return genres.OPEN, []
    if kind == "year":
        return f"t.year IS NULL AND NOT {_CLEARED.format('year')}", []
    junk = [r[0] for r in conn.execute("SELECT DISTINCT album FROM tracks WHERE album IS NOT NULL") if not albums.key(r[0])]
    return (f"(t.album IS NULL OR t.album IN (SELECT value FROM json_each(?))) AND NOT {_CLEARED.format('album')}", [json.dumps(junk)])


def counts(conn: sqlite3.Connection) -> tuple[dict[str, int], dict[str, int]]:
    """({rodzaj: ilu utworom brakuje}, {rodzaj: ile pominięto na stałe})."""
    left, skipped = {}, {}
    for kind in KINDS:
        where, args = _where(conn, kind)
        row = conn.execute(f"SELECT COUNT(*), COALESCE(SUM({_SKIPPED}), 0) FROM tracks t WHERE {where}", (kind, *args)).fetchone()
        left[kind], skipped[kind] = row[0] - row[1], row[1]
    return left, skipped


def queue(conn: sqlite3.Connection, kind: str) -> list[int]:
    """Utwory do uzupełnienia, wykonawcami i albumami: następny często potrzebuje tego samego, co poprzedni."""
    where, args = _where(conn, kind)
    return [r[0] for r in conn.execute(f"SELECT t.id FROM tracks t WHERE {where} AND NOT {_SKIPPED} ORDER BY t.sort_artist, t.album IS NULL, t.album, t.track_no, t.sort_title, t.id", (*args, kind))]


def lacks(conn: sqlite3.Connection, kind: str, track_id: int) -> bool:
    where, args = _where(conn, kind)
    return conn.execute(f"SELECT 1 FROM tracks t WHERE t.id = ? AND {where}", (track_id, *args)).fetchone() is not None


def skip(conn: sqlite3.Connection, kind: str, track_id: int) -> None:
    conn.execute("INSERT OR IGNORE INTO gap_skips(track_id, kind) SELECT id, ? FROM tracks WHERE id = ?", (kind, track_id))


def unskip(conn: sqlite3.Connection, kind: str) -> None:
    conn.execute("DELETE FROM gap_skips WHERE kind = ?", (kind,))


# --- podpowiedzi --------------------------------------------------------------------------

def _pick(found: list[tuple[object, str]], limit: int = HINTS) -> list[dict]:
    """Bez powtórzeń, w kolejności od najlepszych."""
    out, seen = [], set()
    for value, why in found:
        k = albums.key(value) if isinstance(value, str) else value
        if k and k not in seen:
            seen.add(k)
            out.append({"value": value, "why": why})
    return out[:limit]


def _common(values, why: str) -> list[tuple[object, str]]:
    return [(v, why) for v, _ in Counter(v for v in values if v).most_common(HINTS)]


def hints(conn: sqlite3.Connection, kind: str, track: sqlite3.Row) -> dict:
    """Podpowiedzi dla utworu: `hints` z wartościami albo, dla okładki i tekstu, `from` z utworami, od których można je wziąć."""
    cols = "id, title, artist, album, year, genre, has_cover, cover_edit, has_lyrics, mtime, path"
    who, mine = track["main_artist"] or track["artist"], []
    if track["artist"] != UNKNOWN_ARTIST:
        mine = conn.execute(f"SELECT {cols}, song_key FROM tracks WHERE COALESCE(main_artist, artist) = ? AND id != ?", (who, track["id"])).fetchall()
    twins = [r for r in mine if track["song_key"] and r["song_key"] == track["song_key"]]
    album = albums.key(track["album"])
    mates = [r for r in mine if album and albums.key(r["album"]) == album]
    folder = os.path.dirname(track["path"])
    name = os.path.basename(folder)

    if kind == "cover":
        return {"from": _covers([(r, "ten sam album") for r in mates] + [(r, "ten sam utwór w innym pliku") for r in twins])}
    if kind == "lyrics":
        return {"from": [{"id": r["id"], "title": r["title"], "artist": r["artist"], "why": "ten sam utwór w innym pliku"} for r in twins if r["has_lyrics"]][:HINTS]}
    if kind == "genre":
        return {"hints": _pick(_common((r["genre"] for r in mates), "z tego samego albumu") + _common((r["genre"] for r in twins), "z innego pliku tego utworu")
                               + _common((r["genre"] for r in mine), "z innych utworów wykonawcy"))}
    if kind == "year":
        said = [(int(m[1]), "z nazwy pliku") for m in _YEAR.finditer(os.path.basename(track["path"]))] + [(int(m[1]), "z nazwy folderu") for m in _YEAR.finditer(name)]
        return {"hints": _pick(_common((r["year"] for r in mates), "z tego samego albumu") + _common((r["year"] for r in twins), "z innego pliku tego utworu") + said)}

    near = conn.execute("SELECT album, artist, main_artist FROM tracks WHERE path >= ? AND path < ? AND instr(substr(path, ?), '/') = 0 AND id != ? LIMIT 400",
                        (folder + "/", folder + "0", len(folder) + 2, track["id"])).fetchall()
    beside = Counter(r["album"] for r in near if albums.key(r["album"]))
    same = [(a, "z tego samego folderu") for a, n in beside.most_common(1) if n >= 2 and n * 2 > len(near)]
    bare = _YEAR_MARK.sub("", name).strip()
    if fold(os.path.basename(os.path.dirname(folder))) == fold(who) and bare:       # …/Wykonawca/Album/plik
        same.append((bare, "z nazwy folderu"))
    known = Counter(r["album"] for r in mine if albums.key(r["album"]))
    return {"hints": _pick(same + _common((r["album"] for r in twins), "z innego pliku tego utworu") + _common((r["album"] for r in mine), "z innych utworów wykonawcy")),
            "known": [a for a, _ in known.most_common(KNOWN_ALBUMS)]}


def _covers(found: list[tuple[sqlite3.Row, str]]) -> list[dict]:
    """Utwory z okładką. Przesłana okładka bywa wspólna dla całego albumu, więc wystarczy pokazać ją raz."""
    out, seen = [], set()
    for r, why in found:
        if r["has_cover"] and r["id"] not in seen and (not r["cover_edit"] or r["cover_edit"] not in seen):
            seen |= {r["id"], r["cover_edit"]}
            out.append({"id": r["id"], "title": r["title"], "artist": r["artist"], "album": r["album"], "why": why, "row": r})
    return out[:COVER_HINTS]
