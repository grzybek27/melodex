"""Grupy kont: wspólny dostęp, termin i limit pobrań. Kontrakt: docs/API.md, „Grupy kont”, decyzja D55.

Grupa niczego sama nie rozstrzyga: wpisuje swoje zasady do kolumn `users` członków (grant), więc o dostępie nadal decyduje tylko access.py.
Konto w grupie nie ma własnych zasad. Po wyjściu z grupy albo jej usunięciu zostaje z tymi, które miało.
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from . import access, accounts, db  # access importuje ten moduł, więc sięgamy do niego dopiero w funkcjach

MAX, NAME_MAX, NOTE_MAX = 100, 40, 200
GONE = "Tej grupy już nie ma. Odśwież stronę."
ACCESS = ("can_download", "access_until", "dl_limit", "dl_period")
_COLUMNS = ("name", "note", "can_download", "access_until", "days", "dl_limit", "dl_period", "visible")


class Taken(Exception):
    """Jest już grupa o tej nazwie."""


class InUse(Exception):
    """Coś jeszcze wskazuje tę grupę; `args[0]` to powód dla człowieka."""


def get(conn: sqlite3.Connection, group_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM account_groups WHERE id = ?", (group_id,)).fetchone()


def names(conn: sqlite3.Connection) -> dict[int, str]:
    return {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM account_groups")}


def every(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT g.*, (SELECT COUNT(*) FROM users u WHERE u.group_id = g.id) AS members, "
                        "(SELECT COUNT(*) FROM track_groups x JOIN tracks t ON t.id = x.track_id WHERE x.group_id = g.id) AS tracks FROM account_groups g ORDER BY g.id").fetchall()


def grant(group: sqlite3.Row, since: str) -> dict:
    """Zasady grupy jako kolumny konta, które należy do niej od dnia `since`."""
    until = (date.fromisoformat(since) + timedelta(days=group["days"])).isoformat() if group["days"] else group["access_until"]
    return {"can_download": bool(group["can_download"]), "access_until": until, "dl_limit": group["dl_limit"], "dl_period": group["dl_period"]}


def join(conn: sqlite3.Connection, group_id: int | None) -> dict | None:
    """Kolumny konta wchodzącego do grupy dzisiaj; None w `group_id` = wyjście z grupy. None, gdy grupy nie ma."""
    if group_id is None:
        return {"group_id": None, "group_since": None}
    group = get(conn, group_id)
    return group and {"group_id": group_id, "group_since": access.today(), **grant(group, access.today())}


def shown_name(conn: sqlite3.Connection, user: sqlite3.Row) -> str | None:
    """Nazwa grupy dla właściciela konta: tylko gdy administrator pozwolił ją pokazać."""
    group = get(conn, user["group_id"]) if user["group_id"] else None
    return group["name"] if group and group["visible"] else None


# --- zmiany ---------------------------------------------------------------------

def _check_name(conn: sqlite3.Connection, name: str, group_id: int | None) -> None:
    if any(other.casefold() == name.casefold() for i, other in names(conn).items() if i != group_id):
        raise Taken


def create(conn: sqlite3.Connection, columns: dict, actor: sqlite3.Row) -> int:
    from . import users  # users importuje ten moduł

    with db.transaction(conn):
        _check_name(conn, columns["name"], None)
        group_id = conn.execute(f"INSERT INTO account_groups({', '.join(_COLUMNS)}) VALUES({', '.join('?' * len(_COLUMNS))})",
                                [columns[c] for c in _COLUMNS]).lastrowid
        users.log(conn, actor, "group_created", columns["name"])
        return group_id


def update(conn: sqlite3.Connection, group_id: int, columns: dict, actor: sqlite3.Row) -> bool:
    """Nowe zasady obowiązują członków od razu, w tej samej transakcji."""
    from . import users

    with db.transaction(conn):
        old = get(conn, group_id)
        if old is None:
            return False
        _check_name(conn, columns["name"], group_id)
        if all(old[c] == columns[c] for c in _COLUMNS):
            return True
        conn.execute(f"UPDATE account_groups SET {', '.join(f'{c} = ?' for c in _COLUMNS)} WHERE id = ?", [*(columns[c] for c in _COLUMNS), group_id])
        group = get(conn, group_id)
        for user_id, since in conn.execute("SELECT id, group_since FROM users WHERE group_id = ?", (group_id,)).fetchall():
            accounts.set_columns(conn, user_id, grant(group, since))
        users.log(conn, actor, "group_changed", columns["name"])
        return True


def delete(conn: sqlite3.Connection, group_id: int, actor: sqlite3.Row) -> bool:
    from . import home, joining, users, visibility

    with db.transaction(conn):
        group = get(conn, group_id)
        if group is None:
            return False
        if home.active(notice := home.load(conn)["notice"]) and notice.get("group_id") == group_id:
            raise InUse("Do tej grupy kierujesz ogłoszenie. Najpierw zmień je albo usuń w „Wyglądzie sklepu”.")
        if joining.codes_for_group(conn, group_id):
            raise InUse("Do tej grupy przypisują działające kody dostępu. Najpierw je wyłącz albo usuń.")
        conn.execute("UPDATE users SET group_id = NULL, group_since = NULL WHERE group_id = ?", (group_id,))
        visibility.group_gone(conn, group_id)
        conn.execute("DELETE FROM account_groups WHERE id = ?", (group_id,))
        saved = db.get_setting(conn, "accounts", {})
        if saved.get("new_access", {}).get("group_id") == group_id:  # nowe konta znowu zaczynają od dema
            db.set_setting(conn, "accounts", {k: v for k, v in saved.items() if k != "new_access"})
        users.log(conn, actor, "group_deleted", group["name"])
        return True
