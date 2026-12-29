"""Transpozycja (zmiana tonacji bez zmiany tempa) — zadania w tle z postępem i cache. Decyzja D19.

Render: ffmpeg + rubberband (wysoka jakość, zachowuje tempo); gdy filtra brak — asetrate+atempo.
FLAC/WAV zostają bezstratne (FLAC), reszta -> MP3 w bitrate źródła (128–320 kb/s).
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import threading
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

log = logging.getLogger(__name__)

MIN_SEMITONES, MAX_SEMITONES = -12, 12
MAX_PENDING = 4               # publiczne API: ograniczamy kolejkę, żeby nie dało się „zalać” CPU
MAX_DURATION = 3 * 3600       # dłuższych plików nie transponujemy
RENDER_TIMEOUT = 30 * 60      # minimum; długie pliki dostają 0,5 × czas trwania (pomiar: ~0,09 ×)
CACHE_DIRNAME = "melodex-tonacje"   # własny podfolder w miejscu wybranym w ustawieniach; skaner go pomija
# Sprzątamy i przenosimy wyłącznie pliki o naszych nazwach: wybrany folder może należeć do użytkownika.
KEPT_LIMIT_MB = 4096
FILE_RE = re.compile(r"\d+_-?\d+_[+-]\d{1,2}(_[a-z0-9-]+)?\.(mp3|flac)")   # z końcówką: miksy (mixes.py)
TEMP_RE = re.compile(FILE_RE.pattern + r"\.(part|move|mix)")     # mix: źródło z kontenera separacji (mixes.py)


def _has_rubberband() -> bool:
    try:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return " rubberband " in out


def _has_video(path: str) -> bool:
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=index",
                              "-of", "csv=p=0", path], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(out.strip())


def audio_filter(semitones: int, sample_rate: int | None, rubberband: bool) -> str:
    ratio = 2 ** (semitones / 12)
    if rubberband:
        return f"rubberband=pitch={ratio:.6f}:pitchq=quality:formant=preserved"
    sr = sample_rate or 44100
    # Zapas: przyspieszenie próbkowania zmienia wysokość i tempo; atempo przywraca tempo (0.5–2.0 na stopień).
    tempo = 1 / ratio
    chain = [f"asetrate={sr * ratio:.0f}", f"aresample={sr}"]
    while tempo < 0.5:
        chain.append("atempo=0.5"); tempo /= 0.5
    while tempo > 2.0:
        chain.append("atempo=2.0"); tempo /= 2.0
    chain.append(f"atempo={tempo:.6f}")
    return ",".join(chain)


def output_ext(fmt: str) -> str:
    return "flac" if fmt in ("flac", "wav") else "mp3"


def label(semitones: int) -> str:
    """+2 -> '+2 półtony', -1 -> '−1 półton', 5 -> '+5 półtonów' (polska odmiana)."""
    n = abs(semitones)
    word = "półton" if n == 1 else ("półtony" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "półtonów")
    return f"{'+' if semitones > 0 else '−'}{n} {word}"


@dataclass
class Job:
    key: str
    track_id: int
    semitones: int
    out_path: Path
    status: str = "queued"          # queued | processing | ready | error
    progress: float = 0.0
    error: str | None = None
    created: float = field(default_factory=time.time)


class PitchService:
    def __init__(self, cache_dir: Path, cache_limit_mb: int = 2048):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_limit = cache_limit_mb * 1024 * 1024
        self.precious: re.Pattern | None = None     # pliki, których ponowne zrobienie bywa drogie, po nazwie
        self.kept: re.Pattern | None = None         # pliki z osobnym limitem miejsca (wersje bez niepożądanych treści): ani one, ani zwykłe tonacje nie wypychają się nawzajem
        self.kept_limit = KEPT_LIMIT_MB * 1024 * 1024
        self.rubberband = _has_rubberband()
        _drop_temp(self.cache_dir)
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._moving = 0              # ile przenosin plików trwa (najwyżej jedne, poza startem usługi)
        self._slot = threading.Semaphore(1)  # 1 render naraz (kontener ma zwykle 2 rdzenie)
        log.info("Transpozycja: %s", "rubberband" if self.rubberband else "asetrate+atempo (brak rubberband)")

    @staticmethod
    def _key(track: dict, semitones: int, suffix: str = "") -> str:
        return f"{track['id']}_{int(track['mtime'])}_{semitones:+d}{suffix}"

    def path_for(self, track: dict, semitones: int, suffix: str = "", ext: str | None = None) -> Path:
        return self.cache_dir / f"{self._key(track, semitones, suffix)}.{ext or output_ext(track['format'])}"

    def status(self, track: dict, semitones: int, suffix: str = "", ext: str | None = None) -> Job | None:
        key = self._key(track, semitones, suffix)
        with self._lock:
            job = self._jobs.get(key)
        if job:
            return job
        path = self.path_for(track, semitones, suffix, ext)
        if path.is_file():  # z cache po restarcie usługi
            return Job(key, track["id"], semitones, path, status="ready", progress=1.0)
        return None

    def list_for(self, track: dict) -> list[Job]:
        """Gotowe i przygotowywane tonacje utworu, od najwyższej. Nieudanych nie pokazujemy."""
        found: dict[int, Job] = {}
        for n in range(MIN_SEMITONES, MAX_SEMITONES + 1):
            job = self.status(track, n) if n else None
            if job and job.status != "error":
                found[n] = job
        return [found[n] for n in sorted(found, reverse=True)]

    @staticmethod
    def touch(job: Job) -> None:
        """Odsłuch lub pobranie = „ostatnio używany”, więc sprzątanie cache usunie ten plik później."""
        try:
            os.utime(job.out_path)
        except OSError:
            pass

    def request(self, track: dict, semitones: int, suffix: str = "", ext: str | None = None, render: Callable[[Job, Path], None] | None = None) -> Job:
        """Zwraca istniejące zadanie/plik albo kolejkuje nowe. TooBusy przy pełnej kolejce. `render` zapisuje plik inny niż sama zmiana tonacji."""
        existing = self.status(track, semitones, suffix, ext)
        if existing and existing.status != "error":
            if existing.status == "ready":
                self.touch(existing)
            return existing
        key = self._key(track, semitones, suffix)
        with self._lock:
            if self._pending() >= MAX_PENDING:
                raise TooBusy()
            job = Job(key, track["id"], semitones, self.path_for(track, semitones, suffix, ext))
            self._jobs[key] = job
        threading.Thread(target=self._run, args=(job, dict(track), render), name=f"pitch-{key}", daemon=True).start()
        return job

    def _run(self, job: Job, track: dict, render: Callable[[Job, Path], None] | None) -> None:
        with self._slot:
            job.status = "processing"
            tmp = job.out_path.with_suffix(job.out_path.suffix + ".part")
            try:
                if render:
                    render(job, tmp)
                else:
                    self._render(job, track, tmp)
                os.replace(tmp, job.out_path)
                job.progress, job.status = 1.0, "ready"
                self._cleanup(keep=job.out_path)
            except Exception as exc:
                log.warning("Transpozycja %s nieudana: %s", job.key, exc)
                job.error = str(exc) if isinstance(exc, Failed) else "Nie udało się przetworzyć utworu"
                job.status = "error"
                tmp.unlink(missing_ok=True)
            finally:
                with self._lock:  # gotowe zadania nie muszą wisieć w pamięci — plik jest w cache
                    if job.status == "ready":
                        self._jobs.pop(job.key, None)

    def _render(self, job: Job, track: dict, tmp: Path) -> None:
        ext = output_ext(track["format"])
        codec = ["-c:a", "flac"] if ext == "flac" else [
            "-c:a", "libmp3lame", "-b:a", f"{min(320, max(128, track.get('bitrate') or 192))}k"]
        # Okładkę kopiujemy tylko, gdy jest w pliku — opcje dla nieistniejącego strumienia wideo bywają błędem.
        cover = ["-map", "0:v:0", "-c:v", "copy", "-disposition:v:0", "attached_pic"] if _has_video(track["path"]) else []
        cmd = [
            "ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", track["path"],
            "-map", "0:a:0", *cover,
            "-af", audio_filter(job.semitones, track.get("sample_rate"), self.rubberband),
            *codec, "-map_metadata", "0",
            "-metadata", f"title={track['title']} ({label(job.semitones)})",
            "-progress", "pipe:1", "-f", "flac" if ext == "flac" else "mp3", str(tmp),
        ]
        self.run_ffmpeg(job, track, cmd)

    @staticmethod
    def run_ffmpeg(job: Job, track: dict, cmd: list[str], feed: Iterator[bytes] | None = None) -> None:
        """Uruchamia `cmd` z „-progress pipe:1” i przekazuje postęp do zadania. `feed` trafia na wejście, dopóki ffmpeg czyta."""
        duration = track.get("duration") or 0
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE if feed else None, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if feed:
            threading.Thread(target=_pour, args=(feed, proc.stdin.buffer), name=f"feed-{job.key}", daemon=True).start()
        deadline = time.monotonic() + max(RENDER_TIMEOUT, duration * 0.5)
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.startswith("out_time_us=") and duration:
                try:
                    job.progress = min(0.99, int(line.split("=", 1)[1]) / 1e6 / duration)
                except ValueError:
                    pass
            if time.monotonic() > deadline:
                proc.kill()
                raise RuntimeError("przekroczono limit czasu")
        err = proc.stderr.read() if proc.stderr else ""
        if proc.wait() != 0:
            raise RuntimeError(err.strip()[:300] or f"ffmpeg kod {proc.returncode}")

    # --- miejsce i limit -----------------------------------------------------------------

    def _pending(self) -> int:
        return sum(1 for j in self._jobs.values() if j.status in ("queued", "processing"))

    @staticmethod
    def _files(folder: Path) -> list[tuple[Path, os.stat_result]]:
        """Nasze gotowe pliki, od najdawniej używanego. Folder niedostępny = brak plików."""
        found = []
        try:
            for p in folder.iterdir():
                if FILE_RE.fullmatch(p.name):
                    try:
                        found.append((p, p.stat()))
                    except OSError:  # usunięty w międzyczasie
                        pass
        except OSError:
            return []
        return sorted(found, key=lambda x: x[1].st_mtime)

    def _group(self, kept: bool) -> list[tuple[Path, os.stat_result]]:
        return [f for f in self._files(self.cache_dir) if bool(self.kept and self.kept.match(f[0].name)) == kept]

    def kept_usage(self) -> dict:
        files = self._group(True)
        return {"kept_files": len(files), "kept_bytes": sum(st.st_size for _, st in files), "kept_limit_mb": self.kept_limit // (1024 * 1024)}

    def usage(self) -> dict:
        files = self._group(False)
        try:
            free = shutil.disk_usage(self.cache_dir).free
        except OSError:
            free = None
        return {"files": len(files), "used_bytes": sum(st.st_size for _, st in files),
                "free_bytes": free, "moving": self._moving > 0}

    def set_limit(self, limit_mb: int, kept_mb: int | None = None) -> None:
        self.cache_limit = limit_mb * 1024 * 1024
        if kept_mb is not None:
            self.kept_limit = kept_mb * 1024 * 1024
        if not self._moving:  # w trakcie przenosin posprząta ich koniec
            self._cleanup()

    def use_dir(self, new: Path) -> None:
        """Od teraz zapisuje w `new`, a gotowe pliki przenosi w tle. Busy, gdy trwa render lub przenoszenie."""
        with self._lock:
            if new == self.cache_dir:
                return
            if self._pending() or self._moving:
                raise Busy()
            check_writable(new)
            old, self.cache_dir = self.cache_dir, new
            self._jobs.clear()  # zostały tylko nieudane zadania ze ścieżkami w starym folderze
        self.adopt(old)

    def making(self, track: dict, name: re.Pattern) -> bool:
        """Czy powstaje właśnie plik tego utworu, którego nazwa pasuje do `name`."""
        with self._lock:
            return any(j.track_id == track["id"] and j.status in ("queued", "processing") and name.search(j.out_path.name) for j in self._jobs.values())

    def discard(self, track: dict, name: re.Pattern) -> bool:
        """Usuwa gotowe pliki tego utworu, których nazwa pasuje do `name`. Następny odsłuch zrobi je od nowa. True, gdy jakieś były."""
        start = self._key(track, 0).removesuffix("+0")
        return any([_discard(p) for p, _ in self._files(self.cache_dir) if p.name.startswith(start) and name.search(p.name)])

    def adopt(self, old: Path) -> None:
        """Przenosi w tle pliki z poprzedniego folderu (także dokończenie po restarcie usługi)."""
        if old == self.cache_dir or not old.is_dir():
            return
        with self._lock:
            self._moving += 1
        threading.Thread(target=self._move, args=(old, self.cache_dir), name="pitch-move", daemon=True).start()

    def _move(self, old: Path, new: Path) -> None:
        room = {True: self.kept_limit, False: self.cache_limit}
        try:
            for src, st in reversed(self._files(old)):  # najpierw ostatnio używane
                dst = new / src.name
                tmp = new / f"{src.name}.move"
                kept = bool(self.kept and self.kept.match(src.name))
                try:
                    if st.st_size <= room[kept] and not dst.exists():
                        shutil.copyfile(src, tmp)
                        os.utime(tmp, (st.st_atime, st.st_mtime))
                        os.replace(tmp, dst)
                        room[kept] -= st.st_size
                except OSError as exc:  # to tylko cache: plik, który się nie zmieścił, można zrobić ponownie
                    log.warning("Nie przeniesiono %s: %s", src.name, exc)
                    _discard(tmp)
                _discard(src)
            _drop_temp(old)
            if old.name == CACHE_DIRNAME:
                try:
                    old.rmdir()  # tylko nasz podfolder i tylko pusty
                except OSError:
                    pass
        finally:
            with self._lock:
                self._moving -= 1
            self._cleanup()

    def _cleanup(self, keep: Path | None = None) -> None:
        """Usuwa najdawniej używane pliki, gdy cache przekroczy limit. `keep` (świeży render) zostaje zawsze.
        Pliki `precious` idą na koniec, dopóki zajmują najwyżej połowę limitu: inaczej wypchnęłyby każdą zwykłą tonację."""
        self._trim(self._group(True), self.kept_limit, keep)
        self._trim(self._group(False), self.cache_limit, keep)

    def _trim(self, files: list[tuple[Path, os.stat_result]], limit: int, keep: Path | None) -> None:
        total, room, last = sum(st.st_size for _, st in files), limit / 2, set()
        for p, st in reversed(files):
            if self.precious and self.precious.search(p.name) and (room := room - st.st_size) >= 0:
                last.add(p)
        for p, st in sorted(files, key=lambda f: f[0] in last):
            if total <= limit:
                break
            if p != keep and _discard(p):
                total -= st.st_size


def _pour(feed: Iterator[bytes], pipe) -> None:
    try:
        for data in feed:
            pipe.write(data)
    except (OSError, ValueError):   # ffmpeg skończył
        pass
    finally:
        with suppress(OSError, ValueError):
            pipe.close()


def _discard(p: Path) -> bool:
    try:
        p.unlink(missing_ok=True)
        return True
    except OSError as exc:
        log.warning("Nie usunięto %s: %s", p, exc)
        return False


def _drop_temp(folder: Path) -> None:
    """Resztki po przerwanym renderze lub przenoszeniu."""
    try:
        for p in folder.iterdir():
            if TEMP_RE.fullmatch(p.name):
                _discard(p)
    except OSError:
        pass


def check_writable(folder: Path) -> None:
    """Tworzy folder i sprawdza zapis prawdziwym plikiem; OSError, gdy się nie da."""
    folder.mkdir(exist_ok=True)
    probe = folder / ".melodex-zapis"
    probe.write_bytes(b"ok")
    probe.unlink()


class Failed(Exception):
    """Nieudany render z powodem, który można pokazać człowiekowi."""


class Busy(Exception):
    pass


class TooBusy(Exception):
    pass


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None
