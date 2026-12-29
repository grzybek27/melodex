"""Kategorie „sklepu”: wyliczane automatycznie z danych biblioteki (decyzja D18 w docs/DECYZJE.md).

Id kategorii (stabilne, do URL-i):
  new | popular | remix | extended | sets | hifi   — polecane (reguły)
  folder:<skrót ścieżki>                            — kolekcja = podfolder biblioteki
  genre:<nazwa>                                     — tag gatunku
  decade:<rok>                                      — np. decade:2010
  label:<id>                                        — własna etykieta sklepu (labels.py)
"""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from dataclasses import dataclass

from . import labels

MIN_TRACKS = 3          # kolekcje/gatunki/dekady z mniejszą liczbą utworów nie są pokazywane
NEW_LIMIT = 50          # „Nowości” = 50 ostatnio dodanych
IGNORED_GENRES = {"other", "unknown", "inne", "misc", "genre"}

_REMIX = r"(?i)\b(remix|rmx|bootleg|refresh|rework|flip|mashup|vip mix)\b"
_EXTENDED = r"(?i)\b(extended|club mix|original mix|dub mix)\b"


@dataclass(frozen=True)
class Smart:
    id: str
    name: str
    description: str
    where: str           # fragment SQL na tabeli `t`
    sort: str            # domyślne sortowanie (klucz z main.SORTS)
    order: str = "desc"


SMART = (
    Smart("new", "Nowości", "Ostatnio dodane do katalogu",
          f"t.id IN (SELECT id FROM tracks ORDER BY added_at DESC, id DESC LIMIT {NEW_LIMIT})", "added"),
    Smart("popular", "Najczęściej pobierane", "Bestsellery katalogu", "t.downloads > 0", "downloads"),
    Smart("remix", "Remiksy", "Remiksy, bootlegi i nowe wersje znanych utworów",
          f"regexp('{_REMIX}', t.title)", "title", "asc"),
    Smart("extended", "Wersje rozszerzone", "Extended, club i original mix — dla DJ-ów",
          f"regexp('{_EXTENDED}', t.title)", "title", "asc"),
    Smart("sets", "Sety DJ", "Długie miksy i sety (ponad 20 minut)", "t.duration >= 1200", "duration"),
    Smart("hifi", "Hi-Fi", "Najwyższa jakość: 256 kb/s i więcej oraz formaty bezstratne",
          "(t.bitrate >= 256 OR t.format IN ('flac','wav'))", "title", "asc"),
)
SMART_BY_ID = {s.id: s for s in SMART}


def _tracks(n: int) -> str:
    few = n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14)
    return f"{n} " + ("utwór" if n == 1 else "utwory" if few else "utworów")


def has_name(genre: str) -> bool:
    """False dla nazw bez treści („Other”), które nic nie mówią o utworze."""
    return genre.strip().casefold() not in IGNORED_GENRES


def folder_id(folder: str) -> str:
    """Id kolekcji jest publiczne, więc zamiast ścieżki na serwerze ma jej skrót."""
    return "folder:" + hashlib.sha256(folder.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def register_functions(conn: sqlite3.Connection) -> None:
    cache: dict[str, re.Pattern] = {}

    def regexp(pattern: str, value: str | None) -> int:
        if value is None:
            return 0
        rx = cache.get(pattern) or cache.setdefault(pattern, re.compile(pattern))
        return 1 if rx.search(value) else 0

    conn.create_function("regexp", 2, regexp, deterministic=True)


_LABELLED = "t.id IN (SELECT track_id FROM track_labels WHERE label_id = ?)"


class UnknownCategory(ValueError):
    pass


def resolve(conn: sqlite3.Connection, cat_id: str) -> tuple[str, list, str | None, str | None]:
    """Id kategorii -> (where SQL, parametry, domyślny sort, domyślny order)."""
    if cat_id in SMART_BY_ID:
        s = SMART_BY_ID[cat_id]
        return s.where, [], s.sort, s.order
    kind, _, value = cat_id.partition(":")
    if not value:
        raise UnknownCategory(cat_id)
    if kind == "folder":
        # Sama ścieżka działa nadal: takie linki mogły zostać zapisane przed wersją ze skrótami.
        found = [f for (f,) in conn.execute("SELECT DISTINCT folder FROM tracks WHERE folder IS NOT NULL") if folder_id(f) == cat_id]
        return "t.folder = ?", found or [value], "title", "asc"
    if kind == "genre":
        return "t.genre = ?", [value], "title", "asc"
    if kind == "decade" and value.isdigit():
        y = int(value)
        return "t.year BETWEEN ? AND ?", [y, y + 9], "title", "asc"
    if kind == "label" and labels.name_of(conn, value) is not None:
        return _LABELLED, [int(value)], "title", "asc"
    raise UnknownCategory(cat_id)


def _covers(conn, where: str, params: list) -> list[int]:
    rows = conn.execute(
        f"SELECT t.id FROM tracks t WHERE ({where}) AND t.has_cover = 1 "
        "ORDER BY t.downloads DESC, t.plays DESC, t.id LIMIT 4", params).fetchall()
    return [r[0] for r in rows]


def list_all(conn: sqlite3.Connection, library_dirs: list[str]) -> list[dict]:
    out: list[dict] = []

    def add(cat_id, kind, name, description, where, params, count):
        out.append({"id": cat_id, "kind": kind, "name": name, "description": description,
                    "track_count": count, "cover_ids": _covers(conn, where, params)})

    for s in SMART:
        n = conn.execute(f"SELECT COUNT(*) FROM tracks t WHERE {s.where}").fetchone()[0]
        if n:
            add(s.id, "featured", s.name, s.description, s.where, [], n)

    for x in labels.every(conn):      # także te z jednym utworem: ktoś je nadał celowo
        if x["track_count"]:
            add(f"label:{x['id']}", "label", x["name"], f"Etykieta · {_tracks(x['track_count'])}", _LABELLED, [x["id"]], x["track_count"])

    roots = {os.path.normpath(d) for d in library_dirs}
    for folder, n in conn.execute(
            "SELECT folder, COUNT(*) c FROM tracks WHERE folder IS NOT NULL GROUP BY folder "
            "HAVING c >= ? ORDER BY c DESC, folder", (MIN_TRACKS,)):
        if os.path.normpath(folder) in roots:
            continue  # pliki leżące bezpośrednio w folderze biblioteki to nie „kolekcja”
        add(folder_id(folder), "collection", os.path.basename(folder), f"Kolekcja · {_tracks(n)}",
            "t.folder = ?", [folder], n)

    for genre, n in conn.execute(
            "SELECT genre, COUNT(*) c FROM tracks WHERE genre IS NOT NULL GROUP BY genre "
            "HAVING c >= ? ORDER BY c DESC, genre", (MIN_TRACKS,)):
        if not has_name(genre):
            continue
        add(f"genre:{genre}", "genre", genre, f"Gatunek · {_tracks(n)}", "t.genre = ?", [genre], n)

    for decade, n in conn.execute(
            "SELECT year/10*10 d, COUNT(*) c FROM tracks WHERE year IS NOT NULL GROUP BY d "
            "HAVING c >= ? ORDER BY d", (MIN_TRACKS,)):
        add(f"decade:{decade}", "decade", f"Lata {decade}.",
            f"Utwory z lat {decade}–{decade + 9}", "t.year BETWEEN ? AND ?", [decade, decade + 9], n)
    return out
