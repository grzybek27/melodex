"""Scalone utwory: to samo nagranie w kilku plikach jest w sklepie jednym utworem. Kontrakt: docs/API.md, „Scalanie utworów”.

Wiersz w `track_merges` znaczy: utwór `track_id` to kopia utworu `into_id`. Plików nie zmieniamy ani nie usuwamy. Kopii nikt w sklepie nie widzi,
także administrator (widok `tracks` z visibility.only_visible), a jej ulubione, miejsca na listach, oceny i liczniki przechodzą na utwór, który zostaje.
`moved` pamięta, co przeszło, więc rozdzielenie oddaje dokładnie to. Gdy plik głównego utworu zniknie, kopia sama wraca do sklepu.
"""
from __future__ import annotations

import json
import sqlite3

from . import artists, db, search
from .accounts import utcnow

COPIES_MAX = 100
# Jedna osoba, lista albo paczka ma utwór tylko raz. Gdy ma już główny, wiersz kopii zostaje przy niej, niewidoczny.
ONCE = {"favorites": "user_id", "list_items": "list_id", "pack_items": "pack_id", "ratings": "user_id", "user_keys": "user_id", "duets": "user_id", "track_labels": "label_id"}
MANY = ("history", "comments", "requests", "support_threads", "track_reports", "loops", "arrangements", "track_links")
# Kopie, których główny utwór jest w bibliotece.
ACTIVE = "SELECT m.track_id AS track_id FROM main.track_merges m JOIN main.tracks w ON w.id = m.into_id"


class Gone(Exception):
    """Któregoś z tych utworów nie ma już w bibliotece."""


class Refused(ValueError):
    """Tych utworów nie da się tak scalić; treść dla administratora."""


def any_merged(conn: sqlite3.Connection) -> bool:
    return bool(conn.execute("SELECT EXISTS (SELECT 1 FROM main.track_merges)").fetchone()[0])


def current(conn: sqlite3.Connection, track_id: int) -> int:
    """Utwór, który zastąpił kopię. Stare linki i zakładki dalej prowadzą do nagrania."""
    row = conn.execute("SELECT m.into_id FROM main.track_merges m JOIN main.tracks w ON w.id = m.into_id WHERE m.track_id = ?", (track_id,)).fetchone()
    return row[0] if row else track_id


# --- przenoszenie --------------------------------------------------------------------

def _rated(conn: sqlite3.Connection, *track_ids: int) -> None:
    """Wyzwalacze liczą ocenę tylko utworowi, do którego głos przyszedł."""
    for i in track_ids:
        conn.execute(db.RATING.replace("UPDATE tracks", "UPDATE main.tracks", 1).format(id=int(i)))


def _add(conn: sqlite3.Connection, track_id: int, plays: int, downloads: int) -> None:
    conn.execute("UPDATE main.tracks SET plays = plays + ?, downloads = downloads + ? WHERE id = ?", (plays, downloads, track_id))


def _take(conn: sqlite3.Connection, table: str, where: str, params: tuple, wanted: dict[str, int]) -> dict[str, int]:
    """Zabiera z liczników najwyżej tyle, ile w nich jest: po wyczyszczeniu statystyk stare odsłuchy nie mogą wrócić."""
    row = conn.execute(f"SELECT {', '.join(wanted)} FROM {table} WHERE {where}", params).fetchone()
    got = {k: min(n, row[k]) if row else 0 for k, n in wanted.items()}
    if row:
        conn.execute(f"UPDATE {table} SET {', '.join(f'{k} = {k} - ?' for k in got)} WHERE {where}", (*got.values(), *params))
    return got


def _add_day(conn: sqlite3.Connection, day: str, track_id: int, n: dict[str, int]) -> None:
    if any(n.values()):
        conn.execute("INSERT INTO daily_tracks(day, track_id, plays, demos, downloads) VALUES(?, ?, ?, ?, ?) ON CONFLICT(day, track_id) DO UPDATE SET "
                     "plays = plays + excluded.plays, demos = demos + excluded.demos, downloads = downloads + excluded.downloads",
                     (day, track_id, n["plays"], n["demos"], n["downloads"]))


def _move(conn: sqlite3.Connection, copy: int, keep: int) -> dict:
    moved: dict = {}
    for table, owner in ONCE.items():
        found = [r[0] for r in conn.execute(f"SELECT {owner} FROM {table} WHERE track_id = ? AND {owner} NOT IN (SELECT {owner} FROM {table} WHERE track_id = ?)", (copy, keep))]
        conn.executemany(f"UPDATE {table} SET track_id = ? WHERE track_id = ? AND {owner} = ?", [(keep, copy, o) for o in found])
        moved[table] = found
    for table in MANY:
        moved[table] = [r[0] for r in conn.execute(f"SELECT id FROM {table} WHERE track_id = ?", (copy,))]
        conn.execute(f"UPDATE {table} SET track_id = ? WHERE track_id = ?", (keep, copy))
    counts = conn.execute("SELECT plays, downloads FROM main.tracks WHERE id = ?", (copy,)).fetchone()
    moved["counts"] = dict(counts)
    _add(conn, keep, counts["plays"], counts["downloads"])
    _add(conn, copy, -counts["plays"], -counts["downloads"])
    days = conn.execute("SELECT day, plays, demos, downloads FROM daily_tracks WHERE track_id = ?", (copy,)).fetchall()
    moved["days"] = [list(r) for r in days]
    for r in days:
        _add_day(conn, r["day"], keep, dict(r))
    conn.execute("DELETE FROM daily_tracks WHERE track_id = ?", (copy,))
    _rated(conn, keep, copy)
    return {k: v for k, v in moved.items() if v}


def _give_back(conn: sqlite3.Connection, copy: int, keep: int, moved: dict) -> None:
    """Tylko to, co przeszło od kopii i dalej jest przy głównym utworze. Czego ktoś już sam się pozbył, nie wraca."""
    for table, owner in ONCE.items():
        # Ktoś mógł w tym czasie dodać kopię jeszcze raz, więc OR IGNORE.
        conn.executemany(f"UPDATE OR IGNORE {table} SET track_id = ? WHERE track_id = ? AND {owner} = ?", [(copy, keep, o) for o in moved.get(table, [])])
    for table in MANY:
        conn.executemany(f"UPDATE {table} SET track_id = ? WHERE track_id = ? AND id = ?", [(copy, keep, i) for i in moved.get(table, [])])
    if counts := moved.get("counts"):
        got = _take(conn, "main.tracks", "id = ?", (keep,), counts)
        _add(conn, copy, got["plays"], got["downloads"])
    for day, plays, demos, downloads in moved.get("days", []):
        got = _take(conn, "daily_tracks", "day = ? AND track_id = ?", (day, keep), {"plays": plays, "demos": demos, "downloads": downloads})
        _add_day(conn, day, copy, got)
    conn.execute("DELETE FROM daily_tracks WHERE track_id = ? AND plays <= 0 AND demos <= 0 AND downloads <= 0", (keep,))
    _rated(conn, keep, copy)


# --- scalanie i rozdzielanie ------------------------------------------------------------

def merge(conn: sqlite3.Connection, keep: int, copies: list[int]) -> int:
    """Robi z `copies` kopie utworu `keep`. Zwraca, ile ich przybyło."""
    with db.transaction(conn):
        return _merge(conn, keep, copies)


def _merge(conn: sqlite3.Connection, keep: int, copies: list[int]) -> int:
    copies = [i for i in dict.fromkeys(copies) if i != keep]
    if not copies:
        raise Refused("Wybierz przynajmniej jedną kopię do scalenia")
    present = {r[0] for r in conn.execute("SELECT id FROM main.tracks WHERE id IN (SELECT value FROM json_each(?))", (json.dumps([keep, *copies]),))}
    if len(present) < len(copies) + 1:
        raise Gone("Części tych utworów nie ma już w bibliotece. Odśwież stronę i spróbuj ponownie")
    active = {r[0] for r in conn.execute(ACTIVE)}
    if keep in active:
        raise Refused("Ten utwór jest już kopią innego. Najpierw go rozdziel")
    split(conn, keep, inside=True)          # kopia, której główny plik zniknął, sama zostaje teraz główną
    done = 0
    for copy in copies:
        if copy in active:
            continue                        # ktoś scalił ją przed chwilą
        split(conn, copy, inside=True)
        # Kopie tej kopii przechodzą razem z nią. Najpierw oddają jej swoje rzeczy, żeby każdą dało się potem rozdzielić osobno.
        nested = [r[0] for r in conn.execute("SELECT track_id FROM main.track_merges WHERE into_id = ?", (copy,))]
        for n in nested:
            split(conn, n, inside=True)
        for c in (copy, *(n for n in nested if n != keep and conn.execute("SELECT 1 FROM main.tracks WHERE id = ?", (n,)).fetchone())):
            conn.execute("INSERT INTO main.track_merges(track_id, into_id, moved, at) VALUES(?, ?, ?, ?)", (c, keep, json.dumps(_move(conn, c, keep)), utcnow()))
        done += 1
    return done


def split(conn: sqlite3.Connection, copy: int, *, inside: bool = False) -> bool:
    """Kopia znowu jest osobnym utworem. False, gdy nie była scalona. `inside`: w transakcji wołającego."""
    if not inside:
        with db.transaction(conn):
            return split(conn, copy, inside=True)
    row = conn.execute("SELECT into_id, moved FROM main.track_merges WHERE track_id = ?", (copy,)).fetchone()
    if row is None:
        return False
    conn.execute("DELETE FROM main.track_merges WHERE track_id = ?", (copy,))
    _give_back(conn, copy, row["into_id"], json.loads(row["moved"]))
    back = conn.execute("SELECT artist, own_artist FROM main.tracks WHERE id = ?", (copy,)).fetchone()
    if back:
        artists.unify(conn, back["artist"], back["own_artist"] or back["artist"])     # pisownia mogła się zmienić, gdy kopii nie było widać
        search.index_track(conn, copy)
    return True


def adopt(conn: sqlite3.Connection, list_id: int) -> None:
    """Lista odtworzona z kosza może mieć utwory, które w tym czasie stały się kopiami."""
    conn.execute("UPDATE OR IGNORE list_items SET track_id = (SELECT into_id FROM main.track_merges m WHERE m.track_id = list_items.track_id) "
                 f"WHERE list_id = ? AND track_id IN ({ACTIVE})", (list_id,))


def merge_groups(conn: sqlite3.Connection, groups: list[list[int]]) -> int:
    """Wiele nagrań naraz: w każdej grupie zostaje pierwszy utwór. Wszystko albo nic."""
    with db.transaction(conn):
        return sum(_merge(conn, g[0], g[1:]) for g in groups)


# --- lista w Ustawieniach ------------------------------------------------------------------

def total(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(DISTINCT m.into_id) FROM main.track_merges m JOIN main.tracks c ON c.id = m.track_id JOIN main.tracks w ON w.id = m.into_id").fetchone()[0]


def listed(conn: sqlite3.Connection, limit: int, offset: int) -> list[tuple[int, list[sqlite3.Row]]]:
    """[(główny utwór, kopie)], ostatnio scalone pierwsze."""
    out = []
    for r in conn.execute("SELECT m.into_id, MAX(m.at) AS at FROM main.track_merges m JOIN main.tracks c ON c.id = m.track_id JOIN main.tracks w ON w.id = m.into_id "
                          "GROUP BY m.into_id ORDER BY at DESC, m.into_id DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall():
        out.append((r["into_id"], conn.execute("SELECT c.*, m.at AS merged_at FROM main.track_merges m JOIN main.tracks c ON c.id = m.track_id "
                                               "WHERE m.into_id = ? ORDER BY m.at DESC, c.id", (r["into_id"],)).fetchall()))
    return out
