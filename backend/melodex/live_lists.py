"""Listy, które same się uzupełniają: ustawienia administratora, tworzenie, zmiana warunków i zamiana na zwykłą listę.

Taka lista to wiersz `lists` z warunkami w kolumnie `rule` i bez pozycji w list_items. Wyłączenie niczego nie kasuje:
nie da się tylko tworzyć list ani zmieniać warunków. Które utwory pasują: live_rules.py. Kontrakt: docs/KONTA.md.
"""
from __future__ import annotations

import sqlite3

from . import db, lists, live_rules
from .accounts import utcnow

SETTING = "live_lists"
DEFAULTS = {"on": True, "limit": 20}


class Off(Exception):
    """Administrator wyłączył tę możliwość."""


def settings(conn: sqlite3.Connection) -> dict:
    return {**DEFAULTS, **db.get_setting(conn, SETTING, {})}


def save_settings(conn: sqlite3.Connection, changes: dict) -> dict:
    with db.transaction(conn):
        db.set_setting(conn, SETTING, {**settings(conn), **changes})
        return settings(conn)


def _allowed(conn: sqlite3.Connection) -> dict:
    s = settings(conn)
    if not s["on"]:
        raise Off()
    return s


def preview(conn: sqlite3.Connection, rule: dict, before: dict | None = None) -> tuple[int, list[int], dict]:
    """Ile utworów pasuje, które wejdą na listę i warunki po sprawdzeniu."""
    _allowed(conn)
    rule = live_rules.check(conn, rule, before)
    return live_rules.total(conn, rule), live_rules.track_ids(conn, rule), rule


def create(conn: sqlite3.Connection, user_id: int, name: str, description: str, rule: dict) -> int:
    with db.transaction(conn):
        limit = _allowed(conn)["limit"]
        if conn.execute("SELECT COUNT(*) FROM lists WHERE owner_id = ? AND rule IS NOT NULL", (user_id,)).fetchone()[0] >= limit:
            raise lists.Full(f"Limit list, które same się uzupełniają, to {limit} na konto. Usuń jedną z nich albo zamień ją na zwykłą listę")
        rule = live_rules.check(conn, rule)
        if conn.execute("SELECT COUNT(*) FROM lists WHERE owner_id = ?", (user_id,)).fetchone()[0] >= lists.MAX_LISTS:
            raise lists.Full(f"Możesz mieć najwyżej {lists.MAX_LISTS} list")
        now = utcnow()
        return conn.execute("INSERT INTO lists(owner_id, name, description, rule, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?)",
                            (user_id, name, description, live_rules.pack(rule), now, now)).lastrowid


def _rule(conn: sqlite3.Connection, list_id: int) -> dict:
    rule = live_rules.of_list(conn, list_id)
    if rule is None:
        raise lists.Changed("To jest zwykła lista. Odśwież stronę")
    return rule


def update(conn: sqlite3.Connection, list_id: int, name: str, description: str, rule: dict) -> None:
    with db.transaction(conn):
        _allowed(conn)
        rule = live_rules.check(conn, rule, _rule(conn, list_id))
        conn.execute("UPDATE lists SET name = ?, description = ?, rule = ?, updated_at = ? WHERE id = ?",
                     (name, description, live_rules.pack(rule), utcnow(), list_id))


def freeze(conn: sqlite3.Connection, list_id: int, user_id: int) -> None:
    """Zwykła lista z utworami, które są na niej teraz. Działa także po wyłączeniu funkcji."""
    with db.transaction(conn):
        ids, now = live_rules.track_ids(conn, _rule(conn, list_id)), utcnow()
        conn.execute("UPDATE lists SET rule = NULL, updated_at = ? WHERE id = ?", (now, list_id))
        conn.executemany("INSERT INTO list_items(list_id, track_id, added_by, added_at, position) VALUES(?, ?, ?, ?, ?)",
                         [(list_id, track_id, user_id, now, n) for n, track_id in enumerate(ids, 1)])
