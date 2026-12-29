"""Jeden wykonawca mimo różnej pisowni: „Andrzej Rybinski” i „Andrzej Rybiński” to ta sama osoba.

Pisownie, które różnią się tylko polskimi i innymi znakami diakrytycznymi albo wielkością liter, dostają w `tracks` jedną, wspólną.
Zupełnie różne nazwy, np. „2Pac” i „Tupac”, łączy administrator (`artist_merges`).
Plików nie zmieniamy, a pisownię utworu sprzed scalenia pamięta `own_artist` (NULL = taka sama), więc gdy powód scalenia zniknie, wraca.
Kto zapisuje `artist` do `tracks` (skaner, poprawki opisów), zeruje own_artist i woła potem unify().
"""
from __future__ import annotations

import json
import sqlite3
import unicodedata
from collections import defaultdict

from . import db, search
from .accounts import utcnow
from .metadata import UNKNOWN_ARTIST
from .text import fold, main_artist

OWN = "COALESCE(own_artist, artist)"   # pisownia z pliku albo z poprawki


def _marks(name: str) -> int:
    return sum(c.isalpha() and not c.isascii() for c in name)


def _best(names: dict[str, list[int]]) -> str:
    """Najpierw pisownia podana przez administratora, potem ta z największą liczbą znaków diakrytycznych, potem częstsza."""
    return min(names, key=lambda n: (-names[n][1], -_marks(n), -names[n][0], n.isupper(), n.islower(), n))


def _merged(conn: sqlite3.Connection) -> dict[str, tuple[str, str]]:
    """{klucz nieużywanej nazwy: (klucz, nazwa), które ją zastąpiły}."""
    return {r["key"]: (r["into_key"], r["into_name"]) for r in conn.execute("SELECT key, into_key, into_name FROM artist_merges")}


def unify(conn: sqlite3.Connection, *names: str) -> int:
    """Ujednolica wykonawców w całej bibliotece albo tylko tych o podanych nazwach. Zwraca liczbę zmienionych utworów. Wołaj w transakcji."""
    merged = _merged(conn)
    into = lambda key: merged.get(key, (key,))[0]  # noqa: E731
    keys = {into(fold(main_artist(n))) for n in names}
    family = keys | {fold(main_artist(n)) for n in names} | {k for k, (target, _) in merged.items() if target in keys}   # w kolumnach może być jeszcze stara nazwa
    where, params = (f"WHERE {' OR '.join(['substr(sort_artist, 1, ?) = ?'] * len(family))}", [x for k in sorted(family) for x in (len(k), k)]) if names else ("", ())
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
    chosen = {k: _best(found) for k, found in groups.items() if k and (not names or into(k) in keys)}
    for k, (target, name) in merged.items():
        if k in chosen or target in chosen:
            chosen[k] = chosen.get(target, name) if target in groups else name
    changed = 0
    for r in rows:
        main = mains.get(r["id"])
        best = chosen.get(fold(main)) if main else None
        if best is None:
            continue
        artist = r["own"].replace(main, best, 1)
        own = r["own"] if artist != r["own"] else None
        if (artist, best, own) != (r["artist"], r["main_artist"], r["own_artist"]):
            conn.execute("UPDATE main.tracks SET artist = ?, sort_artist = ?, main_artist = ?, own_artist = ? WHERE id = ?", (artist, fold(artist), best, own, r["id"]))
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
    key = fold(name)
    row = conn.execute("SELECT main_artist FROM tracks WHERE sort_artist = ? LIMIT 1", (_merged(conn).get(key, (key,))[0],)).fetchone()
    return row["main_artist"] if row and row["main_artist"] else name


# --- łączenie przez administratora -------------------------------------------------------

class Refused(ValueError):
    """Tych nazw nie da się połączyć; treść dla administratora."""


def _known(conn: sqlite3.Connection, name: str) -> str:
    name = current(conn, name.strip())
    if name == UNKNOWN_ARTIST:
        raise Refused("„Nieznany wykonawca” to utwory bez podanego wykonawcy. Popraw go w opisach tych utworów")
    if not conn.execute("SELECT 1 FROM tracks WHERE main_artist = ? LIMIT 1", (name,)).fetchone():
        raise Refused(f"Nie ma wykonawcy „{name}”. Wybierz nazwę z listy")
    return name


def merge(conn: sqlite3.Connection, name: str, into: str) -> int:
    """Od teraz `name` to `into`, także w utworach dodanych później. Zwraca liczbę zmienionych utworów."""
    with db.transaction(conn):
        old, new = _known(conn, name), _known(conn, into)
        key, target = fold(old), fold(new)
        if key == target:
            raise Refused("To już ten sam wykonawca")
        both = {r[0] for r in conn.execute("SELECT user_id FROM follows WHERE artist = ?", (new,))}
        follows = [[r["user_id"], r["since"], r["seen"], r["user_id"] in both] for r in conn.execute("SELECT * FROM follows WHERE artist = ?", (old,))]
        conn.execute("UPDATE artist_merges SET into_key = ?, into_name = ? WHERE into_key = ?", (target, new, key))
        conn.execute("INSERT OR REPLACE INTO artist_merges(key, name, into_key, into_name, follows, at) VALUES(?, ?, ?, ?, ?, ?)",
                     (key, old, target, new, json.dumps(follows), utcnow()))
        return unify(conn, old, new)


def split(conn: sqlite3.Connection, key: str) -> str | None:
    """Rozdziela wykonawców i oddaje obserwujących. Zwraca nazwę, która wróciła; None, gdy nie była połączona."""
    with db.transaction(conn):
        row = conn.execute("SELECT * FROM artist_merges WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        conn.execute("DELETE FROM artist_merges WHERE key = ?", (key,))
        shown = current(conn, row["into_name"])
        for user, since, seen, both in json.loads(row["follows"]):
            if not conn.execute("SELECT 1 FROM follows WHERE user_id = ? AND artist = ?", (user, shown)).fetchone():
                continue                    # przestał obserwować już po połączeniu
            conn.execute("INSERT OR IGNORE INTO follows(user_id, artist, since, seen) VALUES(?, ?, ?, ?)", (user, row["name"], since, seen))
            if not both:
                conn.execute("DELETE FROM follows WHERE user_id = ? AND artist = ?", (user, shown))
        unify(conn, row["name"], row["into_name"])
        return row["name"]


def merges(conn: sqlite3.Connection) -> list[dict]:
    """[{key, name, into, tracks}], ostatnio połączone pierwsze. `tracks`: ile utworów ma w pliku tę nazwę."""
    count: dict[str, int] = defaultdict(int)
    for r in conn.execute("SELECT own_artist FROM tracks WHERE own_artist IS NOT NULL"):
        count[fold(main_artist(r[0]))] += 1
    return [{"key": r["key"], "name": r["name"], "into": current(conn, r["into_name"]), "tracks": count[r["key"]]}
            for r in conn.execute("SELECT * FROM artist_merges ORDER BY at DESC, key")]
