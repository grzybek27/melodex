"""Prośby o pełny dostęp i kody dostępu. Kontrakt: docs/API.md, „Prośby i kody”, decyzja D56.

Obie rzeczy tylko zmieniają konto przez users.apply, więc reguły dostępu, terminów i limitów zostają w access.py i groups.py.
"""
from __future__ import annotations

import re
import secrets
import sqlite3
from datetime import date, datetime, timedelta, timezone

from . import access, accounts, db, groups, inbox, users

SETTING, DEFAULTS = "joining", {"requests": True, "codes": True}
NOTE_MAX, AGAIN_DAYS = 500, 7
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # bez I, O, 0 i 1
CODE_MIN, CODE_MAX, CODES_MAX = 6, 30, 1000
FOREVER = "9999-12-31"


class No(Exception):
    """Odmowa; `args[0]` to powód dla człowieka."""


class NoCode(No):
    pass


def options(conn: sqlite3.Connection) -> dict:
    return {**DEFAULTS, **db.get_setting(conn, SETTING, {})}


def features(conn: sqlite3.Connection, user: sqlite3.Row | None) -> list[str]:
    if user is None or user["role"] == "admin":
        return []
    on = options(conn)
    return (["access-request"] if on["requests"] else []) + (["access-codes"] if on["codes"] else [])


def note(text: str) -> str:
    text = re.sub(r"[\x00-\x09\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]", "", text.replace("\r\n", "\n")).strip()
    if len(text) > NOTE_MAX:
        raise No(f"Wiadomość może mieć najwyżej {NOTE_MAX} znaków")
    return text


# --- prośby -----------------------------------------------------------------------

def _again(row: sqlite3.Row) -> str:
    at = datetime.strptime(row["decided_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) + timedelta(days=AGAIN_DAYS)
    return accounts.iso(at.timestamp())


def mine(conn: sqlite3.Connection, user: sqlite3.Row) -> dict | None:
    """Prośba tej osoby; None, gdy nie prosiła albo ma już pełny dostęp."""
    row = conn.execute("SELECT * FROM access_requests WHERE user_id = ?", (user["id"],)).fetchone()
    if row is None or access.full(user) or row["status"] == "granted":
        return None
    declined = row["status"] == "declined"
    return {"status": row["status"], "note": row["note"], "created_at": row["created_at"], "answer": row["answer"] if declined else "",
            "again_at": _again(row) if declined else None}


def ask(conn: sqlite3.Connection, user_id: int, text: str) -> None:
    with db.transaction(conn):
        user = accounts.get(conn, user_id)
        if access.full(user):
            raise No("Masz już pełny dostęp")
        row = conn.execute("SELECT * FROM access_requests WHERE user_id = ?", (user_id,)).fetchone()
        if row and row["status"] == "declined" and accounts.utcnow() < _again(row):
            raise No(f"Ponownie możesz poprosić po {AGAIN_DAYS} dniach od odpowiedzi")
        created = row["created_at"] if row and row["status"] == "open" else accounts.utcnow()  # poprawiona wiadomość nie traci miejsca
        conn.execute("INSERT OR REPLACE INTO access_requests(user_id, status, note, answer, created_at) VALUES(?, 'open', ?, '', ?)", (user_id, note(text), created))


def withdraw(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute("DELETE FROM access_requests WHERE user_id = ? AND status = 'open'", (user_id,))


# Kto w międzyczasie dostał dostęp inną drogą albo został zablokowany, już nie czeka.
_OPEN = f"FROM access_requests r JOIN users u ON u.id = r.user_id WHERE r.status = 'open' AND NOT u.blocked AND NOT {access.FULL_SQL}"


def waiting(conn: sqlite3.Connection, but: int = 0) -> int:
    """`but`: bez prośby tego konta."""
    return conn.execute(f"SELECT COUNT(*) {_OPEN} AND u.id != :but", {"today": access.today(), "but": but}).fetchone()[0]


def open_requests(conn: sqlite3.Connection, limit: int = 200) -> list[sqlite3.Row]:
    return conn.execute(f"SELECT r.note, r.created_at AS asked_at, u.* {_OPEN} ORDER BY r.created_at, u.id LIMIT :limit", {"today": access.today(), "limit": limit}).fetchall()


def decide(conn: sqlite3.Connection, user_id: int, changes: dict | None, answer: str, actor: sqlite3.Row) -> sqlite3.Row | None:
    """`changes`: kolumny dostępu albo group_id, None = odmowa. Zwraca konto; None, gdy ta prośba już nie czeka."""
    with db.transaction(conn):
        user = accounts.get(conn, user_id)
        row = conn.execute("SELECT 1 FROM access_requests WHERE user_id = ? AND status = 'open'", (user_id,)).fetchone()
        if user is None or row is None:
            return None
        if changes is None:
            users.log(conn, actor, "request_declined", user["name"])
        else:
            if user["group_id"] and "group_id" not in changes:
                changes = {"group_id": None, **changes}
            users.apply(conn, user, changes, actor)
        conn.execute("UPDATE access_requests SET status = ?, answer = ?, decided_at = ? WHERE user_id = ?",
                     ("declined" if changes is None else "granted", answer := note(answer), accounts.utcnow(), user_id))
        after = accounts.get(conn, user_id)
        inbox.add(conn, user_id, "access_reply", {"ok": changes is not None, "until": after["access_until"] if changes is not None else None, "text": answer or None})
        return after


# --- kody -------------------------------------------------------------------------

def key(code: str) -> str:
    """Po tym poznajemy kod: wielkość liter, odstępy i myślniki nie mają znaczenia."""
    return re.sub(r"[\s\-–—]", "", code).upper()


def generate() -> str:
    raw = "".join(secrets.choice(ALPHABET) for _ in range(12))
    return "-".join((raw[:4], raw[4:8], raw[8:]))


_USED = "(SELECT COUNT(*) FROM access_code_uses x WHERE x.code_id = c.id)"
_SELECT = f"SELECT c.*, {_USED} AS used, g.name AS group_name FROM access_codes c LEFT JOIN account_groups g ON g.id = c.group_id"


def state(c: sqlite3.Row) -> str:
    if not c["active"]:
        return "off"
    if c["valid_until"] and c["valid_until"] < access.today():
        return "expired"
    return "used" if c["max_uses"] is not None and c["used"] >= c["max_uses"] else "active"


def page(conn: sqlite3.Connection, limit: int, offset: int) -> tuple[int, list[sqlite3.Row]]:
    return (conn.execute("SELECT COUNT(*) FROM access_codes").fetchone()[0],
            conn.execute(f"{_SELECT} ORDER BY c.id DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall())


def users_of(conn: sqlite3.Connection, code_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT u.id, u.name, x.at FROM access_code_uses x JOIN users u ON u.id = x.user_id WHERE x.code_id = ? ORDER BY x.at DESC LIMIT 200", (code_id,)).fetchall()


def create(conn: sqlite3.Connection, rules: dict, own: str, count: int, actor: sqlite3.Row) -> list[int]:
    """`rules`: note, group_id, days, dl_limit, dl_period, max_uses, valid_until. `own`: własna treść jednego kodu, "" = losowe."""
    with db.transaction(conn):
        if conn.execute("SELECT COUNT(*) FROM access_codes").fetchone()[0] + count > CODES_MAX:
            raise No(f"Można mieć najwyżej {CODES_MAX} kodów. Usuń niepotrzebne.")
        if rules["group_id"]:
            group = groups.get(conn, rules["group_id"])
            if group is None:
                raise No(groups.GONE)
            if not group["can_download"]:
                raise No("Ta grupa nie daje pełnego dostępu, więc kod nic by nie zmienił")
        made = []
        for _ in range(count):
            code = own or generate()
            row = {**rules, "code": code, "key": key(code), "created_at": accounts.utcnow()}
            try:
                made.append(conn.execute(f"INSERT INTO access_codes({', '.join(row)}) VALUES({', '.join('?' * len(row))})", list(row.values())).lastrowid)
            except sqlite3.IntegrityError:
                raise No("Taki kod już istnieje")
        users.log(conn, actor, "codes_created", rules["note"] or "bez opisu", f"({count})")
        return made


def set_active(conn: sqlite3.Connection, code_id: int, on: bool) -> bool:
    return conn.execute("UPDATE access_codes SET active = ? WHERE id = ?", (on, code_id)).rowcount > 0


def delete(conn: sqlite3.Connection, code_id: int) -> bool:
    return conn.execute("DELETE FROM access_codes WHERE id = ?", (code_id,)).rowcount > 0


def _changes(conn: sqlite3.Connection, user: sqlite3.Row, c: sqlite3.Row) -> dict:
    """Kolumny konta po użyciu kodu. Dni dodają się do dostępu, który jeszcze trwa."""
    if c["group_id"]:
        return groups.join(conn, c["group_id"])
    until = None
    if c["days"]:
        start = max(access.today(), user["access_until"] or "") if access.full(user) else access.today()
        until = (date.fromisoformat(start) + timedelta(days=c["days"])).isoformat()
    return {"group_id": None, "can_download": True, "access_until": until, "dl_limit": c["dl_limit"], "dl_period": c["dl_period"]}


def redeem(conn: sqlite3.Connection, user_id: int, code: str, *, check: bool = False) -> dict:
    """Co daje kod; bez `check` także go używa. Kod, który pogorszyłby obecny dostęp, zostaje niewykorzystany."""
    with db.transaction(conn):
        user = accounts.get(conn, user_id)
        if user["role"] == "admin":
            raise No(users.ALWAYS_FULL)
        c = conn.execute(f"{_SELECT} WHERE c.key = ?", (key(code),)).fetchone()
        if c is None:
            raise NoCode("Nie ma takiego kodu. Sprawdź, czy jest dobrze przepisany.")
        if conn.execute("SELECT 1 FROM access_code_uses WHERE code_id = ? AND user_id = ?", (c["id"], user_id)).fetchone():
            raise No("Ten kod masz już wykorzystany")
        if why := {"off": "Ten kod jest wyłączony", "expired": "Ten kod stracił ważność", "used": "Ten kod został już wykorzystany"}.get(state(c)):
            raise No(why)
        new = _changes(conn, user, c)
        if not new["can_download"] or (new["access_until"] or FOREVER) < access.today():
            raise No("Ten kod nie daje już dostępu")
        if access.full(user):
            now_until = user["access_until"] or FOREVER
            if (new["access_until"] or FOREVER) < now_until:
                raise No(f"Masz już dostęp dłuższy niż ten z kodu ({'bez końca' if now_until == FOREVER else 'do ' + access.day_name(now_until)}). Kod zostaje do wykorzystania.")
            if all(new[k] == user[k] for k in (*groups.ACCESS, "group_id")):
                raise No("Masz już dokładnie taki dostęp. Kod zostaje do wykorzystania.")
        group = groups.get(conn, c["group_id"]) if c["group_id"] else None
        gives = {"access_until": new["access_until"], "download_limit": {"count": new["dl_limit"], "period": new["dl_period"]} if new["dl_limit"] else None,
                 "group": group["name"] if group and group["visible"] else None}
        if not check:
            users.log(conn, user, "code_used", user["name"], c["code"])
            users.apply(conn, user, new, user)
            conn.execute("INSERT INTO access_code_uses(code_id, user_id, at) VALUES(?, ?, ?)", (c["id"], user_id, accounts.utcnow()))
        return gives


def codes_for_group(conn: sqlite3.Connection, group_id: int) -> int:
    """Ile działających kodów przypisuje do tej grupy."""
    return sum(state(c) == "active" for c in conn.execute(f"{_SELECT} WHERE c.group_id = ?", (group_id,)))
