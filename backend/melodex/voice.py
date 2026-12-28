"""Tonacja do mojego głosu: skala melodii utworu i głos użytkownika. O ile zmienić tonację, liczy z nich strona (web/js/voice-fit.js).

Skalę wyznacza melody.py z rozdzielonego wokalu, w osobnym procesie. Kontener separacji z czasem usuwa ścieżki, więc wątek w tle
przegląda gotowe i liczy skalę, póki są; wynik zostaje w bazie. Utwór, na który ktoś patrzy, idzie pierwszy.
Kontrakt: docs/API.md, „Tonacja do mojego głosu”.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

from . import db, processing, stems
from .accounts import utcnow
from .stems_queue_view import id_of, is_fragment

log = logging.getLogger(__name__)

VERSION = 1                  # podbij przy zmianie analizy: skale policzą się od nowa, o ile ścieżki jeszcze są
LOWEST, HIGHEST = 33, 96     # głos użytkownika: od A1 do C7 (numery MIDI, 60 = C4)
NARROWEST = 5                # tyle półtonów co najmniej dzieli skrajne dźwięki głosu
POLL, WAIT = 300.0, 3.0      # tak często pytamy kontener o gotowe ścieżki i o koniec ważniejszych prac
REST = 1                     # przerwa po utworze liczonym na zapas: krotność czasu pracy, czyli najwyżej pół rdzenia
MAX_QUEUE = 20               # publiczne API: nadmiar poczeka na kolejne zapytanie
RETRY_AFTER = 3600
TIMEOUT = 600

Vocals = tuple[str, float]   # klucz ścieżek w kontenerze i chwila, w której powstały: po rozdzieleniu od nowa to już inny wokal


# --- głos użytkownika --------------------------------------------------------------------

def mine(conn: sqlite3.Connection, user_id: int) -> dict | None:
    r = conn.execute("SELECT low, high FROM user_voice WHERE user_id = ?", (user_id,)).fetchone()
    return dict(r) if r else None


def save(conn: sqlite3.Connection, user_id: int, low: int, high: int) -> None:
    conn.execute("INSERT OR REPLACE INTO user_voice(user_id, low, high, at) VALUES(?, ?, ?, ?)", (user_id, low, high, utcnow()))


def forget(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute("DELETE FROM user_voice WHERE user_id = ?", (user_id,))


# --- skala melodii ---------------------------------------------------------------------------

def _known(conn: sqlite3.Connection, track: sqlite3.Row) -> sqlite3.Row | None:
    """Skala należy do nagrania, a nie do daty pliku: po przeniesieniu biblioteki wokalu już nie ma, więc nie byłoby z czego policzyć jej od nowa."""
    return conn.execute("SELECT * FROM track_voice WHERE track_id = ? AND mark IN (?, ?)",
                        (track["id"], track["fingerprint"] or "", f"size:{track['size']}")).fetchone()


def ready(conn: sqlite3.Connection) -> int:
    """W ilu utworach znamy już skalę melodii. Bez tych, w których nikt nie śpiewa."""
    return conn.execute("SELECT COUNT(*) FROM track_voice v JOIN tracks t ON t.id = v.track_id AND v.mark IN (COALESCE(t.fingerprint, ''), 'size:' || t.size) "
                        "WHERE v.low IS NOT NULL").fetchone()[0]


def wanted(conn: sqlite3.Connection) -> bool:
    """Czy da się liczyć nowe skale. Policzone zostają w bazie także po wyłączeniu separacji."""
    on = processing.features(conn)
    return on["pitch"] and on["stems"]


class VoiceService:
    """Jeden wątek: najpierw utwory, na które ktoś patrzy, potem pozostałe z gotowymi ścieżkami."""

    def __init__(self, db_path: Path, worker: stems.StemsClient, folder: Path, busy: Callable[[], bool] = lambda: False):
        self.db_path, self.worker, self.folder = db_path, worker, folder
        self._busy = busy
        self._asked: deque[Vocals] = deque()
        self._found: deque[Vocals] = deque()
        self._errors: dict[Vocals, float] = {}      # kiedy się nie udało
        self._listed: float | None = None
        self._wake, self._stop = threading.Event(), threading.Event()
        self._proc: subprocess.Popen | None = None

    def start(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)          # wokal z pracy przerwanej wyłączeniem usługi
        threading.Thread(target=self._loop, name="melodex-voice", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if proc := self._proc:
            proc.kill()

    def describe(self, conn: sqlite3.Connection, track: sqlite3.Row) -> dict:
        """{status, scale}: skrajne dźwięki melodii. Brakująca skala trafia na początek kolejki, jeśli wokal jest gotowy.

        ready (scale: null = nikt nie śpiewa wyraźnej melodii) | processing | splitting (trwa rozdzielanie) | no_stems (nie ma z czego policzyć) | error"""
        if row := _known(conn, track):        # także ze starszej analizy: nowsza policzy się w tle
            return {"status": "ready", "scale": None if row["low"] is None else {"low": round(row["low"]), "high": round(row["high"])}}
        try:
            job = self.worker.job(track) if wanted(conn) else None
        except (stems.Offline, stems.WorkerError):
            job = None
        if not stems.usable(job):
            return {"status": "splitting" if job and job["status"] in ("queued", "processing") else "no_stems", "scale": None}
        vocals = (self.worker.key(track), job.get("created") or 0.0)        # starszy kontener nie podaje chwili
        if self._failed(vocals):
            return {"status": "error", "scale": None}
        if vocals not in self._asked and len(self._asked) < MAX_QUEUE:
            self._asked.append(vocals)
            self._wake.set()
        return {"status": "processing", "scale": None}

    # --- praca w tle ---

    def _failed(self, vocals: Vocals) -> bool:
        at = self._errors.get(vocals)
        return at is not None and time.monotonic() - at < RETRY_AFTER

    def _list(self) -> None:
        """Gotowe ścieżki całych utworów od najdawniej używanych, bo te kontener usunie pierwsze. Kontener sprzed tej listy odpowiada 404."""
        try:
            items = self.worker.call("GET", "/results", timeout=30)["items"]
        except (stems.Offline, stems.WorkerError):
            items = []
        self._found = deque((x["key"], x["created"]) for x in sorted(items, key=lambda x: x["used"]) if not is_fragment(x["key"]))
        self._listed = time.monotonic()

    def _first(self, conn: sqlite3.Connection, queue: deque[Vocals]) -> sqlite3.Row | None:
        """Utwór z początku kolejki; te, z którymi nie ma już nic do zrobienia, z niej wypadają."""
        while queue:
            key, made = vocals = queue[0]
            track = conn.execute("SELECT * FROM tracks WHERE id = ?", (id_of(key),)).fetchone()
            if track is not None and self.worker.key(track) == key and not self._failed(vocals):
                row = _known(conn, track)
                if row is None or (row["version"], row["made"]) != (VERSION, made):
                    return track
            queue.popleft()
        return None

    def _next(self, conn: sqlite3.Connection) -> tuple[sqlite3.Row, deque[Vocals]] | None:
        if track := self._first(conn, self._asked):
            return track, self._asked
        # Wyłączoną funkcję widzi tylko administrator i wystarczy mu utwór, który otworzył. Przygotowywanie na zapas ma pierwszeństwo.
        if not processing.features(conn)["voice"] or db.get_setting(conn, "processing_run"):
            return None
        if self._listed is None or (not self._found and time.monotonic() - self._listed >= POLL):
            self._list()
        track = self._first(conn, self._found)
        return (track, self._found) if track else None

    def step(self, conn: sqlite3.Connection) -> float | None:
        """Jeden utwór albo czekanie. Zwraca, ile sekund odpocząć; None, gdy nie ma nic do zrobienia."""
        if not wanted(conn):
            self._asked.clear()
            return None
        if (found := self._next(conn)) is None:
            return None
        if self._busy():
            return WAIT
        track, queue = found
        vocals, begun = queue[0], time.monotonic()
        try:
            self._save(conn, track, vocals[1], *self.measure(vocals[0]))
        except stems.Offline:       # wróci z następną listą
            pass
        except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError, stems.WorkerError) as exc:
            if self._stop.is_set():
                return None
            if getattr(exc, "status", None) != 404:          # 404: kontener zdążył usunąć te ścieżki
                log.warning("Skala melodii utworu %s nieznana: %s", track["id"], exc or type(exc).__name__)
            self._errors[vocals] = time.monotonic()
        queue.popleft()
        return 0.0 if queue is self._asked else REST * (time.monotonic() - begun)

    def measure(self, key: str) -> tuple[float | None, float | None]:
        """(najniższy dźwięk, najwyższy). Osobny proces oddaje pamięć i nie blokuje usługi."""
        self.folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.folder) as tmp:
            file = Path(tmp) / "wokal"
            self.worker.save(key, "vocals", file)
            nice = ["nice", "-n", "19"] if shutil.which("nice") else []
            env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "PYTHONPATH": str(Path(__file__).parents[1])}
            with subprocess.Popen([*nice, sys.executable, "-m", "melodex.melody", str(file)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as proc:
                self._proc = proc
                try:
                    out, err = proc.communicate(timeout=TIMEOUT)
                finally:
                    proc.kill()
                    self._proc = None
        if proc.returncode:
            raise RuntimeError(err.decode("utf-8", "replace").strip()[-300:] or "analiza przerwana")
        low, high = json.loads(out) or (None, None)
        return low, high

    @staticmethod
    def _save(conn: sqlite3.Connection, track: sqlite3.Row, made: float, low: float | None, high: float | None) -> None:
        # `track` jest sprzed liczenia: plik podmieniony w trakcie nie dostanie skali poprzedniego. Utwór mógł też zniknąć, stąd wybór z `tracks`.
        conn.execute("INSERT OR REPLACE INTO track_voice(track_id, mark, version, made, low, high, at) SELECT id, ?, ?, ?, ?, ?, ? FROM tracks WHERE id = ?",
                     (track["fingerprint"] or f"size:{track['size']}", VERSION, made, low, high, utcnow(), track["id"]))

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                with db.closing(db.connect(self.db_path)) as conn:
                    while not self._stop.is_set() and (rest := self.step(conn)) is not None:
                        self._wake.wait(rest)            # nowe zapytanie skraca odpoczynek
                        self._wake.clear()
            except sqlite3.Error as exc:  # np. zajęta baza
                log.warning("Liczenie skali melodii przerwane: %s", exc)
            except Exception:
                log.exception("Liczenie skali melodii: błąd pętli")
            self._wake.wait(POLL)
            self._wake.clear()
