"""Paczki utworów: gotowe zestawy układane przez administratora. Kontrakt: docs/API.md, „Paczki utworów”.

Pozycje działają jak na listach: `track_id` bez klucza obcego, więc utwór, którego plik zniknął, wraca na swoje miejsce razem z plikiem.
Okładki leżą obok okładek utworów (edits.store_cover), pod takimi samymi nazwami.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from . import db, edits
from .accounts import utcnow
from .lists import Changed, Full

SETTING = "packs"
NAME_MAX, DESCRIPTION_MAX = 80, 500
MAX_PACKS = 200
MAX_ITEMS = 200   # tyle mieści jedno archiwum ZIP, więc „Pobierz całość” zawsze oddaje całą paczkę
SHELF = 12
_PRESENT = "EXISTS (SELECT 1 FROM pack_items i JOIN tracks t ON t.id = i.track_id WHERE i.pack_id = p.id)"


def enabled(conn: sqlite3.Connection) -> bool:
    return bool(db.get_setting(conn, SETTING, {}).get("on", True))


def set_enabled(conn: sqlite3.Connection, on: bool) -> None:
    db.set_setting(conn, SETTING, {"on": on})


def available(conn: sqlite3.Connection) -> bool:
    """Czy klient ma co oglądać."""
    return enabled(conn) and conn.execute(f"SELECT 1 FROM packs p WHERE p.visible AND {_PRESENT} LIMIT 1").fetchone() is not None


# --- odczyt ------------------------------------------------------------------------

def get(conn: sqlite3.Connection, pack_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM packs WHERE id = ?", (pack_id,)).fetchone()


def shop_ids(conn: sqlite3.Connection, limit: int = MAX_PACKS) -> list[int]:
    """Widoczne paczki, w których jest choć jeden utwór."""
    if not enabled(conn):
        return []
    return [r[0] for r in conn.execute(f"SELECT p.id FROM packs p WHERE p.visible AND {_PRESENT} ORDER BY p.position, p.id LIMIT ?", (limit,))]


def all_ids(conn: sqlite3.Connection) -> list[int]:
    return [r[0] for r in conn.execute("SELECT id FROM packs ORDER BY position, id")]


def summaries(conn: sqlite3.Connection, ids: list[int], covers_dir: Path) -> list[dict]:
    """PackSummary w kolejności `ids`. `track_count` i czas liczą tylko utwory, które są w bibliotece, `missing` resztę, a `hidden` ukryte przed klientami."""
    chosen = ", ".join(map(str, ids))
    rows = {r["id"]: r for r in conn.execute(
        "SELECT p.*, COUNT(i.id) AS all_items, COUNT(t.id) AS present, COUNT(h.track_id) AS hidden, COALESCE(SUM(t.duration), 0) AS total_duration FROM packs p "
        "LEFT JOIN pack_items i ON i.pack_id = p.id AND i.track_id NOT IN (SELECT track_id FROM unseen) LEFT JOIN tracks t ON t.id = i.track_id "
        f"LEFT JOIN hidden_tracks h ON h.track_id = t.id WHERE p.id IN ({chosen}) GROUP BY p.id")}
    covers: dict[int, list[int]] = {}
    for r in conn.execute("SELECT pack_id, track_id FROM (SELECT i.pack_id, i.track_id, ROW_NUMBER() OVER (PARTITION BY i.pack_id ORDER BY i.position, i.id) AS n "
                          f"FROM pack_items i JOIN tracks t ON t.id = i.track_id WHERE i.pack_id IN ({chosen}) AND t.has_cover) WHERE n <= 4 ORDER BY n"):
        covers.setdefault(r["pack_id"], []).append(r["track_id"])

    def cover_url(r: sqlite3.Row) -> str | None:
        there = r["cover"] and edits.cover_path(covers_dir, r["cover"]).is_file()   # bez pliku zostaje mozaika
        return f"/api/packs/{r['id']}/cover?v={r['cover']}" if there else None
    return [{"id": r["id"], "name": r["name"], "description": r["description"], "visible": bool(r["visible"]), "track_count": r["present"],
             "missing": r["all_items"] - r["present"], "hidden": r["hidden"], "total_duration": round(r["total_duration"], 1), "cover_url": cover_url(r),
             "cover_track_ids": covers.get(r["id"], []), "updated_at": r["updated_at"]} for r in (rows[i] for i in ids if i in rows)]


def items(conn: sqlite3.Connection, pack_id: int) -> list[sqlite3.Row]:
    """Wszystkie pozycje; `present` mówi, czy utwór jest teraz w bibliotece."""
    return conn.execute("SELECT i.id AS item_id, i.track_id, t.id IS NOT NULL AS present, COALESCE(t.title, g.title) AS title, COALESCE(t.artist, g.artist) AS artist "
                        "FROM pack_items i LEFT JOIN tracks t ON t.id = i.track_id LEFT JOIN gone_tracks g ON g.id = i.track_id "
                        "WHERE i.pack_id = ? AND i.track_id NOT IN (SELECT track_id FROM unseen) ORDER BY i.position, i.id", (pack_id,)).fetchall()


# --- zmiany ------------------------------------------------------------------------

def _touch(conn: sqlite3.Connection, pack_id: int) -> None:
    conn.execute("UPDATE packs SET updated_at = ? WHERE id = ?", (utcnow(), pack_id))


def create(conn: sqlite3.Connection, name: str, description: str, track_ids: list[int]) -> int:
    """Nowa paczka jest szkicem na początku listy."""
    now = utcnow()
    with db.transaction(conn):
        if conn.execute("SELECT COUNT(*) FROM packs").fetchone()[0] >= MAX_PACKS:
            raise Full(f"Możesz mieć najwyżej {MAX_PACKS} paczek")
        first = conn.execute("SELECT COALESCE(MIN(position), 1) FROM packs").fetchone()[0]
        pack_id = conn.execute("INSERT INTO packs(name, description, position, created_at, updated_at) VALUES(?, ?, ?, ?, ?)",
                               (name, description, first - 1, now, now)).lastrowid
        _add(conn, pack_id, track_ids)
        return pack_id


def update(conn: sqlite3.Connection, pack_id: int, changes: dict) -> None:
    """`changes`: podzbiór name, description, visible."""
    with db.transaction(conn):
        if changes.get("visible") and not conn.execute(f"SELECT 1 FROM packs p WHERE p.id = ? AND {_PRESENT}", (pack_id,)).fetchone():
            raise ValueError("Dodaj do paczki choć jeden utwór, zanim ją pokażesz")
        for column in ("name", "description", "visible"):
            if column in changes:
                conn.execute(f"UPDATE packs SET {column} = ? WHERE id = ?", (changes[column], pack_id))
        _touch(conn, pack_id)


def delete(conn: sqlite3.Connection, pack_id: int) -> str | None:
    """Zwraca nazwę okładki do skasowania."""
    with db.transaction(conn):
        row = get(conn, pack_id)
        conn.execute("DELETE FROM packs WHERE id = ?", (pack_id,))
        return row and row["cover"]


def order(conn: sqlite3.Connection, ids: list[int]) -> None:
    with db.transaction(conn):
        if sorted(ids) != sorted(all_ids(conn)):
            raise Changed("Paczki zmieniły się w międzyczasie. Odśwież stronę i spróbuj ponownie.")
        conn.executemany("UPDATE packs SET position = ? WHERE id = ?", [(n, i) for n, i in enumerate(ids, 1)])


def set_cover(conn: sqlite3.Connection, pack_id: int, name: str | None) -> str | None:
    """Zwraca nazwę poprzedniej okładki. KeyError, gdy paczkę właśnie usunięto."""
    with db.transaction(conn):
        row = get(conn, pack_id)
        if row is None:
            raise KeyError(pack_id)
        conn.execute("UPDATE packs SET cover = ? WHERE id = ?", (name, pack_id))
        _touch(conn, pack_id)
        return row["cover"]


def _add(conn: sqlite3.Connection, pack_id: int, track_ids: list[int]) -> int:
    added = 0
    last = conn.execute("SELECT COALESCE(MAX(position), 0) FROM pack_items WHERE pack_id = ?", (pack_id,)).fetchone()[0]
    for track_id in track_ids:
        added += conn.execute("INSERT OR IGNORE INTO pack_items(pack_id, track_id, position) SELECT p.id, t.id, ? FROM packs p, tracks t WHERE p.id = ? AND t.id = ?",
                              (last + added + 1, pack_id, track_id)).rowcount
    if conn.execute("SELECT COUNT(*) FROM pack_items WHERE pack_id = ?", (pack_id,)).fetchone()[0] > MAX_ITEMS:
        raise Full(f"Paczka może mieć najwyżej {MAX_ITEMS} utworów, bo tyle mieści jedno archiwum ZIP")
    return added


def add_items(conn: sqlite3.Connection, pack_id: int, track_ids: list[int]) -> int:
    """Dopisuje na końcu utwory, których jeszcze nie ma w paczce. Zwraca liczbę dodanych."""
    with db.transaction(conn):
        added = _add(conn, pack_id, track_ids)
        if added:
            _touch(conn, pack_id)
    return added


def remove_items(conn: sqlite3.Connection, pack_id: int, item_ids: list[int]) -> None:
    with db.transaction(conn):
        if sum(conn.execute("DELETE FROM pack_items WHERE pack_id = ? AND id = ?", (pack_id, i)).rowcount for i in item_ids):
            _touch(conn, pack_id)


def reorder(conn: sqlite3.Connection, pack_id: int, item_ids: list[int]) -> None:
    with db.transaction(conn):
        if sorted(item_ids) != [r[0] for r in conn.execute("SELECT id FROM pack_items WHERE pack_id = ? ORDER BY id", (pack_id,))]:
            raise Changed("Paczka zmieniła się w międzyczasie. Odśwież ją i spróbuj ponownie.")
        conn.executemany("UPDATE pack_items SET position = ? WHERE id = ?", [(n, i) for n, i in enumerate(item_ids, 1)])
        _touch(conn, pack_id)
