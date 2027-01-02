"""Wgrywanie utworów przez stronę. Kontrakt: docs/API.md, „Wgrywanie utworów”.

Zapisujemy i kasujemy wyłącznie w jednym folderze, który administrator wybrał do tego celu; folderów z muzyką nie ruszamy.
Plik przychodzi w częściach do ukrytego podfolderu na tym samym dysku (skaner takich nie czyta). Miejsce, od którego można
wznowić przesyłanie, to po prostu rozmiar pliku tymczasowego, więc działa to także po restarcie usługi.
Gotowy plik trafia na miejsce jedną operacją systemu plików, a do katalogu tą samą drogą co ze skanu (Scanner.add).
"""
from __future__ import annotations

import errno
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time
import unicodedata
from collections import OrderedDict
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from . import artists, db, metadata, pitch, search
from .config import AUDIO_EXTENSIONS, SKIP_DIRS, Settings, in_trash, may_be_library
from .scanner import Scanner, _inside, fingerprint, utcnow
from .text import fold

log = logging.getLogger(__name__)

SETTING = FEATURE = "uploads"        # {"on": bool, "folder": str | None, "past": [dawne foldery]}
TEMP = ".melodex-wgrywanie"
TRASH = "files_trash"                # folder wybrany na kosz (filetrash.py)
MB, GB = 1024 ** 2, 1024 ** 3
PART, PART_MAX = 8 * MB, 16 * MB     # pośrednicy odrzucają duże żądania: Cloudflare od 100 MB, nginx zwykle dużo mniejsze
MAX_FILE = 2 * GB
RESERVE = GB                         # tyle wolnego miejsca zawsze zostaje na dysku
KEEP = 24 * 3600                     # przesyłanie bez nowej części od tylu sekund jest porzucone
ACTIVE = 15 * 60                     # krócej czekające ma zarezerwowane miejsce na dysku
SETTLE = 20.0                        # tyle po ostatnim pliku rusza to, co zwykle dzieje się po skanie
LIBRARY_MAX = 32                     # jak w main.SettingsUpdate
NAME_BYTES = 180                     # z dopiskiem „ (2)” i rozszerzeniem mieści się w limicie 255 bajtów
RESULTS = 500

_ID = re.compile(r"[0-9a-f]{32}")
_TEMP_FILE = re.compile(r"([0-9a-f]{32})\.\w+")
# Znaki sterujące i zmieniające kierunek pisma oraz te, których nie przyjmie Windows, gdyby folder był udziałem sieciowym.
_FORBIDDEN = re.compile(r'[\x00-\x1f\x7f-\x9f<>:"/\\|?*\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff\ud800-\udfff]')
_RESERVED = re.compile(r"(?:con|prn|aux|nul|(?:com|lpt)[\d¹²³])\s*(?:\..*)?", re.I)
UNREADABLE = "Tego pliku nie da się odtworzyć. To nie jest nagranie albo plik jest uszkodzony."
UNKNOWN = "Serwer nie pamięta już tego przesyłania. Zacznij je od nowa."


class Refused(Exception):
    """Odmowa ze zdaniem dla administratora. `extra` trafia do odpowiedzi obok `detail`."""

    def __init__(self, detail: str, status: int = 409, **extra) -> None:
        super().__init__(detail)
        self.status, self.body = status, {"detail": detail, **extra}


# --- ustawienia --------------------------------------------------------------------------

def load(conn: sqlite3.Connection) -> dict:
    return {"on": False, "folder": None, "past": [], **db.get_setting(conn, SETTING, {})}


def active(conn: sqlite3.Connection) -> str | None:
    """Folder, do którego trafiają pliki. None, gdy wgrywanie jest wyłączone albo folder usunięto z biblioteki."""
    cfg = load(conn)
    return cfg["folder"] if cfg["on"] and cfg["folder"] in db.get_setting(conn, "library_dirs", []) else None


def trash_clash(conn: sqlite3.Connection, folder: Path) -> str | None:
    """Kosz na powtórki (filetrash.py) nie może być folderem z muzyką ani na wgrane pliki."""
    if in_trash(folder) or os.path.realpath(folder) == db.get_setting(conn, TRASH):
        return f"Folder {folder} to kosz na powtórki. Wybierz inny."
    return None


def features(conn: sqlite3.Connection, admin: bool) -> list[str]:
    return [FEATURE] if admin and active(conn) else []


# --- pliki -------------------------------------------------------------------------------

def size_text(n: int) -> str:
    return (f"{n / GB:.1f} GB" if n >= GB else f"{-(-n // MB)} MB").replace(".", ",")


def explain(exc: OSError) -> str:
    return {errno.EROFS: "jest zamontowany tylko do odczytu", errno.ENOSPC: "jest pełny", errno.EDQUOT: "jest pełny"}.get(
        exc.errno, "nie pozwala Melodexowi na zapis")


def safe_name(name: str) -> str:
    """Nazwa do zapisania na dysku: bez ścieżki i niedozwolonych znaków, nigdy ukryta ani zastrzeżona przez system."""
    stem, ext = os.path.splitext(re.split(r"[\\/]", unicodedata.normalize("NFC", name))[-1].strip())
    if ext.lower() not in AUDIO_EXTENSIONS:
        raise Refused(f"Tego rodzaju pliku nie da się dodać. Obsługiwane: {', '.join(e[1:].upper() for e in sorted(AUDIO_EXTENSIONS))}.", 422)
    stem = " ".join(_FORBIDDEN.sub(" ", stem).split()).strip(" .")
    stem = stem.encode()[:NAME_BYTES].decode("utf-8", "ignore").strip(" .")
    return ("_" if _RESERVED.fullmatch(stem) else "") + (stem or "utwor") + ext.lower()


def playable(path: Path, duration: float) -> bool:
    """Czy da się zdekodować początek. Nagłówek podobny do MP3 trafia się też w zwykłych plikach, więc sam odczyt opisu nie wystarcza."""
    if not pitch.ffmpeg_available():
        return True
    try:
        run = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-t", "10", "-i", str(path), "-map", "0:a:0", "-f", "null", "-progress", "pipe:1", "-"],
                             stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        return False
    times = re.findall(rb"^out_time_us=(\d+)", run.stdout, re.MULTILINE)
    return bool(times) and int(times[-1]) / 1e6 >= min(10.0, duration) / 2


def has_audio(folder: Path) -> bool:
    """Czy w folderze już jest muzyka. Bardzo dużych drzew nie przegląda do końca: wtedy odpowiedź brzmi „tak” i rozstrzygnie skan."""
    for n, (_, dirs, files) in enumerate(os.walk(folder)):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        if n >= 500 or any(os.path.splitext(f)[1].lower() in AUDIO_EXTENSIONS and not f.startswith(".") for f in files):
            return True
    return False


def other_versions(conn: sqlite3.Connection, track_id: int, limit: int = 3) -> list[int]:
    """Inne utwory tego wykonawcy o tym samym tytule, jak „inne wersje” na stronie utworu."""
    r = conn.execute("SELECT song_key, artist, main_artist FROM tracks WHERE id = ?", (track_id,)).fetchone()
    if r is None or not r["song_key"] or r["artist"] == metadata.UNKNOWN_ARTIST:
        return []
    rows = conn.execute("SELECT id, main_artist FROM tracks WHERE song_key = ? AND id != ? ORDER BY downloads DESC, plays DESC, id", (r["song_key"], track_id))
    return [v["id"] for v in rows if fold(v["main_artist"]) == fold(r["main_artist"])][:limit]


@dataclass
class Upload:
    """Plik w drodze. `owner`: żądanie, które ma teraz prawo dopisywać."""
    id: str
    name: str
    size: int
    path: Path
    lock: threading.Lock = field(default_factory=threading.Lock)
    owner: object = None

    @property
    def received(self) -> int:
        return self.path.stat().st_size

    @property
    def info(self) -> Path:
        return self.path.with_suffix(".json")

    def drop(self) -> None:
        for path in (self.path, self.info):
            with suppress(OSError):
                path.unlink(missing_ok=True)


class Part:
    """Jedno żądanie z kolejną częścią pliku. Zerwane potrafi jeszcze długo wisieć, więc pisze tylko to, które zaczęło ostatnie."""

    def __init__(self, upload: Upload, offset: int) -> None:
        self.upload, self.written = upload, 0
        with upload.lock:
            upload.owner = self
            try:
                self.file = open(upload.path, "ab", buffering=0)
            except OSError:
                raise Refused(UNKNOWN, 404) from None
            self.received = os.fstat(self.file.fileno()).st_size
            if offset != self.received:
                self.file.close()
                raise Refused("Ta część nie pasuje do tego, co już dotarło", received=self.received)

    def write(self, chunk: bytes) -> None:
        u = self.upload
        with u.lock:
            if u.owner is not self:
                raise Refused("Ten plik jest już wysyłany od nowa", received=self.received)
            self.written += len(chunk)
            if self.written > PART_MAX:
                raise Refused("Ta część jest za duża", 413)
            if self.received + len(chunk) > u.size:
                raise Refused("Plik okazał się większy, niż zapowiadała przeglądarka", 422)
            view = memoryview(chunk)
            try:
                while view:   # bez bufora zapis bywa częściowy
                    n = self.file.write(view)
                    self.received += n
                    view = view[n:]
            except OSError as exc:
                raise Refused(f"Folder na wgrane utwory {explain(exc)}", 409) from exc

    def close(self) -> None:
        self.file.close()


class UploadService:
    def __init__(self, settings: Settings, scanner: Scanner, pitch_service: pitch.PitchService) -> None:
        self.settings, self.scanner, self.pitch = settings, scanner, pitch_service
        self._lock = threading.Lock()        # przesyłania w toku i rezerwacja miejsca
        self._placing = threading.Lock()     # wybór wolnej nazwy
        self._uploads: dict[str, Upload] = {}
        self._results: OrderedDict[str, dict | Refused] = OrderedDict()   # gdyby odpowiedź nie dotarła do przeglądarki
        self._timer: threading.Timer | None = None

    def stop(self) -> None:
        with self._lock:
            if self._timer:
                self._timer.cancel()

    # --- folder --------------------------------------------------------------------------

    def _clash(self, conn: sqlite3.Connection, folder: Path) -> str | None:
        """Dlaczego folder nie nadaje się na wgrane pliki: jest w nim muzyka użytkownika albo inne dane Melodexa."""
        if clash := trash_clash(conn, folder):
            return clash
        cfg, own = load(conn), self.settings.uploads_dir
        for d in db.get_setting(conn, "library_dirs", []):
            music = Path(os.path.realpath(d))
            if folder == music and d not in (cfg["folder"], *cfg["past"]):
                return f"W folderze {d} jest Twoja muzyka, a Melodex niczego w niej nie zmienia. Wybierz osobny folder."
            if music in folder.parents:
                return f"Ten folder leży wewnątrz folderu z muzyką {d}. Wybierz osobny folder, poza nim."
            if folder in music.parents:
                return f"W tym folderze leży folder z muzyką {d}. Wybierz osobny folder."
        tones, data = Path(os.path.realpath(self.pitch.cache_dir)), own.parent
        if folder.name == pitch.CACHE_DIRNAME or folder == tones or tones in folder.parents:
            return "To folder na pliki zmienionych tonacji. Wybierz inny."
        if folder != own and (folder == data or data in folder.parents or folder in data.parents):
            return "W tym folderze Melodex trzyma swoje dane. Wybierz inny."
        return None

    def problem(self, conn: sqlite3.Connection, folder: Path) -> str | None:
        """Dlaczego nie można teraz korzystać z wybranego folderu. Sprawdzane przed każdym zapisem i kasowaniem."""
        if not folder.is_dir():
            return f"Folder {folder} nie istnieje. Sprawdź, czy jego dysk jest podłączony, albo wybierz inny folder."
        if os.path.realpath(folder) != str(folder) or not may_be_library(folder, self.settings):
            return f"Folder {folder} prowadzi teraz w inne miejsce. Wybierz folder jeszcze raz."
        if clash := self._clash(conn, folder):
            return clash
        if not os.access(folder, os.W_OK | os.X_OK):
            return f"Melodex nie ma prawa zapisu w folderze {folder}. Sprawdź jego uprawnienia na hoście albo wybierz inny folder."
        return None

    def folder(self, conn: sqlite3.Connection) -> Path:
        """Folder na wgrane pliki, sprawdzony przed chwilą."""
        if (path := active(conn)) is None:
            raise Refused("Wgrywanie utworów jest wyłączone")
        if problem := self.problem(conn, Path(path)):
            raise Refused(problem)
        return Path(path)

    def validated(self, conn: sqlite3.Connection, raw: str) -> Path:
        """Nowo wybrany folder. Zapis sprawdza prawdziwym plikiem; własny folder Melodexa powstaje przy pierwszym wyborze."""
        folder = Path(raw)
        if clash := trash_clash(conn, folder):
            raise Refused(clash, 422)
        if not folder.is_absolute() or not may_be_library(folder, self.settings):
            raise Refused(f"Folder poza dozwolonymi lokalizacjami: {raw}", 422)
        folder = Path(os.path.realpath(folder))
        if folder != self.settings.uploads_dir and not folder.is_dir():
            raise Refused(f"Folder nie istnieje: {raw}", 422)
        if clash := self._clash(conn, folder):
            raise Refused(clash, 422)
        try:
            pitch.check_writable(folder)
        except OSError as exc:
            raise Refused(f"Folder {folder} {explain(exc)}", 422) from exc
        return folder

    def save(self, conn: sqlite3.Connection, on: bool, raw: str | None) -> None:
        """Włącza wgrywanie do folderu `raw` (None = ostatnio wybranego) albo wyłącza. Wgrane utwory zostają w bibliotece."""
        cfg = load(conn)
        if not on:
            db.set_setting(conn, SETTING, {**cfg, "on": False})
            return
        if not (raw := raw or cfg["folder"]):
            raise Refused("Najpierw wybierz folder na wgrane utwory", 422)
        folder, old = str(self.validated(conn, raw)), cfg["folder"]
        with db.transaction(conn):
            dirs = db.get_setting(conn, "library_dirs", [])
            if new := folder not in dirs:
                if len(dirs) >= LIBRARY_MAX:
                    raise Refused(f"Biblioteka ma już {LIBRARY_MAX} foldery, a więcej się nie zmieści. Usuń któryś z nich.", 422)
                db.set_setting(conn, "library_dirs", [*dirs, folder])
            past = [p for p in dict.fromkeys([*cfg["past"], old]) if p and p != folder]
            db.set_setting(conn, SETTING, {"on": True, "folder": folder, "past": past})
        if old and old != folder:
            self.sweep(Path(old), 0)
        if new and has_audio(Path(folder)):
            self.scanner.start_async()

    def overlapping(self, conn: sqlite3.Connection, dirs: list[str]) -> str | None:
        """Czy w nowej liście folderów biblioteki któryś z muzyką obejmuje folder na wgrane pliki albo leży w nim."""
        folder = active(conn)
        for d in dirs if folder in dirs else ():
            if d != folder and (Path(folder) in Path(d).parents or Path(d) in Path(folder).parents):
                return f"Folder {d} i folder na wgrane utwory {folder} leżą jeden w drugim. Muszą być osobne."
        return None

    def library_saved(self, conn: sqlite3.Connection) -> None:
        """Folder usunięty z biblioteki przestaje przyjmować pliki, także po ponownym dodaniu go jako zwykłego folderu."""
        cfg = load(conn)
        if cfg["on"] and active(conn) is None:
            db.set_setting(conn, SETTING, {**cfg, "on": False})
            self.sweep(Path(cfg["folder"]), 0)

    # --- miejsce i porządki ----------------------------------------------------------------

    def room(self, folder: Path) -> int:
        """Ile bajtów nowych plików jeszcze się zmieści: bez zapasu i bez tego, co jest już w drodze."""
        waiting = 0
        for info in (folder / TEMP).glob("*.json"):
            with suppress(OSError, Refused):
                upload = self._read(info)
                if time.time() - max(info.stat().st_mtime, upload.path.stat().st_mtime) < ACTIVE:
                    waiting += max(0, upload.size - upload.received)
        # Własny folder powstaje dopiero po wybraniu, ale jego dysk jest już znany.
        return max(0, shutil.disk_usage(folder if folder.is_dir() else folder.parent).free - RESERVE - waiting)

    def sweep(self, folder: Path, age: float = KEEP) -> None:
        """Usuwa przesyłania porzucone dawniej niż `age` sekund temu, a pusty podfolder razem z nimi."""
        with self._lock:
            self._sweep(folder, age)
            with suppress(OSError):   # nie ma go albo coś jeszcze w nim jest
                (folder / TEMP).rmdir()

    def _sweep(self, folder: Path, age: float = KEEP) -> None:
        """Rusza tylko własne pliki, rozpoznane po nazwie."""
        temp, newest = folder / TEMP, {}
        try:
            if temp.is_symlink() or not temp.is_dir():
                return
            files = [e for e in os.scandir(temp) if _TEMP_FILE.fullmatch(e.name) and e.is_file(follow_symlinks=False)]
            for e in files:
                newest[e.name[:32]] = max(newest.get(e.name[:32], 0), e.stat(follow_symlinks=False).st_mtime)
            for e in files:
                if newest[e.name[:32]] <= time.time() - age:
                    os.unlink(e.path)
                    self._uploads.pop(e.name[:32], None)
        except OSError as exc:   # to tylko porządki: spróbuje następny skan
            log.warning("Sprzątanie po wgrywaniu w %s: %s", folder, exc)

    def after_scan(self) -> None:
        with db.closing(db.connect(self.settings.db_path)) as conn:
            if folder := load(conn)["folder"]:
                self.sweep(Path(folder))

    # --- przesyłanie -----------------------------------------------------------------------

    @staticmethod
    def _read(info: Path) -> Upload:
        try:
            data = json.loads(info.read_text("utf-8"))
            return Upload(info.stem, data["name"], data["size"], info.with_suffix(os.path.splitext(safe_name(data["name"]))[1]))
        except (OSError, ValueError, KeyError, TypeError):
            raise Refused(UNKNOWN, 404) from None

    def find(self, folder: Path, upload_id: str) -> Upload:
        with self._lock:
            upload = self._uploads.get(upload_id)
            if upload is None or upload.path.parent != folder / TEMP or not upload.path.is_file():
                self._uploads.pop(upload_id, None)
                # Zły identyfikator czyta plik, którego nie ma: ta sama odpowiedź co po restarcie i sprzątaniu.
                upload = self._read(folder / TEMP / f"{upload_id if _ID.fullmatch(upload_id) else '-'}.json")
                if not upload.path.is_file():
                    raise Refused(UNKNOWN, 404)
                self._uploads[upload_id] = upload
            return upload

    def begin(self, conn: sqlite3.Connection, name: str, size: int) -> Upload:
        folder, ext = self.folder(conn), os.path.splitext(safe_name(name))[1]
        if size <= 0:
            raise Refused("Ten plik jest pusty", 422)
        if size > MAX_FILE:
            raise Refused(f"Plik jest za duży. Jeden może mieć najwyżej {size_text(MAX_FILE)}.", 422)
        temp = folder / TEMP
        try:
            with self._lock:
                temp.mkdir(exist_ok=True)
                if os.path.realpath(temp) != str(temp):
                    raise Refused(f"Podfolder {TEMP} jest dowiązaniem w inne miejsce. Usuń go i spróbuj ponownie.")
                self._sweep(folder)
                if size > (room := self.room(folder)):
                    raise Refused(f"Na dysku brakuje miejsca. Plik ma {size_text(size)}, a zmieści się jeszcze {size_text(room)} "
                                  f"({size_text(RESERVE)} zawsze zostaje w zapasie).", space=True)
                upload_id = secrets.token_hex(16)
                upload = self._uploads[upload_id] = Upload(upload_id, name, size, temp / f"{upload_id}{ext}")
                upload.path.touch(exist_ok=False)
                upload.info.write_text(json.dumps({"name": name, "size": size}), "utf-8")
        except OSError as exc:
            raise Refused(f"Folder {folder} {explain(exc)}") from exc
        return upload

    def part(self, upload_id: str, offset: int) -> Part:
        """Otwiera plik do dopisania od miejsca `offset`. Zawsze trzeba potem wywołać close()."""
        with db.closing(db.connect(self.settings.db_path)) as conn:
            folder = self.folder(conn)
        upload = self.find(folder, upload_id)
        part = Part(upload, offset)
        if upload.size - offset > shutil.disk_usage(folder).free - RESERVE:   # w międzyczasie dysk mogło zapełnić coś innego
            part.close()
            raise Refused(f"Na dysku kończy się miejsce ({size_text(RESERVE)} zawsze zostaje w zapasie)", space=True)
        return part

    def cancel(self, conn: sqlite3.Connection, upload_id: str) -> None:
        upload = self.find(self.folder(conn), upload_id)
        with upload.lock:
            upload.owner = None
            upload.drop()

    # --- gotowy plik -----------------------------------------------------------------------

    def finish(self, conn: sqlite3.Connection, upload_id: str) -> dict:
        """Sprawdza plik i dodaje go do sklepu: {status: added | duplicate, id, file}. Powtórzone wywołanie daje ten sam wynik."""
        folder = self.folder(conn)
        try:
            upload = self.find(folder, upload_id)
        except Refused:
            if upload_id not in self._results:
                raise
        else:
            with upload.lock:
                if upload_id not in self._results:   # inaczej to drugie żądanie czekało na pierwsze
                    if upload.received != upload.size:
                        raise Refused("Plik nie dotarł jeszcze w całości", received=upload.received)
                    upload.owner = None
                    result = self._accept(conn, folder, upload)
                    with self._lock:
                        self._results[upload_id] = result
                        if len(self._results) > RESULTS:
                            self._results.popitem(last=False)
                    upload.drop()   # dopiero po zapisaniu wyniku
        result = self._results[upload_id]
        if isinstance(result, Refused):
            raise Refused(str(result), result.status)
        return result

    def _accept(self, conn: sqlite3.Connection, folder: Path, upload: Upload) -> dict | Refused:
        try:
            with open(upload.path, "rb+") as f:   # oryginał ktoś może zaraz skasować, więc po nagłym wyłączeniu nic nie może zginąć
                os.fsync(f.fileno())
            meta = metadata.read(upload.path)
            if not meta.duration or not playable(upload.path, meta.duration):
                return Refused(UNREADABLE, 422)
            mark = fingerprint(upload.path, upload.size)
            if (same := self._same(conn, mark, upload.size)) is not None:
                return {"status": "duplicate", "id": same, "file": None}
            track_id, file = self._store(conn, folder, upload, mark)
        except (OSError, sqlite3.Error) as exc:
            log.warning("Nie udało się dodać wgranego pliku: %s", exc)
            raise Refused("Nie udało się dodać pliku do sklepu. Spróbuj ponownie.", 503) from exc
        self._settle()
        return {"status": "added", "id": track_id, "file": file}

    @staticmethod
    def _same(conn: sqlite3.Connection, mark: str, size: int) -> int | None:
        """Utwór, który ma już dokładnie ten plik. Zniknięty z dysku się nie liczy: Scanner.add przekaże jego id nowemu plikowi."""
        missing = [Path(d) for d in db.get_setting(conn, "library_dirs", []) if not os.path.isdir(d)]
        for r in conn.execute("SELECT id, path, fingerprint, disk_mark FROM tracks WHERE ? IN (fingerprint, disk_mark) OR (fingerprint IS NULL AND size = ?) ORDER BY id", (mark, size)):
            with suppress(OSError):   # skrótu może jeszcze brakować przy utworach sprzed wersji, która je zapisuje
                # Także plik sprzed zapisu poprawek (filewrites.py): to samo nagranie z dawnym opisem.
                if mark in (r["fingerprint"] or fingerprint(Path(r["path"]), size), r["disk_mark"]) and (os.path.exists(r["path"]) or _inside(r["path"], missing)):
                    return r["id"]
        return None

    def _store(self, conn: sqlite3.Connection, folder: Path, upload: Upload, mark: str) -> tuple[int, str]:
        with self._placing:
            target = self._place(conn, folder, upload, mark)
        try:
            track_id = self.scanner.add(target)
            conn.execute("INSERT OR REPLACE INTO uploads(track_id, at) VALUES(?, ?)", (track_id, utcnow()))
        except BaseException:   # plik wraca do poczekalni, więc ponowienie nie wymaga wysyłania go drugi raz
            if upload.path.exists():
                target.unlink(missing_ok=True)
            else:
                os.rename(target, upload.path)
            raise
        return track_id, target.name

    @staticmethod
    def _place(conn: sqlite3.Connection, folder: Path, upload: Upload, mark: str) -> Path:
        """Pierwsza wolna nazwa: „Utwór.mp3”, potem „Utwór (2).mp3”. Pod nią plik pojawia się od razu cały i niczego nie nadpisuje."""
        stem, ext = os.path.splitext(safe_name(upload.name))
        for n in range(1, 10_000):
            target = folder / (f"{stem} ({n}){ext}" if n > 1 else f"{stem}{ext}")
            # Nazwa bywa zajęta też w bazie: przez utwór, którego plik zniknął, a skan jeszcze tego nie zauważył.
            row = conn.execute("SELECT COALESCE(disk_mark, fingerprint) AS fingerprint FROM tracks WHERE path = ?", (str(target),)).fetchone()
            if os.path.lexists(target) or (row and row["fingerprint"] != mark):
                continue
            try:
                os.link(upload.path, target)
            except FileExistsError:
                continue
            except OSError:   # system plików bez twardych dowiązań, np. udział sieciowy
                os.rename(upload.path, target)
            return target
        raise OSError("brak wolnej nazwy")

    def _settle(self) -> None:
        """Po ostatnim pliku z serii robi to samo co koniec skanu: gatunki z Navidrome, przygotowywanie na zapas."""
        with self._lock:
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(SETTLE, self.scanner.after_scan)
            self._timer.daemon = True
            self._timer.start()

    # --- wgrane utwory ---------------------------------------------------------------------

    @staticmethod
    def recent(conn: sqlite3.Connection, limit: int, offset: int) -> tuple[int, list[sqlite3.Row]]:
        """(ile ich jest, wiersze `tracks` z polem uploaded_at), od najnowszych. Tylko pliki, które można tu usunąć."""
        start = f"{active(conn) or ''}{os.sep}"
        source = "FROM uploads u JOIN tracks t ON t.id = u.track_id WHERE substr(t.path, 1, ?) = ?"
        total = conn.execute(f"SELECT COUNT(*) {source}", (len(start), start)).fetchone()[0] if active(conn) else 0
        return total, conn.execute(f"SELECT t.*, u.at AS uploaded_at {source} ORDER BY u.at DESC, t.id DESC LIMIT ? OFFSET ?",
                                   (len(start), start, limit, offset)).fetchall() if total else []

    def delete(self, conn: sqlite3.Connection, track_id: int) -> None:
        """Kasuje z dysku plik wgrany przez stronę i usuwa utwór z katalogu. Innych plików nie rusza, nawet w tym samym folderze."""
        folder = self.folder(conn)
        r = conn.execute("SELECT t.path, t.artist FROM tracks t JOIN uploads u ON u.track_id = t.id WHERE t.id = ?", (track_id,)).fetchone()
        if r is None:
            raise Refused("Nie ma takiego wgranego pliku", 404)
        if os.path.realpath(r["path"]) != r["path"] or folder not in Path(r["path"]).parents:
            raise Refused("Ten plik leży poza folderem na wgrane utwory, więc Melodex go nie usunie")
        try:
            Path(r["path"]).unlink(missing_ok=True)
        except OSError as exc:
            raise Refused(f"Nie udało się usunąć pliku. Folder {folder} {explain(exc)}.") from exc
        with db.transaction(conn):
            conn.execute("DELETE FROM uploads WHERE track_id = ?", (track_id,))
            conn.execute("DELETE FROM main.tracks WHERE id = ?", (track_id,))
            search.unindex(conn, track_id)
            artists.unify(conn, r["artist"])
