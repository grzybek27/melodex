"""Duplikaty i jakość plików: powtórzone nagrania, pliki uszkodzone i niski bitrate. Tylko odczyt, pliki muzyki zostają nietknięte.

Duplikaty, bitrate i brakująca długość wynikają z danych, które skaner już zapisał w bazie. Uszkodzeń w środku nagrania
nie widać bez zdekodowania całego pliku: robi to jeden wątek, dopiero na polecenie, a wyniki trzyma w osobnym pliku obok bazy.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

from mutagen import MutagenError
from mutagen.mp3 import MP3, BitrateMode

from . import db, text
from .config import is_within
from .metadata import UNKNOWN_ARTIST
from .scanner import on_disk, utcnow

log = logging.getLogger(__name__)

SAME_LENGTH = 2.0        # tyle sekund mogą się różnić kopie tego samego nagrania
LOSSLESS = ("flac", "wav")
LOSSLESS_M4A = 500       # kb/s; AAC tyle nie osiąga, więc taki .m4a to ALAC
BELOW = 192
ROUNDING = 2             # kb/s; średnia z nagłówka pliku 192 kb/s bywa o włos niższa
MISSING = 2.0            # od tylu brakujących sekund plik jest ucięty
GAP = 0.1                # krótsza różnica to dopełnienie kodera, nie dziura w nagraniu
FILE_LIMIT = 30 * 60     # sekundy na jeden plik; potem uznajemy, że dysk nie odpowiada
SAVE_EVERY = 20.0
PROBLEMS = {"unreadable": 0, "truncated": 1, "errors": 2, "header": 3}  # od najpoważniejszych

FIELDS = "id, title, artist, main_artist, path, format, bitrate, sample_rate, size, duration, fingerprint"


# --- powtórzone nagrania -------------------------------------------------------------

def is_lossless(r) -> bool:
    return r["format"] in LOSSLESS or (r["format"] == "m4a" and (r["bitrate"] or 0) > LOSSLESS_M4A)


def rank(r, broken: bool = False) -> tuple:
    """Większa krotka = lepszy plik. Formaty bezstratne porównujemy po częstotliwości i głębi, bo ich bitrate zależy od kompresji."""
    bitrate, rate = r["bitrate"] or 0, r["sample_rate"] or 0
    if is_lossless(r):
        deep = bool(rate) and bitrate * 1000 > 16.5 * 2 * rate  # więcej niż stereo 16 bitów
        return not broken, True, rate, deep
    return not broken, False, round(bitrate / 8), False


def _by_length(rows: list) -> list[list]:
    """Od najkrótszego; grupa obejmuje najwyżej SAME_LENGTH, więc długości nie „rozpełzają się” z pary na parę."""
    out: list[list] = []
    for r in sorted(rows, key=lambda r: (r["duration"], r["id"])):
        if out and r["duration"] - out[-1][0]["duration"] <= SAME_LENGTH:
            out[-1].append(r)
        else:
            out.append([r])
    return out


KEPT = "copies_kept"             # [[numery utworów]]: administrator porównał je i zostawił kilka


def keep_all(conn: sqlite3.Connection, ids: list[int]) -> None:
    found = [g for g in db.get_setting(conn, KEPT) or [] if not set(g) <= set(ids)]
    db.set_setting(conn, KEPT, [*found, sorted(ids)][-5000:])


def forget_kept(conn: sqlite3.Connection) -> None:
    db.set_setting(conn, KEPT, [])


def undecided(conn: sqlite3.Connection, groups: list[dict]) -> tuple[list[dict], int]:
    """(grupy do decyzji, ile pominięto, bo administrator zostawił w nich wszystkie pliki). Nowa kopia w grupie pyta od nowa."""
    kept = [set(g) for g in db.get_setting(conn, KEPT) or []]
    left = [g for g in groups if not any({r["id"] for r in g["files"]} <= k for k in kept)] if kept else groups
    return left, len(groups) - len(left)


def duplicates(conn: sqlite3.Connection, broken: set[int]) -> list[dict]:
    """[{match, bytes, files: [wiersz], best: {id}}], najpierw grupy, w których słabsze kopie zajmują najwięcej miejsca."""
    rows = {r["id"]: r for r in conn.execute(f"SELECT {FIELDS} FROM tracks")}
    parent = {i: i for i in rows}

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(group: list) -> None:
        for r in group[1:]:
            parent[root(r["id"])] = root(group[0]["id"])

    contents: dict[str, list] = {}
    songs: dict[tuple, dict[str, list]] = {}
    for r in rows.values():
        if r["fingerprint"] and r["size"]:
            contents.setdefault(r["fingerprint"], []).append(r)
        if r["duration"] and r["artist"] != UNKNOWN_ARTIST:
            key = text.recording_key(r["artist"], r["title"], os.path.splitext(os.path.basename(r["path"]))[0])
            if key:
                songs.setdefault(key[:-1], {}).setdefault(key[-1], []).append(r)
    for group in contents.values():
        join(group)
    for guests in songs.values():
        # Jeden plik ma „feat.”, drugi nie: to samo nagranie. Różni goście to różne nagrania, a wtedy brak „feat.” też coś znaczy.
        groups = list(guests.values()) if len([g for g in guests if g]) > 1 else [[r for g in guests.values() for r in g]]
        for group in groups:
            for same in _by_length(group):
                join(same)

    found: dict[int, list] = {}
    for r in rows.values():
        found.setdefault(root(r["id"]), []).append(r)
    out = []
    for files in found.values():
        if len(files) < 2:
            continue
        ranks = {r["id"]: rank(r, r["id"] in broken) for r in files}
        files.sort(key=lambda r: (r["size"], r["path"]))
        files.sort(key=lambda r: ranks[r["id"]], reverse=True)
        top = {i for i, value in ranks.items() if value == ranks[files[0]["id"]]}
        marks = {r["fingerprint"] for r in files}
        out.append({"match": "content" if len(marks) == 1 and None not in marks and files[0]["size"] else "tags", "files": files,
                    "best": top if len(top) < len(files) else set(), "bytes": sum(r["size"] for r in files[1:])})
    out.sort(key=lambda g: (-g["bytes"], g["files"][0]["id"]))
    return out


# --- niski bitrate -------------------------------------------------------------------

_LOW = f"bitrate IS NOT NULL AND bitrate < ? AND format NOT IN ({', '.join(repr(f) for f in LOSSLESS)})"


def low_count(conn: sqlite3.Connection, below: int) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM tracks WHERE {_LOW}", (below - ROUNDING,)).fetchone()[0]


def low(conn: sqlite3.Connection, below: int, limit: int, offset: int) -> list[sqlite3.Row]:
    return conn.execute(f"SELECT * FROM tracks WHERE {_LOW} ORDER BY bitrate, sort_artist, sort_title, id LIMIT ? OFFSET ?",
                        (below - ROUNDING, limit, offset)).fetchall()


# --- uszkodzenia ---------------------------------------------------------------------

_EVENT = re.compile(r"Error submitting packet|Error while decoding|Decoding error|CRC mismatch")
_REPEATED = re.compile(r"Last message repeated (\d+) times")
_PICTURE = re.compile(r"^\[(?:mjpeg|png|webp|bmp|gif)\b")  # zepsuta okładka to nie zepsuty dźwięk


def count_errors(stderr: str) -> int:
    """Liczba zdarzeń, nie linii: jeden zły fragment to u ffmpeg dwa lub trzy komunikaty."""
    lines = [line for line in stderr.splitlines() if line.strip() and not _PICTURE.match(line)]
    events, counted = 0, False
    for line in lines:
        if m := _REPEATED.search(line):
            events += int(m[1]) if counted else 0
        else:
            counted = bool(_EVENT.search(line))
            events += counted
    return events or int(bool(lines))


def _true_length(path: Path, duration: float | None) -> float | None:
    """Długość zapisana w pliku. None, gdy to tylko szacunek z rozmiaru (MP3 bez nagłówka, surowe AAC)."""
    ext = path.suffix.lower()
    if ext == ".aac":
        return None
    if ext == ".mp3":
        try:
            return duration if MP3(path).info.bitrate_mode != BitrateMode.UNKNOWN else None
        except (MutagenError, OSError):
            return None
    return duration


def _tail_tag(path: Path) -> bool:
    """Tag ID3v1 lub APE na końcu pliku: dekoder zgłasza na nim błąd, choć nagranie jest całe."""
    with open(path, "rb") as f:
        f.seek(max(0, os.fstat(f.fileno()).st_size - 160))
        tail = f.read()
    return tail[-128:-125] == b"TAG" or b"APETAGEX" in tail


def judge(path: Path, duration: float | None, code: int, decoded: float, stderr: str) -> tuple[str, str]:
    """(kod problemu albo „”, opis dla administratora)."""
    if decoded <= 0:
        return "unreadable", "Nie da się odtworzyć: w pliku nie ma czytelnego dźwięku."
    length = _true_length(path, duration)
    missing = length - decoded if length else 0.0
    if missing > MISSING:
        return "truncated", f"Nagranie jest ucięte: brakuje {round(missing)} z {round(length)} s."
    errors = count_errors(stderr)
    # Pojedynczy błąd bez ubytku to zwykle śmieci za ostatnią ramką. We FLAC każda ramka się liczy, chyba że to doklejony tag.
    if errors == 1 and code == 0 and missing <= GAP and (path.suffix.lower() != ".flac" or _tail_tag(path)):
        errors = 0
    if errors or code:
        return "errors", f"Błędy przy dekodowaniu: {max(1, errors)}. W nagraniu mogą być trzaski albo przeskoki."
    return "", ""


class QualityService:
    def __init__(self, db_path: Path, store: Path, turn: threading.Lock | None = None):
        self.db_path, self.store = db_path, store
        self.turn = turn or threading.Lock()    # wspólny z pozostałymi sprawdzaniami plików: naraz pracuje jedno, reszta czeka
        self._lock = threading.Lock()           # stan przebiegu i wyniki
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._run: dict | None = None           # {done, total, skipped, waiting}
        self._results, self._last = self._load()  # {id: [mtime, size, kod, opis]}

    # --- wyniki --------------------------------------------------------------------------

    def _load(self) -> tuple[dict[int, list], dict | None]:
        try:
            data = json.loads(self.store.read_text("utf-8"))
            return {int(k): v for k, v in data["files"].items() if len(v) == 4}, data.get("last")
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:  # np. ucięty zapis: sprawdzimy jeszcze raz
            log.warning("Wyniki sprawdzania plików nie dały się odczytać: %s", exc)
        return {}, None

    def _save(self) -> None:
        with self._lock:
            data = json.dumps({"last": self._last, "files": self._results}, ensure_ascii=False)
        tmp = self.store.with_suffix(".tmp")
        try:
            tmp.write_text(data, "utf-8")
            os.replace(tmp, self.store)
        except OSError as exc:  # brak miejsca nie może przerwać sprawdzania
            log.warning("Wyniki sprawdzania plików nie zapisały się: %s", exc)

    def problems(self, conn: sqlite3.Connection) -> tuple[list[tuple[int, str, str]], int]:
        """([(id, kod, opis)], ile plików sprawdzono). Wynik dla pliku, który się od tego czasu zmienił, już się nie liczy."""
        found, checked = [], 0
        with self._lock:
            for r in conn.execute("SELECT id, mtime, size, duration FROM tracks ORDER BY sort_artist, sort_title, id"):
                result = self._results.get(r["id"])
                if result and result[:2] != [r["mtime"], r["size"]]:
                    result = None
                checked += result is not None
                if not r["size"]:
                    found.append((r["id"], "unreadable", "Plik jest pusty."))
                elif result and result[2]:
                    found.append((r["id"], result[2], result[3]))
                elif r["duration"] is None:
                    found.append((r["id"], "header", "Nie da się odczytać długości ani bitrate." + (
                        " Dźwięk się odtwarza, ale plik może źle działać w innych odtwarzaczach." if result else " Sprawdź plik, żeby wiedzieć, czy się odtwarza.")))
        found.sort(key=lambda p: PROBLEMS.get(p[1], 9))
        return found, checked

    def state(self, tracks: int, checked: int) -> dict:
        with self._lock:
            run = self._run or {"done": 0, "total": 0, "waiting": False}
            return {"running": self._run is not None, "waiting": run["waiting"], "done": run["done"], "total": run["total"], "checked": checked, "tracks": tracks, "last": self._last}

    # --- przebieg ------------------------------------------------------------------------

    def running(self) -> bool:
        with self._lock:
            return self._run is not None

    def start(self, conn: sqlite3.Connection, *, full: bool = False) -> bool:
        """False, gdy sprawdzanie już trwa. Bez `full` pomija pliki sprawdzone i od tego czasu niezmienione."""
        rows = self._wanted(conn.execute("SELECT id, path, mtime, size, duration, disk_mtime, disk_size, format, bitrate, sample_rate FROM tracks ORDER BY id").fetchall())
        roots = [Path(p) for p in db.get_setting(conn, "library_dirs", [])]
        with self._lock:
            if self._run is not None:
                return False
            known = {r["id"] for r in rows}
            self._results = {k: v for k, v in self._results.items() if k in known}
            todo = [dict(r) for r in rows if full or (self._results.get(r["id"]) or [])[:2] != [r["mtime"], r["size"]]]
            self._run = {"done": 0, "total": len(todo), "skipped": 0, "waiting": True}
            self._stop.clear()
            self._thread = threading.Thread(target=self._work, args=(todo, roots), name="melodex-quality", daemon=True)
            self._thread.start()
        return True

    @staticmethod
    def _wanted(rows: list) -> list:
        """Które utwory w ogóle sprawdzać."""
        return rows

    def stop(self, wait: float = 5.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(wait)

    def _work(self, todo: list[dict], roots: list[Path]) -> None:
        while not self.turn.acquire(timeout=0.3):
            if self._stop.is_set():             # nic nie zrobił, więc ostatnie sprawdzanie zostaje to samo
                with self._lock:
                    self._run = None
                return
        try:
            with self._lock:
                self._run["waiting"] = False
            self._go(todo, roots)
        finally:
            self.turn.release()

    def _go(self, todo: list[dict], roots: list[Path]) -> None:
        reason, saved = "done", time.monotonic()
        try:
            for r in todo:
                if self._stop.is_set():
                    reason = "stopped"
                    break
                result = self.check(r, roots)
                if self._stop.is_set() and result is None:  # przerwany w połowie, nie pominięty
                    reason = "stopped"
                    break
                with self._lock:
                    self._run["done"] += 1
                    if result is None:
                        self._run["skipped"] += 1
                    else:
                        self._results[r["id"]] = [r["mtime"], r["size"], *result]
                if time.monotonic() - saved > SAVE_EVERY:
                    self._save()
                    saved = time.monotonic()
        except Exception:  # np. brak ffmpeg
            log.exception("Sprawdzanie plików przerwane")
            reason = "error"
        with self._lock:
            run, self._run = self._run, None
            self._last = {"finished": utcnow(), "reason": reason, "done": run["done"], "skipped": run["skipped"]}
        self._save()

    @staticmethod
    def _unchanged(r: dict) -> bool:
        try:
            st = os.stat(r["path"])
        except OSError:
            return False
        return (st.st_mtime, st.st_size) == on_disk(r)

    def check(self, r: dict, roots: list[Path]) -> tuple[str, str] | None:
        """None: pliku nie dało się teraz ocenić (zniknął, zmienił się, leży poza biblioteką, dysk nie odpowiada)."""
        path = Path(r["path"])
        if not is_within(path, roots) or not self._unchanged(r):
            return None
        if not r["size"]:
            return "unreadable", "Plik jest pusty."
        try:
            with open(path, "rb") as f:
                f.read(1)
        except PermissionError:
            return "unreadable", "Melodex nie ma prawa odczytać tego pliku."
        except OSError:
            return None
        decoded = self._decode(path)
        if decoded is None:
            return None
        result = judge(path, r["duration"], *decoded)
        # Odłączony w trakcie udział sieciowy wygląda jak uszkodzony plik, więc zły wynik wymaga, żeby plik nadal tam był.
        return result if not result[0] or self._unchanged(r) else None

    def _decode(self, path: Path) -> tuple[int, float, str] | None:
        """(kod wyjścia, zdekodowane sekundy, komunikaty) albo None po zatrzymaniu lub przekroczeniu czasu."""
        nice = ["nice", "-n", "19"] if shutil.which("nice") else []
        proc = subprocess.Popen(
            [*nice, "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-v", "error", "-threads", "1", "-i", str(path),
             "-map", "0:a:0", "-f", "null", "-progress", "pipe:1", "-"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        deadline = time.monotonic() + FILE_LIMIT
        while True:
            try:
                out, err = proc.communicate(timeout=0.3)
                break
            except subprocess.TimeoutExpired:
                if self._stop.is_set() or time.monotonic() > deadline:
                    proc.kill()
                    proc.communicate()
                    return None
        times = re.findall(rb"^out_time_us=(\d+)", out, re.MULTILINE)
        return proc.returncode, int(times[-1]) / 1e6 if times else 0.0, err.decode("utf-8", "replace")
