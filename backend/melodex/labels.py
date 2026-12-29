"""Własne etykiety utworów („wesele”, „kolęda”): kafelek na stronie głównej, filtr i warunek list. Kontrakt: docs/API.md, „Etykiety”.

Układa je administrator. Pliki się nie zmieniają. Gdy funkcja jest wyłączona, połączenie słuchacza dostaje pusty widok `labels` (hide_all),
więc etykiet nie zdradzi żadne zapytanie. Zapis wymaga pełnej nazwy: main.labels.
"""
from __future__ import annotations

import json
import re
import sqlite3

from . import db
from .text import fold

NAME_MAX, LABELS_MAX = 40, 100
_REV = "labels_rev"      # rośnie przy każdej zmianie; do klucza wyników trzymanych w pamięci
_CONTROL = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
_QUOTES = re.compile(r"[\"„”“«»‟]")      # w wyszukiwarce ograniczają frazę


class Missing(Exception):
    """Etykiety albo utworu już nie ma."""


def key(name: str) -> str:
    return " ".join(fold(name).split())


def clean_name(value: str) -> str:
    name = " ".join(_QUOTES.sub("", _CONTROL.sub(" ", value)).split())
    if not key(name):
        raise ValueError("Wpisz nazwę etykiety")
    if len(name) > NAME_MAX:
        raise ValueError(f"Nazwa może mieć najwyżej {NAME_MAX} znaków")
    return name


# --- kto co widzi -------------------------------------------------------------------

def any_labels(conn: sqlite3.Connection) -> bool:
    return bool(conn.execute("SELECT EXISTS (SELECT 1 FROM main.labels)").fetchone()[0])


def hide_all(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TEMP VIEW IF NOT EXISTS labels AS SELECT * FROM main.labels WHERE 0")


def stamp(conn: sqlite3.Connection) -> tuple:
    return db.get_setting(conn, _REV, 0), conn.execute("SELECT COUNT(*) FROM labels").fetchone()[0]


# --- odczyt ---------------------------------------------------------------------------

def every(conn: sqlite3.Connection) -> list[dict]:
    """Po kolei, z liczbą utworów, które widzi to połączenie."""
    return [dict(r) for r in conn.execute(
        "SELECT l.id, l.name, (SELECT COUNT(*) FROM track_labels x JOIN tracks t ON t.id = x.track_id WHERE x.label_id = l.id) AS track_count "
        "FROM labels l ORDER BY l.position, l.id")]


def name_of(conn: sqlite3.Connection, value: str) -> str | None:
    """Nazwa etykiety z części id kategorii po „label:”."""
    row = conn.execute("SELECT name FROM labels WHERE id = ?", (int(value),)).fetchone() if value.isascii() and value.isdigit() and len(value) < 16 else None
    return row[0] if row else None


def of_track(conn: sqlite3.Connection, track_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT l.id, l.name FROM track_labels x JOIN labels l ON l.id = x.label_id WHERE x.track_id = ? ORDER BY l.position, l.id", (track_id,))]


def used(conn: sqlite3.Connection, track_ids: list[int]) -> dict[int, int]:
    """{id etykiety: ile z tych utworów ją ma}"""
    return dict(conn.execute("SELECT label_id, COUNT(*) FROM track_labels WHERE track_id IN (SELECT value FROM json_each(?)) GROUP BY label_id", (json.dumps(track_ids),)).fetchall())


# --- zmiany -----------------------------------------------------------------------------

def _changed(conn: sqlite3.Connection) -> None:
    db.set_setting(conn, _REV, db.get_setting(conn, _REV, 0) + 1)


def _free(conn: sqlite3.Connection, name: str, but: int = 0) -> None:
    if row := conn.execute("SELECT name FROM main.labels WHERE key = ? AND id <> ?", (key(name), but)).fetchone():
        raise ValueError(f"Etykieta „{row[0]}” już istnieje")


def add(conn: sqlite3.Connection, name: str) -> int:
    name = clean_name(name)
    with db.transaction(conn):
        _free(conn, name)
        count, last = conn.execute("SELECT COUNT(*), COALESCE(MAX(position), 0) FROM main.labels").fetchone()
        if count >= LABELS_MAX:
            raise ValueError(f"Może być najwyżej {LABELS_MAX} etykiet")
        _changed(conn)
        return conn.execute("INSERT INTO main.labels(name, key, position) VALUES(?, ?, ?)", (name, key(name), last + 1)).lastrowid


def rename(conn: sqlite3.Connection, label_id: int, name: str) -> None:
    name = clean_name(name)
    with db.transaction(conn):
        _free(conn, name, label_id)
        if not conn.execute("UPDATE main.labels SET name = ?, key = ? WHERE id = ?", (name, key(name), label_id)).rowcount:
            raise Missing()
        _changed(conn)


def remove(conn: sqlite3.Connection, label_id: int) -> None:
    with db.transaction(conn):
        if not conn.execute("DELETE FROM main.labels WHERE id = ?", (label_id,)).rowcount:
            raise Missing()
        _changed(conn)


def order(conn: sqlite3.Connection, ids: list[int]) -> None:
    with db.transaction(conn):
        if sorted(ids) != [r[0] for r in conn.execute("SELECT id FROM main.labels ORDER BY id")]:
            raise Missing()
        conn.executemany("UPDATE main.labels SET position = ? WHERE id = ?", [(i, label) for i, label in enumerate(ids, 1)])
        _changed(conn)


def assign(conn: sqlite3.Connection, changes: list[dict]) -> list[dict]:
    """`changes`: [{"label_id", "add": [utwory], "remove": [utwory]}]. Zwraca to samo, ale tylko z tym, co się naprawdę zmieniło, więc odwrócenie tego cofa zmianę."""
    done = []
    with db.transaction(conn):
        for c in changes:
            label = c["label_id"]
            if not conn.execute("SELECT 1 FROM main.labels WHERE id = ?", (label,)).fetchone():
                raise Missing("Tej etykiety już nie ma. Odśwież stronę i spróbuj ponownie")
            wanted = list(dict.fromkeys(c["add"]))
            there = {r[0] for r in conn.execute("SELECT id FROM main.tracks WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(wanted),))}
            if len(there) < len(wanted):
                raise Missing("Części tych utworów nie ma już w bibliotece. Odśwież stronę i spróbuj ponownie")
            added = [i for i in wanted if conn.execute("INSERT OR IGNORE INTO track_labels(label_id, track_id) VALUES(?, ?)", (label, i)).rowcount]
            removed = [i for i in dict.fromkeys(c["remove"]) if conn.execute("DELETE FROM track_labels WHERE label_id = ? AND track_id = ?", (label, i)).rowcount]
            if added or removed:
                done.append({"label_id": label, "add": added, "remove": removed})
        if done:
            _changed(conn)
    return done
