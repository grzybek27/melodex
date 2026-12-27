"""Rozpoznawanie tonacji utworu: tag pliku, a gdy go brak — analiza dźwięku. Decyzja D32.

Dźwięk ocenia mała sieć neuronowa (keynet.py) z niewielkim udziałem prostych wag (decyzja D47), dopiero przy wejściu na stronę utworu albo w przebiegu całej biblioteki.
Zapis w tabeli track_keys; ręczna poprawka jest trzymana osobno i zawsze wygrywa z automatem.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

import mutagen

from . import db

log = logging.getLogger(__name__)

Key = tuple[int, str]            # (tonika 0–11 od C, "major" | "minor")
MODES = ("major", "minor")
NAMES = {
    "major": ("C-dur (C)", "Des-dur (D♭)", "D-dur (D)", "Es-dur (E♭)", "E-dur (E)", "F-dur (F)",
              "Fis-dur (F♯)", "G-dur (G)", "As-dur (A♭)", "A-dur (A)", "B-dur (B♭)", "H-dur (B)"),
    "minor": ("c-moll (Cm)", "cis-moll (C♯m)", "d-moll (Dm)", "es-moll (E♭m)", "e-moll (Em)", "f-moll (Fm)",
              "fis-moll (F♯m)", "g-moll (Gm)", "gis-moll (G♯m)", "a-moll (Am)", "b-moll (B♭m)", "h-moll (Bm)"),
}

ANALYSIS_VERSION = 2             # podbij przy zmianie analizy: wyniki automatyczne policzą się od nowa
SURE = 0.6                       # poniżej: niepewna, do sprawdzenia; ten sam próg w web/js/views/pitch.js (pilnuje test)
MAX_SECONDS = 360                # dłuższe nagrania: tyle ze środka
MAX_QUEUE = 20                   # publiczne API: nadmiar nie jest odrzucany, tylko poczeka na kolejne zapytanie
RETRY_AFTER = 3600               # po błędzie nie próbujemy przy każdym wejściu na stronę
TIMEOUT = 300

SCHEMA = """
CREATE TABLE IF NOT EXISTS track_keys (
    track_id      INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    mtime         REAL,          -- plik, z którego pochodzi wynik automatyczny
    version       INTEGER,       -- ANALYSIS_VERSION
    source        TEXT,          -- tag | auto
    tonic         INTEGER,
    mode          TEXT,
    confidence    REAL,
    alt_tonic     INTEGER,
    alt_mode      TEXT,
    manual_tonic  INTEGER,       -- poprawka administratora
    manual_mode   TEXT
)
"""


# --- tag pliku -------------------------------------------------------------------

TAG_NAMES = {"tkey", "initialkey", "initial key", "initial_key", "key"}
_NOTES = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11, "h": 11}
_PL_NOTES = {"c": 0, "cis": 1, "des": 1, "d": 2, "dis": 3, "es": 3, "e": 4, "eis": 5, "f": 5, "fis": 6, "ges": 6,
             "g": 7, "gis": 8, "as": 8, "a": 9, "ais": 10, "b": 10, "h": 11, "ces": 11, "his": 0, "fes": 4}
_WHEEL = re.compile(r"0?([1-9]|1[0-2])\s*([abdm])", re.I)                 # Camelot 8A/8B, Open Key 1m/1d
_PL = re.compile(r"([a-h](?:is|es|s)?)[\s-]*(dur|moll)", re.I)
_INTL = re.compile(r"([A-Ha-h])\s*([#♯b♭]?)\s*-?\s*(major|maj|minor|min|m|M)?")


def _parse_one(text: str) -> Key | None:
    if m := _WHEEL.fullmatch(text):
        n, letter = int(m[1]), m[2].lower()
        if letter in "ab":
            return ((n - 8) * 7 + (0 if letter == "b" else 9)) % 12, "major" if letter == "b" else "minor"
        return ((n - 1) * 7 + (0 if letter == "d" else 9)) % 12, "major" if letter == "d" else "minor"
    if m := _PL.fullmatch(text):                                           # polskie B = B♭, H = B
        tonic = _PL_NOTES.get(m[1].lower())
        return None if tonic is None else (tonic, "major" if m[2].lower() == "dur" else "minor")
    if m := _INTL.fullmatch(text):
        if not m[3] and m[1].islower():
            return None                                                    # samo „a”: nie wiadomo, dur czy moll
        shift = {"": 0, "#": 1, "♯": 1, "b": -1, "♭": -1}[m[2]]
        return (_NOTES[m[1].lower()] + shift) % 12, "minor" if m[3] in ("m", "min", "minor") else "major"
    return None


def parse_key(text: str | None) -> Key | None:
    """„Am”, „A minor”, „a-moll”, „8A”, „8A/Am”. Sprzeczne lub niejasne zapisy -> None."""
    found = set()
    for piece in re.split(r"[/|,;]|\s-\s", (text or "").replace("\x00", "").strip()):
        piece = piece.strip()
        piece = re.sub(r"(?i)\b(major|minor|maj|min)\b", lambda m: m[0].lower(), piece)
        if piece and (key := _parse_one(piece)):
            found.add(key)
    return found.pop() if len(found) == 1 else None


def tag_key(path: str | Path) -> Key | None:
    try:
        f = mutagen.File(path)
        items = list(f.tags.items()) if f is not None and f.tags else []
    except Exception as exc:  # uszkodzone tagi: zostaje analiza dźwięku
        log.debug("Tag tonacji %s: %s", path, exc)
        return None
    for name, value in items:
        if str(name).lower().rsplit(":", 1)[-1] not in TAG_NAMES:
            continue
        value = getattr(value, "text", value)
        if isinstance(value, (list, tuple)):
            value = value[0] if value else ""
        text = value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)
        if key := parse_key(text):
            return key
    return None


# --- analiza dźwięku -------------------------------------------------------------

OCTAVES, STEPS = 6, 5            # sześć oktaw od A1 (55 Hz), 5 kolumn widma na półton
WIDTH = OCTAVES * 12 * STEPS
FPS = 4

# Wagi dźwięków względem toniki i stała trybu, wyuczone na 550 utworach zbioru GiantSteps MTG i 240 progresjach
# syntetycznych (pomiar na innych utworach: D32). Są wspólne dla 12 tonik; softmax daje pewność od razu
# w skali trafności, czego gotowe profile (Krumhansl, Temperley, EDMA) nie dają.
WEIGHTS = {
    "major": ((6.09, -4.55, 1.25, -8.63, 3.99, -2.85, -5.15, 4.80, -6.01, -3.20, -5.71, -1.80), 0.98),
    "minor": ((7.47, -5.07, -0.39, -0.64, -1.57, -2.62, -3.86, 8.12, -3.80, -5.98, 2.84, -4.30), -0.98),
}


def spectrum(path: str | Path, duration: float | None = None) -> list[float]:
    """Średnia głośność (0–255, skala zbliżona do logarytmicznej) każdej z WIDTH kolumn widma o stałym Q."""
    low = 55 * 2 ** (-0.5 / 12)  # skraj półtonu, żeby A1 wypadło na środku pierwszych STEPS kolumn
    start = max(0.0, ((duration or 0) - MAX_SECONDS) / 2)
    graph = (f"[0:a:0]aresample=22050,aformat=channel_layouts=mono,showcqt=s={WIDTH}x2:fps={FPS}:axis=0:bar_h=0:"
             f"axis_h=0:sono_h=2:basefreq={low:.6f}:endfreq={low * 2 ** OCTAVES:.6f}:cscheme=1|1|1|1|1|1:count=1:"
             f"sono_v=16:sono_g=3,format=gray,crop={WIDTH}:1:0:0[o]")
    nice = ["nice", "-n", "19"] if shutil.which("nice") else []
    run = subprocess.run([*nice, "ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-threads", "1",
                          "-filter_complex_threads", "1", "-ss", f"{start:.3f}", "-t", str(MAX_SECONDS),
                          "-i", str(path), "-filter_complex", graph, "-map", "[o]", "-f", "rawvideo", "pipe:1"],
                         capture_output=True, timeout=TIMEOUT)
    frames = len(run.stdout) // WIDTH
    if not frames:
        raise RuntimeError(run.stderr.decode("utf-8", "replace").strip()[:300] or "brak dźwięku")
    data = run.stdout[:frames * WIDTH]
    return [sum(data[x::WIDTH]) / frames for x in range(WIDTH)]


def chroma(levels: list[float]) -> list[float]:
    """12 klas wysokości od C: bez szumu tła i po korekcie stroju (nagrania bywają przestrojone o część półtonu)."""
    half = WIDTH // OCTAVES // 4
    total = [0.0]
    for v in levels:
        total.append(total[-1] + v)
    peaks = []
    for i, v in enumerate(levels):
        a, b = max(0, i - half), min(WIDTH, i + half + 1)
        peaks.append(max(0.0, v - (total[b] - total[a]) / (b - a)))
    pos = [(i + 0.5) / STEPS - 0.5 for i in range(WIDTH)]                  # półtony od A1
    # Najniższa oktawa jest w showcqt rozmyta na kilka półtonów, a najwyższa to głównie perkusja: liczymy 110–1760 Hz.
    # Strój mierzymy od 220 Hz, bo rozmyty bas potrafił przesunąć go o pół półtonu, czyli wynik o cały.
    octave = WIDTH // OCTAVES
    used, tuned = list(zip(peaks, pos))[octave:5 * octave], list(zip(peaks, pos))[2 * octave:]
    re_, im = (sum(v * v * fn(2 * math.pi * p) for v, p in tuned) for fn in (math.cos, math.sin))
    tuning = math.atan2(im, re_) / (2 * math.pi)
    out = [0.0] * 12
    for v, p in used:
        near = round(p - tuning)
        out[(near + 9) % 12] += v * math.exp(-0.5 * ((p - tuning - near) / 0.2) ** 2)
    return out


def profile(pitches: list[float]) -> list[float]:
    """Szanse 24 tonacji według samych wag: 12 durowych od C, potem 12 molowych."""
    levels = [math.sqrt(v) for v in pitches]
    norm = math.sqrt(sum(v * v for v in levels))
    if norm < 1e-6:
        raise RuntimeError("brak dźwięków o określonej wysokości")
    return _softmax([bias + sum(w * levels[(t + i) % 12] for i, w in enumerate(weights)) / norm
                     for weights, bias in (WEIGHTS[mode] for mode in MODES) for t in range(12)])


def _softmax(scores: list[float]) -> list[float]:
    top = max(scores)
    parts = [math.exp(s - top) for s in scores]
    return [p / sum(parts) for p in parts]


def network(path: str | Path, start: float) -> list[float]:
    """Szanse 24 tonacji według sieci neuronowej, w tej samej kolejności; osobny proces (keynet.py)."""
    nice = ["nice", "-n", "19"] if shutil.which("nice") else []
    env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "PYTHONPATH": str(Path(__file__).parents[1])}
    run = subprocess.run([*nice, sys.executable, "-m", "melodex.keynet", str(path), f"{start:.3f}", str(MAX_SECONDS)],
                         capture_output=True, timeout=TIMEOUT, env=env)
    if run.returncode:
        raise RuntimeError(run.stderr.decode("utf-8", "replace").strip()[-300:] or "analiza przerwana")
    return json.loads(run.stdout)


PROFILE_SHARE = 0.2              # głos samych wag obok sieci (1,0): trafność 75,3% zamiast 73,9%, pomiar w D47


def combine(net: list[float], own: list[float]) -> tuple[Key, Key, float]:
    """Tonacja, drugi kandydat i pewność 0–1."""
    chances = _softmax([math.log(n + 1e-6) + PROFILE_SHARE * math.log(o + 1e-6) for n, o in zip(net, own)])
    best = sorted(range(24), key=lambda i: (-chances[i], i))
    first, second = ((i % 12, MODES[i // 12]) for i in best[:2])
    return first, second, round(chances[best[0]], 2)


def analyze(path: str | Path, duration: float | None = None) -> tuple[Key, Key, float]:
    """Około 3 s pracy na minutę nagrania; liczone dopiero przy wejściu na stronę utworu."""
    own = profile(chroma(spectrum(path, duration)))
    return combine(network(path, max(0.0, ((duration or 0) - MAX_SECONDS) / 2)), own)


# --- zapis i kolejka -------------------------------------------------------------

def _key_out(tonic: int | None, mode: str | None) -> dict | None:
    return None if tonic is None or mode not in MODES else {"tonic": tonic, "mode": mode, "name": NAMES[mode][tonic]}


REST, REST_MIN = 2, 0.2     # przerwa po utworze z przebiegu: krotność czasu pracy i najkrótsza w sekundach


class KeyService:
    """Jedna analiza naraz, zawsze po renderach tonacji (`busy`), z najniższym priorytetem procesora."""

    def __init__(self, db_path: Path, busy: Callable[[], bool] = lambda: False):
        self.db_path = db_path
        self._busy = busy
        self._queue: deque[dict] = deque()
        self._waiting: set[int] = set()      # w kolejce lub właśnie liczone
        self._errors: dict[int, tuple[float, float]] = {}   # id -> (mtime pliku, kiedy)
        self._lock = threading.Lock()
        self._slot = threading.Lock()        # wspólne z dopełnianiem biblioteki
        self._worker = False
        self.run = lambda conn: None         # processing.Scope, gdy trwa przygotowywanie całej biblioteki
        self.on_done = lambda track, seconds, ok: None   # koniec utworu z przebiegu
        self._skip: tuple[str, set[int]] = ("", set())   # przebieg i utwory, których nie udało się w nim policzyć
        self._wake, self._stop = threading.Event(), threading.Event()
        with db.closing(db.connect(db_path)) as conn:
            conn.execute(SCHEMA)

    def describe(self, conn: sqlite3.Connection, track: dict) -> dict:
        r = conn.execute("SELECT * FROM track_keys WHERE track_id=?", (track["id"],)).fetchone()
        out = {"status": "ready", "key": None, "source": None, "confidence": None, "alternative": None}
        if r and (key := _key_out(r["manual_tonic"], r["manual_mode"])):
            return {**out, "key": key, "source": "manual", "confidence": 1.0}
        if r and r["mtime"] == track["mtime"] and r["version"] == ANALYSIS_VERSION:
            return {**out, "key": _key_out(r["tonic"], r["mode"]), "source": r["source"],
                    "confidence": r["confidence"], "alternative": _key_out(r["alt_tonic"], r["alt_mode"])}
        return {**out, "status": self.request(track)}

    def set_manual(self, conn: sqlite3.Connection, track_id: int, key: Key | None) -> None:
        conn.execute("INSERT INTO track_keys(track_id, manual_tonic, manual_mode) VALUES(?,?,?) ON CONFLICT(track_id) "
                     "DO UPDATE SET manual_tonic=excluded.manual_tonic, manual_mode=excluded.manual_mode",
                     (track_id, *(key or (None, None))))

    def unsure(self, conn: sqlite3.Connection, limit: int, offset: int) -> dict:
        """Aktualne wyniki analizy poniżej progu, bez poprawionych ręcznie; najczęściej słuchane pierwsze."""
        fresh = "FROM track_keys k JOIN tracks t ON t.id = k.track_id WHERE (k.manual_tonic IS NOT NULL OR (k.mtime = t.mtime AND k.version = ?))"
        doubtful = fresh + " AND k.manual_tonic IS NULL AND k.source = 'auto' AND k.confidence < ?"
        rows = conn.execute(f"SELECT t.*, k.tonic, k.mode, k.confidence, k.alt_tonic, k.alt_mode {doubtful} "
                            "ORDER BY t.plays DESC, k.confidence, t.id LIMIT ? OFFSET ?", (ANALYSIS_VERSION, SURE, limit, offset)).fetchall()
        return {"total": conn.execute(f"SELECT COUNT(*) {doubtful}", (ANALYSIS_VERSION, SURE)).fetchone()[0],
                "known": conn.execute(f"SELECT COUNT(*) {fresh}", (ANALYSIS_VERSION,)).fetchone()[0],
                "tracks": conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0],
                "items": [{"track": r, "key": _key_out(r["tonic"], r["mode"]), "confidence": r["confidence"],
                           "alternative": _key_out(r["alt_tonic"], r["alt_mode"])} for r in rows]}

    def request(self, track: dict) -> str:
        """Dopisuje utwór do kolejki. Zwraca „processing” albo „error” (niedawna nieudana analiza)."""
        with self._lock:
            if self._failed(track):
                return "error"
            if track["id"] not in self._waiting and len(self._queue) < MAX_QUEUE:
                self._waiting.add(track["id"])
                self._queue.append(track)
                if not self._worker:
                    self._worker = True
                    threading.Thread(target=self._run, name="melodex-key", daemon=True).start()
        return "processing"

    def _failed(self, track: dict) -> bool:
        mtime, at = self._errors.get(track["id"], (None, 0.0))
        return mtime == track["mtime"] and time.monotonic() - at < RETRY_AFTER

    def _run(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    self._worker = False
                    return
                track = self._queue.popleft()
            try:
                self._process(track)
            finally:
                with self._lock:
                    self._waiting.discard(track["id"])

    def _process(self, track: dict) -> None:
        with self._slot:
            while self._busy():
                time.sleep(1)
            try:
                key, alt, confidence, source = tag_key(track["path"]), None, 1.0, "tag"
                if key is None:
                    key, alt, confidence = analyze(track["path"], track.get("duration"))
                    source = "auto"
                self._save(track, key, alt, confidence, source)
                self._errors.pop(track["id"], None)
            except Exception as exc:
                log.warning("Tonacja utworu %s nierozpoznana: %s", track["id"], exc)
                self._errors[track["id"]] = (track["mtime"], time.monotonic())

    def _save(self, track: dict, key: Key, alt: Key | None, confidence: float, source: str) -> None:
        with db.closing(db.connect(self.db_path)) as conn:
            # Utwór mógł zniknąć w trakcie analizy, a jego id dostać inny plik: stąd warunek na ścieżkę.
            conn.execute(
                "INSERT INTO track_keys(track_id, mtime, version, source, tonic, mode, confidence, alt_tonic, alt_mode) "
                "SELECT id, ?, ?, ?, ?, ?, ?, ?, ? FROM tracks WHERE id=? AND path=? "
                "ON CONFLICT(track_id) DO UPDATE SET mtime=excluded.mtime, version=excluded.version, "
                "source=excluded.source, tonic=excluded.tonic, mode=excluded.mode, confidence=excluded.confidence, "
                "alt_tonic=excluded.alt_tonic, alt_mode=excluded.alt_mode",
                (track["mtime"], ANALYSIS_VERSION, source, *key, confidence, *(alt or (None, None)),
                 track["id"], track["path"]))

    # --- cała biblioteka na zapas (processing.py mówi, kiedy) ---

    def start(self) -> None:
        threading.Thread(target=self._library, name="melodex-key-all", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def _missing(self, conn: sqlite3.Connection, since: str = "") -> list[dict]:
        return [dict(r) for r in conn.execute(
            "SELECT t.* FROM tracks t LEFT JOIN track_keys k ON k.track_id = t.id WHERE t.added_at >= ? "
            "AND k.manual_tonic IS NULL AND (k.mtime IS NOT t.mtime OR k.version IS NOT ?) ORDER BY t.plays DESC, t.id",
            (since, ANALYSIS_VERSION)) if r["id"] not in self._skip[1]]

    def left(self, conn: sqlite3.Connection, since: str = "") -> int:
        return len(self._missing(conn, since))

    def step(self, conn: sqlite3.Connection) -> bool:
        """Jeden utwór z biblioteki; True, gdy było co robić."""
        scope = self.run(conn)
        if scope is None:
            return False
        if self._skip[0] != scope.id:  # nowy przebieg próbuje jeszcze raz tego, co się wcześniej nie udało
            self._skip = (scope.id, set())
        rows = self._missing(conn, scope.since)
        if not rows:
            return False
        track, begun = rows[0], time.monotonic()
        if Path(track["path"]).is_file() and not self._failed(track):
            self._process(track)
        done = conn.execute("SELECT 1 FROM track_keys WHERE track_id=? AND mtime=? AND version=?", (track["id"], track["mtime"], ANALYSIS_VERSION)).fetchone()
        if done is None:
            self._skip[1].add(track["id"])
        self.on_done(track, max(REST_MIN + (spent := time.monotonic() - begun), (1 + REST) * spent), done is not None)
        return True

    def _library(self) -> None:
        while not self._stop.is_set():
            started, busy = time.monotonic(), False
            try:
                with db.closing(db.connect(self.db_path)) as conn:
                    busy = self.step(conn)
            except sqlite3.Error as exc:
                log.warning("Dopełnianie tonacji przerwane: %s", exc)
            if busy:  # najwyżej 1/3 czasu jednego rdzenia
                self._stop.wait(max(REST_MIN, REST * (time.monotonic() - started)))
            else:
                self._wake.wait(60)
                self._wake.clear()
