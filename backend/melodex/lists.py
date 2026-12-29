"""Ulubione i listy utworów: własne, wspólne i udostępnione. Kontrakt: docs/KONTA.md.

Pozycja trzyma tylko id utworu. Gdy plik zniknie, tytuł i wykonawcę podaje gone_tracks, a gdy wróci, pozycja znów działa sama.
"""
from __future__ import annotations

import secrets
import sqlite3

from . import db, live_rules
from .accounts import utcnow
from .text import fold

NAME_MAX, DESCRIPTION_MAX = 80, 300
# Konto może założyć każdy, więc jego dane nie mogą rosnąć bez końca.
MAX_LISTS, MAX_ITEMS, MAX_MEMBERS = 200, 5000, 100


class Full(Exception):
    """Przekroczony limit liczby list, pozycji lub współtwórców."""


class Changed(Exception):
    """Lista zmieniła się od czasu, gdy ktoś ją czytał."""


class Live(Changed):
    """Lista sama się uzupełnia, więc nie ma w niej ręcznych pozycji ani współtwórców."""


# --- dostęp ---------------------------------------------------------------------

def role(conn: sqlite3.Connection, user_id: int, list_id: int) -> str | None:
    """"owner", "editor" albo None. Jedyne miejsce, które decyduje o dostępie do listy po jej id.

    Zablokowany właściciel nie odbiera współtwórcom ich pracy; zablokowany współtwórca nie ma sesji, więc nie dojdzie tutaj.
    """
    row = conn.execute("SELECT l.owner_id = :user AS owner, m.user_id IS NOT NULL AS member FROM lists l "
                       "LEFT JOIN list_members m ON m.list_id = l.id AND m.user_id = :user WHERE l.id = :list",
                       {"user": user_id, "list": list_id}).fetchone()
    return None if row is None else "owner" if row["owner"] else "editor" if row["member"] else None


def by_link(conn: sqlite3.Connection, kind: str, token: str) -> int | None:
    """Id listy z linku. `kind`: share | invite. Listy zablokowanego konta są dla obcych niedostępne."""
    where = "l.share_token = ? AND l.visibility != 'private'" if kind == "share" else "l.invite_token = ?"
    row = conn.execute(f"SELECT l.id FROM lists l JOIN users o ON o.id = l.owner_id WHERE {where} AND o.blocked = 0", (token,)).fetchone()
    return row and row["id"]


# --- listy ----------------------------------------------------------------------

def of_user(conn: sqlite3.Connection, user_id: int) -> list[int]:
    """Własne i współtworzone."""
    return [r[0] for r in conn.execute("SELECT id FROM lists WHERE owner_id = :user UNION "
                                       "SELECT list_id FROM list_members WHERE user_id = :user", {"user": user_id})]


def public(conn: sqlite3.Connection, q: str) -> list[int]:
    """Ostatnio zmienione pierwsze; `q` jak w katalogu: bez polskich znaków i wielkości liter, w nazwie listy lub autora."""
    rows = conn.execute("SELECT l.id, l.name, o.name AS owner FROM lists l JOIN users o ON o.id = l.owner_id "
                        "WHERE l.visibility = 'public' AND o.blocked = 0 ORDER BY l.updated_at DESC, l.id DESC").fetchall()
    words = fold(q).split()
    return [r["id"] for r in rows if not words or all(w in fold(f"{r['name']} {r['owner']}") for w in words)]


def share_tokens(conn: sqlite3.Connection, ids: list[int]) -> dict[int, str]:
    """Tokeny list, które w tej chwili są publiczne."""
    return dict(conn.execute(f"SELECT id, share_token FROM lists WHERE id IN ({', '.join(map(str, ids))}) AND visibility = 'public'").fetchall())


def summaries(conn: sqlite3.Connection, viewer: int | None, ids: list[int], *, shared: bool = False) -> list[dict]:
    """ListSummary, ostatnio zmienione pierwsze. `shared`: widok z linku, liczy tylko utwory, które są w sklepie."""
    chosen = ", ".join(map(str, ids))
    rows = conn.execute(
        "SELECT l.*, o.name AS owner_name, m.user_id IS NOT NULL AS member, COUNT(i.id) AS all_items, COUNT(t.id) AS present, "
        "COALESCE(SUM(t.duration), 0) AS total_duration FROM lists l JOIN users o ON o.id = l.owner_id "
        "LEFT JOIN list_members m ON m.list_id = l.id AND m.user_id = ? "
        "LEFT JOIN list_items i ON i.list_id = l.id AND i.track_id NOT IN (SELECT track_id FROM unseen) LEFT JOIN tracks t ON t.id = i.track_id "
        f"WHERE l.id IN ({chosen}) GROUP BY l.id ORDER BY l.updated_at DESC, l.id DESC", (viewer,)).fetchall()
    covers: dict[int, list[int]] = {}
    for r in conn.execute(
            "SELECT list_id, track_id FROM (SELECT i.list_id, i.track_id, "
            "ROW_NUMBER() OVER (PARTITION BY i.list_id ORDER BY i.position, i.id) AS n FROM list_items i "
            f"JOIN tracks t ON t.id = i.track_id WHERE i.list_id IN ({chosen}) AND t.has_cover) WHERE n <= 4 ORDER BY n"):
        covers.setdefault(r["list_id"], []).append(r["track_id"])
    out = [{"id": r["id"], "name": r["name"], "description": r["description"], "visibility": r["visibility"],
            "role": "owner" if r["owner_id"] == viewer else "editor" if r["member"] else "viewer",
            "owner": {"id": r["owner_id"], "name": r["owner_name"]}, "track_count": r["present"] if shared else r["all_items"],
            "total_duration": round(r["total_duration"], 1), "cover_track_ids": covers.get(r["id"], []),
            "updated_at": r["updated_at"]} for r in rows]
    return live_rules.fill(conn, viewer, rows, out)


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


def _manual(conn, list_id: int) -> None:
    if live_rules.of_list(conn, list_id):
        raise Live("Ta lista sama się uzupełnia według warunków. Żeby układać ją ręcznie albo z innymi, zamień ją na zwykłą listę.")


# --- pozycje --------------------------------------------------------------------

def items(conn: sqlite3.Connection, list_id: int) -> list[sqlite3.Row]:
    if rule := live_rules.of_list(conn, list_id):
        return live_rules.items(conn, rule)
    return conn.execute(_items("list_items", "i.added_by", "i.list_id = ? ORDER BY i.position, i.id", ", i.note, i.semitones"), (list_id,)).fetchall()


def favorites(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    return conn.execute(_items("favorites", "i.user_id", "i.user_id = ? ORDER BY i.id DESC"), (user_id,)).fetchall()


def _items(table: str, author: str, where: str, extra: str = "") -> str:
    return (f"SELECT i.id AS item_id, i.track_id, i.added_at, u.id AS author_id, u.name AS author_name, "
            f"COALESCE(t.title, g.title) AS title, COALESCE(t.artist, g.artist) AS artist{extra} FROM {table} i "
            f"LEFT JOIN users u ON u.id = {author} LEFT JOIN tracks t ON t.id = i.track_id "
            f"LEFT JOIN gone_tracks g ON g.id = i.track_id WHERE i.track_id NOT IN (SELECT track_id FROM unseen) AND {where}")


def unavailable(conn: sqlite3.Connection, table: str, owner: int) -> int:
    """Ile pozycji listy (list_items) albo ulubionych (favorites) jest teraz ukrytych przed oglądającym. Bez tych, których plik zniknął: one mogą nie wrócić, i bez kopii utworu, który i tak jest na liście."""
    column = {"list_items": "list_id", "favorites": "user_id"}[table]
    return conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {column} = ? AND track_id IN (SELECT track_id FROM unseen) AND track_id IN (SELECT id FROM main.tracks) "
                        "AND track_id NOT IN (SELECT track_id FROM main.track_merges)", (owner,)).fetchone()[0]


def add_items(conn: sqlite3.Connection, list_id: int, user_id: int, track_ids: list[int],
              stage: dict[int, tuple[str | None, int | None]] | None = None) -> int:
    """Dopisuje na końcu istniejące utwory, których jeszcze nie ma na liście. Zwraca liczbę dodanych.

    `stage`: id utworu -> (notatka, półtony) dla nowych pozycji (cofnięcie usunięcia, kopia, import); obecnych nie zmienia.
    """
    now, added = utcnow(), 0
    with db.transaction(conn):
        _manual(conn, list_id)
        last = conn.execute("SELECT COALESCE(MAX(position), 0) FROM list_items WHERE list_id = ?", (list_id,)).fetchone()[0]
        for track_id in track_ids:
            added += conn.execute(
                "INSERT OR IGNORE INTO list_items(list_id, track_id, added_by, added_at, position, note, semitones) "
                "SELECT l.id, t.id, ?, ?, ?, ?, ? FROM lists l, tracks t WHERE l.id = ? AND t.id = ?",
                (user_id, now, last + added + 1, *(stage or {}).get(track_id, (None, None)), list_id, track_id)).rowcount
        if conn.execute("SELECT COUNT(*) FROM list_items WHERE list_id = ?", (list_id,)).fetchone()[0] > MAX_ITEMS:
            raise Full(f"Lista może mieć najwyżej {MAX_ITEMS} utworów")
        if added:
            _touch(conn, list_id)
    return added


def _with_unseen(item_ids: list[int], rows: list[sqlite3.Row]) -> list[int]:
    """Nowa kolejność razem z pozycjami, których układający nie widzi: każda zostaje za tą, za którą stała."""
    behind, last = {None: []}, None
    for r in rows:
        if r["unseen"]:
            behind[last].append(r["id"])
        else:
            last = r["id"]
            behind[last] = []
    return [*behind[None], *(i for item in item_ids for i in (item, *behind[item]))]


def reorder(conn: sqlite3.Connection, list_id: int, item_ids: list[int]) -> None:
    """Changed, gdy ktoś w tym czasie dodał lub usunął pozycję: inaczej jego zmiana trafiłaby w przypadkowe miejsce."""
    with db.transaction(conn):
        _manual(conn, list_id)
        rows = conn.execute("SELECT id, track_id IN (SELECT track_id FROM unseen) AS unseen FROM list_items WHERE list_id = ? ORDER BY position, id", (list_id,)).fetchall()
        if sorted(item_ids) != sorted(r["id"] for r in rows if not r["unseen"]):
            raise Changed("Lista zmieniła się w międzyczasie. Odśwież ją i spróbuj ponownie.")
        order = _with_unseen(item_ids, rows)
        conn.executemany("UPDATE list_items SET position = ? WHERE id = ?", [(n, i) for n, i in enumerate(order, 1)])
        _touch(conn, list_id)


def remove_items(conn: sqlite3.Connection, list_id: int, item_ids: list[int]) -> None:
    with db.transaction(conn):
        _manual(conn, list_id)
        removed = sum(conn.execute("DELETE FROM list_items WHERE list_id = ? AND id = ?", (list_id, i)).rowcount for i in item_ids)
        if removed:
            _touch(conn, list_id)


# --- udostępnianie ----------------------------------------------------------------

def new_token() -> str:
    return secrets.token_urlsafe(24)  # 192 bity: nie do odgadnięcia bez limitu prób


def share(conn: sqlite3.Connection, list_id: int) -> dict | None:
    """ListShare; None, gdy listę właśnie usunięto."""
    row = conn.execute("SELECT visibility, share_token, invite_token FROM lists WHERE id = ?", (list_id,)).fetchone()
    members = conn.execute("SELECT u.id, u.name FROM list_members m JOIN users u ON u.id = m.user_id "
                           "WHERE m.list_id = ? ORDER BY m.joined_at, u.id", (list_id,))
    return row and {**dict(row), "members": [dict(m) for m in members]}


def set_visibility(conn: sqlite3.Connection, list_id: int, visibility: str) -> None:
    conn.execute("UPDATE lists SET visibility = :v, share_token = CASE WHEN :v = 'private' THEN share_token "
                 "ELSE COALESCE(share_token, :token) END WHERE id = :id", {"v": visibility, "token": new_token(), "id": list_id})


def set_link(conn: sqlite3.Connection, list_id: int, kind: str, token: str | None) -> None:
    """Nowy token (albo None) od razu unieważnia poprzedni. `kind`: share | invite."""
    if kind == "invite" and token:
        _manual(conn, list_id)
    column = {"share": "share_token", "invite": "invite_token"}[kind]
    conn.execute(f"UPDATE lists SET {column} = ? WHERE id = ?", (token, list_id))


def join(conn: sqlite3.Connection, token: str, user_id: int) -> int | None:
    """Dołącza jako współtwórca i zwraca id listy; None przy nieważnym zaproszeniu. Właściciela i obecnych współtwórców nie dopisuje."""
    with db.transaction(conn):  # wyłączenie zaproszenia w tej samej chwili: wygrywa pierwsze
        list_id = by_link(conn, "invite", token)
        if list_id is None or role(conn, user_id, list_id):
            return list_id
        count = lambda column, value: conn.execute(f"SELECT COUNT(*) FROM list_members WHERE {column} = ?", (value,)).fetchone()[0]  # noqa: E731
        if count("list_id", list_id) >= MAX_MEMBERS:
            raise Full(f"Lista może mieć najwyżej {MAX_MEMBERS} współtwórców")
        if count("user_id", user_id) >= MAX_LISTS:
            raise Full(f"Możesz współtworzyć najwyżej {MAX_LISTS} list")
        conn.execute("INSERT INTO list_members(list_id, user_id, joined_at) VALUES(?, ?, ?)", (list_id, user_id, utcnow()))
        return list_id


def remove_member(conn: sqlite3.Connection, list_id: int, user_id: int) -> None:
    """Dodane przez niego utwory zostają na liście."""
    conn.execute("DELETE FROM list_members WHERE list_id = ? AND user_id = ?", (list_id, user_id))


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
