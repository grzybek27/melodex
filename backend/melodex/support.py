"""Rozmowy klientów z obsługą sklepu. Kontrakt: docs/API.md, „Wiadomości”.

Rozmowa trwa niezależnie od dzwonka: tam trafia tylko znak, że przyszła odpowiedź. Stan „nowe” jest jeden (support_threads.news),
więc przeczytanie w rozmowie gasi dzwonek i odwrotnie.
"""
from __future__ import annotations

import sqlite3
import time

from . import db, inbox
from .accounts import iso, utcnow
from .home import clean_text

SETTING = "support"
BEFORE = "Administrator"      # podpis odpowiedzi sprzed zapisywania, kto ją napisał
SUBJECT_MAX, TEXT_MAX, SNIPPET = 100, 2000, 160
OPEN_MAX, DAY_MAX = 5, 30   # otwarte rozmowy jednego konta i jego wiadomości na dobę


class No(Exception):
    """Odmowa; `args[0]` to powód dla człowieka."""


class Gone(No):
    """Nie ma takiej rozmowy albo jest cudza."""

    def __init__(self):
        super().__init__("Tej rozmowy już nie ma. Odśwież stronę.")


def enabled(conn: sqlite3.Connection) -> bool:
    return bool(db.get_setting(conn, SETTING, {}).get("on", True))


def features(conn: sqlite3.Connection, user: sqlite3.Row | None) -> list[str]:
    return ["support"] if user is not None and user["role"] != "admin" and enabled(conn) else []


def news_count(conn: sqlite3.Connection, user_id: int) -> int:
    return conn.execute("SELECT COUNT(*) FROM support_threads WHERE user_id = ? AND news", (user_id,)).fetchone()[0] if enabled(conn) else 0


def _key(thread_id: int) -> str:
    return f"support:{thread_id}"


def _text(value: str) -> str:
    value = clean_text(value, "Wiadomość", TEXT_MAX)
    if not value:
        raise ValueError("Wpisz wiadomość")
    return value


# --- odczyt -----------------------------------------------------------------------

_LAST = "(SELECT MAX(id) FROM support_messages WHERE thread_id = t.id)"
_SELECT = (f"SELECT t.*, tr.id AS track_now, u.name, u.email, u.blocked, m.staff AS last_staff, m.author_id AS last_author_id, m.author AS last_author, substr(m.text, 1, {SNIPPET}) AS last_text "
           f"FROM support_threads t JOIN users u ON u.id = t.user_id JOIN support_messages m ON m.id = {_LAST} LEFT JOIN tracks tr ON tr.id = t.track_id ")


def mine(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    return conn.execute(f"{_SELECT} WHERE t.user_id = ? ORDER BY t.updated_at DESC, t.id DESC LIMIT 200", (user_id,)).fetchall()


def page(conn: sqlite3.Connection, closed: bool, limit: int, offset: int) -> tuple[int, list[sqlite3.Row]]:
    """Najpierw te, które czekają na odpowiedź."""
    return (conn.execute("SELECT COUNT(*) FROM support_threads WHERE closed = ?", (closed,)).fetchone()[0],
            conn.execute(f"{_SELECT} WHERE t.closed = ? ORDER BY t.waiting AND NOT t.closed AND NOT u.blocked DESC, t.updated_at DESC, t.id DESC LIMIT ? OFFSET ?",
                         (closed, limit, offset)).fetchall())


def get(conn: sqlite3.Connection, thread_id: int, user_id: int | None = None) -> sqlite3.Row:
    """`user_id`: tylko rozmowa tej osoby; None = administrator."""
    row = conn.execute(f"{_SELECT} WHERE t.id = ?1 AND (?2 IS NULL OR t.user_id = ?2)", (thread_id, user_id)).fetchone()
    if row is None:
        raise Gone()
    return row


def messages(conn: sqlite3.Connection, thread_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT id, staff, text, at, author_id, author FROM support_messages WHERE thread_id = ? ORDER BY id", (thread_id,)).fetchall()


def signed(author_id: int | None, author: str | None, viewer: sqlite3.Row | None) -> str | None:
    """Kto z obsługi to napisał; None = patrzący. Klient tego nie dostaje, dla niego zawsze pisze obsługa sklepu."""
    if author_id is None:
        return BEFORE if viewer is not None and viewer["role"] != "admin" else None
    return None if viewer is not None and viewer["id"] == author_id else author


def waiting(conn: sqlite3.Connection) -> int:
    """Ile otwartych rozmów czeka na odpowiedź obsługi."""
    if not enabled(conn):
        return 0
    return conn.execute("SELECT COUNT(*) FROM support_threads t JOIN users u ON u.id = t.user_id WHERE t.waiting AND NOT t.closed AND NOT u.blocked").fetchone()[0]


# --- klient -----------------------------------------------------------------------

def _may_write(conn: sqlite3.Connection, user_id: int) -> None:
    if not enabled(conn):
        raise No("Wiadomości do obsługi są wyłączone")
    if conn.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()["role"] == "admin":
        raise No("Administrator odpowiada na wiadomości w Ustawieniach")
    sent = conn.execute("SELECT COUNT(*) FROM support_messages m JOIN support_threads t ON t.id = m.thread_id WHERE t.user_id = ? AND NOT m.staff AND m.at > ?",
                        (user_id, iso(time.time() - 86400))).fetchone()[0]
    if sent >= DAY_MAX:
        raise No("To już dużo wiadomości jak na jeden dzień. Napisz ponownie jutro.")


def _open_left(conn: sqlite3.Connection, user_id: int) -> None:
    if conn.execute("SELECT COUNT(*) FROM support_threads WHERE user_id = ? AND NOT closed", (user_id,)).fetchone()[0] >= OPEN_MAX:
        raise No(f"Masz już {OPEN_MAX} otwartych rozmów. Dopisz się do jednej z nich.")


def _say(conn: sqlite3.Connection, thread_id: int, staff: bool, text: str, actor: sqlite3.Row | None = None) -> None:
    conn.execute("INSERT INTO support_messages(thread_id, staff, text, at, author_id, author) VALUES(?, ?, ?, ?, ?, ?)",
                 (thread_id, staff, text, utcnow(), actor and actor["id"], actor and actor["name"]))


def start(conn: sqlite3.Connection, user_id: int, subject: str, text: str, track_id: int | None) -> int:
    subject, text = " ".join(clean_text(subject, "Temat", SUBJECT_MAX).split()), _text(text)
    if not subject:
        raise ValueError("Wpisz temat")
    with db.transaction(conn):
        _may_write(conn, user_id)
        _open_left(conn, user_id)
        track = conn.execute("SELECT artist, title FROM tracks WHERE id = ?", (track_id,)).fetchone() if track_id else None
        if track_id and track is None:
            raise No("Tego utworu nie ma już w sklepie")
        now = utcnow()
        thread_id = conn.execute("INSERT INTO support_threads(user_id, subject, track_id, track, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?)",
                                 (user_id, subject, track_id, f"{track['artist']} – {track['title']}" if track else None, now, now)).lastrowid
        _say(conn, thread_id, False, text)
        return thread_id


def write(conn: sqlite3.Connection, user_id: int, thread_id: int, text: str) -> None:
    """Dopisanie do zamkniętej rozmowy otwiera ją ponownie."""
    text = _text(text)
    with db.transaction(conn):
        thread = get(conn, thread_id, user_id)
        _may_write(conn, user_id)
        if thread["closed"]:
            _open_left(conn, user_id)
        _say(conn, thread_id, False, text)
        conn.execute("UPDATE support_threads SET waiting = 1, closed = 0, updated_at = ? WHERE id = ?", (utcnow(), thread_id))


def mark_seen(conn: sqlite3.Connection, user_id: int, thread_id: int) -> None:
    with db.transaction(conn):
        get(conn, thread_id, user_id)
        conn.execute("UPDATE support_threads SET news = 0 WHERE id = ?", (thread_id,))
        inbox.seen(conn, user_id, _key(thread_id))


# --- obsługa ----------------------------------------------------------------------

def reply(conn: sqlite3.Connection, thread_id: int, text: str, close: bool, actor: sqlite3.Row | None) -> str:
    """Zwraca oczyszczoną treść, żeby ta sama poszła e-mailem. `actor`: administrator albo pomocnik."""
    text = _text(text)
    with db.transaction(conn):
        thread = get(conn, thread_id)
        if not enabled(conn):
            raise No("Wiadomości do obsługi są wyłączone, więc klient nie zobaczyłby odpowiedzi. Najpierw je włącz.")
        _say(conn, thread_id, True, text, actor)
        conn.execute("UPDATE support_threads SET waiting = 0, news = 1, closed = ?, updated_at = ? WHERE id = ?", (close, utcnow(), thread_id))
        inbox.post(conn, [thread["user_id"]], "support_reply", {"id": thread_id, "subject": thread["subject"], "text": text[:SNIPPET]}, _key(thread_id))
    return text


def set_closed(conn: sqlite3.Connection, thread_id: int, closed: bool) -> None:
    if not conn.execute("UPDATE support_threads SET closed = ? WHERE id = ?", (closed, thread_id)).rowcount:
        raise Gone()


def delete(conn: sqlite3.Connection, thread_id: int) -> None:
    """Znika też u klienta, razem z powiadomieniem."""
    with db.transaction(conn):
        if not conn.execute("DELETE FROM support_threads WHERE id = ?", (thread_id,)).rowcount:
            raise Gone()
        inbox.withdraw(conn, _key(thread_id))
