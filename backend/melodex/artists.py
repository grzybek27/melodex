"""Jeden wykonawca mimo różnej pisowni: „Andrzej Rybinski” i „Andrzej Rybiński” to ta sama osoba.

Pisownie, które różnią się tylko polskimi i innymi znakami diakrytycznymi albo wielkością liter, dostają w `tracks` jedną, wspólną.
Plików nie zmieniamy, a pisownię utworu sprzed scalenia pamięta `own_artist` (NULL = taka sama), więc gdy powód scalenia zniknie, wraca.
Kto zapisuje `artist` do `tracks` (skaner, poprawki opisów), zeruje own_artist i woła potem unify().
"""
from __future__ import annotations

import sqlite3
import unicodedata
from collections import defaultdict

from . import search
from .metadata import UNKNOWN_ARTIST
from .text import fold, main_artist

OWN = "COALESCE(own_artist, artist)"   # pisownia z pliku albo z poprawki


def _marks(name: str) -> int:
    return sum(c.isalpha() and not c.isascii() for c in name)


def _best(names: dict[str, list[int]]) -> str:
    """Najpierw pisownia podana przez administratora, potem ta z największą liczbą znaków diakrytycznych, potem częstsza."""
    return min(names, key=lambda n: (-names[n][1], -_marks(n), -names[n][0], n.isupper(), n.islower(), n))


def unify(conn: sqlite3.Connection, name: str | None = None) -> int:
    """Ujednolica pisownię w całej bibliotece albo tylko pisownie nazwy `name`. Zwraca liczbę zmienionych utworów. Wołaj w transakcji."""
    key = fold(main_artist(name)) if name else None
    where, params = ("WHERE substr(sort_artist, 1, ?) = ?", (len(key), key)) if key else ("", ())
    rows = conn.execute(f"SELECT id, artist, main_artist, own_artist, {OWN} AS own, EXISTS(SELECT 1 FROM track_edits e WHERE e.track_id = tracks.id "
                        f"AND e.field = 'artist') AS edited FROM tracks {where}", params).fetchall()
    groups: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))   # klucz -> pisownia -> [utwory, poprawki]
    mains = {}
    for r in rows:
        if r["own"] == UNKNOWN_ARTIST:
            continue
        main = mains[r["id"]] = main_artist(r["own"])
        count = groups[fold(main)][unicodedata.normalize("NFC", main)]
        count[0] += 1
        count[1] += r["edited"]
    chosen = {k: _best(names) for k, names in groups.items() if k and (key is None or k == key)}
    changed = 0
    for r in rows:
        main = mains.get(r["id"])
        best = chosen.get(fold(main)) if main else None
        if best is None:
            continue
        artist = r["own"].replace(main, best, 1)
        own = r["own"] if artist != r["own"] else None
        if (artist, best, own) != (r["artist"], r["main_artist"], r["own_artist"]):
            conn.execute("UPDATE tracks SET artist = ?, sort_artist = ?, main_artist = ?, own_artist = ? WHERE id = ?", (artist, fold(artist), best, own, r["id"]))
            search.index_track(conn, r["id"])
            changed += 1
    for f in conn.execute("SELECT DISTINCT artist FROM follows").fetchall():
        best = chosen.get(fold(f["artist"]))
        if best and best != f["artist"]:
            conn.execute("INSERT OR IGNORE INTO follows(user_id, artist, since, seen) SELECT user_id, ?, since, seen FROM follows WHERE artist = ?", (best, f["artist"]))
            conn.execute("DELETE FROM follows WHERE artist = ?", (f["artist"],))
    return changed


def current(conn: sqlite3.Connection, name: str) -> str:
    """Nazwa używana teraz. Stare adresy i zakładki z inną pisownią dalej prowadzą do wykonawcy."""
    if conn.execute("SELECT 1 FROM tracks WHERE artist = ?1 OR main_artist = ?1 LIMIT 1", (name,)).fetchone():
        return name
    row = conn.execute("SELECT main_artist FROM tracks WHERE sort_artist = ? LIMIT 1", (fold(name),)).fetchone()
    return row["main_artist"] if row and row["main_artist"] else name
