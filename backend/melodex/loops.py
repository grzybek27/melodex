"""Zapisane fragmenty: pętla z nazwą i tempem, do której wraca się jednym kliknięciem. Kontrakt: docs/API.md, „Zapisane fragmenty”.

Fragment należy do konta i nikt inny go nie widzi. Gdy plik utworu zniknie, fragmenty czekają na jego powrót, tak jak zapamiętana tonacja.
"""
from __future__ import annotations

import re
import sqlite3

from . import db
from .accounts import utcnow

NAME_MAX, PER_TRACK, PER_USER = 60, 50, 5000
SHORTEST = 0.5                    # sekundy; krótsza pętla to już tylko terkot
SLOWEST, FASTEST = 50, 150        # procent, jak suwak tempa
_CONTROL = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")


class Missing(Exception):
    """Ta osoba nie ma takiego fragmentu w tym utworze."""


class Full(Exception):
    """Limit fragmentów; treść dla użytkownika."""


def clean_name(value: str) -> str:
    name = " ".join(_CONTROL.sub(" ", value).split())
    if not name:
        raise ValueError("Wpisz nazwę fragmentu")
    if len(name) > NAME_MAX:
        raise ValueError(f"Nazwa może mieć najwyżej {NAME_MAX} znaków")
    return name


def _checked(name: str, start: float, end: float, tempo: int, duration: float | None) -> tuple[str, float, float, int]:
    if end - start < SHORTEST:
        raise ValueError("Fragment musi trwać przynajmniej pół sekundy")
    if duration and start >= duration:
        raise ValueError("Ten fragment zaczyna się po końcu utworu")
    return clean_name(name), round(start, 3), round(end, 3), tempo


def of_track(conn: sqlite3.Connection, user_id: int, track_id: int) -> list[dict]:
    """W kolejności, w jakiej są w utworze."""
    return [dict(r) for r in conn.execute("SELECT id, name, start_sec AS start, end_sec AS end, tempo FROM loops WHERE user_id = ? AND track_id = ? ORDER BY start_sec, end_sec, id", (user_id, track_id))]


def one(conn: sqlite3.Connection, user_id: int, track_id: int, loop_id: int) -> dict:
    found = next((x for x in of_track(conn, user_id, track_id) if x["id"] == loop_id), None)
    if found is None:
        raise Missing()
    return found


def add(conn: sqlite3.Connection, user_id: int, track: sqlite3.Row, name: str, start: float, end: float, tempo: int) -> dict:
    values = _checked(name, start, end, tempo, track["duration"])
    with db.transaction(conn):
        here, total = conn.execute("SELECT COALESCE(SUM(track_id = ?), 0), COUNT(*) FROM loops WHERE user_id = ?", (track["id"], user_id)).fetchone()
        if here >= PER_TRACK:
            raise Full(f"W jednym utworze możesz mieć najwyżej {PER_TRACK} fragmentów. Usuń któryś, żeby zapisać nowy.")
        if total >= PER_USER:
            raise Full(f"Możesz mieć najwyżej {PER_USER} zapisanych fragmentów. Usuń któryś, żeby zapisać nowy.")
        new = conn.execute("INSERT INTO loops(user_id, track_id, name, start_sec, end_sec, tempo, created_at) VALUES(?, ?, ?, ?, ?, ?, ?)", (user_id, track["id"], *values, utcnow())).lastrowid
    return one(conn, user_id, track["id"], new)


def change(conn: sqlite3.Connection, user_id: int, track: sqlite3.Row, loop_id: int, name: str, start: float, end: float, tempo: int) -> dict:
    values = _checked(name, start, end, tempo, track["duration"])
    conn.execute("UPDATE loops SET name = ?, start_sec = ?, end_sec = ?, tempo = ? WHERE id = ? AND user_id = ? AND track_id = ?", (*values, loop_id, user_id, track["id"]))
    return one(conn, user_id, track["id"], loop_id)


def remove(conn: sqlite3.Connection, user_id: int, track_id: int, loop_id: int) -> None:
    conn.execute("DELETE FROM loops WHERE id = ? AND user_id = ? AND track_id = ?", (loop_id, user_id, track_id))
