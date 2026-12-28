"""Lista na występ: notatka i tonacja przy pozycji listy oraz komplet danych do grania na żywo.

Notatkę i tonację trzyma sama pozycja (list_items), więc przestawianie ich nie rusza, a usunięcie kasuje je razem z pozycją.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Annotated, Callable

from pydantic import BaseModel, Field, field_validator

from . import accounts, bpm, db, keys, lists

NOTE_MAX = 200
VERSE_GAP = 4.0     # po tylu sekundach ciszy w tekście z czasami zaczyna się nowa zwrotka


class Values(BaseModel):
    """`semitones: null` = domyślnie: „Moja tonacja” oglądającego, a bez niej oryginał. 0 = oryginał mimo „Mojej tonacji”."""
    note: str | None = Field(None, max_length=2000)
    semitones: Annotated[int, Field(ge=-12, le=12, strict=True)] | None = None

    @field_validator("note")
    @classmethod
    def one_line(cls, value: str | None) -> str | None:
        text = accounts.clean(value or "")
        if text is None or len(text) > NOTE_MAX:
            raise ValueError(f"Notatka może mieć najwyżej {NOTE_MAX} znaków, bez znaków sterujących")
        return text or None


def update(conn: sqlite3.Connection, list_id: int, item_id: int, changes: dict) -> dict | None:
    """`changes`: podzbiór note, semitones. None, gdy nie ma takiej pozycji na tej liście."""
    with db.transaction(conn):
        for column in ("note", "semitones"):
            if column in changes:
                conn.execute(f"UPDATE list_items SET {column} = ? WHERE id = ? AND list_id = ?", (changes[column], item_id, list_id))
        row = conn.execute("SELECT id AS item_id, note, semitones FROM list_items WHERE id = ? AND list_id = ?", (item_id, list_id)).fetchone()
        if row and changes:
            lists._touch(conn, list_id)
    return row and dict(row)


def items(conn: sqlite3.Connection, user_id: int, list_id: int, *, text: bool, tempo: bool, ask: Callable[[int], str]) -> list[dict]:
    """Pozycje w kolejności listy, także te, których plik zniknął: na scenie potrzebny jest tytuł, nie plik.

    `ask(track_id)` zleca rozpoznanie brakującej tonacji i zwraca „processing” albo „error”.
    """
    rows = conn.execute(
        "SELECT i.id AS item_id, i.track_id, i.note, i.semitones, COALESCE(u.semitones, 0) AS mine, t.id IS NOT NULL AS present, "
        "COALESCE(t.title, g.title) AS title, COALESCE(t.artist, g.artist) AS artist, t.duration, t.bpm, t.bpm_state, "
        "k.manual_tonic, k.manual_mode, k.tonic, k.mode, k.confidence, k.mtime = t.mtime AND k.version = :version AS fresh"
        + (", y.text, y.lines " if text else " ") +
        "FROM list_items i LEFT JOIN tracks t ON t.id = i.track_id LEFT JOIN gone_tracks g ON g.id = i.track_id "
        "LEFT JOIN track_keys k ON k.track_id = t.id LEFT JOIN user_keys u ON u.track_id = i.track_id AND u.user_id = :user "
        + ("LEFT JOIN lyrics y ON y.track_id = t.id " if text else "") +
        "WHERE i.list_id = :list AND i.track_id NOT IN (SELECT track_id FROM unseen) ORDER BY i.position, i.id", {"version": keys.ANALYSIS_VERSION, "user": user_id, "list": list_id}).fetchall()
    out, asked = [], 0
    for r in rows:
        key, status = keys._key_out(r["manual_tonic"], r["manual_mode"]), "ready"
        sure = key is not None
        if key is None and r["fresh"]:
            key, sure = keys._key_out(r["tonic"], r["mode"]), (r["confidence"] or 0) >= keys.SURE
        elif key is None:
            status = "error" if not r["present"] else ask(r["track_id"]) if asked < keys.MAX_QUEUE else "processing"
            asked += r["present"] and status == "processing"  # reszta długiej listy trafi do kolejki przy następnym zapytaniu
        out.append({"item_id": r["item_id"], "track_id": r["track_id"], "title": r["title"], "artist": r["artist"], "duration": r["duration"],
                    "note": r["note"], "semitones": r["semitones"], "my_semitones": r["mine"],
                    "key": key, "key_sure": sure, "key_status": status,
                    **({"bpm": bpm.public(r)} if tempo else {}), **({"text": _text(r)} if text else {})})
    return out


def _text(r: sqlite3.Row) -> str | None:
    if not r["lines"]:
        return r["text"] or None
    out, end = [], None
    for line in json.loads(r["lines"]):
        if end is not None and line["start"] - end > VERSE_GAP:
            out.append("")
        out.append(line["text"])
        end = line["end"]
    return "\n".join(out) or None
