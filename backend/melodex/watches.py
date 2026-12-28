"""Obserwowanie gatunku, dekady, kolekcji albo wyszukiwania: klient dostaje znać pod dzwonkiem, gdy pojawi się coś nowego. Kontrakt: docs/KONTA.md.

Szuka ta sama wyszukiwarka co w katalogu (live_rules.py). Nowe są utwory dodane po `seen`, czyli po najnowszym, który ta osoba już widziała.
Nic nie działa w tle, liczy się przy odczycie. Strona pyta o nowości co minutę, więc wynik zostaje przy obserwowaniu razem ze stanem biblioteki,
dla którego powstał (_added), i dopóki ten stan się nie zmieni, nikt nie szuka ponownie.
"""
from __future__ import annotations

import sqlite3
import time

from . import categories, db, live_rules, search
from .accounts import utcnow
from .text import fold

SETTING = "watches"
DEFAULTS = {"on": True, "limit": 20}
LIMIT_MAX = 50                          # tyle wpisów jednego rodzaju mieści dzwonek (inbox.MAX_LIVE)
KINDS = ("genre", "decade", "folder")   # „Nowości” i inne listy układane przez sklep zmieniają się same, nie ma czego obserwować
RECHECK = 900                           # s


class Off(Exception):
    """Administrator wyłączył obserwowanie."""


class Full(Exception):
    """Limit na konto."""


def settings(conn: sqlite3.Connection) -> dict:
    return {**DEFAULTS, **db.get_setting(conn, SETTING, {})}


def save_settings(conn: sqlite3.Connection, changes: dict) -> dict:
    with db.transaction(conn):
        db.set_setting(conn, SETTING, {**settings(conn), **changes})
        return settings(conn)


def allowed(conn: sqlite3.Connection) -> dict:
    s = settings(conn)
    if not s["on"]:
        raise Off()
    return s


# --- dodawanie i rezygnacja ----------------------------------------------------------

def _key(row) -> tuple[str, str]:
    """„Abba” i „abba” to to samo wyszukiwanie; „LUB” to operator, więc jego zapis ma znaczenie."""
    return row["category"] or "", " ".join(t.raw if t.is_operator else fold(t.raw) for t in search.tokenize(row["q"]))


def newest(conn: sqlite3.Connection) -> str:
    """Kiedy doszedł ostatni utwór; '' = biblioteka jest pusta."""
    return conn.execute("SELECT MAX(added_at) FROM tracks").fetchone()[0] or ""


def add(conn: sqlite3.Connection, user_id: int, q: str, category: str | None, before: dict | None = None) -> tuple[int, bool]:
    """(id, czy powstało nowe). `before`: to, co zwróciło remove(), gdy ktoś cofa rezygnację; wtedy nowe dalej są nowe."""
    before = before or {}
    with db.transaction(conn):
        limit = allowed(conn)["limit"]
        if category and category.partition(":")[0] not in KINDS:
            raise ValueError("Tej kategorii nie da się obserwować")
        rule = live_rules.check(conn, {"q": q, "category": category}, {"category": category} if before.get("category_name") else None)
        if not rule["q"] and not rule["category"]:
            raise ValueError("Wybierz gatunek, dekadę albo kolekcję lub wpisz, czego szukasz")
        mine = conn.execute("SELECT id, q, category FROM watches WHERE user_id = ?", (user_id,)).fetchall()
        if same := next((r["id"] for r in mine if _key(r) == _key(rule)), None):
            return same, False
        if len(mine) >= limit:
            raise Full(f"Limit obserwowanych gatunków, kolekcji i wyszukiwań to {limit} na konto. Zrezygnuj z któregoś w „Mojej muzyce”, w zakładce „Dla Ciebie”")
        now, name = utcnow(), rule["category"] and (live_rules.category_name(conn, rule["category"]) or before.get("category_name"))
        # Najnowszy utwór zamiast „teraz”: to, co trwający skan dopisze za chwilę, będzie już nowe.
        seen = min(before.get("seen") or newest(conn) or now, now)
        return conn.execute("INSERT INTO watches(user_id, q, category, category_name, since, seen) VALUES(?, ?, ?, ?, ?, ?)",
                            (user_id, rule["q"], rule["category"] or "", name or "", min(before.get("since") or now, now), seen)).lastrowid, True


def get(conn: sqlite3.Connection, user_id: int, watch_id: int) -> sqlite3.Row | None:
    allowed(conn)
    return conn.execute("SELECT * FROM watches WHERE id = ? AND user_id = ?", (watch_id, user_id)).fetchone()


def remove(conn: sqlite3.Connection, user_id: int, watch_id: int) -> dict | None:
    """Zwraca dane do add(), żeby dało się to cofnąć; None, gdy nie ma czego usunąć. Wpis pod dzwonkiem zabiera inbox.sync()."""
    with db.transaction(conn):
        row = get(conn, user_id, watch_id)
        if row is None:
            return None
        conn.execute("DELETE FROM watches WHERE id = ?", (watch_id,))
        return {"q": row["q"], "category": row["category"] or None, "category_name": row["category_name"] or None, "since": row["since"], "seen": row["seen"]}


# --- co jest nowe ----------------------------------------------------------------------

def new_ids(conn: sqlite3.Connection, watch: sqlite3.Row | dict, after: str | None = None) -> list[int]:
    """Pasujące dodane po `after` (bez niego: jeszcze nieobejrzane), najnowsze pierwsze."""
    return live_rules.added_after(conn, {"q": watch["q"], "category": watch["category"]}, after or watch["seen"])


def _added(conn: sqlite3.Connection, after: str) -> str:
    """Stan tego, co doszło po podanej chwili; '' = nic. Zmienia się, gdy coś przybyło albo zniknęło, a poza tym co RECHECK:
    gatunek z Navidrome, tempo i tekst nowy utwór dostaje dopiero jakiś czas po dodaniu, więc wtedy zaczyna pasować."""
    count, last, newest = conn.execute("SELECT COUNT(*), MAX(id), MAX(added_at) FROM tracks WHERE added_at > ?", (after,)).fetchone()
    return f"{count}/{last}/{newest}/{int(time.time() // RECHECK)}" if count else ""


def unseen(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """Obserwowania, w których jest coś nowego, najświeższe pierwsze: wiersz tabeli z `fresh` (ile) i `newest` (kiedy doszedł ostatni)."""
    if not settings(conn)["on"]:
        return []
    rows = [dict(r) for r in conn.execute("SELECT * FROM watches WHERE user_id = ?", (user_id,))]
    states = {seen: _added(conn, seen) for seen in {w["seen"] for w in rows}}
    rows = [w for w in rows if states[w["seen"]]]  # w pozostałych nic nowego być nie może
    stale = [w for w in rows if w["state"] != states[w["seen"]]]
    for w in stale:
        ids = new_ids(conn, w)
        last = conn.execute("SELECT added_at FROM tracks WHERE id = ?", (ids[0],)).fetchone() if ids else None
        w.update(state=states[w["seen"]], fresh=len(ids) if last else 0, newest=last and last[0])
    if stale:
        _remember(conn, stale)
    return sorted((w for w in rows if w["fresh"]), key=lambda w: (w["newest"], w["id"]), reverse=True)


def _remember(conn: sqlite3.Connection, rows: list[dict]) -> None:
    """Tylko dla szybkości: zajęta baza (np. skan) nie może zatrzymać żądania, a policzy to następne."""
    conn.execute("PRAGMA busy_timeout=0")
    try:
        with db.transaction(conn):  # `seen` w warunku: ktoś mógł w tej chwili obejrzeć nowe na innym urządzeniu
            conn.executemany("UPDATE watches SET state = :state, fresh = :fresh, newest = :newest WHERE id = :id AND seen = :seen", rows)
    except sqlite3.OperationalError:
        pass
    finally:
        conn.execute("PRAGMA busy_timeout=10000")


def unseen_count(conn: sqlite3.Connection, user_id: int) -> int:
    return sum(w["fresh"] for w in unseen(conn, user_id))


def mark_seen(conn: sqlite3.Connection, user_id: int, watch_id: int | None = None, until: str | None = None) -> None:
    """Bez `watch_id`: wszystkie. `until`: data najnowszego obejrzanego utworu; dodane po niej dalej są nowe."""
    last = newest(conn)
    conn.execute("UPDATE watches SET seen = ?1, state = '' WHERE user_id = ?2 AND (?3 IS NULL OR id = ?3) AND seen < ?1",
                 (min(until or last, last), user_id, watch_id))


# --- do pokazania --------------------------------------------------------------------------

def ids(conn: sqlite3.Connection, user_id: int) -> list[int]:
    return [r[0] for r in conn.execute("SELECT id FROM watches WHERE user_id = ?", (user_id,))]


def mine(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """Do GET /api/me/library: tyle, żeby przyciski wiedziały, co jest obserwowane."""
    rows = conn.execute("SELECT id, q, category FROM watches WHERE user_id = ? ORDER BY id", (user_id,)) if settings(conn)["on"] else []
    return [{"id": r["id"], "q": r["q"], "category": r["category"] or None} for r in rows]


def _gone(conn: sqlite3.Connection, category: str) -> bool:
    where, params, _, _ = categories.resolve(conn, category)
    return conn.execute(f"SELECT 1 FROM tracks t WHERE {where} LIMIT 1", params).fetchone() is None


def describe(conn: sqlite3.Connection, watch: sqlite3.Row, new: int | None = None) -> dict:
    return {"id": watch["id"], "q": watch["q"], "category": watch["category"] or None, "category_name": watch["category_name"] or None,
            "gone": bool(watch["category"]) and _gone(conn, watch["category"]), "total": live_rules.total(conn, {"q": watch["q"], "category": watch["category"]}),
            "new": len(new_ids(conn, watch)) if new is None else new, "since": watch["since"], "seen": watch["seen"]}


def summaries(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """Najpierw te, w których jest coś nowego."""
    allowed(conn)
    fresh = {w["id"]: w["fresh"] for w in unseen(conn, user_id)}
    out = [describe(conn, r, fresh.get(r["id"], 0)) for r in conn.execute("SELECT * FROM watches WHERE user_id = ?", (user_id,)).fetchall()]
    return sorted(out, key=lambda w: (w["new"] == 0, fold(w["category_name"] or w["q"]), w["id"]))
