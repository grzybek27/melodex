"""Pomocnik sklepu: zwykłe konto, które dodatkowo obsługuje klientów. Kontrakt: docs/KONTA.md, „Pomocnik”.

Pomocnik to kolumna `users.helper`, a rola zostaje „user”: wszędzie, gdzie potrzebny jest administrator, nadal go nie ma. Do paru tras
wpuszcza go tylko `require_staff` z nazwą działu, a działy włącza i wyłącza administrator dla wszystkich pomocników naraz.
Które to trasy, pilnuje test_access.py.
"""
from __future__ import annotations

import sqlite3

from . import db, joining, requests, social, support

SETTING = "helpers"
AREAS = ("support", "requests", "access", "comments")   # wiadomości, zgłoszenia utworów, prośby o dostęp, zgłoszone komentarze
DEFAULTS = {"on": True, **dict.fromkeys(AREAS, True), "emails": False}
OWN_REQUEST = "O Twoim dostępie decyduje administrator"


def settings(conn: sqlite3.Connection) -> dict[str, bool]:
    saved = db.get_setting(conn, SETTING, {})
    return {k: bool(saved.get(k, v)) for k, v in DEFAULTS.items()}


def save_settings(conn: sqlite3.Connection, changes: dict[str, bool]) -> dict[str, bool]:
    with db.transaction(conn):
        db.set_setting(conn, SETTING, {**settings(conn), **changes})
        return settings(conn)


def is_helper(user: sqlite3.Row) -> bool:
    return bool(user["helper"]) and user["role"] == "user"


def areas(conn: sqlite3.Connection, user: sqlite3.Row | None) -> list[str]:
    """Czym zajmuje się to konto jako pomocnik; administrator nim nie jest, więc dla niego pusto."""
    if user is None or not is_helper(user):
        return []
    s = settings(conn)
    return [a for a in AREAS if s["on"] and s[a]]


def sees_emails(conn: sqlite3.Connection, user: sqlite3.Row | None) -> bool:
    """Administrator widzi adresy klientów zawsze, pomocnik za jego zgodą."""
    return user is None or not is_helper(user) or settings(conn)["emails"]


_WAITING = {
    "support": lambda conn, me: support.waiting(conn),
    "requests": lambda conn, me: requests.page(conn, None, "new", "", "newest", 0, 0)[0],
    "access": joining.waiting,   # bez własnej prośby, bo jej pomocnik nie załatwi
    "comments": lambda conn, me: social.reported(conn, None, 1, 0)[0],
}


def desk(conn: sqlite3.Connection, user: sqlite3.Row | None) -> dict | None:
    """Do GET /api/auth/me: działy pomocnika i ile spraw w nich czeka. None, gdy to nie pomocnik albo administrator wszystko wyłączył."""
    mine = areas(conn, user)
    return {"areas": mine, "waiting": {a: _WAITING[a](conn, user["id"]) for a in mine}} if mine else None
