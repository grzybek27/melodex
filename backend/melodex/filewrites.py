"""Zapis poprawek w plikach z muzyką. Kontrakt: docs/API.md, „Zapisywanie w plikach”.

Działa tylko po włączeniu i tylko dla utworów, które administrator zatwierdził. Jedna zasada: w każdej chwili pod nazwą utworu leży cały,
dobry plik. Nowa wersja powstaje obok, na tym samym dysku. Zanim zajmie miejsce starej, składamy z niej stary plik i porównujemy co do bajta;
to, czego w nowej już nie ma (dawny opis), zostaje w `kept`, więc każdy zapis da się cofnąć.

`file_writes` zna każdy zapis od pierwszego bajta. Po nagłym wyłączeniu albo zerwaniu udziału sieciowego settle() poznaje po skrótach plików,
co się naprawdę stało. Dopóki dysk nie odpowiada, niczego nie zgaduje.
"""
from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import secrets
import shutil
import sqlite3
import stat
import threading
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

from . import db, edits, merges, metadata, tagcopy
from .config import Settings, is_within
from .media import _atomic_write
from .scanner import TEMP, Scanner, fingerprint, on_disk, unmounted, utcnow
from .text import fold, main_artist
from .uploads import Refused

log = logging.getLogger(__name__)

SETTING = "files"                # {"on": bool, "asr": bool, "tools": bool}
MB = 1024 ** 2
SPARE, DATA_SPARE = 64 * MB, 256 * MB   # tyle wolnego miejsca zostaje na dysku z muzyką i w kontenerze
ERRORS = 100                     # tyle błędów jednego zadania pamiętamy
ORPHAN = 24 * 3600
RETRIES, PAUSE = 4, 0.5          # plik otwarty w innym programie (Samba) często zwalnia się po chwili
NO_TEXT = "-"                    # `lyrics.written`, gdy tekst jest w pliku, ale skaner uznaje go za zbyt krótki

BUSY = {errno.EBUSY, errno.ETXTBSY, errno.EAGAIN, errno.EACCES}
# Dalsze pliki też się nie udadzą, więc zadanie się zatrzymuje.
DISK_GONE = {getattr(errno, n) for n in ("EIO", "ENOTCONN", "ESTALE", "EHOSTDOWN", "ETIMEDOUT", "EHOSTUNREACH", "ENETUNREACH", "ENETDOWN",
                                         "ECONNRESET", "ECONNABORTED", "EREMOTEIO", "ENODEV", "ENXIO", "ESHUTDOWN") if hasattr(errno, n)}
FULL = {errno.ENOSPC, errno.EDQUOT}


class Problem(Exception):
    """Tego pliku nie da się zmienić; treść dla administratora. `stop`: nie ma sensu próbować z następnymi."""

    def __init__(self, text: str, stop: bool = False):
        super().__init__(text)
        self.stop = stop


def explain(exc: OSError) -> Problem:
    code = exc.errno
    if code in DISK_GONE:
        return Problem("Dysk z muzyką przestał odpowiadać. Sprawdź, czy udział sieciowy działa, i spróbuj ponownie.", True)
    if code in FULL:
        return Problem("Na dysku z muzyką brakuje miejsca.", True)
    if code == errno.EROFS:
        return Problem("Folder z muzyką jest podłączony tylko do odczytu.", True)
    if code in (errno.EBUSY, errno.ETXTBSY, errno.EAGAIN):
        return Problem("Plik jest teraz otwarty w innym programie. Spróbuj później.")
    if code in (errno.EACCES, errno.EPERM):
        return Problem("Melodex nie ma prawa zmienić tego pliku albo plik jest otwarty w innym programie.")
    if code in (errno.ENOENT, errno.ENOTDIR):
        return Problem("Pliku nie ma już na swoim miejscu. Przeskanuj bibliotekę.")
    if code == errno.ENAMETOOLONG:
        return Problem("Nazwa pliku jest za długa.")
    return Problem(f"Dysk zgłosił błąd: {exc.strerror or type(exc).__name__}.")


def load(conn: sqlite3.Connection) -> dict:
    return {"on": False, "asr": False, "tools": True, **db.get_setting(conn, SETTING, {})}


def features(conn: sqlite3.Connection, admin: bool) -> list[str]:
    """Przyciski „Do kosza” i „Podmień plik” przy utworach."""
    cfg = load(conn) if admin else {"on": False}
    return ["file_tools"] if cfg["on"] and cfg["tools"] else []


# --- co czeka na zapis ------------------------------------------------------------------------

def _hash(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]


def _first_lines(text: str | None) -> str | None:
    lines = [x for x in (text or "").split("\n") if x.strip()][:2]
    return " / ".join(lines)[:160] or None


@dataclass
class Pending:
    """Poprawki jednego utworu, których nie ma w jego pliku."""
    row: sqlite3.Row
    at: str
    fields: dict                     # pole -> [w pliku, po zapisie]; okładka: [czy jest, nazwa], tekst: [None, {"source", "timed", "at", "size"}]

    @property
    def id(self) -> int:
        return self.row["id"]

    @property
    def mark(self) -> str:
        """Zmienia się z każdą zmianą tego, co administrator widział na liście."""
        return _hash([self.id, self.fields])


def pending(conn: sqlite3.Connection, covers: Path, asr: bool, only: int | None = None) -> list[Pending]:
    """Ostatnio poprawione pierwsze. Bez scalonych kopii: tych nikt w sklepie nie widzi."""
    one, args = ("", ()) if only is None else (" AND t.id = ?", (only,))
    hidden = f"t.id NOT IN ({merges.ACTIVE})"
    fixed: dict[int, dict[str, sqlite3.Row]] = {}
    for e in conn.execute(f"SELECT e.* FROM track_edits e JOIN tracks t ON t.id = e.track_id WHERE e.written = 0 AND {hidden}{one}", args):
        fixed.setdefault(e["track_id"], {})[e["field"]] = e
    sources = "('manual', 'asr')" if asr else "('manual')"
    words = {r["track_id"]: r for r in conn.execute(
        "SELECT l.track_id, l.source, l.updated_at, l.lines IS NOT NULL AS timed, length(l.text) AS size FROM lyrics l JOIN tracks t ON t.id = l.track_id "
        f"WHERE l.written IS NULL AND l.text != '' AND l.source IN {sources} AND {hidden}{one}", args)}
    # Wykonawca połączony z innym: co naprawdę jest w pliku, gdy nazwa sprzed połączenia pochodzi z poprawki.
    own = {r["id"]: r["said"] or r["own_artist"] for r in conn.execute(
        "SELECT t.id, t.own_artist, (SELECT e.file_value FROM track_edits e WHERE e.track_id = t.id AND e.field = 'artist') AS said "
        f"FROM tracks t WHERE t.own_artist IS NOT NULL AND {hidden}{one}", args)}
    stored: dict[str, bool] = {}
    out = []
    for r in _rows(conn, sorted({*fixed, *words, *own})):
        fields, at, mine = {}, [], fixed.get(r["id"], {})
        for f in edits.FIELDS:
            if f in mine:
                now = r["file_genre"] if f == "genre" else mine[f]["file_value"]
                if now != mine[f]["value"]:
                    fields[f] = [now, mine[f]["value"]]
                    at.append(mine[f]["at"])
        # Inny wykonawca, a nie tylko inna pisownia: administrator połączył nazwy (artists.merge). Jak edits.for_download().
        if r["own_artist"] and fold(main_artist(r["own_artist"])) != fold(r["main_artist"]):
            fields.pop("artist", None)
            if own[r["id"]] != r["artist"]:
                fields["artist"] = [own[r["id"]], r["artist"]]
        if edits.COVER in mine:
            name = mine[edits.COVER]["value"]
            if name not in stored:
                stored[name] = edits.cover_path(covers, name).is_file()
            if stored[name]:
                fields[edits.COVER] = [bool(mine[edits.COVER]["file_value"]), name]
                at.append(mine[edits.COVER]["at"])
        if w := words.get(r["id"]):
            fields["lyrics"] = [None, {"source": w["source"], "timed": bool(w["timed"]), "at": w["updated_at"], "size": w["size"]}]
            at.append(w["updated_at"])
        if fields:
            out.append(Pending(r, max(at, default=""), fields))
    out.sort(key=lambda p: (p.at, p.id), reverse=True)
    return out


def _rows(conn: sqlite3.Connection, ids: list[int]) -> Iterator[sqlite3.Row]:
    return conn.execute("SELECT * FROM tracks WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(ids),))


def whole(items: list[Pending]) -> str:
    return _hash([p.mark for p in items])


def old_words(path: str) -> str | None:
    """Początek tekstu, który jest teraz w pliku."""
    try:
        found = metadata.embedded_lyrics(Path(path))
    except Exception:            # lista ma się pokazać także z uszkodzonym plikiem
        return None
    return _first_lines(found[0]) if found else None


def new_words(conn: sqlite3.Connection, track_id: int) -> str | None:
    r = conn.execute("SELECT text FROM lyrics WHERE track_id = ?", (track_id,)).fetchone()
    return _first_lines(r["text"]) if r else None


# --- zadanie w tle ------------------------------------------------------------------------------

@dataclass
class Job:
    kind: str                        # write | undo | trash | restore | delete | swap | rename | unrename
    total: int
    done: int = 0
    failed: int = 0
    current: str | None = None
    errors: list = field(default_factory=list)
    started: str = field(default_factory=utcnow)
    finished: str | None = None
    stopping: bool = False
    made: list = field(default_factory=list)      # wpisy w koszu, które powstały: przydają się do „Cofnij”
    halted: str | None = None        # powód, dla którego dalszych plików już nie próbowano

    def out(self) -> dict:
        return {"kind": self.kind, "total": self.total, "done": self.done, "failed": self.failed, "current": self.current, "errors": list(self.errors),
                "started_at": self.started, "finished_at": self.finished, "stopping": self.stopping, "made": list(self.made), "halted": self.halted}


class FileService:
    def __init__(self, settings: Settings, scanner: Scanner):
        self.settings, self.scanner = settings, scanner
        self.kept = settings.data_dir / "cofanie"
        self.disk = threading.RLock()        # najwyżej jedna zmiana plików naraz
        self.settlers: list[Callable[[sqlite3.Connection], None]] = [self._settle_writes]    # kosz (filetrash.py) dopisuje swój
        self.job: Job | None = None
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._halt = threading.Event()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with db.closing(db.connect(self.settings.db_path)) as conn:
            conn.execute("PRAGMA synchronous=FULL")     # wpis o zapisie musi być na dysku, zanim zmieni się plik
            yield conn

    # --- zadania --------------------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self.job is not None and self.job.finished is None

    def start(self, kind: str, items: list[tuple[int, str]], act: Callable[[sqlite3.Connection, int], None]) -> None:
        """`items`: (id, podpis na ekranie). `act` rzuca Problem, gdy z tym plikiem się nie uda."""
        with self._lock:
            if self.running:
                raise Refused("Poczekaj, aż skończy się poprzednie zadanie.")
            self.job = Job(kind, len(items))
            self._thread = threading.Thread(target=self._run, args=(self.job, items, act), name="melodex-pliki", daemon=True)
            self._thread.start()

    def cancel(self) -> None:
        if self.job:
            self.job.stopping = True

    def stop(self) -> None:
        self._halt.set()
        self.cancel()
        if self._thread:
            self._thread.join(10)

    def _run(self, job: Job, items: list, act: Callable) -> None:
        try:
            self.recover()
            with self.connect() as conn:
                for item, label in items:
                    if job.stopping:
                        break
                    job.current = label
                    try:
                        with self.disk:
                            made = act(conn, item)
                        job.done += 1
                        if isinstance(made, int):
                            job.made.append(made)
                    except Exception as exc:
                        problem = exc if isinstance(exc, Problem) else explain(exc) if isinstance(exc, OSError) else None
                        if problem is None:
                            log.exception("Zmiana pliku utworu %s nie udała się", item)
                            problem = Problem("Coś poszło nie tak. Szczegóły są w dzienniku usługi.")
                        job.failed += 1
                        if len(job.errors) < ERRORS:
                            job.errors.append({"id": item, "label": label, "message": str(problem)})
                        if problem.stop:
                            job.halted = str(problem)
                            break
        except Exception:
            log.exception("Zadanie na plikach przerwane")
            job.halted = "Coś poszło nie tak. Szczegóły są w dzienniku usługi."
        finally:
            job.current, job.finished = None, utcnow()

    def recover_soon(self) -> None:
        threading.Thread(target=self.recover, name="melodex-pliki-porzadki", daemon=True).start()

    def recover(self) -> None:
        """Kończy albo cofa to, co przerwało wyłączenie lub zerwany udział, i sprząta pliki robocze. Przy starcie, po skanie i przed każdym zadaniem."""
        with self.disk:
            try:
                with self.connect() as conn:
                    for settler in self.settlers:
                        settler(conn)
                    self._sweep(conn)
            except Exception as exc:
                log.warning("Porządki po zapisie w plikach odłożone: %s", exc)

    def _sweep(self, conn: sqlite3.Connection) -> None:
        known = {r[0] for r in conn.execute("SELECT temp FROM file_writes WHERE temp IS NOT NULL")}
        dirs = self._dirs(conn)
        for path in self.scanner.take_leftovers():
            with suppress(OSError):
                if str(path) not in known and is_within(path, dirs) and time.time() - path.lstat().st_mtime > ORPHAN:
                    path.unlink()
        used = {r[0] for r in conn.execute("SELECT kept FROM file_writes WHERE kept IS NOT NULL")}
        for path in self.kept.glob("*") if self.kept.is_dir() else ():
            with suppress(OSError):
                if path.name not in used and time.time() - path.stat().st_mtime > ORPHAN:
                    path.unlink()

    # --- sprawdzanie pliku ------------------------------------------------------------------

    @staticmethod
    def _dirs(conn: sqlite3.Connection) -> list[Path]:
        return [Path(d) for d in db.get_setting(conn, "library_dirs", [])]

    def examine(self, conn: sqlite3.Connection, row: sqlite3.Row) -> os.stat_result:
        """Plik jest na miejscu, jest zwykłym plikiem w bibliotece i nie zmienił się od ostatniego odczytu."""
        path = Path(row["path"])
        try:
            st = path.lstat()
        except OSError as exc:
            if unmounted(conn, row["path"]):
                raise Problem("Folder z muzyką jest teraz niedostępny. Sprawdź, czy udział sieciowy działa.", True) from exc
            raise explain(exc) from exc
        if not stat.S_ISREG(st.st_mode) or not is_within(path, self._dirs(conn)):
            raise Problem("To tylko skrót do pliku w innym miejscu, więc Melodex go nie rusza.")
        if (st.st_mtime, st.st_size) != on_disk(row):
            raise Problem("Plik zmienił się od ostatniego skanu. Przeskanuj bibliotekę i sprawdź poprawki jeszcze raz.")
        return st

    # --- zapis ------------------------------------------------------------------------------

    def write(self, conn: sqlite3.Connection, track_id: int, mark: str) -> None:
        found = pending(conn, self.settings.cover_edits, load(conn)["asr"], track_id)
        if not found:
            raise Problem("Nie ma już czego zapisać: poprawki zniknęły albo są już w pliku.")
        item = found[0]
        if item.mark != mark:
            raise Problem("Poprawki zmieniły się po zatwierdzeniu. Sprawdź je jeszcze raz.")
        row, path = item.row, Path(item.row["path"])
        st = self.examine(conn, row)
        if st.st_nlink > 1:
            raise Problem("Ten sam plik jest na dysku pod kilkoma nazwami (twarde dowiązanie). Zapis by je rozdzielił, więc Melodex go nie rusza.")
        old_mark = fingerprint(path, st.st_size)
        if (row["disk_mark"] or row["fingerprint"] or old_mark) != old_mark:
            raise Problem("Plik zmienił się od ostatniego skanu. Przeskanuj bibliotekę i sprawdź poprawki jeszcze raz.")
        changes, fields = self._changes(conn, item)
        src = tagcopy.FileSource(path)
        try:
            copy = tagcopy.build(src, changes)
            kept = tagcopy.recipe(src, copy)
        except tagcopy.Unsupported as exc:
            log.warning("Nie da się zmienić opisu w pliku %s: %s", path, exc)
            raise Problem("Ten plik ma nietypową budowę i nie da się go bezpiecznie zmienić. Poprawka zostaje w Melodexie.") from exc
        self._room(path.parent, copy.size, len(kept))
        temp = self._temp(path)
        with db.transaction(conn):
            conn.execute("UPDATE tracks SET fingerprint = ? WHERE id = ? AND fingerprint IS NULL", (old_mark, track_id))
            entry = conn.execute("INSERT INTO file_writes(track_id, path, at, state, title, artist, fields, temp, old_mark) VALUES(?, ?, ?, 'writing', ?, ?, ?, ?, ?)",
                                 (track_id, str(path), utcnow(), row["title"], row["artist"], json.dumps(fields, ensure_ascii=False), str(temp), old_mark)).lastrowid
        try:
            self._stage(path, st, temp, copy)
            before = _digest(src.stream(0, src.size - 1))
            fresh = tagcopy.FileSource(temp)
            if fresh.size != copy.size or _digest(tagcopy.restored(fresh, kept).stream()) != before:
                raise Problem("Nowy plik nie zgadza się z oryginałem, więc nic nie zostało zmienione.")
            self._plays(path, temp)
            name = secrets.token_hex(16)
            self.kept.mkdir(parents=True, exist_ok=True)
            _atomic_write(self.kept / name, before + kept)
            _sync(self.kept / name)
            with db.transaction(conn):
                conn.execute("UPDATE file_writes SET new_mark = ?, kept = ?, bytes = ? WHERE id = ?", (fingerprint(temp, fresh.size), name, 32 + len(kept), entry))
        except BaseException as exc:
            self._after_error(conn, entry, exc)
        self._swap(conn, entry, path, st, temp)

    def _after_error(self, conn: sqlite3.Connection, entry: int, exc: BaseException) -> None:
        """Oryginału nikt jeszcze nie ruszył. Gdy dysk właśnie zniknął, resztę posprząta recover()."""
        with suppress(OSError, sqlite3.Error):
            self._settle(conn, entry)
        if isinstance(exc, tagcopy.Unsupported):
            raise Problem("Nowy plik nie zgadza się z oryginałem, więc nic nie zostało zmienione.") from exc
        raise (explain(exc) if isinstance(exc, OSError) else exc) from exc

    def _changes(self, conn: sqlite3.Connection, item: Pending) -> tuple[tagcopy.Changes, dict]:
        """(co wpisać, opis zmian do zapamiętania)."""
        fields, words = {k: list(v) for k, v in item.fields.items()}, None
        if "lyrics" in fields:
            r = conn.execute("SELECT text, lines, language, source FROM lyrics WHERE track_id = ?", (item.id,)).fetchone()
            words = tagcopy.Words(r["text"], json.loads(r["lines"]) if r["lines"] else None, r["language"])
            fields["lyrics"] = [old_words(item.row["path"]), {**fields["lyrics"][1], "start": _first_lines(r["text"]), "hash": _hash([r["text"], r["lines"]])}]
        base = edits.for_download(conn, item.row, self.settings.cover_edits) or tagcopy.Changes({})
        # Poprawka równa temu, co już jest w pliku, nie jest zmianą, ale tytuł i wykonawca dalej idą razem (for_download).
        values = {f: v for f, v in base.values.items() if f in fields or f in base.names or f in ("title", "artist")}
        names = base.names | (values.keys() - fields.keys())
        cover = base.cover if edits.COVER in fields else None
        return tagcopy.Changes(values, frozenset(names), cover, words), fields

    def _room(self, folder: Path, size: int, kept: int) -> None:
        try:
            free = shutil.disk_usage(folder).free
        except OSError as exc:
            raise explain(exc) from exc
        if free < size + SPARE:
            raise Problem("Na dysku z muzyką brakuje miejsca.", True)
        if shutil.disk_usage(self.settings.data_dir).free < kept + DATA_SPARE:
            raise Problem("W kontenerze Melodexa brakuje miejsca na dane do cofania zmian.", True)

    @staticmethod
    def _temp(path: Path) -> Path:
        return path.with_name(f"{TEMP}{secrets.token_hex(8)}{path.suffix}")

    @staticmethod
    def _stage(path: Path, st: os.stat_result, temp: Path, copy: tagcopy.Copy) -> None:
        """Cały nowy plik na dysku, z prawami i właścicielem starego."""
        with open(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644), "wb") as f:
            for chunk in copy.stream():
                f.write(chunk)
            f.flush()
            os.fsync(f.fileno())
            if hasattr(os, "posix_fadvise"):     # sprawdzamy to, co jest na dysku, a nie to, co zostało w pamięci
                with suppress(OSError):
                    os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        # Udziały sieciowe często nie znają właścicieli i praw; tam obowiązują te z podłączenia.
        for step in (lambda: os.chown(temp, -1, st.st_gid), lambda: os.chown(temp, st.st_uid, -1), lambda: shutil.copystat(path, temp),
                     lambda: os.chmod(temp, stat.S_IMODE(st.st_mode))):
            with suppress(OSError):
                step()
        # Pełne, parzyste sekundy: dokładniejszy czas udział sieciowy albo FAT zaokrągla dopiero po chwili i plik wyglądałby na zmieniony.
        at = int(time.time()) // 2 * 2
        os.utime(temp, (at, at + 2 if at == st.st_mtime else at))

    @staticmethod
    def _plays(path: Path, temp: Path) -> None:
        old, new = metadata.read(path).duration, metadata.read(temp).duration
        if old and (not new or abs(new - old) > max(0.5, old * 0.01)):
            raise Problem("Nowy plik nie zgadza się z oryginałem, więc nic nie zostało zmienione.")

    def _swap(self, conn: sqlite3.Connection, entry: int, path: Path, st: os.stat_result, temp: Path) -> None:
        """Nowy plik zajmuje miejsce starego jedną operacją. Co się stało, gdy nie wiadomo, rozstrzyga _settle()."""
        try:
            for left in range(RETRIES - 1, -1, -1):
                now = path.lstat()
                if (now.st_mtime_ns, now.st_size) != (st.st_mtime_ns, st.st_size):      # numer pliku na udziale sieciowym bywa zmienny
                    raise Problem("Ktoś zmienił ten plik w trakcie zapisu. Przeskanuj bibliotekę i spróbuj ponownie.")
                try:
                    os.replace(temp, path)
                    break
                except OSError as exc:
                    if exc.errno not in BUSY or not left:
                        raise
                    time.sleep(PAUSE)
            _sync(path.parent)
        except BaseException as exc:
            done = False
            with suppress(OSError, sqlite3.Error):
                done = self._settle(conn, entry)
            if done:               # błąd przyszedł, choć zamiana się udała
                return
            raise (explain(exc) if isinstance(exc, OSError) else exc) from exc
        try:
            if not self._settle(conn, entry):
                raise Problem("Ktoś zmienił ten plik zaraz po zapisie. Przeskanuj bibliotekę i sprawdź poprawki jeszcze raz.")
        except OSError as exc:     # plik jest już dobry, a katalog uzupełni recover()
            raise explain(exc) from exc

    # --- cofanie ------------------------------------------------------------------------------

    def undo(self, conn: sqlite3.Connection, entry: int) -> None:
        e = conn.execute("SELECT * FROM file_writes WHERE id = ? AND state = 'done'", (entry,)).fetchone()
        if e is None:
            raise Problem("Tego zapisu nie ma już na liście.")
        if conn.execute("SELECT 1 FROM file_writes WHERE track_id = ? AND id > ?", (e["track_id"], entry)).fetchone():
            raise Problem("Najpierw cofnij późniejszy zapis tego utworu.")
        row = conn.execute("SELECT * FROM tracks WHERE id = ?", (e["track_id"],)).fetchone()
        if row is None:
            raise Problem("Tego utworu nie ma teraz w bibliotece.")
        path = Path(row["path"])
        st = self.examine(conn, row)
        if fingerprint(path, st.st_size) != e["new_mark"]:
            raise Problem("Plik zmienił się już po tym zapisie. Cofnięcie skasowałoby tamte zmiany, więc Melodex go nie rusza.")
        try:
            data = (self.kept / e["kept"]).read_bytes()
            copy = tagcopy.restored(tagcopy.FileSource(path), data[32:])
        except FileNotFoundError as exc:
            raise Problem("Nie ma już danych potrzebnych do cofnięcia.") from exc
        except (tagcopy.Unsupported, ValueError) as exc:
            raise Problem("Nie udało się odtworzyć poprzedniego pliku, więc nic nie zostało zmienione.") from exc
        self._room(path.parent, copy.size, 0)
        temp = self._temp(path)
        with db.transaction(conn):
            conn.execute("UPDATE file_writes SET state = 'undoing', temp = ?, path = ? WHERE id = ?", (str(temp), str(path), entry))
        try:
            self._stage(path, st, temp, copy)
            fresh = tagcopy.FileSource(temp)
            if _digest(fresh.stream(0, fresh.size - 1)) != data[:32] or fingerprint(temp, fresh.size) != e["old_mark"]:
                raise Problem("Nie udało się odtworzyć poprzedniego pliku, więc nic nie zostało zmienione.")
        except BaseException as exc:
            self._after_error(conn, entry, exc)
        self._swap(conn, entry, path, st, temp)

    def forget(self, conn: sqlite3.Connection) -> None:
        """Zwalnia miejsce: dotychczasowych zapisów nie da się już cofnąć."""
        with self.disk:
            names = [r[0] for r in conn.execute("SELECT kept FROM file_writes WHERE state = 'done'")]
            with db.transaction(conn):
                conn.execute("DELETE FROM file_writes WHERE state = 'done'")
            self._drop(*names)

    def _drop(self, *names: str | None) -> None:
        for name in names:
            if name:
                with suppress(OSError):   # dokończy _sweep()
                    (self.kept / name).unlink(missing_ok=True)

    # --- rozstrzyganie, co się stało -----------------------------------------------------------

    def _settle_writes(self, conn: sqlite3.Connection) -> None:
        for r in conn.execute("SELECT id, path FROM file_writes WHERE state != 'done'").fetchall():
            try:
                self._settle(conn, r["id"])
            except OSError as exc:
                log.warning("Przerwany zapis w pliku %s czeka, aż dysk odpowie: %s", r["path"], exc)

    def _settle(self, conn: sqlite3.Connection, entry: int) -> bool:
        """True, gdy zapis (albo jego cofnięcie) jest na dysku. OSError, gdy dysk nie odpowiada: wtedy nic się nie zmienia i zapytamy później."""
        e = conn.execute("SELECT * FROM file_writes WHERE id = ?", (entry,)).fetchone()
        path, temp, undoing = Path(e["path"]), Path(e["temp"]), e["state"] == "undoing"
        if unmounted(conn, e["path"]):
            raise OSError(errno.ENOTCONN, "folder biblioteki jest niedostępny")
        wanted = e["old_mark"] if undoing else e["new_mark"]
        now = _mark(path)
        if now is None and wanted and _mark(temp) == wanted:
            os.replace(temp, path)      # niektóre serwery plików usuwają stary plik, zanim nazwą nowy
            now = wanted
        if wanted and now == wanted:
            self.scanner.refresh(conn, e["track_id"], path, wanted, lambda words: self._record(conn, e, words))
            if undoing:
                self._drop(e["kept"])
            done = True
        else:
            done = False
        temp.unlink(missing_ok=True)
        if not done:
            with db.transaction(conn):
                if undoing:
                    conn.execute("UPDATE file_writes SET state = 'done', temp = NULL WHERE id = ?", (entry,))
                else:
                    conn.execute("DELETE FROM file_writes WHERE id = ?", (entry,))
            if not undoing:
                self._drop(e["kept"])
        return done

    @staticmethod
    def _record(conn: sqlite3.Connection, e: sqlite3.Row, words: str | None) -> None:
        """W transakcji odświeżenia katalogu: które poprawki są już w pliku, a po cofnięciu które znowu czekają."""
        undoing, fields = e["state"] == "undoing", json.loads(e["fields"])
        for f, (_, new) in fields.items():
            if f == "lyrics":
                r = conn.execute("SELECT text, lines FROM lyrics WHERE track_id = ?", (e["track_id"],)).fetchone()
                if r and _hash([r["text"], r["lines"]]) == new["hash"]:
                    conn.execute("UPDATE lyrics SET written = ? WHERE track_id = ?", (None if undoing else words or NO_TEXT, e["track_id"]))
            else:
                conn.execute("UPDATE track_edits SET written = ? WHERE track_id = ? AND field = ? AND value IS ?", (int(not undoing), e["track_id"], f, new))
        if undoing:
            conn.execute("DELETE FROM file_writes WHERE id = ?", (e["id"],))
        else:
            conn.execute("UPDATE file_writes SET state = 'done', temp = NULL WHERE id = ?", (e["id"],))

    # --- lista zapisów -------------------------------------------------------------------------

    def history(self, conn: sqlite3.Connection, limit: int, offset: int) -> dict:
        total, size = conn.execute("SELECT COUNT(*), COALESCE(SUM(bytes), 0) FROM file_writes WHERE state = 'done'").fetchone()
        items = []
        for r in conn.execute("SELECT w.*, t.id IS NOT NULL AS here, NOT EXISTS(SELECT 1 FROM file_writes n WHERE n.track_id = w.track_id AND n.id > w.id) AS last "
                              "FROM file_writes w LEFT JOIN main.tracks t ON t.id = w.track_id WHERE w.state = 'done' ORDER BY w.id DESC LIMIT ? OFFSET ?", (limit, offset)):
            items.append({"id": r["id"], "track_id": r["track_id"] if r["here"] else None, "title": r["title"], "artist": r["artist"], "at": r["at"], "path": r["path"],
                          "fields": fields_out(json.loads(r["fields"])), "can_undo": bool(r["here"] and r["last"])})
        return {"total": total, "bytes": size, "items": items}


def fields_out(fields: dict) -> list[dict]:
    out = []
    for f, (old, new) in fields.items():
        if f == edits.COVER:
            out.append({"field": f, "old": old, "new": True})
        elif f == "lyrics":
            out.append({"field": f, "old": old, "new": new.get("start"), "timed": new["timed"], "source": new["source"]})
        else:
            out.append({"field": f, "old": old, "new": new})
    return out


def _digest(chunks: Iterator[bytes]) -> bytes:
    h = hashlib.sha256()
    for chunk in chunks:
        h.update(chunk)
    return h.digest()


def _mark(path: Path) -> str | None:
    """None tylko wtedy, gdy pliku na pewno nie ma."""
    try:
        return fingerprint(path, path.lstat().st_size)
    except (FileNotFoundError, NotADirectoryError):
        return None


def _sync(path: Path) -> None:
    with suppress(OSError):        # Windows i niektóre udziały nie pozwalają na to dla folderów
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
