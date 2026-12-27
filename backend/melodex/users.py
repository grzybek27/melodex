"""Panel użytkowników: lista kont, liczby, zmiany administratora i ich dziennik. Kontrakt: docs/API.md, „Zarządzanie kontami”.

Historii słuchania ani treści list administrator nie widzi, tylko ich liczbę.
"""
from __future__ import annotations

import secrets
import sqlite3
import time

from . import accounts, auth, db
from .text import fold

ACTIVE_DAYS, LOG_MAX, BULK_MAX = 30, 1000, 500
NO_USER = "Nie znaleziono konta"
OWN = "To Twoje konto. Rolę, blokadę i usunięcie może zmienić tylko inny administrator."
ALWAYS_FULL = "Administrator zawsze ma pełny dostęp"


class Refused(Exception):
    """Tej zmiany nie wolno zrobić; `args[0]` to powód dla człowieka."""


# --- odczyt ---------------------------------------------------------------------

_FULL = "(role = 'admin' OR can_download)"
FILTERS = {
    "role": {"user": "role = 'user'", "admin": "role = 'admin'"},
    "access": {"full": _FULL, "demo": f"NOT {_FULL}"},
    "blocked": {True: "blocked", False: "NOT blocked"},
    "activity": {"active": "last_active >= :since", "inactive": "last_active < :since", "never": "last_active IS NULL"},
}
SORTS = {"oldest": "id", "newest": "id DESC", "name": "fold(name), id", "active": "last_active DESC, id DESC"}  # NULL na końcu


def _since(days: int = ACTIVE_DAYS) -> str:
    return accounts.iso(time.time() - days * 24 * 3600)


def page(conn: sqlite3.Connection, q: str, filters: dict, sort: str, limit: int, offset: int) -> tuple[int, list[sqlite3.Row]]:
    """`filters`: klucze jak w FILTERS, None = bez filtra. Szuka jak katalog: bez polskich znaków i wielkości liter."""
    words = set(fold(q).split())

    def found(name: str, email: str) -> bool:
        text = fold(f"{name} {email}")
        return all(w in text for w in words)

    conn.create_function("fold", 1, fold, deterministic=True)
    conn.create_function("found", 2, found, deterministic=True)
    where = " AND ".join([FILTERS[k][v] for k, v in filters.items() if v is not None] + (["found(name, email)"] if words else [])) or "1"
    params = {"since": _since(), "limit": limit, "offset": offset}
    total = conn.execute(f"SELECT COUNT(*) FROM users WHERE {where}", params).fetchone()[0]
    return total, conn.execute(f"SELECT * FROM users WHERE {where} ORDER BY {SORTS[sort]} LIMIT :limit OFFSET :offset", params).fetchall()


def summary(conn: sqlite3.Connection, days: int = ACTIVE_DAYS) -> dict[str, int]:
    """Każda liczba zgadza się z odpowiednim filtrem listy; `days`: okres dla `new` i `active`."""
    row = conn.execute(f"SELECT COUNT(*), SUM(created_at >= :since), SUM(last_active >= :since), SUM({_FULL}), SUM(blocked) FROM users",
                       {"since": _since(days)}).fetchone()
    return dict(zip(("total", "new", "active", "full", "blocked"), (n or 0 for n in row)))


def counts(conn: sqlite3.Connection, user_id: int) -> dict[str, int]:
    row = conn.execute("SELECT (SELECT COUNT(*) FROM favorites WHERE user_id = :id), (SELECT COUNT(*) FROM lists WHERE owner_id = :id), "
                       "(SELECT COUNT(*) FROM comments WHERE user_id = :id), (SELECT COUNT(*) FROM request_votes WHERE user_id = :id)",
                       {"id": user_id}).fetchone()
    return dict(zip(("favorites", "lists", "comments", "requests"), row))


# --- dziennik -------------------------------------------------------------------

def _log(conn: sqlite3.Connection, actor: sqlite3.Row, action: str, target: sqlite3.Row) -> None:
    """W transakcji zmiany, której dotyczy."""
    conn.execute("INSERT INTO account_log(at, actor, action, target) VALUES(?, ?, ?, ?)", (accounts.utcnow(), actor["name"], action, target["name"]))
    conn.execute("DELETE FROM account_log WHERE id <= (SELECT MAX(id) FROM account_log) - ?", (LOG_MAX,))


def log_page(conn: sqlite3.Connection, limit: int, offset: int) -> tuple[int, list[sqlite3.Row]]:
    return (conn.execute("SELECT COUNT(*) FROM account_log").fetchone()[0],
            conn.execute("SELECT id, at, actor, action, target FROM account_log ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall())


# --- zmiany; `actor` to administrator, który je robi ------------------------------

_ACTIONS = {("role", "admin"): "role_admin", ("role", "user"): "role_user", ("can_download", True): "access_on", ("can_download", False): "access_off",
            ("blocked", True): "blocked", ("blocked", False): "unblocked"}


def _apply(conn: sqlite3.Connection, user: sqlite3.Row, changes: dict, actor: sqlite3.Row) -> bool:
    """Czy coś się zmieniło. Zmiana, która już obowiązuje, nie trafia do dziennika."""
    new = {k: v for k, v in changes.items() if user[k] != v}
    if user["id"] == actor["id"] and new.keys() & {"role", "blocked"}:
        raise Refused(OWN)
    for column, value in new.items():
        conn.execute(f"UPDATE users SET {column} = ? WHERE id = ?", (value, user["id"]))
        _log(conn, actor, _ACTIONS[column, value], user)
    if new.get("blocked"):
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
    return bool(new)


def update(conn: sqlite3.Connection, user_id: int, changes: dict, actor: sqlite3.Row) -> sqlite3.Row | None:
    """`changes`: podzbiór role, blocked, can_download. Refused i LastAdmin cofają całą zmianę."""
    with db.transaction(conn):
        user = accounts.get(conn, user_id)
        if user is None:
            return None
        _apply(conn, user, changes, actor)
        accounts.check_admins(conn)
        return accounts.get(conn, user_id)


def update_many(conn: sqlite3.Connection, ids: list[int], changes: dict, actor: sqlite3.Row) -> dict:
    """`changes`: can_download albo blocked. Odmowa dotyczy jednego konta, a pozostałe się zmieniają; błąd bazy cofa wszystko."""
    out: dict = {"changed": 0, "unchanged": 0, "failed": []}
    with db.transaction(conn):
        for user_id in dict.fromkeys(ids):
            user = accounts.get(conn, user_id)
            conn.execute("SAVEPOINT one")
            try:
                if user is None:
                    raise Refused(NO_USER)
                if user["role"] == "admin" and "can_download" in changes:
                    if not changes["can_download"]:
                        raise Refused(ALWAYS_FULL)
                    changed = False
                else:
                    changed = _apply(conn, user, changes, actor)
                    accounts.check_admins(conn)
                out["changed" if changed else "unchanged"] += 1
            except (Refused, accounts.LastAdmin) as e:
                conn.execute("ROLLBACK TO one")
                out["failed"].append({"id": user_id, "name": user["name"] if user else None,
                                      "reason": e.args[0] if isinstance(e, Refused) else accounts.LAST_ADMIN})
            conn.execute("RELEASE one")
    return out


def create(conn: sqlite3.Connection, email: str, name: str, role: str, can_download: bool, actor: sqlite3.Row) -> tuple[sqlite3.Row, str, int] | None:
    """(konto, token linku, ważność linku). Hasło ustawia sobie właściciel; do tego czasu konto ma losowe, którego nikt nie zna.
    None, gdy adres jest zajęty."""
    hashed = auth.hash_password(secrets.token_urlsafe(32))  # wolne PBKDF2 przed blokadą bazy
    try:
        with db.transaction(conn):
            user_id = accounts.insert(conn, email, name, hashed, role)
            conn.execute("UPDATE users SET can_download = ? WHERE id = ?", (can_download, user_id))
            user = accounts.get(conn, user_id)
            _log(conn, actor, "created", user)
            return user, *accounts.make_reset(conn, user_id)
    except sqlite3.IntegrityError:
        return None


def reset_link(conn: sqlite3.Connection, user_id: int, actor: sqlite3.Row) -> tuple[str, int] | None:
    with db.transaction(conn):
        user = accounts.get(conn, user_id)
        if user is None:
            return None
        _log(conn, actor, "reset_link", user)
        return accounts.make_reset(conn, user_id)


def end_sessions(conn: sqlite3.Connection, user_id: int, token: str | None, actor: sqlite3.Row) -> bool:
    """`token`: sesja administratora. Na własnym koncie zostaje, żeby nie wylogował sam siebie."""
    with db.transaction(conn):
        user = accounts.get(conn, user_id)
        if user is None:
            return False
        if accounts.close_other_sessions(conn, user_id, token):
            _log(conn, actor, "sessions_ended", user)
        return True


def delete(conn: sqlite3.Connection, user_id: int, actor: sqlite3.Row) -> bool:
    with db.transaction(conn):
        user = accounts.get(conn, user_id)
        if user is None:
            return False
        if user_id == actor["id"]:
            raise Refused(OWN)
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        accounts.check_admins(conn)
        _log(conn, actor, "deleted", user)
        return True
