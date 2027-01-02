"""Ostrzeżenie o dzieleniu konta: z jednego konta korzysta naraz więcej urządzeń, niż ustawił administrator. Kontrakt: docs/API.md, „Dzielenie konta”.

Niczego nie blokuje. Zapisujemy tylko liczby: ile urządzeń i z ilu adresów, bez samych adresów i bez tego, czego ktoś słuchał.
Liczy się przy odświeżaniu „ostatnio aktywne” (accounts.touch_session), czyli najwyżej raz na parę minut z jednego urządzenia.
"""
from __future__ import annotations

import sqlite3
import time

from . import db

SETTING = "sharing"
DEFAULTS = {"on": True, "limit": 3}     # tyle urządzeń naraz to jeszcze nic dziwnego: telefon, komputer i tablet
LIMITS = (1, 20)
WINDOW = 15 * 60                        # „naraz”: aktywne w tym samym kwadransie
QUIET_DAYS = 30                         # po „W porządku” tyle dni spokoju
KEEP_DAYS = 60                          # starsze ostrzeżenia znikają same


def _iso(at: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))


def settings(conn: sqlite3.Connection) -> dict:
    return {**DEFAULTS, **db.get_setting(conn, SETTING, {})}


def save_settings(conn: sqlite3.Connection, changes: dict) -> dict:
    with db.transaction(conn):
        db.set_setting(conn, SETTING, {**settings(conn), **changes})
        if not settings(conn)["on"]:
            conn.execute("DELETE FROM account_sharing")
        return settings(conn)


def note(conn: sqlite3.Connection, user_id: int, now: float) -> None:
    """W transakcji, która właśnie zapisała aktywność sesji. To samo urządzenie po ponownym zalogowaniu liczy się raz."""
    s = settings(conn)
    if not s["on"] or conn.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()[0] == "admin":
        return
    seen = conn.execute("SELECT DISTINCT COALESCE(user_agent, ''), COALESCE(ip, '') FROM sessions WHERE user_id = ? AND last_seen BETWEEN ? AND ?", (user_id, _iso(now - WINDOW), _iso(now))).fetchall()
    if len(seen) <= s["limit"]:
        return
    old = conn.execute("SELECT * FROM account_sharing WHERE user_id = ?", (user_id,)).fetchone()
    at, places = _iso(now), len({r[1] for r in seen})
    if old and old["quiet_until"]:
        if old["quiet_until"] > at:
            return
        old = None                      # po okresie spokoju liczymy od nowa
    days = old["days"] + (old["last_at"][:10] != at[:10]) if old else 1
    conn.execute("INSERT OR REPLACE INTO account_sharing(user_id, since, last_at, devices, addresses, days) VALUES(?, ?, ?, ?, ?, ?)",
                 (user_id, old["since"] if old else at, at, max(len(seen), old["devices"] if old else 0), max(places, old["addresses"] if old else 0), days))


_OPEN = "s.quiet_until IS NULL AND s.devices > ? AND s.last_at >= ? AND NOT u.blocked AND u.role <> 'admin'"


def found(conn: sqlite3.Connection) -> list[dict]:
    """Konta do sprawdzenia, od ostatnio zauważonego."""
    s = settings(conn)
    if not s["on"]:
        return []
    rows = conn.execute(f"SELECT u.id, u.name, u.email, s.since, s.last_at, s.devices, s.addresses, s.days FROM account_sharing s JOIN users u ON u.id = s.user_id WHERE {_OPEN} ORDER BY s.last_at DESC, u.id",
                        (s["limit"], _iso(time.time() - KEEP_DAYS * 86400))).fetchall()
    return [{"user": {k: r[k] for k in ("id", "name", "email")}, **{k: r[k] for k in ("since", "last_at", "devices", "addresses", "days")}} for r in rows]


def waiting(conn: sqlite3.Connection) -> int:
    return len(found(conn))


def fine(conn: sqlite3.Connection, user_id: int) -> bool:
    """„W porządku”: przez QUIET_DAYS nie ostrzegamy o tym koncie."""
    return bool(conn.execute("UPDATE account_sharing SET quiet_until = ? WHERE user_id = ?", (_iso(time.time() + QUIET_DAYS * 86400), user_id)).rowcount)
