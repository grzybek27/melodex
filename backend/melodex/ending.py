"""Kończące się dostępy: komu niedługo minie pełny dostęp, komu niedawno minął i przedłużanie wielu naraz. Kontrakt: docs/API.md, „Kończące się dostępy”.

Nowy termin liczy się od obecnego, dopóki dostęp trwa, a od dzisiaj, gdy już minął (tak samo jak dni z kodu, joining._changes).
Termin osoby w grupie ustala grupa, więc taka osoba zostaje bez zmian, chyba że administrator wprost wybierze wypisanie jej z grupy.
"""
from __future__ import annotations

import calendar
import sqlite3
from datetime import date, timedelta

from . import access, accounts, db, groups, users

PERIODS = (7, 14, 30)
SOON = 7             # tyle dni naprzód patrzy Pulpit
MAX = users.BULK_MAX
BY = {"30d": lambda d: d + timedelta(days=30), "3m": lambda d: _months(d, 3), "1y": lambda d: _months(d, 12)}  # poza tym „date” i „forever”
# Konta, których dostęp ma termin; te same, o których klient dowiaduje się pod dzwonkiem (inbox._ends), ale bez zablokowanych.
_DATED = "FROM users WHERE role = 'user' AND NOT blocked AND can_download AND access_until"


def _months(day: date, count: int) -> date:
    """Ten sam dzień miesiąca, a gdy go nie ma, ostatni: 30 listopada + 3 miesiące = 28 lutego."""
    at = day.year * 12 + day.month - 1 + count
    year, month = at // 12, at % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _shift(days: int) -> str:
    return (access.now().date() + timedelta(days=days)).isoformat()


def reminder(conn: sqlite3.Connection) -> bool:
    return db.get_setting(conn, "ending", {}).get("reminder", True)


def set_reminder(conn: sqlite3.Connection, on: bool) -> None:
    with db.transaction(conn):
        db.set_setting(conn, "ending", {"reminder": on})


def due(conn: sqlite3.Connection) -> int:
    """Dla Pulpitu: ilu osobom dostęp skończy się w najbliższych dniach; 0, gdy przypomnienie jest wyłączone."""
    return conn.execute(f"SELECT COUNT(*) {_DATED} BETWEEN ? AND ?", (access.today(), _shift(SOON))).fetchone()[0] if reminder(conn) else 0


def people(conn: sqlite3.Connection, days: int) -> dict[str, tuple[int, list[sqlite3.Row]]]:
    """Kończące się w `days` dni i zakończone w ostatnich `days` dniach: (ile razem, najbliższe dzisiejszego dnia)."""
    def part(first: str, last: str, order: str) -> tuple[int, list[sqlite3.Row]]:
        return (conn.execute(f"SELECT COUNT(*) {_DATED} BETWEEN ? AND ?", (first, last)).fetchone()[0],
                conn.execute(f"SELECT * {_DATED} BETWEEN ? AND ? ORDER BY access_until {order}, id LIMIT ?", (first, last, MAX)).fetchall())

    return {"soon": part(access.today(), _shift(days), "ASC"), "ended": part(_shift(-days), _shift(-1), "DESC")}


def _plan(user: sqlite3.Row | None, seen: str, by: str, until: str | None, group: str | None, leave_group: bool) -> tuple[str | None, str | None]:
    """(nowy ostatni dzień albo None = bez końca, powód pominięcia)."""
    if user is None:
        return None, users.NO_USER
    if user["role"] == "admin":
        return None, users.ALWAYS_FULL
    if user["blocked"]:
        return None, "Konto jest zablokowane"
    if not user["can_download"] or user["access_until"] != seen:  # inny administrator, kod albo drugie kliknięcie
        return None, "Dostęp tej osoby zmienił się w międzyczasie"
    if group and not leave_group:
        return None, f"Termin ustala grupa „{group}”"
    if by == "forever":
        return None, None
    lasts = access.full(user)
    if by == "date":
        return (None, f"Dostęp trwa już do {access.day_name(seen)}") if lasts and until <= seen else (until, None)
    try:
        return BY[by](date.fromisoformat(seen if lasts else access.today())).isoformat(), None
    except (OverflowError, ValueError):  # po roku 9999
        return None, "Tego terminu nie da się już przedłużyć"


def extend(conn: sqlite3.Connection, chosen: dict[int, str], by: str, until: str | None, leave_group: bool, actor: sqlite3.Row, *, check: bool) -> list[dict]:
    """`chosen`: konto -> termin, który administrator widział; `check` tylko liczy. Wszystko w jednej transakcji, pominięte osoby zostają bez zmian."""
    out = []
    with db.transaction(conn):
        names = groups.names(conn)
        for user_id, seen in chosen.items():
            user = accounts.get(conn, user_id)
            group = names.get(user["group_id"]) if user and user["group_id"] else None
            new, reason = _plan(user, seen, by, until, group, leave_group)
            if reason is None and not check:
                users.apply(conn, user, {"can_download": True, "access_until": new, **({"group_id": None} if group else {})}, actor)
            out.append({"id": user_id, "name": user["name"] if user else None, "from": seen, "to": new, "group": group, "reason": reason})
    return out
