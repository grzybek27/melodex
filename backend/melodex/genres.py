"""Podpowiedzi gatunku dla utworów, które go nie mają. Kontrakt: docs/API.md.

Sieć (genrenet.py) słucha trzech wycinków utworu w osobnym procesie, w nocy, po jednym utworze i dopiero wtedy, gdy nic ważniejszego nie czeka.
Nic nie wychodzi do internetu; z internetu pobierają się tylko wagi sieci, raz, po włączeniu funkcji. Domyślnie jest wyłączona.

Propozycje układają się przy odczycie, więc każdy zatwierdzony gatunek od razu działa na resztę listy (`rank`).
Zatwierdzony gatunek to zwykła poprawka opisu (edits.py): plik zostaje bez zmian, a zmianę da się cofnąć.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import urllib.request
from collections import Counter
from contextlib import suppress
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Callable, NamedTuple

from . import bpm, db, edits, processing
from .categories import IGNORED_GENRES
from .scanner import utcnow
from .text import fold

log = logging.getLogger(__name__)

ANALYSIS_VERSION = 1     # podbij przy zmianie sieci: utwory policzą się od nowa
SETTING = "genres"       # {"enabled", "now": liczenie na żądanie, także w dzień}
NIGHT = (1, 6)           # godziny serwera
POLL, WAIT, REST = 30.0, 3.0, 1     # jak w bpm.py: REST to krotność czasu pracy
RETRY_AFTER = 3600
ERRORS = (OSError, RuntimeError, ValueError, subprocess.SubprocessError)

# Część dźwiękowa laion/clap2-medium-audioxl-s1B leży na początku pliku, więc pobieramy tylko ją.
MODEL_URL = "https://huggingface.co/laion/clap2-medium-audioxl-s1B/resolve/e4cfb5be492691f1da7104b0d02b9de1596782db/open_clip_model.safetensors"
MODEL_BYTES = 257_736_508
MODEL_SHA256 = "c27bf8b1786b1c8b8e1d6ebf8e2b8be8ffbefe20c5838953d605a1848151eaab"
RESERVE = 500 * 1024 * 1024      # tyle ma zostać wolne na dysku
CHUNK = 1024 * 1024

# Rodziny w kolejności z tools/gatunki/wagi.py: nazwa i inne zapisy, które znaczą to samo.
FAMILIES = (("Hip-hop", "rap", "hip-hop/rap", "rap/hip-hop"), ("Pop",), ("Rock i metal", "rock"), ("Disco polo",), ("Trance",), ("Eurodance",),
            ("Hardstyle i hardcore", "hardstyle"), ("House",), ("Techno",), ("Dubstep i drum and bass",), ("Reggae",), ("Folk",), ("Latino", "latin"),
            ("Soul, funk i disco",), ("Jazz i blues",), ("Klasyka i filmowa",))
SCALE = 121.167          # logit_scale sieci
EXAMPLES = 3             # od tylu zatwierdzonych utworów nowa nazwa sama staje się propozycją
CAUTION = 3.0            # im więcej, tym wolniej uczą zatwierdzenia; dobrane w próbie (tools/gatunki/WYNIKI.md)

_EMPTY = "(t.genre IS NULL OR LOWER(TRIM(t.genre)) IN ('', " + ", ".join(f"'{g}'" for g in sorted(IGNORED_GENRES)) + "))"
_EDIT = "SELECT 1 FROM track_edits e WHERE e.track_id = t.id AND e.field = 'genre'"
# Bez gatunku i bez decyzji administratora. Gatunek celowo wyczyszczony to też decyzja.
_OPEN = f"{_EMPTY} AND NOT EXISTS ({_EDIT})"
_SKIPPED = "EXISTS (SELECT 1 FROM genre_skips s WHERE s.track_id = t.id)"
_FRESH = f"g.mtime = t.mtime AND g.version = {ANALYSIS_VERSION}"
# Do policzenia: utwory bez gatunku oraz te, którym nadał go administrator, bo na nich uczą się propozycje.
_WANTED = f"((({_OPEN}) AND NOT {_SKIPPED}) OR EXISTS ({_EDIT} AND e.value IS NOT NULL))"
_PENDING = f"FROM tracks t LEFT JOIN track_sounds g ON g.track_id = t.id WHERE (g.track_id IS NULL OR NOT ({_FRESH})) AND {_WANTED}"


# --- propozycje ---------------------------------------------------------------------

def key(genre: str) -> str:
    """„Hip-Hop”, „hip hop” i „HIPHOP” to jeden gatunek."""
    return re.sub(r"[\W_]+", "", fold(genre))


def spelling(names: Counter) -> list[str]:
    """Nazwy rodzin w takiej pisowni, jakiej używa już ten sklep."""
    out = []
    for family in FAMILIES:
        same = {key(x) for x in family}
        used = [(n, name) for name, n in names.items() if key(name) in same]
        out.append(min(used, key=lambda x: (-x[0], x[1]))[1] if used else family[0])
    return out


@lru_cache(maxsize=1)
def _words():
    """Opisy słowne rodzin przeliczone na liczby, porównywalne z brzmieniem utworu."""
    import numpy as np

    from . import genrenet
    return np.array(genrenet.load(genrenet.TUNING)["text"], np.float32)


def rank(sounds, families, names: list[str], examples: list[tuple[int, str]]):
    """(nazwy gatunków, ocena każdego dla każdego utworu). `examples`: (wiersz w `sounds`, gatunek od administratora).

    Punkt wyjścia to dwie niezależne oceny sieci. Zatwierdzone gatunki uczą, gdzie się ona myli: poprawka jest regresją grzbietową,
    więc bez przykładów nic nie zmienia, a z każdym kolejnym waży więcej.
    """
    import numpy as np

    match = sounds @ _words().T * SCALE
    match = np.exp(match - match.max(1, keepdims=True))
    match /= match.sum(1, keepdims=True)
    known = families / np.maximum(families.sum(1, keepdims=True), 1e-6)
    score = np.sqrt((known + 0.01) * (match + 0.01))
    score /= score.sum(1, keepdims=True)

    columns = {key(n): i for i, n in enumerate(names)}
    count = Counter(key(g) for _, g in examples)
    names = list(names)
    for _, genre in examples:
        if key(genre) not in columns and count[key(genre)] >= EXAMPLES:
            columns[key(genre)] = len(names)
            names.append(genre)
    score = np.hstack([score, np.zeros((len(score), len(names) - score.shape[1]), score.dtype)])
    taught = [(row, columns[key(g)]) for row, g in examples if key(g) in columns]
    if taught:
        rows = [row for row, _ in taught]
        x, wanted = sounds[rows], np.zeros((len(rows), len(names)))
        wanted[range(len(rows)), [c for _, c in taught]] = 1
        score = score + sounds @ np.linalg.solve(x.T @ x + CAUTION * np.eye(x.shape[1]), x.T @ (wanted - score[rows]))
    return names, score


class Proposal(NamedTuple):
    row: sqlite3.Row
    genres: list[str]


def pending(conn: sqlite3.Connection) -> list[Proposal]:
    """Utwory bez gatunku z dwiema propozycjami, w kolejności liczenia: najczęściej słuchane na początku, a nowe na końcu, więc lista nie przesuwa się pod ręką."""
    todo = conn.execute(f"SELECT t.*, g.sound, g.families FROM tracks t JOIN track_sounds g ON g.track_id = t.id "
                        f"WHERE g.sound IS NOT NULL AND {_FRESH} AND {_OPEN} AND NOT {_SKIPPED} ORDER BY g.at, t.plays DESC, t.id").fetchall()
    if not todo:
        return []
    import numpy as np

    taught = conn.execute("SELECT e.value, g.sound, g.families FROM track_edits e JOIN tracks t ON t.id = e.track_id JOIN track_sounds g ON g.track_id = t.id "
                          f"WHERE e.field = 'genre' AND e.value IS NOT NULL AND g.sound IS NOT NULL AND {_FRESH} ORDER BY e.at, t.id").fetchall()
    every = [*todo, *taught]
    sounds, families = (np.frombuffer(b"".join(r[c] for r in every), "<f2").reshape(len(every), -1).astype(np.float32) for c in ("sound", "families"))
    used = Counter({r[0]: r[1] for r in conn.execute("SELECT genre, COUNT(*) FROM tracks WHERE genre IS NOT NULL GROUP BY genre")})
    names, score = rank(sounds, families, spelling(used), [(len(todo) + i, r["value"]) for i, r in enumerate(taught)])
    return [Proposal(r, [names[c] for c in best]) for r, best in zip(todo, np.argsort(-score[:len(todo)], axis=1, kind="stable")[:, :2])]


# --- decyzje administratora ------------------------------------------------------------

HISTORY = edits.History("genres_undo", 50)


def approve(conn: sqlite3.Connection, wanted: dict[int, str]) -> tuple[int, int, str | None]:
    """(ilu utworom nadano gatunek, ile pominięto, bo zniknęły albo mają już gatunek, identyfikator do cofnięcia)."""
    with db.transaction(conn):
        values = {i: {"genre": g} for i, g in wanted.items() if conn.execute(f"SELECT 1 FROM tracks t WHERE t.id = ? AND {_OPEN}", (i,)).fetchone()}
        return len(values), len(wanted) - len(values), HISTORY.save(conn, values) if values else None


def undo(conn: sqlite3.Connection, token: str) -> tuple[int, int]:
    """(ile utworów wróciło, ile pominięto, bo poprawiono je później). KeyError, gdy nie da się cofnąć."""
    with db.transaction(conn):
        return HISTORY.undo(conn, token)


def skip(conn: sqlite3.Connection, ids: list[int]) -> None:
    with db.transaction(conn):
        conn.executemany("INSERT OR IGNORE INTO genre_skips(track_id) SELECT id FROM tracks WHERE id = ?", [(i,) for i in ids])


def unskip(conn: sqlite3.Connection) -> None:
    with db.transaction(conn):
        conn.execute("DELETE FROM genre_skips")


# --- praca w tle --------------------------------------------------------------------------

def config(conn: sqlite3.Connection) -> dict:
    return {"enabled": False, "now": False, **db.get_setting(conn, SETTING, {})}


class GenreService:
    """Jeden wątek: pobiera wagi, a potem po kolei liczy utwory. `now` jest do podmiany w testach."""

    def __init__(self, db_path: Path, data_dir: Path, busy: Callable[[], bool] = lambda: False, now: Callable[[], datetime] = datetime.now):
        self.db_path, self.model = db_path, data_dir / "models" / "clap2-audio.safetensors"
        self._busy, self._now = busy, now
        self._errors: dict[int, tuple[float, float]] = {}      # id -> (mtime pliku, kiedy)
        self._wake, self._stop = threading.Event(), threading.Event()
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()                           # zapis ustawień: panel i wątek
        self._loaded: int | None = None                         # pobrane bajty; None = nic się nie pobiera
        self._failure: tuple[str, float] | None = None          # (dlaczego się nie pobrało, kiedy)

    def start(self) -> None:
        threading.Thread(target=self._loop, name="melodex-genres", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        self._kill()

    def _kill(self) -> None:
        if proc := self._proc:
            proc.kill()

    # --- panel ---

    def switch(self, conn: sqlite3.Connection, on: bool) -> None:
        self._save_config(conn, enabled=on, now=False)
        self._failure = None
        if not on:
            self._kill()
        self._wake.set()

    def run_now(self, conn: sqlite3.Connection, on: bool = True) -> None:
        """Liczenie bez czekania na noc; ponawia też nieudane."""
        self._save_config(conn, now=on)
        if on:
            self._failure = None
            self._errors.clear()
        self._wake.set()

    def _save_config(self, conn: sqlite3.Connection, **changes: bool) -> None:
        with self._lock:
            db.set_setting(conn, SETTING, {**config(conn), **changes})

    def night(self) -> bool:
        return NIGHT[0] <= self._now().hour < NIGHT[1]

    def ready(self) -> bool:
        with suppress(OSError):
            return self.model.stat().st_size == MODEL_BYTES
        return False

    def summary(self, conn: sqlite3.Connection) -> dict:
        cfg = config(conn)
        waiting = conn.execute(f"SELECT t.id, t.mtime {_PENDING}").fetchall()
        failed = sum(self._failed(r) for r in waiting)
        ready, loaded, failure = self.ready(), self._loaded, self._failure
        return {"enabled": cfg["enabled"], "now": cfg["now"], "night": self.night(), "from": NIGHT[0], "until": NIGHT[1],
                "model": {"ready": ready, "bytes": MODEL_BYTES, "loaded": loaded, "error": failure[0] if failure and not ready and loaded is None else None},
                "waiting": len(waiting) - failed, "failed": failed,
                "without": conn.execute(f"SELECT COUNT(*) FROM tracks t WHERE {_OPEN}").fetchone()[0],
                "taught": conn.execute("SELECT COUNT(*) FROM track_edits e JOIN tracks t ON t.id = e.track_id WHERE e.field = 'genre' AND e.value IS NOT NULL").fetchone()[0],
                "skipped": conn.execute(f"SELECT COUNT(*) FROM tracks t WHERE {_OPEN} AND {_SKIPPED}").fetchone()[0]}

    # --- wagi ---

    def fetch(self) -> None:
        """Pobiera wagi i sprawdza sumę kontrolną. RuntimeError z powodem dla administratora."""
        part = self.model.with_suffix(".part")
        self._loaded = 0
        try:
            self.model.parent.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(self.model.parent).free < MODEL_BYTES + RESERVE:
                raise RuntimeError(f"Brakuje miejsca na dysku: potrzeba {(MODEL_BYTES + RESERVE) // 10**6} MB")
            digest = hashlib.sha256()
            request = urllib.request.Request(MODEL_URL, headers={"Range": f"bytes=0-{MODEL_BYTES - 1}", "User-Agent": "Melodex"})
            with urllib.request.urlopen(request, timeout=30) as source, open(part, "wb") as target:
                while self._loaded < MODEL_BYTES and (data := source.read(min(CHUNK, MODEL_BYTES - self._loaded))):
                    if self._stop.is_set() or not self._wanted():
                        return
                    digest.update(data)
                    target.write(data)
                    self._loaded += len(data)
                target.flush()
                os.fsync(target.fileno())
            if self._loaded != MODEL_BYTES or digest.hexdigest() != MODEL_SHA256:
                raise RuntimeError("Pobrany plik jest niepełny albo uszkodzony")
            os.replace(part, self.model)
        except (OSError, http.client.HTTPException) as exc:
            raise RuntimeError("Brakuje miejsca na dysku" if getattr(exc, "errno", None) == 28 else "Nie udało się pobrać modelu. Sprawdź, czy serwer ma dostęp do internetu") from exc
        finally:
            self._loaded = None
            with suppress(OSError):
                part.unlink(missing_ok=True)

    def _wanted(self) -> bool:
        with db.closing(db.connect(self.db_path)) as conn:
            return config(conn)["enabled"]

    # --- liczenie ---

    def _failed(self, track) -> bool:
        mtime, at = self._errors.get(track["id"], (None, 0.0))
        return mtime == track["mtime"] and time.monotonic() - at < RETRY_AFTER

    def step(self, conn: sqlite3.Connection) -> float | None:
        """Jeden utwór albo czekanie. Zwraca, ile sekund odpocząć; None, gdy nie ma nic do zrobienia."""
        cfg = config(conn)
        if not cfg["enabled"]:
            with suppress(OSError):
                self.model.unlink(missing_ok=True)      # 258 MB; policzone utwory zostają
            return None
        if not self.ready():
            if self._failure and time.monotonic() - self._failure[1] < RETRY_AFTER:
                return None
            try:
                self._failure = None
                self.fetch()
            except RuntimeError as exc:
                log.warning("Model do podpowiedzi gatunku: %s (%s)", exc, exc.__cause__)
                self._failure = (str(exc), time.monotonic())
                return None
            return 0.0
        if not (cfg["now"] or self.night()) or processing.heavy(conn):
            return None
        track = next((r for r in conn.execute(f"SELECT t.* {_PENDING} ORDER BY t.plays DESC, t.id") if not self._failed(r)), None)
        if track is None:
            if cfg["now"]:
                self._save_config(conn, now=False)
            return None
        if self._busy():
            return WAIT
        begun = time.monotonic()
        try:
            self._save(conn, track, self.listen(track["path"], track["duration"]))
        except ERRORS as exc:
            if self._stop.is_set() or not self._wanted():
                return None
            log.warning("Gatunek utworu %s nierozpoznany: %s", track["id"], exc)
            self._errors[track["id"]] = (track["mtime"], time.monotonic())
        return REST * (time.monotonic() - begun)

    def listen(self, path: str, duration: float | None) -> dict | None:
        """{"sound", "families"}; None dla nagrania bez dźwięku. Kilkanaście sekund pracy jednego rdzenia."""
        return json.loads(bpm.run_module(self, "genrenet", str(self.model), path, f"{duration or 0:.3f}"))

    def _save(self, conn: sqlite3.Connection, track: sqlite3.Row, found: dict | None) -> None:
        import numpy as np

        sound, families = (np.array(found[k], "<f2").tobytes() if found else None for k in ("sound", "families"))
        with db.transaction(conn):      # warunek na ścieżkę jak w bpm._save
            conn.execute("INSERT OR REPLACE INTO track_sounds(track_id, mtime, version, sound, families, at) SELECT id, ?, ?, ?, ?, ? FROM tracks WHERE id = ? AND path = ?",
                         (track["mtime"], ANALYSIS_VERSION, sound, families, utcnow(), track["id"], track["path"]))

    def _loop(self) -> None:
        while not self._stop.is_set():
            wait = POLL
            try:
                with db.closing(db.connect(self.db_path)) as conn:
                    while not self._stop.is_set() and (rest := self.step(conn)) is not None:
                        self._wake.wait(rest)
                        self._wake.clear()
            except sqlite3.Error as exc:  # np. zajęta baza
                log.warning("Podpowiedzi gatunku przerwane: %s", exc)
            except Exception:
                log.exception("Podpowiedzi gatunku: błąd pętli")
                wait = 10 * POLL
            self._wake.wait(wait)
            self._wake.clear()
