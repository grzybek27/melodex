"""Powiadomienia pod dzwonkiem. Kontrakt: docs/KONTA.md, „Powiadomienia”.

Dwa źródła wpisów:
- add(): wpis o zdarzeniu, wołany w transakcji miejsca, w którym coś się stało (np. decyzja o prośbie o dostęp);
- post(): wiadomość od obsługi, która nie może przepaść: przy wyłączonym dzwonku czeka ukryta;
- sync(): nowości obserwowanych, odpowiedzi na zgłoszenia i termin dostępu wynikają z tego, co już jest w bazie. Przeczytane pod dzwonkiem gaśnie
  w „Mojej muzyce” i odwrotnie, bo stan „nowe” jest jeden: follows.seen, watches.seen i request_votes.news. Nic nie działa w tle.
"""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import timedelta

from . import access, db, panel, requests, watches
from .accounts import iso, utcnow

SETTING = "inbox"
KINDS = ("followed", "watched", "request", "access", "access_reply", "support_reply", "broadcast")
FEATURE = {"watched": watches.SETTING, "support_reply": "support", "broadcast": "broadcasts"}   # rodzaj -> ustawienie {on} funkcji, bez której go nie ma
LIVE = ("followed", "watched", "request")
KEEP_DAYS = 60
MAX_ENTRIES = 100
MAX_LIVE = 50          # tylu wykonawców, tyle obserwowań i tyle zgłoszeń naraz; więcej jest na własnych stronach
SOON_DAYS, ENDED_DAYS = 7, 14


class Off(Exception):
    """Administrator wyłączył powiadomienia."""


# --- włączniki --------------------------------------------------------------------

def settings(conn: sqlite3.Connection) -> dict[str, bool]:
    saved = db.get_setting(conn, SETTING, {})
    return {k: bool(saved.get(k, True)) for k in ("on", *KINDS)}


def save_settings(conn: sqlite3.Connection, changes: dict[str, bool]) -> dict[str, bool]:
    with db.transaction(conn):
        db.set_setting(conn, SETTING, {**settings(conn), **changes})
        return settings(conn)


def offered(conn: sqlite3.Connection) -> list[str]:
    """Rodzaje, na które pozwala administrator. Pusta lista: dzwonka nie ma."""
    s = settings(conn)
    return [k for k in KINDS if s["on"] and s[k] and (k != "request" or requests.enabled(conn))
            and (k not in FEATURE or db.get_setting(conn, FEATURE[k], {}).get("on", True))]


def rings(conn: sqlite3.Connection, kind: str) -> bool:
    """Czy dzwonek w ogóle pokazuje ten rodzaj; nie patrzy na włącznik samej funkcji."""
    s = settings(conn)
    return s["on"] and s[kind]


def _muted(conn: sqlite3.Connection, user_id: int) -> list[str]:
    row = conn.execute("SELECT off FROM inbox_prefs WHERE user_id = ?", (user_id,)).fetchone()
    return json.loads(row["off"]) if row else []


def choices(conn: sqlite3.Connection, user_id: int) -> dict[str, bool]:
    off = _muted(conn, user_id)
    return {k: k not in off for k in offered(conn)}


def choose(conn: sqlite3.Connection, user_id: int, changes: dict[str, bool]) -> None:
    with db.transaction(conn):
        may = offered(conn)
        if any(k not in may for k in changes):
            raise Off()
        off = [k for k in KINDS if not changes.get(k, k not in _muted(conn, user_id))]
        conn.execute("INSERT OR REPLACE INTO inbox_prefs(user_id, off) VALUES(?, ?)", (user_id, json.dumps(off)))


def wanted(conn: sqlite3.Connection, user_id: int) -> list[str]:
    return [k for k, on in choices(conn, user_id).items() if on]


# --- wpisy --------------------------------------------------------------------------

def add(conn: sqlite3.Connection, user_id: int, kind: str, data: dict, key: str | None = None) -> bool:
    """Dodaje wpis, chyba że ten rodzaj jest wyłączony albo wpis z tym kluczem już był (także usunięty przez odbiorcę).

    Nie otwiera transakcji: wołaj w tej samej, która zapisuje zdarzenie. `data` trafia do strony bez zmian, więc tylko to, co odbiorca może zobaczyć.
    """
    if kind not in KINDS:
        raise ValueError(kind)
    if kind not in wanted(conn, user_id):
        return False
    done = conn.execute("INSERT OR IGNORE INTO inbox(user_id, kind, key, data, at) VALUES(?, ?, ?, ?, ?)",
                        (user_id, kind, key, _json(data), utcnow())).rowcount > 0
    _tidy(conn, user_id)
    return done


def post(conn: sqlite3.Connection, user_ids: list[int], kind: str, data: dict, key: str) -> None:
    """Jak add(), ale do wielu osób i zawsze zapisuje: kto ma ten rodzaj wyłączony, zobaczy wpis po włączeniu. Nowy wpis zastępuje poprzedni z tym kluczem."""
    now, text = utcnow(), _json(data)
    conn.executemany("INSERT INTO inbox(user_id, kind, key, data, at) VALUES(?, ?, ?, ?, ?) "
                     "ON CONFLICT(user_id, key) DO UPDATE SET data = excluded.data, at = excluded.at, read = 0, gone = 0", [(i, kind, key, text, now) for i in user_ids])
    full = {r["user_id"] for r in conn.execute("SELECT user_id FROM inbox WHERE NOT gone GROUP BY user_id HAVING COUNT(*) > ?", (MAX_ENTRIES,))}
    for user_id in full.intersection(user_ids):
        _tidy(conn, user_id)


def withdraw(conn: sqlite3.Connection, key: str) -> None:
    """Zabiera wpis wszystkim, którzy go dostali."""
    conn.execute("DELETE FROM inbox WHERE key = ?", (key,))


def seen(conn: sqlite3.Connection, user_id: int, key: str) -> None:
    conn.execute("UPDATE inbox SET read = 1 WHERE user_id = ? AND key = ?", (user_id, key))


def _json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False)


def oldest() -> str:
    return iso(time.time() - KEEP_DAYS * 86400)


def _tidy(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute("DELETE FROM inbox WHERE user_id = ? AND at < ?", (user_id, oldest()))
    # Nieprzeczytane nowości zostają: sync() zaraz by je odtworzył. Ślad po usuniętym wpisie pilnuje, żeby nie wrócił.
    conn.execute("UPDATE inbox SET gone = 1, data = '{}' WHERE id IN (SELECT id FROM inbox WHERE user_id = ? AND NOT gone ORDER BY at DESC, id DESC LIMIT -1 OFFSET ?) "
                 "AND (read OR kind NOT IN ('followed', 'watched', 'request'))", (user_id, MAX_ENTRIES))


def sync(conn: sqlite3.Connection, user: sqlite3.Row) -> list[str]:
    """Uzgadnia wpisy z bazą i zwraca rodzaje, które ta osoba dostaje. Strona woła to co minutę, więc zapis jest tylko przy zmianie."""
    kinds, user_id = wanted(conn, user["id"]), user["id"]
    if not kinds:
        return kinds
    want, since = {}, oldest()
    if "followed" in kinds:
        for r in panel.unseen_artists(conn, user_id, since, MAX_LIVE):
            want[f"followed:{r['artist']}"] = ("followed", _json({"artist": r["artist"], "count": r["n"]}), r["newest"])
    if "watched" in kinds:
        for w in watches.unseen(conn, user_id):
            if w["newest"] >= since:  # `after`: od kiedy to nowe; po przeczytaniu wpisu `seen` już tego nie powie
                want[f"watched:{w['id']}"] = ("watched", _json({"id": w["id"], "q": w["q"], "category": w["category"] or None, "category_name": w["category_name"] or None,
                                                                "count": w["fresh"], "after": w["seen"]}), w["newest"])
    if "request" in kinds:
        for r in requests.news(conn, user_id, since, MAX_LIVE):
            want[f"request:{r['id']}"] = ("request", _json({k: r[k] for k in ("id", "title", "artist", "status", "reply")}), r["updated_at"])
    ends = _ends(user) if "access" in kinds else None
    have = {r["key"]: r for r in conn.execute("SELECT id, kind, key, data, at, read, gone FROM inbox WHERE user_id = ? AND kind IN ('followed', 'watched', 'request', 'access') "
                                              "AND key IS NOT NULL", (user_id,)) if r["kind"] in kinds}
    same = lambda key, data: key in have and not have[key]["read"] and not have[key]["gone"] and have[key]["data"] == data  # noqa: E731
    put = [(user_id, kind, key, data, at) for key, (kind, data, at) in want.items() if not same(key, data)]
    seen = [r["id"] for key, r in have.items() if r["kind"] in LIVE and not r["read"] and key not in want]
    stale = [r["id"] for key, r in have.items() if r["kind"] == "access" and (ends is None or key != ends[0])]
    if seen:  # nowości nie ma, choć nikt do niej nie zajrzał: utwór zniknął albo jest ukryty, więc wpis znika razem z nim
        looked = {f"followed:{r['artist']}": r["seen"] for r in conn.execute("SELECT artist, seen FROM follows WHERE user_id = ?", (user_id,))}
        looked |= {f"watched:{r['id']}": r["seen"] for r in conn.execute("SELECT id, seen FROM watches WHERE user_id = ?", (user_id,))}
        stale += [r["id"] for key, r in have.items() if r["id"] in seen and key in looked and looked[key] < r["at"]]
    asked = [r for r in have.values() if r["kind"] == "request" and not r["gone"]]
    if asked:  # zgłoszenie usunięte przez administratora, wycofany głos albo utwór znów ukryty
        mine = {f"request:{r['request_id']}" for r in conn.execute("SELECT request_id FROM request_votes WHERE user_id = ?", (user_id,))}
        mine -= {f"request:{i}" for i in requests.withheld(conn)}
        stale += [r["id"] for r in asked if r["key"] not in mine]
    if watching := [r for r in have.values() if r["kind"] == "watched"]:  # rezygnacja z obserwowania zabiera wpis
        mine = {f"watched:{i}" for i in watches.ids(conn, user_id)}
        stale += [r["id"] for r in watching if r["key"] not in mine]
    new_end = ends is not None and ends[2] and ends[0] not in have
    if put or seen or stale or new_end:
        with db.transaction(conn):
            conn.executemany("INSERT INTO inbox(user_id, kind, key, data, at) VALUES(?, ?, ?, ?, ?) "
                             "ON CONFLICT(user_id, key) DO UPDATE SET data = excluded.data, at = excluded.at, read = 0, gone = 0", put)
            conn.executemany("UPDATE inbox SET read = 1 WHERE id = ?", [(i,) for i in seen])
            conn.executemany("DELETE FROM inbox WHERE id = ?", [(i,) for i in stale])
            if new_end:
                conn.execute("INSERT OR IGNORE INTO inbox(user_id, kind, key, data, at) VALUES(?, 'access', ?, ?, ?)", (user_id, ends[0], json.dumps(ends[1]), utcnow()))
            _tidy(conn, user_id)
    return kinds


def _ends(user: sqlite3.Row) -> tuple[str, dict, bool] | None:
    """(klucz, treść, czy to jeszcze świeże) dla kończącego się albo zakończonego dostępu."""
    until = user["access_until"]
    if user["role"] == "admin" or not user["can_download"] or until is None:
        return None
    today = access.now().date()
    if until >= today.isoformat():
        return (f"access:{until}:soon", {"until": until, "ended": False}, True) if until <= (today + timedelta(days=SOON_DAYS)).isoformat() else None
    return f"access:{until}:ended", {"until": until, "ended": True}, until >= (today - timedelta(days=ENDED_DAYS)).isoformat()


def _shown(kinds: list[str]) -> tuple[str, str]:
    return "user_id = ? AND NOT gone AND at >= ? AND kind IN (SELECT value FROM json_each(?))", json.dumps(kinds)


def badge(conn: sqlite3.Connection, user: sqlite3.Row) -> dict | None:
    """Do GET /api/auth/me; None, gdy administrator wyłączył dzwonek."""
    if not offered(conn):
        return None
    kinds = sync(conn, user)
    where, names = _shown(kinds)
    return {"unread": conn.execute(f"SELECT COUNT(*) FROM inbox WHERE {where} AND NOT read", (user["id"], oldest(), names)).fetchone()[0], "kinds": kinds}


def entries(conn: sqlite3.Connection, user: sqlite3.Row) -> dict:
    if not offered(conn):
        raise Off()
    kinds = sync(conn, user)
    where, names = _shown(kinds)
    rows = conn.execute(f"SELECT * FROM inbox WHERE {where} ORDER BY at DESC, id DESC", (user["id"], oldest(), names)).fetchall()
    return {"unread": sum(not r["read"] for r in rows), "kinds": kinds,
            "items": [{"id": r["id"], "kind": r["kind"], "at": r["at"], "read": bool(r["read"]), "data": json.loads(r["data"])} for r in rows]}


def mark_read(conn: sqlite3.Connection, user_id: int, entry_id: int | None = None) -> None:
    """Jeden wpis albo wszystkie. Gasi też to samo w „Mojej muzyce”."""
    if not offered(conn):
        raise Off()
    with db.transaction(conn):
        kinds = wanted(conn, user_id)
        if entry_id is None:
            if "followed" in kinds:
                panel.mark_seen(conn, user_id)
            if "watched" in kinds:  # każde do chwili ze swojego wpisu
                for row in conn.execute("SELECT * FROM inbox WHERE user_id = ? AND kind = 'watched'", (user_id,)).fetchall():
                    _settle(conn, row)
            if "request" in kinds:
                requests.mark_seen(conn, user_id)
            if "support_reply" in kinds:
                conn.execute("UPDATE support_threads SET news = 0 WHERE user_id = ? AND news", (user_id,))
            conn.execute("UPDATE inbox SET read = 1 WHERE user_id = ? AND NOT read AND kind IN (SELECT value FROM json_each(?))", (user_id, json.dumps(kinds)))
        elif row := conn.execute("SELECT * FROM inbox WHERE id = ? AND user_id = ?", (entry_id, user_id)).fetchone():
            _settle(conn, row)
            conn.execute("UPDATE inbox SET read = 1 WHERE id = ?", (entry_id,))


def _settle(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    if row["read"] or row["gone"]:
        return
    name = (row["key"] or "").partition(":")[2]
    if row["kind"] == "followed":  # do chwili z wpisu, więc utwór dodany przed sekundą dalej jest nowy
        conn.execute("UPDATE follows SET seen = MAX(seen, ?) WHERE user_id = ? AND artist = ?", (row["at"], row["user_id"], name))
    elif row["kind"] == "watched":
        watches.mark_seen(conn, row["user_id"], int(name), row["at"])
    elif row["kind"] == "request":
        conn.execute("UPDATE request_votes SET news = 0 WHERE user_id = ? AND request_id = ?", (row["user_id"], int(name)))
    elif row["kind"] == "support_reply":
        conn.execute("UPDATE support_threads SET news = 0 WHERE user_id = ? AND id = ?", (row["user_id"], int(name)))


def remove(conn: sqlite3.Connection, user_id: int, entry_id: int | None = None) -> None:
    """Zostaje pusty ślad z kluczem, żeby to samo powiadomienie nie wróciło."""
    if not offered(conn):
        raise Off()
    if entry_id is None:
        mark_read(conn, user_id)
    with db.transaction(conn):
        rows = conn.execute("SELECT * FROM inbox WHERE user_id = ?1 AND NOT gone AND (?2 IS NULL OR id = ?2) AND kind IN (SELECT value FROM json_each(?3))",
                            (user_id, entry_id, json.dumps(wanted(conn, user_id)))).fetchall()
        for row in rows:
            _settle(conn, row)
        conn.executemany("UPDATE inbox SET gone = 1, read = 1, data = '{}' WHERE id = ?", [(r["id"],) for r in rows])
