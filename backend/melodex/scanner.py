"""Przyrostowe skanowanie folderów biblioteki w wątku tła."""
from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path

from . import db, metadata
from .config import AUDIO_EXTENSIONS, SKIP_DIRS, Settings
from .text import fold, main_artist, song_key

log = logging.getLogger(__name__)

BATCH = 50


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class ScanState:
    running: bool = False
    processed: int = 0
    total: int = 0
    added: int = 0
    updated: int = 0
    removed: int = 0
    errors: int = 0
    last_scan: str | None = None
    last_error: str | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def snapshot(self) -> dict:
        # Nie asdict(): ono robi deepcopy wszystkich pól, a threading.Lock się nie kopiuje (TypeError).
        with self._lock:
            return {f.name: getattr(self, f.name) for f in fields(self) if f.name != "_lock"}


def iter_audio_files(dirs: list[Path]):
    seen: set[str] = set()
    for root in dirs:
        if not root.is_dir():
            log.warning("Folder biblioteki nie istnieje: %s", root)
            continue
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
            for name in sorted(filenames):
                if name.startswith(".") or os.path.splitext(name)[1].lower() not in AUDIO_EXTENSIONS:
                    continue
                full = os.path.join(dirpath, name)
                if full not in seen:  # foldery mogą się zagnieżdżać
                    seen.add(full)
                    yield Path(full)


class Scanner:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.state = ScanState()
        self._run_lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()

    # --- API publiczne -------------------------------------------------------
    def start_async(self) -> bool:
        """Uruchamia skan w tle. False, gdy skan już trwa."""
        if not self._run_lock.acquire(blocking=False):
            return False
        with self.state._lock:
            self.state.running = True  # ustawione od razu, żeby GET /api/scan nie „mrugał”
        threading.Thread(target=self._run_locked, name="melodex-scan", daemon=True).start()
        return True

    def scan_blocking(self) -> None:
        with self._run_lock:
            self._scan()

    def start_scheduler(self) -> None:
        threading.Thread(target=self._schedule_loop, name="melodex-scheduler", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def reschedule(self) -> None:
        self._wake.set()

    # --- wnętrzności ---------------------------------------------------------
    def _run_locked(self) -> None:
        try:
            self._scan()
        finally:
            self._run_lock.release()

    def _schedule_loop(self) -> None:
        while not self._stop.is_set():
            with db.closing(db.connect(self.settings.db_path)) as conn:
                interval = db.get_setting(conn, "scan_interval", self.settings.default_scan_interval)
            timeout = interval * 60 if interval else None
            woke = self._wake.wait(timeout)
            self._wake.clear()
            if self._stop.is_set():
                return
            if not woke:  # minął interwał (a nie zmiana ustawień)
                self.start_async()

    def _scan(self) -> None:
        st = self.state
        with st._lock:
            st.running, st.processed, st.total = True, 0, 0
            st.added = st.updated = st.removed = st.errors = 0
            st.last_error = None
        started = time.monotonic()
        try:
            with db.closing(db.connect(self.settings.db_path)) as conn:
                dirs = [Path(p) for p in db.get_setting(conn, "library_dirs", [])]
                files = list(iter_audio_files(dirs))
                with st._lock:
                    st.total = len(files)

                known = {r["path"]: (r["id"], r["mtime"], r["size"])
                         for r in conn.execute("SELECT id, path, mtime, size FROM tracks")}
                reparse = db.get_setting(conn, "parser_version") != metadata.PARSER_VERSION
                if reparse:
                    log.info("Nowa wersja parsera (%s) — ponowny odczyt metadanych", metadata.PARSER_VERSION)
                present: set[str] = set()
                pending: list[tuple] = []

                for path in files:
                    key = str(path)
                    present.add(key)
                    try:
                        stt = path.stat()
                    except OSError:
                        self._bump("errors")
                        continue
                    prev = known.get(key)
                    if not reparse and prev and prev[1] == stt.st_mtime and prev[2] == stt.st_size:
                        self._bump("processed")
                        continue
                    try:
                        meta = metadata.read(path)
                    except Exception as exc:
                        log.exception("Błąd odczytu %s", path)
                        with st._lock:
                            st.errors += 1
                            st.last_error = f"{path.name}: {exc}"
                        self._bump("processed")
                        continue
                    pending.append((prev[0] if prev else None, path, stt, meta))
                    if len(pending) >= BATCH:
                        self._flush(conn, pending)
                    self._bump("processed")
                self._flush(conn, pending)

                # Folder skonfigurowany, ale niedostępny (np. odmontowany udział): NIE kasujemy
                # jego utworów, bo stracilibyśmy liczniki. Usunięty z ustawień -> kasujemy.
                missing = [d for d in dirs if not d.is_dir()]
                if missing:
                    with st._lock:
                        st.last_error = "Niedostępne foldery: " + ", ".join(map(str, missing))

                def is_gone(p: str) -> bool:
                    if p in present:
                        return False
                    return not any(p.startswith(str(m).rstrip("/") + "/") for m in missing)

                gone = [(tid,) for p, (tid, _, _) in known.items() if is_gone(p)]
                if gone:
                    with db.transaction(conn):
                        conn.executemany("DELETE FROM tracks WHERE id=?", gone)
                        conn.executemany("DELETE FROM tracks_fts WHERE rowid=?", gone)
                    with st._lock:
                        st.removed = len(gone)
                if reparse:
                    db.set_setting(conn, "parser_version", metadata.PARSER_VERSION)
            log.info("Skan zakończony w %.1fs: %s", time.monotonic() - started, self.state.snapshot())
        except Exception as exc:
            log.exception("Skan przerwany")
            with st._lock:
                st.last_error = str(exc)
        finally:
            with st._lock:
                st.running = False
                st.last_scan = utcnow()

    def _bump(self, attr: str) -> None:
        with self.state._lock:
            setattr(self.state, attr, getattr(self.state, attr) + 1)

    def _flush(self, conn, pending: list[tuple]) -> None:
        if not pending:
            return
        added = updated = 0
        now = utcnow()
        with db.transaction(conn):
            for track_id, path, stt, m in pending:
                values = dict(
                    path=str(path), mtime=stt.st_mtime, size=stt.st_size, title=m.title,
                    artist=m.artist, album=m.album, genre=m.genre, year=m.year,
                    track_no=m.track_no, duration=m.duration, bitrate=m.bitrate,
                    sample_rate=m.sample_rate, format=path.suffix.lower().lstrip("."),
                    has_cover=int(m.has_cover), sort_title=fold(m.title), sort_artist=fold(m.artist),
                    main_artist=main_artist(m.artist),
                    folder=str(path.parent),
                    song_key=song_key(m.title),
                )
                if track_id is None:
                    values["added_at"] = now
                    cols = ", ".join(values)
                    marks = ", ".join(f":{k}" for k in values)
                    track_id = conn.execute(f"INSERT INTO tracks({cols}) VALUES({marks})", values).lastrowid
                    added += 1
                else:
                    sets = ", ".join(f"{k}=:{k}" for k in values)
                    conn.execute(f"UPDATE tracks SET {sets} WHERE id=:id", {**values, "id": track_id})
                    conn.execute("DELETE FROM tracks_fts WHERE rowid=?", (track_id,))
                    updated += 1
                conn.execute(
                    "INSERT INTO tracks_fts(rowid, title, artist, album, filename) VALUES(?,?,?,?,?)",
                    (track_id, fold(m.title), fold(m.artist), fold(m.album), fold(path.stem)),
                )
        with self.state._lock:
            self.state.added += added
            self.state.updated += updated
        pending.clear()
