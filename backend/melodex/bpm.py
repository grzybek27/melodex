"""Tempo utworu w uderzeniach na minutę (BPM). Uderzenia wskazuje sieć w osobnym procesie (temponet.py), tutaj jest wynik i kolejka.

Liczy się samo, w tle: jeden utwór naraz, z najniższym priorytetem i dopiero wtedy, gdy nic ważniejszego nie czeka (`busy`).
Do policzenia jest każdy utwór bez wyniku dla obecnego pliku, więc po restarcie praca idzie dalej sama. Obowiązujący wynik leży
w `tracks.bpm`; poprawka administratora (bpm_manual) zawsze wygrywa i zostaje także po zmianie pliku.
"""
from __future__ import annotations

import json
import logging
import math
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from statistics import median
from typing import Callable

from . import db, metronome, processing
from .scanner import utcnow

log = logging.getLogger(__name__)

ANALYSIS_VERSION = 1     # podbij przy zmianie analizy: wyniki automatyczne policzą się od nowa
SURE = 0.9               # taka część odstępów między uderzeniami musi być zgodna z wynikiem, inaczej jest niepewny
LOW, HIGH = 20, 400      # zakres ręcznej poprawki
MIN_GAPS = 8             # przy mniejszej liczbie odstępów nie zgadujemy
SAME = 0.06              # odstępy różniące się najwyżej o tyle (logarytm) to to samo tempo
POLL, WAIT = 30.0, 3.0   # tak często pytamy o nowe utwory i o koniec ważniejszych prac
REST = 1                 # przerwa po utworze z biblioteki: krotność czasu pracy, czyli najwyżej pół rdzenia
MAX_QUEUE = 20           # publiczne API: nadmiar poczeka na kolejne zapytanie albo na swoją kolej w bibliotece
RETRY_AFTER = 3600
TIMEOUT = 600

UNSURE, CERTAIN, MANUAL = 0, 1, 2      # tracks.bpm_state

_PENDING = ("FROM tracks t LEFT JOIN track_bpm b ON b.track_id = t.id WHERE (b.track_id IS NULL OR b.mtime <> t.mtime OR "
            f"b.version <> {ANALYSIS_VERSION}) AND NOT EXISTS (SELECT 1 FROM bpm_manual m WHERE m.track_id = t.id)")


# --- tempo z uderzeń ----------------------------------------------------------------

def tempo(parts: list[list[float]]) -> tuple[float | None, float]:
    """(BPM, jaka część odstępów się z nim zgadza) z czasów uderzeń w kolejnych wycinkach; None, gdy brak wyraźnego rytmu."""
    runs = [[b - a for a, b in zip(p, p[1:])] for p in parts]
    gaps = sorted(g for r in runs for g in r)
    if len(gaps) < MIN_GAPS:
        return None, 0.0
    fits = lambda g, ref: abs(math.log(g / ref)) < SAME  # noqa: E731
    middle = max(gaps, key=lambda ref: sum(fits(g, ref) for g in gaps))
    middle = median(g for g in gaps if fits(g, middle))          # najczęstszy odstęp, a nie średni: rytm bywa przerywany
    seconds, count = 0.0, 0
    for run in runs:                                             # długi równy ciąg mierzy tempo dokładniej niż jeden odstęp
        streak: list[float] = []
        for g in [*run, None]:
            if g is not None and fits(g, middle):
                streak.append(g)
                continue
            if len(streak) >= 3:
                seconds, count = seconds + sum(streak), count + len(streak)
            streak = []
    return round(60 / (seconds / count if count else middle), 1), round(sum(fits(g, middle) for g in gaps) / len(gaps), 2)


# --- wynik ----------------------------------------------------------------------------

def public(r: sqlite3.Row) -> dict | None:
    """`Track.bpm`; None = jeszcze nie wiadomo albo brak wyraźnego rytmu."""
    if r["bpm"] is None:
        return None
    return {"value": r["bpm"], "sure": r["bpm_state"] != UNSURE, "source": "manual" if r["bpm_state"] == MANUAL else "auto"}


def _apply(conn: sqlite3.Connection, track_id: int) -> None:
    conn.execute(f"UPDATE main.tracks SET (bpm, bpm_state) = (SELECT value, {MANUAL} FROM bpm_manual WHERE track_id = tracks.id UNION ALL "
                 f"SELECT value, confidence >= {SURE} FROM track_bpm WHERE track_id = tracks.id LIMIT 1) WHERE id = ?", (track_id,))


def set_manual(conn: sqlite3.Connection, track_id: int, value: float | None) -> None:
    """Poprawka administratora; None przywraca wynik automatyczny."""
    with db.transaction(conn):
        if value is None:
            conn.execute("DELETE FROM bpm_manual WHERE track_id = ?", (track_id,))
        else:
            conn.execute("INSERT OR REPLACE INTO bpm_manual(track_id, value, at) VALUES(?, ?, ?)", (track_id, round(value, 1), utcnow()))
        _apply(conn, track_id)


def run_module(owner, module: str, *args: str) -> bytes:
    """Analiza w osobnym procesie oddaje pamięć i nie blokuje usługi. `owner._proc` pozwala ją przerwać."""
    nice = ["nice", "-n", "19"] if shutil.which("nice") else []
    env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "PYTHONPATH": str(Path(__file__).parents[1])}
    with subprocess.Popen([*nice, sys.executable, "-m", f"melodex.{module}", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as proc:
        owner._proc = proc
        try:
            out, err = proc.communicate(timeout=TIMEOUT)
        finally:
            proc.kill()
            owner._proc = None
    if proc.returncode:
        raise RuntimeError(err.decode("utf-8", "replace").strip()[-300:] or "analiza przerwana")
    return out


class BpmService:
    """Jeden wątek: najpierw utwory, na które ktoś patrzy, potem reszta biblioteki od najczęściej słuchanych."""

    def __init__(self, db_path: Path, busy: Callable[[], bool] = lambda: False):
        self.db_path = db_path
        self._busy = busy
        self._asked: deque[int] = deque()
        self._rhythm: deque[int] = deque()                     # metronom całego utworu, tylko na życzenie
        self._errors: dict[int, tuple[float, float]] = {}      # id -> (mtime pliku, kiedy)
        self._wake, self._stop = threading.Event(), threading.Event()
        self._proc: subprocess.Popen | None = None

    def start(self) -> None:
        threading.Thread(target=self._loop, name="melodex-bpm", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if proc := self._proc:
            proc.kill()

    def wake(self) -> None:
        self._wake.set()

    def describe(self, conn: sqlite3.Connection, track_id: int) -> dict:
        """{status, bpm}; brakujący wynik trafia na początek kolejki."""
        track = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
        if track is None or conn.execute(f"SELECT 1 {_PENDING} AND t.id = ?", (track_id,)).fetchone() is None:
            return {"status": "ready", "bpm": track and public(track)}
        if self._failed(track):
            return {"status": "error", "bpm": public(track)}
        if track_id not in self._asked and len(self._asked) < MAX_QUEUE:
            self._asked.append(track_id)
            self._wake.set()
        return {"status": "processing", "bpm": public(track)}

    def rhythm(self, conn: sqlite3.Connection, track: sqlite3.Row) -> dict:
        """{status, beats} dla metronomu; brakujący wynik trafia do kolejki."""
        if row := metronome.stored(conn, track):
            return {"status": "ready", "beats": metronome.shown(conn, track, row)}
        if not 0 < (track["duration"] or 0) <= metronome.MAX_SECONDS:
            return {"status": "ready", "beats": None}
        if self._failed(track):
            return {"status": "error", "beats": None}
        if track["id"] not in self._rhythm and len(self._rhythm) < MAX_QUEUE:
            self._rhythm.append(track["id"])
            self._wake.set()
        return {"status": "processing", "beats": None}

    def summary(self, conn: sqlite3.Connection) -> dict:
        total, known, unsure, manual = conn.execute(
            f"SELECT COUNT(*), COUNT(bpm), COALESCE(SUM(bpm IS NOT NULL AND bpm_state = {UNSURE}), 0), COALESCE(SUM(bpm_state = {MANUAL}), 0) FROM tracks").fetchone()
        waiting = [r for r in conn.execute(f"SELECT t.id, t.mtime {_PENDING}")]
        failed = sum(self._failed(r) for r in waiting)
        return {"tracks": total, "known": known, "unsure": unsure, "manual": manual, "waiting": len(waiting) - failed, "failed": failed}

    # --- praca w tle ---

    def _failed(self, track) -> bool:
        mtime, at = self._errors.get(track["id"], (None, 0.0))
        return mtime == track["mtime"] and time.monotonic() - at < RETRY_AFTER

    def _next(self, conn: sqlite3.Connection) -> tuple[sqlite3.Row | None, bool]:
        """(utwór, czy ktoś na niego czeka)"""
        while self._asked:
            row = conn.execute(f"SELECT t.* {_PENDING} AND t.id = ?", (self._asked[0],)).fetchone()
            if row is not None and not self._failed(row):
                return row, True
            self._asked.popleft()
        if processing.heavy(conn):       # przygotowywanie na zapas ma pierwszeństwo
            return None, False
        rows = conn.execute(f"SELECT t.* {_PENDING} ORDER BY t.plays DESC, t.id")
        return next((r for r in rows if not self._failed(r)), None), False

    def step(self, conn: sqlite3.Connection) -> float | None:
        """Jeden utwór albo czekanie. Zwraca, ile sekund odpocząć; None, gdy nie ma nic do zrobienia."""
        if self._rhythm:
            if self._busy():
                return WAIT
            self._count(conn, self._rhythm[0])
            self._rhythm.popleft()
            return 0.0
        if not processing.features(conn)["bpm"]:
            self._asked.clear()
            return None
        track, asked = self._next(conn)
        if track is None:
            return None
        if self._busy():
            return WAIT
        begun = time.monotonic()
        try:
            value, confidence = tempo(self.beats(track["path"], track["duration"]))
            self._save(conn, track, value, confidence)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            if self._stop.is_set():
                return None
            log.warning("Tempo utworu %s nierozpoznane: %s", track["id"], exc)
            self._errors[track["id"]] = (track["mtime"], time.monotonic())
        if track["id"] in self._asked:
            self._asked.remove(track["id"])
        return 0.0 if asked else REST * (time.monotonic() - begun)

    def _count(self, conn: sqlite3.Connection, track_id: int) -> None:
        """Uderzenia całego utworu, na który ktoś czeka z metronomem."""
        track = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
        if track is None or metronome.stored(conn, track):
            return
        try:
            metronome.save(conn, track, self.analyse("beatgrid", track["path"], track["duration"]))
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            if not self._stop.is_set():
                log.warning("Metronom utworu %s nie powstał: %s", track["id"], exc)
                self._errors[track["id"]] = (track["mtime"], time.monotonic())

    def beats(self, path: str, duration: float | None) -> list[list[float]]:
        """Około 5 s pracy jednego rdzenia na wycinek, najwyżej trzy."""
        return self.analyse("temponet", path, duration)

    def analyse(self, module: str, path: str, duration: float | None) -> list:
        return json.loads(run_module(self, module, path, f"{duration or 0:.3f}"))

    def _save(self, conn: sqlite3.Connection, track: sqlite3.Row, value: float | None, confidence: float) -> None:
        with db.transaction(conn):
            # Utwór mógł zniknąć w trakcie, a jego id dostać inny plik: stąd warunek na ścieżkę.
            conn.execute("INSERT OR REPLACE INTO track_bpm(track_id, mtime, version, value, confidence, at) "
                         "SELECT id, ?, ?, ?, ?, ? FROM tracks WHERE id = ? AND path = ?",
                         (track["mtime"], ANALYSIS_VERSION, value, confidence, utcnow(), track["id"], track["path"]))
            _apply(conn, track["id"])

    def _loop(self) -> None:
        while not self._stop.is_set():
            wait = POLL
            try:
                with db.closing(db.connect(self.db_path)) as conn:
                    while not self._stop.is_set() and (rest := self.step(conn)) is not None:
                        self._wake.wait(rest)            # nowe zapytanie skraca odpoczynek
                        self._wake.clear()
            except sqlite3.Error as exc:  # np. zajęta baza
                log.warning("Rozpoznawanie tempa przerwane: %s", exc)
            except Exception:
                log.exception("Rozpoznawanie tempa: błąd pętli")
                wait = 10 * POLL
            self._wake.wait(wait)
            self._wake.clear()
