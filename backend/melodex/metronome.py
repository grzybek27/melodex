"""Metronom i odliczanie: gdzie w utworze wypada każde uderzenie i początek taktu. Kontrakt: docs/API.md, „Metronom”.

Liczy to sieć od tempa (beatgrid.py) dopiero wtedy, gdy ktoś włączy metronom, bo cały utwór to do minuty pracy jednego rdzenia.
Kolejkę prowadzi BpmService (bpm.py). Tu jest zapis wyniku i to, co z niego pokazujemy.
"""
from __future__ import annotations

import json
import sqlite3
from statistics import median

from . import beatgrid, db
from .scanner import utcnow

VERSION = 1               # podbij przy zmianie beatgrid: zapisane wyniki policzą się od nowa
MAX_SECONDS = 15 * 60     # dłuższych nagrań (całe koncerty) nie liczymy
FEATURE = "metronome"

Beats = list[list]        # [sekunda, miejsce w takcie od 1]


def stored(conn: sqlite3.Connection, track: sqlite3.Row) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM track_beats WHERE track_id = ? AND mtime = ? AND version = ?", (track["id"], track["mtime"], VERSION)).fetchone()


def save(conn: sqlite3.Connection, track: sqlite3.Row, found: list) -> None:
    beats, even, sure = found
    with db.transaction(conn):
        # Utwór mógł zniknąć w trakcie, a jego id dostać inny plik: stąd warunek na ścieżkę.
        conn.execute("INSERT OR REPLACE INTO track_beats(track_id, mtime, version, beats, even, sure, at) SELECT id, ?, ?, ?, ?, ?, ? FROM main.tracks WHERE id = ? AND path = ?",
                     (track["mtime"], VERSION, json.dumps(beats, separators=(",", ":")), even, sure, utcnow(), track["id"], track["path"]))


def shown(conn: sqlite3.Connection, track: sqlite3.Row, row: sqlite3.Row) -> Beats | None:
    """Uderzenia dla strony; None = nie słychać równego rytmu albo wyraźnych taktów."""
    if row["even"] < beatgrid.EVEN or row["sure"] < beatgrid.SURE:
        return None
    manual = conn.execute("SELECT value FROM bpm_manual WHERE track_id = ?", (track["id"],)).fetchone()
    return fit(json.loads(row["beats"]), manual[0] if manual else None)


def fit(beats: Beats, bpm: float | None) -> Beats:
    """Administrator poprawił tempo dwa razy w górę albo w dół: metronom idzie za nim."""
    if bpm is None or len(beats) < 3:
        return beats
    ratio = bpm / 60 * median(b[0] - a[0] for a, b in zip(beats, beats[1:]))
    meter = max(p for _, p in beats)
    if abs(ratio / 2 - 1) < 0.08:
        out = []
        for (t, p), after in zip(beats, [*beats[1:], None]):
            out.append([t, (2 * p - 2) % meter + 1])
            if after:
                out.append([round((t + after[0]) / 2, 3), (2 * p - 1) % meter + 1])
        return out
    if abs(ratio * 2 - 1) < 0.08 and meter == 4:
        kept = [t for t, p in beats if p % 2]
        begin = kept.index(next(t for t, p in beats if p == 1))
        return [[t, (i - begin) % 4 + 1] for i, t in enumerate(kept)]
    return beats
