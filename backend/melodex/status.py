"""Stan serwera w Ustawieniach: miejsce, pamięć, foldery, kontener separacji, aktualizacje i ostatnie błędy usługi.

Tylko odczyt i tanio: to, co bywa wolne (rozmiary katalogów, dysk sieciowy, drugi kontener), czyta osobny wątek, a żądanie
czeka na niego najwyżej WAIT. Czego nie da się odczytać (Windows, brak cgroup), tego nie ma: None, w panelu „brak danych”.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import backup, db, demo, processing, stems, update_api
from .config import VERSION, Settings
from .scanner import utcnow

GB, MB = 1024 ** 3, 1024 ** 2
WAIT = 0.05            # tyle najwyżej czeka odpowiedź na wątki z odczytami
SIZES_TTL = 60.0       # rozmiary katalogów i dostęp do folderów: najwyżej raz na minutę
STEMS_TTL = 5.0
STUCK = 10.0           # folder, który tyle nie odpowiada, uznajemy za niedostępny (np. zerwany udział sieciowy)
# Poniżej pierwszego progu ostrzeżenie, poniżej drugiego problem poważny (znacznik w menu).
DISK_SHARE, DISK_WARN = 0.10, 5 * GB     # 10% dysku, ale na dużym dysku nie więcej niż 5 GB
DB_SPARE = 256 * MB                      # aktualizacja najpierw kopiuje bazę, więc musi się zmieścić z zapasem
MEMORY_WARN, MEMORY_LOW = 0.10, 0.05     # część pamięci, którą można jeszcze zająć (bufory plików liczą się jako wolne)
CPU_WINDOW = 120.0     # średnia z dłuższego czasu nie mówi już nic o obciążeniu teraz
BACKUP_RE = re.compile(r"melodex-.+-\d{8}-\d{6}\.db")   # nazwy z install/update.sh
PROC, CGROUP = Path("/proc"), Path("/sys/fs/cgroup")


# --- błędy usługi --------------------------------------------------------------------

# Długości są ograniczone, żeby bardzo długie słowo nie zatrzymało zapisu dziennika.
_EMAIL = re.compile(r"[^\s@<>\"'(),;:=]{1,100}@[^\s@<>\"'(),;:]+")
_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s\"'<>]+", re.I)
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.]*\d)")
_IPV6 = re.compile(r"(?<![\w:])[0-9a-f:]{2,45}(?:%\w+)?(?![\w:])", re.I)
_SECRET = re.compile(r"([\w-]{0,40}(?:pass|pwd|has[łl]|token|secret|sekret|api[_-]?key|authorization|cookie|session)[\w-]{0,40}[\"']?\s*[:=]\s*)"
                     r"(?:(?:bearer|basic)\s+)?(?:\"[^\"]*\"|'[^']*'|[^\s,;&]+)", re.I)
_BEARER = re.compile(r"\b(bearer|basic)\s+[\w.~+/=-]{8,}", re.I)
_LONG = re.compile(r"(?<![\w-])(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[A-Za-z0-9_-]{32,}(?![\w-])")   # klucze i skróty bez nazwy


def redact(text: str, limit: int = 300) -> str:
    """Komunikat bez e-maili, haseł, tokenów i adresów; najpierw usuwanie, potem skracanie, żeby nie zostały ich kawałki."""
    def ipv6(m: re.Match) -> str:
        try:
            ipaddress.IPv6Address(m[0].partition("%")[0])
            return "[adres]"
        except ValueError:   # np. godzina 12:30:05
            return m[0]

    text = " ".join(text[:2000].split())
    text = _URL.sub("[adres]", text)
    text = _SECRET.sub(r"\1[ukryto]", text)
    text = _BEARER.sub(r"\1 [ukryto]", text)
    text = _EMAIL.sub("[e-mail]", text)
    text = _IPV6.sub(ipv6, _IPV4.sub("[adres]", text))
    text = _LONG.sub("[ukryto]", text)
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


class LogBuffer(logging.Handler):
    """Ostatnie ostrzeżenia i błędy w pamięci. Restart usługi zaczyna liczenie od nowa."""
    KEEP = 50

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self._entries: deque[dict] = deque(maxlen=self.KEEP)
        self._hours: dict[int, list[int]] = {}      # godzina -> [błędy, ostrzeżenia]

    def install(self) -> None:
        for name in ("melodex", "uvicorn.error"):   # uvicorn.error: wyjątki z obsługi żądań
            logger = logging.getLogger(name)
            if self not in logger.handlers:
                logger.addHandler(self)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = record.getMessage()
            if record.exc_info and record.exc_info[1] is not None:
                text = f"{text}: {type(record.exc_info[1]).__name__}: {record.exc_info[1]}"
            text, error = redact(text), record.levelno >= logging.ERROR
            hour = int(record.created // 3600)
            self._hours.setdefault(hour, [0, 0])[0 if error else 1] += 1
            for old in [h for h in self._hours if h <= hour - 24]:
                del self._hours[old]
            same = next((e for e in self._entries if e["message"] == text and e["error"] == error), None)
            if same:
                self._entries.remove(same)
            self._entries.append({"time": record.created, "error": error, "message": text, "count": same["count"] + 1 if same else 1})
        except Exception:
            self.handleError(record)
        self._pass_on(record)

    def _pass_on(self, record: logging.LogRecord) -> None:
        """Bez żadnej obsługi Python sam wypisuje ostrzeżenia (do dziennika systemd). Ten bufor nie może ich zabrać."""
        logger: logging.Logger | None = logging.getLogger(record.name)
        while logger:
            if any(h is not self for h in logger.handlers):
                return
            logger = logger.parent if logger.propagate else None
        if logging.lastResort and record.levelno >= logging.lastResort.level:
            logging.lastResort.handle(record)

    def clear(self) -> None:
        with self.lock:
            self._entries.clear()
            self._hours.clear()

    def snapshot(self, shown: int = 10) -> dict:
        now = time.time()
        with self.lock:
            hours = [n for h, n in self._hours.items() if h > now // 3600 - 24]
            last = [dict(e) for e in reversed(self._entries) if e["time"] > now - 86400][:shown]
        return {"errors": sum(e for e, _ in hours), "warnings": sum(w for _, w in hours),
                "last": [{"at": iso(e["time"]), "level": "error" if e["error"] else "warning", "count": e["count"], "message": e["message"]}
                         for e in last]}


LOG = LogBuffer()


# --- odczyty -------------------------------------------------------------------------

def iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Probe:
    """Wynik odczytu, który może trwać długo albo zawisnąć: liczy go osobny wątek, najwyżej jeden naraz."""

    def __init__(self, read: Callable[[], Any], ttl: float):
        self.read, self.ttl = read, ttl
        self.value: Any = None
        self._at: float | None = None
        self._started: float | None = None
        self._lock, self._done = threading.Lock(), threading.Event()

    def start(self) -> None:
        with self._lock:
            now = time.monotonic()
            if self._started is not None or (self._at is not None and now - self._at < self.ttl):
                return
            self._started = now
            self._done.clear()
        threading.Thread(target=self._run, name="melodex-status", daemon=True).start()

    def _run(self) -> None:
        try:
            value = self.read()
        except Exception:   # brak katalogu albo prawa, system bez gniazd Unix
            value = None
        with self._lock:
            self.value, self._at, self._started = value, time.monotonic(), None
            self._done.set()

    def wait(self, deadline: float) -> None:
        self._done.wait(max(0.0, deadline - time.monotonic()))

    @property
    def stuck(self) -> bool:
        started = self._started
        return started is not None and time.monotonic() - started > STUCK


def refresh(probes: list[Probe], wait: float = WAIT) -> None:
    deadline = time.monotonic() + wait
    for p in probes:
        p.start()
    for p in probes:
        p.wait(deadline)


def _number(path: Path, key: str | None = None) -> int | None:
    """Liczba z pliku jądra albo z wiersza „klucz liczba”; „max” i brak pliku to None."""
    try:
        text = path.read_text("ascii")
        if key is None:
            return int(text)
        return next(int(p[1]) for line in text.splitlines() if (p := line.replace(":", " ").split())[:1] == [key])
    except (OSError, ValueError, IndexError, StopIteration):
        return None


def memory() -> dict | None:
    """Pamięć kontenera. W LXC na Proxmoxie limit ustawia grupa nadrzędna, której z wnętrza nie widać (memory.max = „max”),
    a właściwe liczby podaje /proc/meminfo z lxcfs. Limit z cgroup wygrywa, gdy jest niższy: bez lxcfs meminfo opisuje hosta."""
    total, available = (_number(PROC / "meminfo", k) for k in ("MemTotal", "MemAvailable"))
    for limit, used, stat, cache in (("memory.max", "memory.current", "memory.stat", "inactive_file"),
                                     ("memory/memory.limit_in_bytes", "memory/memory.usage_in_bytes", "memory/memory.stat", "total_inactive_file")):
        cap, now = _number(CGROUP / limit), _number(CGROUP / used)
        if cap and now is not None and cap < (total * 1024 if total else 1 << 60):
            now = max(0, now - (_number(CGROUP / stat, cache) or 0))   # bufory plików jądro odda, gdy zabraknie pamięci
            return {"total": cap, "available": max(0, cap - now), "source": "cgroup"}
    if not total or available is None:
        return None
    return {"total": total * 1024, "available": available * 1024, "source": "meminfo"}


class CpuMeter:
    """Użycie procesora przez cały kontener między kolejnymi odczytami. Nie loadavg: w LXC to zwykle obciążenie hosta."""

    def __init__(self) -> None:
        self._lock, self._percent = threading.Lock(), None
        self._last = self._sample()

    @staticmethod
    def _sample() -> tuple[float, float] | None:
        used = _number(CGROUP / "cpu.stat", "usage_usec")
        if used is None and (ns := _number(CGROUP / "cpuacct" / "cpuacct.usage")) is not None:
            used = ns // 1000
        return None if used is None else (time.monotonic(), used / 1e6)

    def read(self) -> dict | None:
        """`percent` jest None, dopóki nie ma dwóch świeżych odczytów."""
        cpus = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
        with self._lock:
            now, last = self._sample(), self._last
            if now is None:
                return None
            if last is None or (passed := now[0] - last[0]) >= 1:
                self._last = now
                self._percent = round(min(100.0, max(0.0, 100 * (now[1] - last[1]) / (passed * cpus)))) if last and passed <= CPU_WINDOW else None
            return {"cpus": cpus, "percent": self._percent}


def folder_state(path: str) -> str:
    try:
        with os.scandir(path) as items:
            return "ok" if next(items, None) is not None else "empty"
    except (FileNotFoundError, NotADirectoryError):
        return "missing"
    except OSError:
        return "unreadable"


def _size(folder: Path) -> int:
    total = 0
    with os.scandir(folder) as items:
        for item in items:
            try:
                if item.is_file(follow_symlinks=False):
                    total += item.stat(follow_symlinks=False).st_size
            except OSError:   # usunięty w międzyczasie
                pass
    return total


def _backups(data: Path) -> dict:
    """Kopie bazy robi `update` przed każdą zmianą, a pełne kopie (backup.py) administrator i harmonogram."""
    folder, archives = data / "backups", backup.items(data)
    files = [p.stat() for p in folder.iterdir() if BACKUP_RE.fullmatch(p.name)] if folder.is_dir() else []
    dates = [iso(s.st_mtime) for s in files] + [x["created_at"] for x in archives]
    return {"bytes": sum(s.st_size for s in files) + sum(x["size"] for x in archives), "count": len(dates), "last": max(dates, default=None)}


def _gb(n: int) -> str:
    return (f"{n / GB:.1f} GB" if n >= GB else f"{n // MB} MB").replace(".", ",")


def problem(id: str, level: str, title: str, hint: str, target: str | None = None) -> dict:
    """`target`: pole `target` z web/js/views/settings-index.js, do którego prowadzi przycisk."""
    return {"id": id, "level": level, "title": title, "hint": hint, "target": target}


def failed_update(name: str, message: str) -> dict:
    return problem("update", "warn", f"Ostatnia aktualizacja {name} się nie udała",
                   f"{redact(str(message)).rstrip('.')}. Zobacz przebieg aktualizacji i spróbuj ponownie.", "update-log-toggle")


# --- całość --------------------------------------------------------------------------

class StatusService:
    def __init__(self, settings: Settings, state):
        self.settings, self.state = settings, state   # state: app.state z pozostałymi usługami
        self.started, self.started_at = time.monotonic(), utcnow()
        self.cpu = CpuMeter()
        data = settings.data_dir
        self.sizes = {
            "demo": Probe(lambda: state.demo.usage()["used_bytes"], SIZES_TTL),
            "pitch": Probe(self._pitch, SIZES_TTL),
            "covers": Probe(lambda: _size(settings.cover_cache), SIZES_TTL),
            "undo": Probe(lambda: _size(settings.data_dir / "cofanie"), SIZES_TTL),
            "backups": Probe(lambda: _backups(data), SIZES_TTL),
        }
        self.stems = Probe(self._stems, STEMS_TTL)
        self._folders: dict[str, Probe] = {}
        LOG.install()

    def _pitch(self) -> dict:
        folder = self.state.pitch.cache_dir   # administrator mógł wybrać inny dysk
        return {"bytes": self.state.pitch.usage()["used_bytes"] + self.state.pitch.kept_usage()["kept_bytes"], "own_disk": folder.stat().st_dev != self.settings.data_dir.stat().st_dev}

    def _stems(self) -> dict:
        client = self.state.stems
        if not client.installed:
            return {"state": "not_installed"}
        try:
            s = client.status()
        except (stems.Offline, stems.WorkerError):
            return {"state": "offline"}
        jobs, last = s.get("jobs") or {}, (s.get("update") or {}).get("last") or {}
        return {"state": "online", "version": s.get("version"), "active": bool(jobs.get("active")), "queued": jobs.get("queued"),
                "model_ready": (s.get("model") or {}).get("ready", True), "update_error": last.get("message") if last.get("state") == "error" else None,
                "updating": last.get("state") == "running"}

    # --- części ---------------------------------------------------------------------

    def folders(self, conn: sqlite3.Connection, others: tuple[Probe, ...] = (), wait: float = WAIT) -> list[dict]:
        """`state`: ok | empty | missing | unreadable | timeout | None (jeszcze nie wiadomo). `others` odświeża w tym samym czasie."""
        paths = [str(p) for p in db.get_setting(conn, "library_dirs", [])]
        probes = self._folders = {p: self._folders.get(p) or Probe(lambda p=p: folder_state(p), SIZES_TTL) for p in paths}
        refresh([*probes.values(), *others], wait)
        out = []
        for path, probe in probes.items():
            state, tracks = "timeout" if probe.stuck else probe.value, False
            if state == "empty":   # pusty punkt montowania wygląda tak samo jak nowy folder; różnią je utwory w bibliotece
                start = path.rstrip("/\\") + os.sep
                tracks = conn.execute("SELECT 1 FROM tracks WHERE path >= ? AND path < ? LIMIT 1", (start, start[:-1] + chr(ord(os.sep) + 1))).fetchone() is not None
            out.append({"path": path, "state": state, "lost": tracks or state in ("missing", "unreadable", "timeout")})
        return out

    def disk(self) -> dict | None:
        try:
            d = shutil.disk_usage(self.settings.data_dir)
        except OSError:
            return None
        return {"total": d.total, "used": d.used, "free": d.free}

    def database(self) -> int | None:
        path = self.settings.db_path
        try:
            wal = path.with_name(path.name + "-wal")
            return path.stat().st_size + (wal.stat().st_size if wal.exists() else 0)
        except OSError:
            return None

    # --- problemy -------------------------------------------------------------------

    def vital(self, disk: dict | None, ram: dict | None, folders: list[dict], sizes: dict | None = None) -> list[dict]:
        """Problemy, które mogą być poważne. Bez rozmiarów katalogów, bo pyta o nie też znacznik w menu."""
        out = []
        for f in folders:
            if f["lost"]:
                why = {"empty": "jest pusty, choć w bibliotece są z niego utwory", "missing": "nie istnieje",
                       "unreadable": "nie daje się odczytać", "timeout": "nie odpowiada"}[f["state"]]
                out.append(problem("folder", "error", f"Folder z muzyką {f['path']} {why}",
                                   "Sprawdź, czy dysk z muzyką działa i jest zamontowany w kontenerze, a potem uruchom skanowanie.", "add-folder"))
        if not folders:
            out.append(problem("no_folder", "warn", "Nie wybrano żadnego folderu z muzyką", "Dodaj folder, z którego Melodex ma brać utwory.", "add-folder"))
        if disk:
            low = max(demo.MIN_FREE, (self.database() or 0) + DB_SPARE)   # poniżej: bez nowych dem i bez miejsca na kopię bazy
            warn = max(2 * low, min(DISK_SHARE * disk["total"], DISK_WARN))
            if disk["free"] < warn:
                hint, target = "Powiększ dysk kontenera na hoście Proxmox.", None
                caches = {k: v for k, v in (sizes or {}).items() if k in ("demo", "pitch") and v and v > 200 * MB}
                if caches:
                    top = max(caches, key=caches.get)
                    what, target = {"demo": ("dema", "demo-limit"), "pitch": ("pliki tonacji", "pitch-limit")}[top]
                    hint = f"Zmniejsz limit miejsca na {what} (zajmują {_gb(caches[top])}) albo powiększ dysk kontenera na hoście Proxmox."
                level = "error" if disk["free"] < low else "warn"
                out.append(problem("disk", level, f"{'Kończy się miejsce' if level == 'error' else 'Mało miejsca'} na dysku: wolne {_gb(disk['free'])} z {_gb(disk['total'])}", hint, target))
        if ram and ram["available"] < MEMORY_WARN * ram["total"]:
            level = "error" if ram["available"] < MEMORY_LOW * ram["total"] else "warn"
            out.append(problem("memory", level, f"{'Brakuje' if level == 'error' else 'Mało wolnej'} pamięci: wolne {_gb(ram['available'])} z {_gb(ram['total'])}",
                               "Jeśli to się powtarza, zwiększ pamięć RAM kontenera na hoście Proxmox."))
        return out

    def alert(self, conn: sqlite3.Connection) -> bool:
        """Czy jest poważny problem: znacznik przy „Ustawieniach”, sprawdzany przy zwykłym odświeżeniu sesji administratora."""
        self.cpu.read()   # świeży punkt odniesienia, gdy ktoś zaraz otworzy kartę
        return any(p["level"] == "error" for p in self.vital(self.disk(), memory(), self.folders(conn)))

    def serious(self, conn: sqlite3.Connection) -> tuple[dict[str, dict], set[str]]:
        """Dla powiadomień (notices.py): {klucz: problem}, czyli problemy poważne i nieudane aktualizacje, oraz klucze, o których teraz
        nic nie wiadomo. Woła to osobny wątek, więc na wolny folder można poczekać, aż będzie jasne, że nie odpowiada."""
        folders, disk, ram = self.folders(conn, (self.stems,), STUCK + 1), self.disk(), memory()
        found = {p["id"]: p for p in self.vital(disk, ram, []) if p["level"] == "error"}
        found |= {f"folder:{f['path']}": p for f in folders if f["lost"] for p in self.vital(None, None, [f])}
        unknown = {f"folder:{f['path']}" for f in folders if f["state"] is None}
        unknown |= {key for key, value in (("disk", disk), ("memory", ram)) if value is None}
        update, worker = update_api.last() or {}, self.stems.value or {"state": "offline"}
        for key, name, message, busy in (("melodex", "Melodexa", update.get("message") if update.get("state") == "error" else None, update.get("state") == "running"),
                                         ("stems", "kontenera separacji", worker.get("update_error"), worker["state"] == "offline" or worker.get("updating"))):
            if message:
                found[f"update:{key}"] = failed_update(name, message)
            elif busy:
                unknown.add(f"update:{key}")
        return found, unknown

    def snapshot(self, conn: sqlite3.Connection) -> dict:
        app, on = self.state, processing.features(conn)
        folders = self.folders(conn, (*self.sizes.values(), self.stems))
        disk, ram = self.disk(), memory()
        pitch, backups = self.sizes["pitch"].value or {}, self.sizes["backups"].value or {}
        sizes = {"demo": self.sizes["demo"].value, "pitch": pitch.get("bytes"), "covers": self.sizes["covers"].value, "undo": self.sizes["undo"].value, "backups": backups.get("bytes")}
        worker = {"enabled": on["stems"] or on["lyrics"], "state": None, "version": None, "active": None, "queued": None, **(self.stems.value or {})}
        ready, stems_update = worker.pop("model_ready", True), worker.pop("update_error", None)
        worker.pop("updating", None)
        scan, update, journal = app.scanner.state.snapshot(), update_api.last(), LOG.snapshot()
        scan = {k: scan[k] for k in ("running", "processed", "total", "last_scan", "last_error")}
        scan["last_error"] = scan["last_error"] and redact(scan["last_error"])
        if update:
            update = {**update, "message": redact(str(update["message"]))}

        found = self.vital(disk, ram, folders, {**sizes, "pitch": None if pitch.get("own_disk") else sizes["pitch"]})
        if worker["enabled"] and worker["state"] == "offline":
            found.append(problem("stems", "warn", "Kontener separacji nie odpowiada",
                                 "Uruchom go na hoście Proxmox. Jeśli go nie używasz, wyłącz separację i rozpoznawanie tekstu.", "stems-enabled"))
        elif on["stems"] and not ready:
            found.append(problem("stems_model", "warn", "Separacja nie działa, bo jej model nie jest pobrany",
                                 "Polecenie naprawy jest na karcie separacji.", "stems-access"))
        for name, message in (("Melodexa", update["message"] if update and update["state"] == "error" else None), ("kontenera separacji", stems_update)):
            if message:
                found.append(failed_update(name, message))
        if scan["last_error"] and not scan["running"] and not any(f["lost"] for f in folders):
            found.append(problem("scan", "warn", "Ostatnie skanowanie biblioteki się nie udało", f"{scan['last_error'].rstrip('.')}. Uruchom je jeszcze raz.", "scan-now"))
        if journal["errors"]:
            found.append(problem("errors", "warn", f"Błędy usługi z ostatniej doby: {journal['errors']}",
                                 "Szczegóły są na dole tej karty. Pełny dziennik pokaże w konsoli kontenera „journalctl -u melodex”."))
        found.sort(key=lambda p: p["level"] != "error")

        run = db.get_setting(conn, "processing_run")
        count = lambda key: sum((run.get(key) or {}).values())  # noqa: E731
        with app.pitch._lock:
            pitches = app.pitch._pending()
        with app.demo._cond:
            demos = sum(j.status in ("queued", "processing") for j in app.demo._jobs.values())
        demos += len(app.demo_variants._active())
        return {
            "ok": not found, "problems": found,
            "version": VERSION, "commit": update_api.commit(), "started_at": self.started_at, "uptime": round(time.monotonic() - self.started),
            "cpu": self.cpu.read(), "memory": ram, "disk": disk, "sizes": sizes, "pitch_own_disk": pitch.get("own_disk"),
            "database": {"bytes": self.database(), "backups": backups.get("count"), "last_backup": backups.get("last")},
            "folders": [{"path": f["path"], "state": f["state"]} for f in folders],
            "stems": worker, "scan": scan, "update": update,
            "queues": {"pitch": pitches, "demo": demos,
                       "lyrics": conn.execute("SELECT COUNT(*) FROM asr_jobs WHERE state='waiting'").fetchone()[0]},
            "processing": {"run": run and {"source": run["source"], "started": run["started"], "done": count("done"), "failed": count("failed")},
                           "next": db.get_setting(conn, "processing_next")},
            "log": journal,
        }
