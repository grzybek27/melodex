"""Zgłoszone pomyłki w utworach: słychać niepożądane słowo, zły tekst, tonacja, tempo albo opis. Kontrakt: docs/API.md, „Zgłaszanie pomyłek”.

Zgłasza zalogowany klient, sprawdza administrator. Nic tu samo nie zmienia utworu.
"""
from __future__ import annotations

import json
import sqlite3
import time

from . import db, processing
from .accounts import iso, utcnow
from .home import clean_text

SETTING = FEATURE = "track-reports"
KINDS = ("mute", "lyrics", "key", "tempo", "tags", "other")
NEEDS = {"mute": "clean", "key": "pitch", "tempo": "bpm"}   # rodzaj -> funkcja sklepu, bez której klient nie ma czego zgłaszać
TIMED = ("mute", "lyrics")                                  # tu liczy się miejsce w utworze
NOTE_MAX, DAY_MAX, KEEP_DAYS = 500, 20, 30


class No(Exception):
    """Odmowa; `args[0]` to powód dla człowieka."""


class Gone(No):
    pass


def enabled(conn: sqlite3.Connection) -> bool:
    return bool(db.get_setting(conn, SETTING, {}).get("on", True))


def features(conn: sqlite3.Connection, user: sqlite3.Row | None) -> list[str]:
    return [FEATURE] if user is not None and user["role"] != "admin" and enabled(conn) else []


def send(conn: sqlite3.Connection, user: sqlite3.Row, track_id: int, kind: str, at: float | None, note: str) -> None:
    """Ponowne zgłoszenie tego samego (rodzaj i miejsce) zastępuje poprzednie, dopóki nikt go nie załatwił."""
    note = clean_text(note, "Opis", NOTE_MAX)
    if kind == "other" and not note:
        raise ValueError("Napisz, co jest nie tak")
    at = round(at, 1) if at is not None and kind in TIMED else None
    with db.transaction(conn):
        if not enabled(conn):
            raise No("Zgłaszanie pomyłek jest wyłączone")
        if user["role"] == "admin":
            raise No("Administrator poprawia utwory sam, na stronie utworu")
        track = conn.execute("SELECT artist, title, duration FROM tracks WHERE id = ?", (track_id,)).fetchone()
        if track is None:
            raise Gone("Nie znaleziono utworu")
        if (need := NEEDS.get(kind)) and not processing.features(conn)[need]:
            raise No("Tego nie można teraz zgłosić")
        if at is not None and track["duration"] and at > track["duration"] + 1:
            raise ValueError("To już po końcu utworu")
        conn.execute("DELETE FROM track_reports WHERE user_id = ? AND track_id = ? AND kind = ? AND at_sec IS ? AND done_at IS NULL", (user["id"], track_id, kind, at))
        if conn.execute("SELECT COUNT(*) FROM track_reports WHERE user_id = ? AND created_at > ?", (user["id"], iso(time.time() - 86400))).fetchone()[0] >= DAY_MAX:
            raise No("To już dużo zgłoszeń jak na jeden dzień. Wróć jutro.")
        conn.execute("INSERT INTO track_reports(track_id, track, user_id, kind, at_sec, note, created_at) VALUES(?, ?, ?, ?, ?, ?, ?)",
                     (track_id, f"{track['artist']} – {track['title']}", user["id"], kind, at, note, utcnow()))


# --- administrator ------------------------------------------------------------------

def waiting(conn: sqlite3.Connection) -> int:
    """Ile utworów ma niezałatwione zgłoszenia."""
    return conn.execute("SELECT COUNT(DISTINCT track_id) FROM track_reports WHERE done_at IS NULL").fetchone()[0]


def page(conn: sqlite3.Connection, limit: int, offset: int) -> list[tuple[sqlite3.Row | None, list[sqlite3.Row]]]:
    """(utwór albo None, gdy nie ma go już w bibliotece; jego zgłoszenia). Najpierw utwory, na które skarży się najwięcej osób."""
    ids = [r[0] for r in conn.execute("SELECT track_id FROM track_reports WHERE done_at IS NULL GROUP BY track_id "
                                      "ORDER BY COUNT(DISTINCT user_id) DESC, MAX(id) DESC LIMIT ? OFFSET ?", (limit, offset))]
    chosen = json.dumps(ids)
    found = {r["id"]: r for r in conn.execute("SELECT * FROM tracks WHERE id IN (SELECT value FROM json_each(?))", (chosen,))}
    groups: dict[int, list[sqlite3.Row]] = {i: [] for i in ids}
    for r in conn.execute("SELECT r.*, u.name, u.email FROM track_reports r JOIN users u ON u.id = r.user_id WHERE r.done_at IS NULL "
                          "AND r.track_id IN (SELECT value FROM json_each(?)) ORDER BY r.kind, r.at_sec, r.id", (chosen,)):
        groups[r["track_id"]].append(r)
    return [(found.get(i), rows) for i, rows in groups.items()]


def finish(conn: sqlite3.Connection, ids: list[int], done: bool) -> None:
    with db.transaction(conn):
        conn.execute("UPDATE track_reports SET done_at = CASE WHEN ? THEN COALESCE(done_at, ?) END WHERE id IN (SELECT value FROM json_each(?))", (done, utcnow(), json.dumps(ids)))


def prune(conn: sqlite3.Connection) -> None:
    """Raz na jakiś czas z trends.tick, w jego transakcji."""
    conn.execute("DELETE FROM track_reports WHERE done_at < ?", (iso(time.time() - KEEP_DAYS * 86400),))
