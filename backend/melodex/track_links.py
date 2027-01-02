"""Pełny utwór z linku: wybrana osoba bez konta słucha jednego utworu w całości. Kontrakt: docs/API.md, „Pełny utwór z linku”.

Link ma termin i może mieć limit odsłuchów. Odsłuch zalicza się przy „Odtwórz”, a nie przy pobieraniu kawałków dźwięku: przeglądarka dostaje wtedy
podpisaną przepustkę na czas słuchania. Otwarcie strony ani podgląd linku w komunikatorze niczego nie zużywa.
Usunięty link, minięty termin i wyłączenie funkcji odbierają dźwięk od razu, także z ważną przepustką.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import time
from datetime import date, timedelta

from . import access, auth, db, merges
from .accounts import utcnow
from .loops import _CONTROL

SETTING = "track_links"
NOTE_MAX, DAYS_MAX, PLAYS_MAX, LINKS_MAX = 80, 365, 1000, 500
SPARE = 15 * 60                   # przepustka: dwie długości utworu i tyle sekund zapasu na pauzy


class Refused(Exception):
    """Treść dla administratora."""


class Closed(Exception):
    """Link już nie działa; `args[0]` to powód dla słuchacza."""


def on(conn: sqlite3.Connection) -> bool:
    return bool(db.get_setting(conn, SETTING, {}).get("on", True))


def switch(conn: sqlite3.Connection, value: bool) -> None:
    db.set_setting(conn, SETTING, {"on": value})


def expired(row: sqlite3.Row) -> bool:
    return row["until"] < access.today()


def spent(row: sqlite3.Row) -> bool:
    return row["plays_max"] is not None and row["plays"] >= row["plays_max"]


_ROWS = ("SELECT l.*, COALESCE(t.title, g.title) AS title, COALESCE(t.artist, g.artist) AS artist, t.id IS NOT NULL AS present FROM track_links l "
         "LEFT JOIN main.tracks t ON t.id = l.track_id LEFT JOIN gone_tracks g ON g.id = l.track_id")


def every(conn: sqlite3.Connection, track_id: int | None = None) -> list[sqlite3.Row]:
    """Od najnowszego."""
    return conn.execute(f"{_ROWS} {'WHERE l.track_id = ?' if track_id else ''} ORDER BY l.id DESC", (track_id,) if track_id else ()).fetchall()


def add(conn: sqlite3.Connection, track_id: int, days: int, plays: int | None, note: str, author: str) -> sqlite3.Row:
    note = " ".join(_CONTROL.sub(" ", note).split())
    if len(note) > NOTE_MAX:
        raise ValueError(f"Opis może mieć najwyżej {NOTE_MAX} znaków")
    until = (date.fromisoformat(access.today()) + timedelta(days=days)).isoformat()
    with db.transaction(conn):
        if conn.execute("SELECT COUNT(*) FROM track_links").fetchone()[0] >= LINKS_MAX:
            raise Refused(f"Możesz mieć najwyżej {LINKS_MAX} linków. Usuń te, które już nie działają.")
        new = conn.execute("INSERT INTO track_links(token, track_id, note, until, plays_max, created_at, author) VALUES(?, ?, ?, ?, ?, ?, ?)",
                           (secrets.token_urlsafe(18), track_id, note, until, plays, utcnow(), author)).lastrowid
    return conn.execute(f"{_ROWS} WHERE l.id = ?", (new,)).fetchone()


def remove(conn: sqlite3.Connection, link_id: int) -> bool:
    return bool(conn.execute("DELETE FROM track_links WHERE id = ?", (link_id,)).rowcount)


def remove_dead(conn: sqlite3.Connection) -> int:
    return conn.execute("DELETE FROM track_links WHERE until < ? OR plays >= plays_max", (access.today(),)).rowcount


# --- słuchacz ---------------------------------------------------------------------

def find(conn: sqlite3.Connection, token: str) -> tuple[sqlite3.Row, int]:
    """Link i utwór, który teraz otwiera (po scaleniu kopii ten, który został)."""
    row = conn.execute("SELECT * FROM track_links WHERE token = ?", (token,)).fetchone() if on(conn) else None
    if row is None:
        raise Closed("Ten link już nie działa. Poproś o nowy osobę, która go wysłała.")
    if expired(row):
        raise Closed("Termin tego linku minął. Poproś o nowy osobę, która go wysłała.")
    return row, merges.current(conn, row["track_id"])


def listen(conn: sqlite3.Connection, token: str, duration: float | None) -> str:
    """Zalicza odsłuch i zwraca przepustkę do dźwięku."""
    with db.transaction(conn):
        row, _ = find(conn, token)
        if spent(row):
            raise Closed("Wszystkie odsłuchy z tego linku są już wykorzystane. Poproś o nowy osobę, która go wysłała.")
        conn.execute("UPDATE track_links SET plays = plays + 1, last_at = ? WHERE id = ?", (utcnow(), row["id"]))
    until = int(time.time() + 2 * (duration or 1800) + SPARE)
    return f"{until}.{_sign(conn, token, until)}"


def _sign(conn: sqlite3.Connection, token: str, until: int) -> str:
    return hmac.new(auth.secret_key(conn).encode(), f"track-link:{token}:{until}".encode(), hashlib.sha256).hexdigest()


def good_pass(conn: sqlite3.Connection, token: str, ticket: str) -> bool:
    until, _, sig = ticket.partition(".")
    return until.isascii() and until.isdigit() and len(until) < 12 and int(until) > time.time() and hmac.compare_digest(_sign(conn, token, int(until)).encode(), sig.encode())
