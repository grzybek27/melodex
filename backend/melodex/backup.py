"""Kopia zapasowa z panelu: baza (konta, zdjęcia profilowe, listy, liczniki, ustawienia) i przesłane okładki w jednym pliku ZIP z manifestem.

Bez muzyki, dem, tonacji, okładek z plików i ścieżek: to da się odtworzyć. Kopie bazy sprzed aktualizacji robi osobno
install/update.sh (<dane>/backups, *.db); te tutaj leżą w <dane>/archives i żadna strona nie sprząta plików drugiej.

Przywracanie nie podmienia bazy pod działającą usługą. Skaner i wątki tła trzymają w pamięci identyfikatory utworów
i ustawienia, więc po podmianie zapisywałyby wyniki do cudzych wierszy. Dlatego request() tylko sprawdza kopię
i przygotowuje plik, usługa startuje od nowa, a apply() na samym początku startu, gdy nikt jeszcze nie pisze:
  ready → copy (kopia obecnego stanu, razem z ostatnimi zapisami) → swap (podmiana jedną transakcją SQLite) → finish().
Etap jest zapisany w job.json. Każdy wykonuje się najwyżej raz, więc awaria nie zapętla startu: przed `swap` baza jest
nietknięta, a w trakcie `swap` wraca poprzednia. To, czy podmiana doszła do skutku, mówi znacznik MARK w samej bazie.
"""
from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import stat
import sys
import threading
import time
import zipfile
import zlib
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from . import accounts, db, processing
from .config import VERSION, Settings, is_within

log = logging.getLogger(__name__)

SETTING, STATE, MARK = "backup", "backup_state", "restore_mark"
DEFAULTS = {"enabled": True, "at": "03:00", "keep": 7}   # przed automatyczną aktualizacją o 4:00
KEEP_MAX = 60
MANUAL_MAX = 20               # ręcznych nie kasujemy same z siebie, tylko prosimy o porządek
KEEP_BEFORE = 5               # sprzed przywrócenia: zostają najnowsze
KINDS = {"reczna": "manual", "nocna": "nightly", "przed": "before_restore"}
NAME = re.compile(r"melodex-[0-9A-Za-z.]{1,20}-(\d{8}-\d{6})-(reczna|nocna|przed)\.zip")
UPLOAD = "upload"             # zamiast nazwy: plik przysłany z komputera

FORMAT, MANIFEST, DATABASE = 1, "manifest.json", "melodex.db"
MB = 1024 * 1024
MAX_ARCHIVE, MAX_DATABASE, MAX_MANIFEST, MAX_COVER = 1024 * MB, 4096 * MB, 8 * MB, 10 * MB
RESERVE = 100 * MB            # tyle ma zostać wolne po każdej operacji
CHUNK = MB
BUSY_SECONDS = 60
JOB_SECONDS = 15 * 60         # starszego zlecenia nie wykonujemy, np. po dniu z wyłączonym serwerem
UPLOAD_SECONDS = 3600
RETRY = timedelta(hours=1)    # po nieudanej nocnej
TICK, START_DELAY = 30.0, 60.0
TIME = "%Y-%m-%dT%H:%M:%S"

REQUIRED = frozenset({"tracks", "settings", "users", "sessions", "password_resets", "favorites", "lists", "list_items", "gone_tracks"})
_NAME = r"(?:\d{1,16}|w)-[0-9a-f]{16}"                      # nazwy z edits.store_cover(), „w” to okładka wspólna
_COVER = re.compile(_NAME, re.ASCII)
_COVER_ENTRY = re.compile(rf"covers/({_NAME}\.jpg)", re.ASCII)
_HASH = re.compile(r"pbkdf2_sha256\$[1-9]\d{0,6}\$(?:[0-9a-f]{2})+\$[0-9a-f]{64}")
BAD = "To nie jest poprawna kopia zapasowa Melodexa albo plik jest uszkodzony"
NEWER = "Kopia pochodzi z nowszej wersji Melodexa. Najpierw zaktualizuj Melodexa"


class BackupError(Exception):
    """Komunikat dla administratora."""


class Busy(BackupError):
    def __init__(self) -> None:
        super().__init__("Trwa inna operacja na kopiach. Spróbuj za chwilę.")


class Full(BackupError):
    """Za dużo ręcznych kopii."""


def explain(exc: BaseException) -> str:
    if isinstance(exc, BackupError):
        return str(exc)
    if getattr(exc, "errno", None) == errno.ENOSPC or "disk is full" in str(exc):
        return "Brakuje miejsca na dysku"
    if isinstance(exc, TimeoutError):
        return "Baza jest zajęta. Spróbuj ponownie"
    return f"Błąd zapisu lub odczytu ({type(exc).__name__})"


# --- pliki ------------------------------------------------------------------------------

def archives(data_dir: Path) -> Path:
    return data_dir / "archives"


def _folder(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def _create(path: Path):
    """Nowy plik czytelny tylko dla usługi; istniejącego ani dowiązania nie nadpisuje."""
    return os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_BINARY", 0), 0o600), "wb+")


def _sync(path: Path) -> None:
    with open(path, "rb+") as f:
        os.fsync(f.fileno())


def _sync_dir(folder: Path) -> None:
    with suppress(OSError):   # nie każdy system plików to umie
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _drop(path: Path) -> None:
    for p in (path, *(path.with_name(path.name + x) for x in ("-wal", "-shm", "-journal"))):
        p.unlink(missing_ok=True)


def _digest(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _db_size(path: Path) -> int:
    size = path.stat().st_size
    with suppress(FileNotFoundError):
        size += path.with_name(path.name + "-wal").stat().st_size
    return size


def _need(folder: Path, size: int) -> None:
    if shutil.disk_usage(folder).free < size + RESERVE:
        raise BackupError(f"Za mało miejsca na dysku. Potrzeba około {(size + RESERVE) // MB + 1} MB")


# --- baza -------------------------------------------------------------------------------

def _patient() -> Callable[[int, int, int], None]:
    """sqlite3 ponawia próbę w nieskończoność, gdy baza jest zajęta. Po tym czasie rezygnujemy."""
    limit = time.monotonic() + BUSY_SECONDS

    def progress(status: int, _remaining: int, _total: int) -> None:
        if status & 0xFF in (5, 6) and time.monotonic() > limit:   # SQLITE_BUSY, SQLITE_LOCKED
            raise TimeoutError("baza jest zajęta")
    return progress


def snapshot(source: Path, target: Path) -> None:
    """Spójny obraz bazy w jednym pliku, także w trakcie zapisów. Nikogo nie blokuje."""
    if not source.is_file():
        raise BackupError("Nie ma bazy do skopiowania")
    _create(target).close()
    with db.closing(sqlite3.connect(source, timeout=30)) as src, db.closing(sqlite3.connect(target)) as dst:
        src.backup(dst, progress=_patient())
        dst.execute("PRAGMA journal_mode=DELETE").fetchone()   # jeden plik, bez -wal i -shm
    _sync(target)


def _load(source: Path, live: Path) -> None:
    """Zastępuje całą zawartość bazy jedną transakcją: po awarii w dowolnej chwili jest stara albo nowa, nigdy pół."""
    with db.closing(sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True)) as src, db.closing(sqlite3.connect(live, timeout=30)) as dst:
        dst.execute("PRAGMA synchronous=FULL")
        src.backup(dst, progress=_patient())
        with suppress(sqlite3.Error):
            dst.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()


def _intact(path: Path) -> bool:
    try:
        with db.closing(sqlite3.connect(path)) as conn:   # nie mode=ro: niektóre wersje SQLite nie sprawdzą wtedy indeksu FTS5
            return conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    except sqlite3.DatabaseError:
        return False


# --- archiwum ---------------------------------------------------------------------------

def _cover_files(database: Path, covers: Path) -> list[Path]:
    """Okładki przesłane przez administratora, których używa ta baza. Brakujący plik pomijamy: widać wtedy okładkę z utworu."""
    names = []
    for query in ("SELECT DISTINCT value FROM track_edits WHERE field = 'cover' ORDER BY value", "SELECT cover FROM packs WHERE cover IS NOT NULL ORDER BY cover"):
        with suppress(sqlite3.Error), db.closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as conn:   # baza sprzed tej tabeli albo uszkodzona, którą i tak trzeba zachować
            names += [r[0] for r in conn.execute(query)]
    return [p for n in names if isinstance(n, str) and _COVER.fullmatch(n) and (p := covers / f"{n}.jpg").is_file()]


def _pack(database: Path, folder: Path, kind: str, covers: Path) -> Path:
    """Gotowy plik kopii: zapisany obok, odczytany z powrotem i dopiero wtedy nazwany."""
    with db.closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as conn:
        schema = conn.execute("PRAGMA user_version").fetchone()[0]
    size, now = database.stat().st_size, time.time()
    if size > MAX_DATABASE:
        raise BackupError("Baza jest za duża na kopię z panelu")
    manifest = {"app": "melodex", "format": FORMAT, "version": VERSION, "schema": schema, "kind": KINDS[kind], "created_at": accounts.iso(now),
                "files": {DATABASE: {"size": size, "sha256": _digest(database)}}}
    pictures = _cover_files(database, covers)
    part = folder / ".kopia.zip"
    _drop(part)
    try:
        with _create(part) as raw:
            with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as z:
                def entry(name: str) -> zipfile.ZipInfo:
                    info = zipfile.ZipInfo(name, time.localtime(now)[:6])
                    info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, (stat.S_IFREG | 0o600) << 16
                    return info
                for picture in pictures:
                    with suppress(FileNotFoundError):   # administrator zmienił ją w tej chwili
                        data = picture.read_bytes()
                        name = f"covers/{picture.name}"
                        z.writestr(entry(name), data, compress_type=zipfile.ZIP_STORED)   # JPEG już się nie zmniejszy
                        manifest["files"][name] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                z.writestr(entry(MANIFEST), json.dumps(manifest, ensure_ascii=False, indent=2))
                with open(database, "rb") as src, z.open(entry(DATABASE), "w", force_zip64=True) as dst:
                    shutil.copyfileobj(src, dst, CHUNK)
            raw.flush()
            os.fsync(raw.fileno())
        if part.stat().st_size > MAX_ARCHIVE:
            raise BackupError("Kopia jest za duża, żeby dało się ją przywrócić z panelu")
        unpack(part, None)
        while (target := folder / f"melodex-{VERSION}-{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}-{kind}.zip").exists():
            now += 1
        os.replace(part, target)
        _sync_dir(folder)
        return target
    finally:
        _drop(part)


def _manifest(raw: bytes) -> dict:
    m = json.loads(raw)
    if not isinstance(m, dict) or m.get("app") != "melodex" or type(m.get("format")) is not int or type(m.get("schema")) is not int:
        raise ValueError("manifest")
    if m["format"] > FORMAT or m["schema"] > db.SCHEMA_VERSION:
        raise BackupError(NEWER)
    m["files"][DATABASE]
    for name, file in m["files"].items():
        if (name != DATABASE and not _COVER_ENTRY.fullmatch(name)) or type(file["size"]) is not int or not re.fullmatch(r"[0-9a-f]{64}", file["sha256"]):
            raise ValueError("manifest")
    datetime.strptime(m["created_at"], "%Y-%m-%dT%H:%M:%SZ")
    return m


def unpack(archive: Path, target: Path | None, covers: Path | None = None) -> dict:
    """Sprawdza archiwum i zapisuje z niego bazę do `target`, a okładki do `covers` (None = samo sprawdzenie). Zwraca manifest.

    Nazwy z archiwum nigdy nie są ścieżkami: muszą to być manifest i dokładnie te pozycje, które wymienia, o znanych nazwach. Zapis idzie zawsze pod nasz adres.
    """
    try:
        with zipfile.ZipFile(archive) as z:
            items = {i.filename: i for i in z.infolist()}
            if len(z.infolist()) != len(items) or not {MANIFEST, DATABASE} <= set(items):
                raise ValueError("zawartość")
            for i in items.values():
                if stat.S_IFMT(i.external_attr >> 16) not in (0, stat.S_IFREG) or i.flag_bits & 1 \
                        or i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise ValueError("rodzaj pozycji")
            if items[MANIFEST].file_size > MAX_MANIFEST:
                raise ValueError("manifest")
            with z.open(items[MANIFEST]) as f:
                manifest = _manifest(f.read(MAX_MANIFEST + 1))
            files = manifest["files"]
            if set(items) != {MANIFEST, *files}:
                raise ValueError("zawartość")
            if any(f["size"] != items[n].file_size or (n != DATABASE and f["size"] > MAX_COVER) for n, f in files.items()):
                raise ValueError("rozmiar")
            want = files[DATABASE]
            if want["size"] > MAX_DATABASE:
                raise BackupError("Baza w tej kopii jest za duża")
            if target is not None:
                _need(target.parent, sum(f["size"] for f in files.values()))
            digest, size = hashlib.sha256(), 0
            with z.open(items[DATABASE]) as src, (_create(target) if target else open(os.devnull, "wb")) as dst:
                while data := src.read(CHUNK):
                    size += len(data)
                    if size > want["size"]:   # nagłówek może kłamać
                        raise ValueError("rozmiar")
                    digest.update(data)
                    dst.write(data)
                if target is not None:
                    dst.flush()
                    os.fsync(dst.fileno())
            if size != want["size"] or digest.hexdigest() != want["sha256"]:
                raise ValueError("suma kontrolna")
            for name in files:
                if picture := _COVER_ENTRY.fullmatch(name):
                    with z.open(items[name]) as src:
                        data = src.read(files[name]["size"] + 1)
                    if len(data) != files[name]["size"] or hashlib.sha256(data).hexdigest() != files[name]["sha256"]:
                        raise ValueError("okładka")
                    if covers is not None:
                        with _create(_folder(covers) / picture[1]) as dst:
                            dst.write(data)
            return manifest
    except (zipfile.BadZipFile, zlib.error, EOFError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, RecursionError) as exc:
        log.info("Odrzucona kopia: %s", exc)
        raise BackupError(BAD) from exc


# --- sprawdzenie i przygotowanie bazy z kopii -----------------------------------------------

def _tables(conn: sqlite3.Connection) -> dict[str, str]:
    return {r[1]: r[2] for r in conn.execute("PRAGMA table_list") if r[0] == "main"}


def _names(conn: sqlite3.Connection, kind: str) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = ?", (kind,))}


def _inspect(path: Path, model: sqlite3.Connection) -> None:
    """Tylko odczyt, przed pierwszym zapisem: wyzwalacz z obcej bazy uruchomiłby się już przy migracji."""
    with db.closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        if conn.execute("PRAGMA user_version").fetchone()[0] > db.SCHEMA_VERSION:
            raise BackupError(NEWER)
        if conn.execute("PRAGMA page_size").fetchone()[0] != model.execute("PRAGMA page_size").fetchone()[0]:
            raise ValueError("rozmiar strony")   # takiej bazy nie da się wczytać do bazy w trybie WAL
        known, tables = _tables(model), _tables(conn)
        foreign = [n for n, kind in tables.items() if kind == "view" or (kind == "virtual" and known.get(n) != "virtual")]
        foreign += _names(conn, "view") | (_names(conn, "trigger") - _names(model, "trigger"))
        if foreign:
            raise ValueError(f"obce obiekty: {foreign[:5]}")
        if missing := REQUIRED - set(tables):
            raise ValueError(f"brak tabel: {sorted(missing)}")
        if (result := conn.execute("PRAGMA integrity_check").fetchone()[0]) != "ok":
            raise ValueError(f"integrity_check: {result}")


def _prepare(path: Path, model: sqlite3.Connection, settings: Settings, mark: str) -> None:
    """Zwykła migracja do obecnego schematu, a potem wszystko, co nie może wrócić z kopii: sesje, linki do hasła, klucz ciasteczek."""
    with db.closing(db.connect(path)) as conn:
        for name in _names(conn, "trigger"):   # init() założy je od nowa z kodu, więc treść z pliku nigdy się nie uruchomi
            conn.execute('DROP TRIGGER "{}"'.format(name.replace('"', '""')))
    db.init(path)
    with db.closing(db.connect(path)) as conn:
        columns = lambda c, table: {r[1] for r in c.execute(f'PRAGMA table_info("{table}")')}  # noqa: E731
        for table, kind in _tables(model).items():
            if kind == "table" and not table.startswith("sqlite_") and not columns(model, table) <= columns(conn, table):
                raise ValueError(f"brak kolumn w {table}")
        for row in conn.execute("SELECT value FROM settings"):
            json.loads(row[0])
        # Nazwa okładki staje się ścieżką pliku.
        names = conn.execute("SELECT value FROM track_edits WHERE field = 'cover' UNION SELECT cover_edit FROM tracks WHERE cover_edit IS NOT NULL "
                             "UNION SELECT cover FROM packs WHERE cover IS NOT NULL")
        if any(not isinstance(r[0], str) or not _COVER.fullmatch(r[0]) for r in names):
            raise ValueError("nazwa okładki")
        dirs = db.get_setting(conn, "library_dirs", [])
        if not isinstance(dirs, list) or not all(isinstance(d, str) for d in dirs):
            raise ValueError("foldery")
        # Nie usuwamy ich po cichu: skan skasowałby wtedy z bazy wszystkie utwory z tych folderów.
        if outside := [d for d in dirs if not is_within(Path(d), settings.allowed_roots)]:
            raise BackupError(f"Kopia korzysta z folderu z muzyką, do którego ten serwer nie ma dostępu: {outside[0][:200]}. Zamontuj go pod tą samą ścieżką.")
        with db.transaction(conn):
            conn.execute("DELETE FROM sessions")
            conn.execute("DELETE FROM password_resets")
            conn.execute("DELETE FROM settings WHERE key = ?", (STATE,))
            db.set_setting(conn, "secret_key", secrets.token_hex(32))
            if isinstance(cache := db.get_setting(conn, "pitch_cache"), dict):   # stamtąd start usługi przenosiłby pliki
                db.set_setting(conn, "pitch_cache", {**cache, "previous": None})
            _check_admin(conn)
            db.set_setting(conn, MARK, mark)
        conn.execute("PRAGMA journal_mode=DELETE").fetchone()
    _sync(path)


def _check_admin(conn: sqlite3.Connection) -> None:
    rows = conn.execute("SELECT password_hash FROM users WHERE role = 'admin' AND blocked = 0 AND last_active IS NOT NULL")
    if not any(isinstance(r[0], str) and _HASH.fullmatch(r[0]) for r in rows):
        raise BackupError("W tej kopii nie ma aktywnego administratora, więc po przywróceniu nikt nie mógłby zarządzać stroną")


# --- podmiana przy starcie --------------------------------------------------------------------

def _workdir(settings: Settings) -> Path:
    return settings.data_dir / "restore"


def _write_job(folder: Path, job: dict) -> None:
    part = folder / "job.part"
    part.unlink(missing_ok=True)
    with _create(part) as f:
        f.write(json.dumps(job).encode())
        f.flush()
        os.fsync(f.fileno())
    os.replace(part, folder / "job.json")
    _sync_dir(folder)


def _clean(folder: Path) -> None:
    """Zlecenie znika pierwsze: bez niego pozostałe pliki nic nie znaczą. Gdy się nie da, dokończy to następny start."""
    with suppress(OSError):
        (folder / "job.json").unlink()
        _sync_dir(folder)
    shutil.rmtree(folder, ignore_errors=True)


def _live(settings: Settings, key: str):
    with db.closing(db.connect(settings.db_path)) as conn:
        return db.get_setting(conn, key)


def _landed(settings: Settings, job: dict) -> bool:
    """Czy baza z kopii jest już na miejscu. Nieczytelna baza też wymaga cofnięcia."""
    try:
        return _live(settings, MARK) == job["id"]
    except (sqlite3.Error, ValueError):
        return True


def _place_covers(source: Path, target: Path) -> None:
    """Każda okładka ma niepowtarzalną nazwę, więc obecnych nie rusza. Po cofnięciu zbędne usunie edits.sweep()."""
    for picture in source.iterdir() if source.is_dir() else ():
        target.mkdir(parents=True, exist_ok=True)
        part = target / f".{picture.stem}.tmp"
        shutil.copyfile(picture, part)
        os.replace(part, target / picture.name)


def apply(settings: Settings) -> dict | None:
    """Wywołuje create_app(), zanim ktokolwiek otworzy bazę. None = nie było zlecenia; inaczej wynik dla finish()."""
    folder = _workdir(settings)
    try:
        job = json.loads((folder / "job.json").read_text("utf-8"))
        phase, _ = job["phase"], job["id"]
    except FileNotFoundError:
        _clean(folder)
        return None
    except (OSError, ValueError, KeyError, TypeError):
        log.exception("Nieczytelne zlecenie przywrócenia w %s: pomijam, pliki zostają", folder)
        return None
    staged, previous = folder / "new.db", folder / "previous.db"
    if phase == "swap":   # poprzedni start nie doszedł do końca
        if _landed(settings, job):
            log.error("Start z przywróconą kopią został przerwany: wraca poprzednia baza")
            _load(previous, settings.db_path)
        elif ((_live(settings, STATE) or {}).get("restore") or {}).get("id") == job["id"]:
            _clean(folder)   # wszystko się udało, zabrakło tylko sprzątania
            return None
        return _failed(job, "Przywracanie zostało przerwane")
    if phase != "ready" or not 0 <= time.time() - job["at"] <= JOB_SECONDS:
        return _failed(job, "Przywracanie zostało przerwane")
    swapping = False
    try:
        _write_job(folder, {**job, "phase": "copy"})
        if _digest(staged) != job["sha256"]:
            raise BackupError("Przygotowany plik się uszkodził")
        with db.closing(sqlite3.connect(f"{staged.as_uri()}?mode=ro", uri=True)) as conn:
            if conn.execute("PRAGMA user_version").fetchone()[0] > db.SCHEMA_VERSION:   # w międzyczasie wróciła starsza wersja
                raise BackupError(NEWER)
        _drop(previous)
        snapshot(settings.db_path, previous)
        if not _intact(previous):   # przywracanie bywa ratunkiem właśnie dla takiej bazy
            log.warning("Obecna baza jest uszkodzona. Kopia sprzed przywrócenia zawiera ją w tym stanie")
        target = _folder(archives(settings.data_dir))
        _pack(previous, target, "przed", settings.cover_edits)
        _prune(target, "przed", KEEP_BEFORE)
        _place_covers(folder / "covers", settings.cover_edits)
        _write_job(folder, {**job, "phase": "swap"})
        swapping = True
        _load(staged, settings.db_path)
    except Exception as exc:
        log.exception("Przywracanie kopii się nie udało")
        return undo(settings, {"job": job}, explain(exc)) if swapping else _failed(job, explain(exc))
    return {"job": job, "restored": True, "error": None}


def _failed(job: dict, error: str) -> dict:
    return {"job": job, "restored": False, "error": f"{error.rstrip('.')}. Konta, listy i ustawienia są takie jak przed przywracaniem."}


def undo(settings: Settings, result: dict, error: str) -> dict:
    if _landed(settings, result["job"]):
        _load(_workdir(settings) / "previous.db", settings.db_path)
    return _failed(result["job"], error)


def finish(settings: Settings, result: dict) -> None:
    """Koniec udanego startu. Wyjątek przy przywróconej bazie znaczy, że trzeba ją cofnąć."""
    job, ok = result["job"], result["restored"]
    entry = {"id": job["id"], "at": accounts.utcnow(), "ok": ok, "error": result["error"], "created_at": job["created_at"]}
    try:
        with db.closing(db.connect(settings.db_path)) as conn:
            with db.transaction(conn):
                if ok:
                    conn.execute("SELECT COUNT(*) FROM tracks").fetchone()
                    _check_admin(conn)
                conn.execute("DELETE FROM settings WHERE key = ?", (MARK,))
                # Nowy stan właśnie powstał z kopii, więc nocna może poczekać do swojej godziny.
                state = {"tried": datetime.now().strftime(TIME)} if ok else db.get_setting(conn, STATE, {})
                db.set_setting(conn, STATE, {**state, "restore": entry})
    except sqlite3.Error:
        if ok:
            raise
        log.exception("Wynik przywracania się nie zapisał")
    _clean(_workdir(settings))


# --- lista kopii i stan --------------------------------------------------------------------------

def items(data_dir: Path) -> list[dict]:
    """Od najnowszej. Datę mówi nazwa, bo czas pliku zmienia się przy przenoszeniu."""
    out = []
    try:
        with os.scandir(archives(data_dir)) as files:
            for f in files:
                if (m := NAME.fullmatch(f.name)) and f.is_file(follow_symlinks=False):
                    with suppress(ValueError, OSError):   # niemożliwa data albo plik właśnie usunięty
                        at = datetime.strptime(m[1], "%Y%m%d-%H%M%S").astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                        out.append({"name": f.name, "kind": KINDS[m[2]], "created_at": at, "size": f.stat(follow_symlinks=False).st_size})
    except FileNotFoundError:
        pass
    return sorted(out, key=lambda x: (x["created_at"], x["name"]), reverse=True)


def _prune(folder: Path, kind: str, keep: int) -> None:
    for item in [x for x in items(folder.parent) if x["kind"] == KINDS[kind]][keep:]:
        with suppress(OSError):
            (folder / item["name"]).unlink()


def config(conn: sqlite3.Connection) -> dict:
    stored = db.get_setting(conn, SETTING, {})
    return {k: stored.get(k, v) for k, v in DEFAULTS.items()}


def status(conn: sqlite3.Connection, data_dir: Path) -> dict:
    """{last: ostatnia udana kopia {name, kind, created_at, size} | None, error: {at, message} | None, gdy ostatnia próba się nie udała}."""
    found = items(data_dir)
    return {"last": found[0] if found else None, "error": db.get_setting(conn, STATE, {}).get("error")}


def due(cfg: dict, state: dict, now: datetime) -> bool:
    """Nocna kopia: raz po każdej wyznaczonej godzinie, także gdy serwer był wtedy wyłączony."""
    if not cfg["enabled"]:
        return False
    try:
        tried = datetime.strptime(state["tried"], TIME)
    except (KeyError, TypeError, ValueError):
        return True
    if tried > now + timedelta(days=1):   # zegar był przestawiony
        return True
    slot = processing.next_start({"when": "daily", "at": cfg["at"]}, now) - timedelta(days=1)
    return tried < slot or (bool(state.get("failed")) and now - tried >= RETRY)


class BackupService:
    def __init__(self, settings: Settings, now: Callable[[], datetime] = datetime.now):
        self.settings, self.now = settings, now
        self._lock = threading.Lock()        # jedna operacja naraz
        self._uploading = threading.Lock()
        self._wake, self._stop = threading.Event(), threading.Event()
        self.pending = False                 # przywrócenie zlecone, usługa zaraz wystartuje od nowa

    @property
    def busy(self) -> bool:
        return self.pending or self._lock.locked()

    def _enter(self) -> None:
        if self.pending or not self._lock.acquire(blocking=False):
            raise Busy()

    def _connect(self) -> sqlite3.Connection:
        return db.connect(self.settings.db_path)

    def _note(self, **changes) -> None:
        with db.closing(self._connect()) as conn, db.transaction(conn):
            db.set_setting(conn, STATE, {**db.get_setting(conn, STATE, {}), **changes})

    def find(self, name: str) -> Path | None:
        path = archives(self.settings.data_dir) / name
        return path if NAME.fullmatch(name) and path.is_file() and not path.is_symlink() else None

    # --- tworzenie ----------------------------------------------------------------------------

    def create(self, kind: str = "reczna") -> str:
        """Nazwa nowej kopii. Nieudana próba zostaje w stanie, żeby było ją widać w karcie i na pulpicie."""
        self._enter()
        try:
            if kind == "reczna" and sum(x["kind"] == "manual" for x in items(self.settings.data_dir)) >= MANUAL_MAX:
                raise Full(f"Masz już {MANUAL_MAX} ręcznych kopii. Usuń te, których nie potrzebujesz.")
            tried = {"tried": self.now().strftime(TIME)} if kind == "nocna" else {}
            try:
                name = self._create(kind)
            except Exception as exc:
                log.exception("Kopia zapasowa się nie udała")
                with suppress(sqlite3.Error):
                    self._note(error={"at": accounts.utcnow(), "message": explain(exc)}, **({**tried, "failed": True} if tried else {}))
                if isinstance(exc, BackupError):
                    raise
                raise BackupError(explain(exc)) from exc
            with suppress(sqlite3.Error):   # kopia już jest; najwyżej nocna powtórzy się po chwili
                self._note(error=None, failed=False, **tried)
            return name
        finally:
            self._lock.release()

    def _create(self, kind: str) -> str:
        folder = _folder(archives(self.settings.data_dir))
        snap = folder / ".kopia.db"
        for left in (snap, folder / ".kopia.zip"):   # po przerwanej kopii
            _drop(left)
        _need(folder, 2 * _db_size(self.settings.db_path))
        try:
            snapshot(self.settings.db_path, snap)
            if not _intact(snap):
                raise BackupError("Baza jest uszkodzona, więc nie powstała nowa kopia. Przywróć ostatnią dobrą")
            _need(folder, snap.stat().st_size + sum(p.stat().st_size for p in _cover_files(snap, self.settings.cover_edits)))
            name = _pack(snap, folder, kind, self.settings.cover_edits).name
        finally:
            _drop(snap)
        if kind == "nocna":   # dopiero po udanej, więc seria błędów nie zje starych kopii
            with db.closing(self._connect()) as conn:
                _prune(folder, "nocna", config(conn)["keep"])
        return name

    def delete(self, name: str) -> bool:
        self._enter()
        try:
            path = self.find(name)
            if path is None:
                return False
            path.unlink()
            return True
        finally:
            self._lock.release()

    # --- plik z komputera ------------------------------------------------------------------------

    @property
    def upload_path(self) -> Path:
        return _workdir(self.settings) / "upload.zip"

    def upload_begin(self):
        """Otwarty plik i limit rozmiaru. Zawsze trzeba potem wywołać upload_end()."""
        if self.pending or not self._uploading.acquire(blocking=False):
            raise Busy()
        try:
            folder = _folder(_workdir(self.settings))
            part = folder / "upload.part"
            part.unlink(missing_ok=True)
            return _create(part), min(MAX_ARCHIVE, max(0, shutil.disk_usage(folder).free - RESERVE))
        except BaseException:
            self._uploading.release()
            raise

    def upload_end(self, file, complete: bool) -> dict | None:
        """Kompletny plik zastępuje poprzednio przysłany, ale dopiero po sprawdzeniu archiwum. Zwraca manifest."""
        part = _workdir(self.settings) / "upload.part"
        try:
            file.close()
            if not complete:
                return None
            manifest = unpack(part, None)
            self._enter()   # przywracanie mogłoby właśnie czytać poprzedni plik
            try:
                os.replace(part, self.upload_path)
            finally:
                self._lock.release()
            return manifest
        finally:
            with suppress(OSError):
                part.unlink(missing_ok=True)
            self._uploading.release()

    # --- przywracanie ------------------------------------------------------------------------------

    def request(self, name: str) -> dict:
        """Sprawdza całą kopię i przygotowuje podmianę; obecnej bazy nie rusza. Potem trzeba wywołać restart_soon()."""
        self._enter()
        try:
            source = self.upload_path if name == UPLOAD else self.find(name)
            if source is None or not source.is_file():
                raise FileNotFoundError(name)
            folder = _folder(_workdir(self.settings))
            staged, model_path, covers = folder / "new.db", folder / "model.db", folder / "covers"
            for left in (staged, model_path, folder / "previous.db"):
                _drop(left)
            shutil.rmtree(covers, ignore_errors=True)
            try:
                manifest = unpack(source, staged, covers)
                # Jeszcze: dziennik podmiany, obraz obecnej bazy i jej archiwum.
                pictures = sum(f["size"] for f in manifest["files"].values()) + sum(p.stat().st_size for p in _cover_files(self.settings.db_path, self.settings.cover_edits))
                _need(folder, 2 * staged.stat().st_size + 2 * _db_size(self.settings.db_path) + pictures)
                mark = secrets.token_hex(16)
                try:
                    db.init(model_path)   # wzorzec: jak wygląda baza tej wersji
                    with db.closing(sqlite3.connect(model_path)) as model:
                        _inspect(staged, model)
                        _prepare(staged, model, self.settings, mark)
                except (sqlite3.Error, ValueError, KeyError, TypeError, AttributeError) as exc:
                    log.info("Odrzucona baza z kopii: %s", exc)
                    raise BackupError(explain(exc) if "disk is full" in str(exc) else BAD) from exc
                finally:
                    _drop(model_path)
                _write_job(folder, {"id": mark, "phase": "ready", "at": time.time(), "sha256": _digest(staged), "created_at": manifest["created_at"]})
            except BaseException:
                _drop(staged)
                shutil.rmtree(covers, ignore_errors=True)
                raise
            self.pending = True
            return manifest
        finally:
            self._lock.release()

    def restart_soon(self) -> None:
        threading.Timer(1.0, self.restart).start()   # odpowiedź ma jeszcze dojść do przeglądarki

    def restart(self) -> None:
        """Ten sam proces zaczyna od nowa. Nie zależy to od systemd, a przerwane zapisy SQLite cofa sam."""
        log.warning("Przywracanie kopii: usługa startuje od nowa")
        try:
            os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])
        except OSError as exc:
            log.exception("Usługa nie wystartowała od nowa")
            self.cancel(f"Nie udało się uruchomić usługi od nowa ({exc.strerror})")

    def cancel(self, error: str) -> None:
        job = json.loads((_workdir(self.settings) / "job.json").read_text("utf-8"))
        finish(self.settings, _failed(job, error))
        self.pending = False

    # --- harmonogram ---------------------------------------------------------------------------------

    def save(self, conn: sqlite3.Connection, cfg: dict) -> None:
        with db.transaction(conn):
            if cfg["at"] != config(conn)["at"]:   # nowa godzina, która dziś już minęła, nie znaczy „teraz”
                db.set_setting(conn, STATE, {**db.get_setting(conn, STATE, {}), "tried": self.now().strftime(TIME)})
            db.set_setting(conn, SETTING, cfg)
        self._wake.set()

    def tick(self) -> None:
        with suppress(FileNotFoundError):
            if not self.busy and time.time() - self.upload_path.stat().st_mtime > UPLOAD_SECONDS:
                self.upload_path.unlink()   # przysłany, ale nikt go nie przywrócił
        with db.closing(self._connect()) as conn:
            wanted = due(config(conn), db.get_setting(conn, STATE, {}), self.now())
        if wanted:
            with suppress(BackupError):   # zapisany w stanie; zajęte = następny obieg
                self.create("nocna")

    def start(self) -> None:
        threading.Thread(target=self._loop, name="melodex-backup", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _loop(self) -> None:
        self._stop.wait(START_DELAY)
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:   # np. zajęta baza; harmonogram ma przeżyć pojedynczy błąd
                log.exception("Kopia zapasowa: błąd obiegu")
            self._wake.wait(TICK)
            self._wake.clear()
