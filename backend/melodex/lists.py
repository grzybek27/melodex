"""Ulubione i prywatne listy utworów. Kontrakt: docs/KONTA.md.

Pozycja trzyma tylko id utworu. Gdy plik zniknie, tytuł i wykonawcę podaje gone_tracks, a gdy wróci, pozycja znów działa sama.
"""
from __future__ import annotations

import sqlite3

from . import db
from .accounts import utcnow

NAME_MAX, DESCRIPTION_MAX = 80, 300
# Konto może założyć każdy, więc jego dane nie mogą rosnąć bez końca.
MAX_LISTS, MAX_ITEMS = 200, 5000


class Full(Exception):
    """Przekroczony limit liczby list lub pozycji."""


# --- listy ----------------------------------------------------------------------

def owned(conn: sqlite3.Connection, user_id: int, list_id: int) -> sqlite3.Row | None:
    """Jedyne miejsce, które decyduje, czyja jest lista: wszystkie operacje na liście zaczynają się tutaj."""
    return conn.execute("SELECT * FROM lists WHERE id = ? AND owner_id = ?", (list_id, user_id)).fetchone()


def summaries(conn: sqlite3.Connection, user: sqlite3.Row, list_id: int | None = None) -> list[dict]:
    """ListSummary wszystkich list konta (albo jednej), ostatnio zmienione pierwsze."""
    one, params = ("AND l.id = :list", {"user": user["id"], "list": list_id}) if list_id else ("", {"user": user["id"]})
    rows = conn.execute(
        "SELECT l.*, COUNT(i.id) AS track_count, COALESCE(SUM(t.duration), 0) AS total_duration FROM lists l "
        "LEFT JOIN list_items i ON i.list_id = l.id LEFT JOIN tracks t ON t.id = i.track_id "
        f"WHERE l.owner_id = :user {one} GROUP BY l.id ORDER BY l.updated_at DESC, l.id DESC", params).fetchall()
    covers: dict[int, list[int]] = {}
    for r in conn.execute(
            "SELECT list_id, track_id FROM (SELECT i.list_id, i.track_id, i.id, "
            "ROW_NUMBER() OVER (PARTITION BY i.list_id ORDER BY i.id) AS n FROM list_items i "
            f"JOIN lists l ON l.id = i.list_id JOIN tracks t ON t.id = i.track_id WHERE l.owner_id = :user {one} AND t.has_cover) "
            "WHERE n <= 4 ORDER BY id", params):
        covers.setdefault(r["list_id"], []).append(r["track_id"])
    return [{"id": r["id"], "name": r["name"], "description": r["description"], "visibility": r["visibility"], "role": "owner",
             "owner": {"id": user["id"], "name": user["name"]}, "track_count": r["track_count"],
             "total_duration": round(r["total_duration"], 1), "cover_track_ids": covers.get(r["id"], []),
             "updated_at": r["updated_at"]} for r in rows]


def create(conn: sqlite3.Connection, user_id: int, name: str, description: str) -> int:
    now = utcnow()
    with db.transaction(conn):
        if conn.execute("SELECT COUNT(*) FROM lists WHERE owner_id = ?", (user_id,)).fetchone()[0] >= MAX_LISTS:
            raise Full(f"Możesz mieć najwyżej {MAX_LISTS} list")
        return conn.execute("INSERT INTO lists(owner_id, name, description, created_at, updated_at) VALUES(?, ?, ?, ?, ?)",
                            (user_id, name, description, now, now)).lastrowid


def update(conn: sqlite3.Connection, list_id: int, changes: dict) -> None:
    """`changes`: podzbiór name, description."""
    with db.transaction(conn):
        for column in ("name", "description"):
            if column in changes:
                conn.execute(f"UPDATE lists SET {column} = ? WHERE id = ?", (changes[column], list_id))
        _touch(conn, list_id)


def delete(conn: sqlite3.Connection, list_id: int) -> None:
    conn.execute("DELETE FROM lists WHERE id = ?", (list_id,))


def _touch(conn, list_id: int) -> None:
    conn.execute("UPDATE lists SET updated_at = ? WHERE id = ?", (utcnow(), list_id))


# --- pozycje --------------------------------------------------------------------

def items(conn: sqlite3.Connection, list_id: int) -> list[sqlite3.Row]:
    return conn.execute(_items("list_items", "i.added_by", "i.list_id = ? ORDER BY i.id"), (list_id,)).fetchall()


def favorites(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    return conn.execute(_items("favorites", "i.user_id", "i.user_id = ? ORDER BY i.id DESC"), (user_id,)).fetchall()


def _items(table: str, author: str, where: str) -> str:
    return (f"SELECT i.id AS item_id, i.track_id, i.added_at, u.id AS author_id, u.name AS author_name, "
            f"COALESCE(t.title, g.title) AS title, COALESCE(t.artist, g.artist) AS artist FROM {table} i "
            f"LEFT JOIN users u ON u.id = {author} LEFT JOIN tracks t ON t.id = i.track_id "
            f"LEFT JOIN gone_tracks g ON g.id = i.track_id WHERE {where}")


def add_items(conn: sqlite3.Connection, list_id: int, user_id: int, track_ids: list[int]) -> int:
    """Dopisuje istniejące utwory, których jeszcze nie ma na liście. Zwraca liczbę dodanych."""
    now = utcnow()
    with db.transaction(conn):
        added = sum(conn.execute(
            "INSERT OR IGNORE INTO list_items(list_id, track_id, added_by, added_at) "
            "SELECT l.id, t.id, ?, ? FROM lists l, tracks t WHERE l.id = ? AND t.id = ?",
            (user_id, now, list_id, track_id)).rowcount for track_id in track_ids)
        if conn.execute("SELECT COUNT(*) FROM list_items WHERE list_id = ?", (list_id,)).fetchone()[0] > MAX_ITEMS:
            raise Full(f"Lista może mieć najwyżej {MAX_ITEMS} utworów")
        if added:
            _touch(conn, list_id)
    return added


def remove_items(conn: sqlite3.Connection, list_id: int, item_ids: list[int]) -> None:
    with db.transaction(conn):
        removed = sum(conn.execute("DELETE FROM list_items WHERE list_id = ? AND id = ?", (list_id, i)).rowcount for i in item_ids)
        if removed:
            _touch(conn, list_id)


# --- ulubione -------------------------------------------------------------------

def favorite_ids(conn: sqlite3.Connection, user_id: int) -> list[int]:
    return [r[0] for r in conn.execute("SELECT f.track_id FROM favorites f JOIN tracks t ON t.id = f.track_id "
                                       "WHERE f.user_id = ? ORDER BY f.id DESC", (user_id,))]


def set_favorite(conn: sqlite3.Connection, user_id: int, track_id: int, on: bool) -> bool:
    """False, gdy nie ma takiego utworu (usunąć można także ten, który zniknął)."""
    if not on:
        conn.execute("DELETE FROM favorites WHERE user_id = ? AND track_id = ?", (user_id, track_id))
        return True
    with db.transaction(conn):
        if conn.execute("SELECT 1 FROM tracks WHERE id = ?", (track_id,)).fetchone() is None:
            return False
        conn.execute("INSERT OR IGNORE INTO favorites(user_id, track_id, added_at) VALUES(?, ?, ?)", (user_id, track_id, utcnow()))
        if conn.execute("SELECT COUNT(*) FROM favorites WHERE user_id = ?", (user_id,)).fetchone()[0] > MAX_ITEMS:
            raise Full(f"Możesz mieć najwyżej {MAX_ITEMS} ulubionych")
    return True
