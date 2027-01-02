"""Przyrostowe skanowanie folderów biblioteki w wątku tła."""
from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from contextlib import nullcontext
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import artists, db, edits, lyrics, metadata, search, visibility
from .config import AUDIO_EXTENSIONS, SKIP_DIRS, Settings
from .text import fold, main_artist, song_key

log = logging.getLogger(__name__)

BATCH = 50
SAMPLE = 64 * 1024     # trzy fragmenty tej wielkości rozpoznają przeniesiony plik bez czytania go w całości
TEMP = ".melodex-zapis-"     # początek nazwy pliku roboczego przy zapisie poprawek (filewrites.py)
FILL_SECONDS = 10      # tyle najwyżej trwa dopełnianie skrótów po skanie z melodex-cli; usługa kończy je w tle


def utcnow(at: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if at is None else at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class ScanState:
    running: bool = False
    processed: int = 0
    total: int = 0
    added: int = 0
    updated: int = 0
    removed: int = 0
    errors: int = 0
    missing: int = 0       # niedostępne foldery biblioteki
    last_scan: str | None = None
    last_error: str | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def snapshot(self) -> dict:
        # Nie asdict(): ono robi deepcopy wszystkich pól, a threading.Lock się nie kopiuje (TypeError).
        with self._lock:
            return {f.name: getattr(self, f.name) for f in fields(self) if f.name != "_lock"}


def iter_audio_files(dirs: list[Path], sidecars: dict[str, list[Path]] | None = None, leftovers: list[Path] | None = None):
    """Pliki audio; do `sidecars` trafiają leżące obok pliki z tekstem (.lrc, .txt) o tej samej nazwie, a do `leftovers` porzucone pliki robocze."""
    seen: set[str] = set()
    for root in dirs:
        if not root.is_dir():
            log.warning("Folder biblioteki nie istnieje: %s", root)
            continue
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
            texts: dict[str, list[Path]] = {}
            for name in filenames:
                stem, ext = os.path.splitext(name)
                if ext.lower() in lyrics.SIDECARS and not name.startswith("."):
                    texts.setdefault(stem, []).append(Path(dirpath, name))
            for name in sorted(filenames):
                if leftovers is not None and name.startswith(TEMP):
                    leftovers.append(Path(dirpath, name))
                if name.startswith(".") or os.path.splitext(name)[1].lower() not in AUDIO_EXTENSIONS:
                    continue
                full = os.path.join(dirpath, name)
                if full not in seen:  # foldery mogą się zagnieżdżać
                    seen.add(full)
                    if sidecars is not None and (found := texts.get(os.path.splitext(name)[0])):
                        sidecars[full] = found
                    yield Path(full)


def _stat(path: Path) -> tuple[float, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_mtime, st.st_size


def fingerprint(path: Path, size: int) -> str:
    """Rozmiar i skrót początku, środka i końca pliku."""
    digest = hashlib.blake2b(digest_size=16)
    with open(path, "rb") as f:
        for at in sorted({0, max(0, size // 2 - SAMPLE // 2), max(0, size - SAMPLE)}):
            f.seek(at)
            digest.update(f.read(SAMPLE))
    return f"{size}-{digest.hexdigest()}"


def unmounted(conn, path: str) -> bool:
    """Czy folder biblioteki z tym plikiem zniknął w całości, np. odłączony udział sieciowy: nie ma go albo jest pusty."""
    for d in db.get_setting(conn, "library_dirs", []):
        if _inside(path, [Path(d)]):
            try:
                with os.scandir(d) as entries:
                    return next(entries, None) is None
            except OSError:
                return True
    return False


# Usunięte utwory z opisem z pliku, a nie z poprawki administratora: po nim poznajemy plik, który wrócił na swoje miejsce.
_GONE = ("SELECT g.id, g.path, g.fingerprint, COALESCE(t.file_value, g.title) AS title, COALESCE(a.file_value, g.artist) AS artist "
         "FROM gone_tracks g LEFT JOIN track_edits t ON t.track_id = g.id AND t.field = 'title' "
         "LEFT JOIN track_edits a ON a.track_id = g.id AND a.field = 'artist' ")


def on_disk(row) -> tuple[float, int]:
    """(czas zmiany, rozmiar), jakie plik miał przy ostatnim odczycie. Po zapisie poprawek inne niż `mtime` i `size` nagrania."""
    return (row["mtime"], row["size"]) if row["disk_mtime"] is None else (row["disk_mtime"], row["disk_size"])


def _inside(path: str, folders: list[Path]) -> bool:
    return path.startswith(tuple(str(f).rstrip(os.sep) + os.sep for f in folders))


def pair(new: dict[str, str], old: dict[str, tuple[int, str]]) -> dict[str, int]:
    """{nowa ścieżka: id} dla tych samych plików pod inną nazwą. `new`: ścieżka -> skrót, `old`: ścieżka -> (id, skrót).

    Tylko dopasowania jeden do jednego. Kopie tego samego pliku rozstrzyga niezmieniona nazwa, a gdy i ona się powtarza, nic.
    """
    found: dict[str, int] = {}
    for key in (lambda path, mark: mark, lambda path, mark: (mark, os.path.basename(path))):
        sources: dict[object, list[int]] = {}
        targets: dict[object, list[str]] = {}
        used = set(found.values())
        for path, (track_id, mark) in old.items():
            if track_id not in used:
                sources.setdefault(key(path, mark), []).append(track_id)
        for path, mark in new.items():
            if path not in found:
                targets.setdefault(key(path, mark), []).append(path)
        for k, paths in targets.items():
            if len(paths) == 1 and len(sources.get(k, ())) == 1:
                found[paths[0]] = sources[k][0]
    return found


class Scanner:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.state = ScanState()
        self._run_lock = threading.Lock()
        self._fill_lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._leftovers: list[Path] = []
        self.after_scan: Callable[[], None] = lambda: None  # pobranie gatunków z Navidrome

    # --- API publiczne -------------------------------------------------------
    def start_async(self) -> bool:
        """Uruchamia skan w tle. False, gdy skan już trwa."""
        if not self._run_lock.acquire(blocking=False):
            return False
        with self.state._lock:
            self.state.running = True  # ustawione od razu, żeby GET /api/scan nie „mrugał”
        threading.Thread(target=self._run_locked, name="melodex-scan", daemon=True).start()
        return True

    def take_leftovers(self) -> list[Path]:
        found, self._leftovers = self._leftovers, []
        return found

    def scan_blocking(self) -> None:
        with self._run_lock:
            self._scan()
        self.after_scan()
        self._fill_fingerprints(time.monotonic() + FILL_SECONDS)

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
        self.after_scan()
        self._fill_fingerprints()  # już po skanie: niczego nie blokuje, a nowy skan je przerywa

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
            st.added = st.updated = st.removed = st.errors = st.missing = 0
            st.last_error = None
        started, started_at = time.monotonic(), time.time() - 2
        try:
            with db.closing(db.connect(self.settings.db_path)) as conn:
                dirs = [Path(p) for p in db.get_setting(conn, "library_dirs", [])]
                # Najpierw baza, potem dysk: utwór dodany w tym czasie przez add() nie wygląda wtedy na zniknięty.
                known = {r["path"]: (r["id"], r["mtime"], r["size"], r["lyrics_sig"], r["fingerprint"])
                         for r in conn.execute("SELECT id, path, COALESCE(disk_mtime, mtime) AS mtime, COALESCE(disk_size, size) AS size, lyrics_sig, "
                                                "COALESCE(disk_mark, fingerprint) AS fingerprint FROM tracks")}
                sidecars: dict[str, list[Path]] = {}
                leftovers: list[Path] = []
                files = list(iter_audio_files(dirs, sidecars, leftovers))
                self._leftovers = leftovers
                with st._lock:
                    st.total = len(files)

                present = {str(p) for p in files}
                # Folder skonfigurowany, ale niedostępny (np. odmontowany udział): NIE kasujemy
                # jego utworów, bo stracilibyśmy liczniki. Usunięty z ustawień -> kasujemy.
                missing = [d for d in dirs if not d.is_dir()]
                vanished = {p: row for p, row in known.items() if p not in present and not _inside(p, missing)}
                gone = {r["path"]: r for r in conn.execute(f"{_GONE} ORDER BY g.id")} if any(p not in known for p in present) else {}
                moved, marks = self._recognize([p for p in files if str(p) not in known], vanished, gone)
                kept = set(moved.values())
                reparse = db.get_setting(conn, "parser_version") != metadata.PARSER_VERSION
                if reparse:
                    log.info("Nowa wersja parsera (%s) — ponowny odczyt metadanych", metadata.PARSER_VERSION)
                pending: list[tuple] = []
                pending_lyrics: list[tuple] = []

                for path in files:
                    key = str(path)
                    try:
                        stt = path.stat()
                    except OSError:
                        self._bump("errors")
                        continue
                    prev = known.get(key)
                    sig, texts = lyrics.signature(sidecars.get(key, []), dirs)
                    if not reparse and prev and prev[1] == stt.st_mtime and prev[2] == stt.st_size:
                        if prev[3] != sig:  # nowy lub zmieniony .lrc/.txt albo pierwszy skan z obsługą tekstów
                            found = lyrics.from_files(texts, lambda: metadata.embedded_lyrics(path))
                            pending_lyrics.append((prev[0], sig, found))
                            if len(pending_lyrics) >= BATCH:
                                self._flush_lyrics(conn, pending_lyrics)
                        self._bump("processed")
                        continue
                    try:
                        meta = metadata.read(path)
                        same = prev and prev[1] == stt.st_mtime and prev[2] == stt.st_size
                        mark = marks.get(key) or (prev[4] if same else None) or fingerprint(path, stt.st_size)
                    except Exception as exc:
                        log.exception("Błąd odczytu %s", path)
                        with st._lock:
                            st.errors += 1
                            st.last_error = f"{path.name}: {exc}"
                        self._bump("processed")
                        continue
                    found = lyrics.from_files(texts, lambda: meta.lyrics)
                    track_id = prev[0] if prev else moved.get(key) or self._returned(gone.get(key), meta, kept)
                    pending.append((track_id, path, stt, meta, sig, found, mark))
                    if len(pending) >= BATCH:
                        self._flush(conn, pending)
                    self._bump("processed")
                self._flush(conn, pending)
                self._flush_lyrics(conn, pending_lyrics)

                missing = [d for d in dirs if not d.is_dir()]  # jeszcze raz: udział mógł zniknąć w trakcie skanu
                if missing:
                    with st._lock:
                        st.missing = len(missing)
                        st.last_error = "Niedostępne foldery: " + ", ".join(map(str, missing))

                # Bez przeniesionych, także tych, których nowego pliku nie dało się teraz odczytać: następny skan spróbuje znowu.
                removed = [(row[0], p) for p, row in vanished.items() if row[0] not in kept and not _inside(p, missing)]
                if removed:   # plik, który właśnie zamieniamy na poprawiony (filewrites.py), mógł wypaść z listy plików folderu
                    busy = {r[0] for r in conn.execute("SELECT track_id FROM file_writes WHERE state != 'done' OR at > ? "
                                                     "UNION SELECT track_id FROM file_trash WHERE kind = 'swap' AND (state != 'trashed' OR at > ?) "
                                                     "UNION SELECT track_id FROM file_renames WHERE state != 'done' OR at > ?", (utcnow(started_at),) * 3)}
                    removed = [(i, p) for i, p in removed if i not in busy]
                if removed:
                    with db.transaction(conn):  # ścieżka też: utwór mógł już dostać nowy plik z add()
                        removed = [(i, p) for i, p in removed if conn.execute("DELETE FROM tracks WHERE id = ? AND path = ?", (i, p)).rowcount]
                        for track_id, _ in removed:
                            search.unindex(conn, track_id)
                    with st._lock:
                        st.removed = len(removed)
                with db.transaction(conn):
                    artists.unify(conn)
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

    @staticmethod
    def _recognize(new: list[Path], vanished: dict[str, tuple], gone: dict) -> tuple[dict[str, int], dict[str, str]]:
        """Nowe pliki, które są przeniesionymi utworami: ({ścieżka: id}, {ścieżka: policzony skrót}).

        Najpierw utwory, które zniknęły właśnie teraz, potem usunięte wcześniej. Czytamy tylko pliki o pasującym rozmiarze.
        """
        now = {p: (row[0], row[4]) for p, row in vanished.items() if row[4]}
        before = {p: (r["id"], r["fingerprint"]) for p, r in gone.items() if r["fingerprint"]}
        sizes = {mark.split("-")[0] for _, mark in (*now.values(), *before.values())}
        marks: dict[str, str] = {}
        for path in new if sizes else ():
            try:
                size = path.stat().st_size
                if str(size) in sizes:
                    marks[str(path)] = fingerprint(path, size)
            except OSError:  # zgłosi go pętla skanu
                pass
        moved = pair(marks, now)
        return {**pair({p: m for p, m in marks.items() if p not in moved}, before), **moved}, marks

    @staticmethod
    def _returned(gone, meta, taken: set[int]) -> int | None:
        """Id utworu, który wrócił na swoje miejsce ze zmienioną treścią (np. nowe tagi), ale nadal jest tym samym utworem."""
        same = gone and (fold(gone["title"]), fold(gone["artist"])) == (fold(meta.title), fold(meta.artist))
        return gone["id"] if same and gone["id"] not in taken else None

    def _fill_fingerprints(self, deadline: float | None = None) -> None:
        """Skróty utworów sprzed wersji, która je zapisuje. Ustępuje nowemu skanowi, a reszta czeka na następny."""
        def interrupted() -> bool:
            return self._stop.is_set() or self._run_lock.locked() or bool(deadline and time.monotonic() > deadline)

        if not self._fill_lock.acquire(blocking=False):
            return
        try:
            with db.closing(db.connect(self.settings.db_path)) as conn:
                rows = conn.execute("SELECT id, path, mtime, size FROM tracks WHERE fingerprint IS NULL").fetchall()
                for at in range(0, len(rows), BATCH):
                    if interrupted():
                        return
                    done = []
                    for r in rows[at:at + BATCH]:
                        try:
                            stt = os.stat(r["path"])
                            if (stt.st_mtime, stt.st_size) == (r["mtime"], r["size"]):  # zmieniony odczyta skan
                                done.append((fingerprint(Path(r["path"]), r["size"]), r["id"], r["path"], r["mtime"]))
                        except OSError:
                            continue
                    with db.transaction(conn):
                        conn.executemany("UPDATE tracks SET fingerprint = ? WHERE id = ? AND path = ? AND mtime = ?", done)
        except Exception as exc:  # to tylko przygotowanie na przyszłe przenosiny
            log.warning("Dopełnianie skrótów plików przerwane: %s", exc)
        finally:
            self._fill_lock.release()

    def _bump(self, attr: str) -> None:
        with self.state._lock:
            setattr(self.state, attr, getattr(self.state, attr) + 1)

    def add(self, path: Path) -> int:
        """Dodaje do katalogu jeden plik, który już leży w folderze biblioteki, i zwraca id utworu. Także w trakcie skanu."""
        stt, meta = path.stat(), metadata.read(path)
        mark, key = fingerprint(path, stt.st_size), str(path)
        with db.closing(db.connect(self.settings.db_path)) as conn, db.transaction(conn):
            dirs = [Path(p) for p in db.get_setting(conn, "library_dirs", [])]
            sig, texts = lyrics.signature([p for p in map(path.with_suffix, lyrics.SIDECARS) if p.is_file()], dirs)
            missing = [d for d in dirs if not d.is_dir()]
            vanished = {r["path"]: (r["id"], r["mtime"], r["size"], r["lyrics_sig"], r["fingerprint"])
                        for r in conn.execute("SELECT id, path, mtime, size, lyrics_sig, COALESCE(disk_mark, fingerprint) AS fingerprint FROM tracks "
                                              "WHERE disk_mark = ? OR (disk_mark IS NULL AND fingerprint = ?)", (mark, mark))
                        if not os.path.exists(r["path"]) and not _inside(r["path"], missing)}
            gone = {r["path"]: r for r in conn.execute(f"{_GONE} WHERE g.path = ? OR g.fingerprint = ? ORDER BY g.id", (key, mark))}
            moved, _ = self._recognize([path], vanished, gone)
            track_id = moved.get(key) or self._returned(gone.get(key), meta, set())
            self._flush(conn, [(track_id, path, stt, meta, sig, lyrics.from_files(texts, lambda: meta.lyrics), mark)], count=False)
            track_id, artist = conn.execute("SELECT id, artist FROM tracks WHERE path = ?", (key,)).fetchone()
            artists.unify(conn, artist)
        return track_id

    def refresh(self, conn, track_id: int, path: Path, mark: str, prepare: Callable[[str | None], None]) -> None:
        """Katalog po zapisie poprawek w pliku (filewrites.py). Nagranie jest to samo, więc zostają gotowe wyniki, data dodania i liczniki.
        `prepare(skrót tekstu z pliku)` działa w tej samej transakcji, przed odczytem opisów do katalogu."""
        stt, meta = path.stat(), metadata.read(path)
        dirs = [Path(p) for p in db.get_setting(conn, "library_dirs", [])]
        sig, texts = lyrics.signature([p for p in map(path.with_suffix, lyrics.SIDECARS) if p.is_file()], dirs)
        found = lyrics.from_files(texts, lambda: meta.lyrics)
        with db.transaction(conn):
            conn.execute("UPDATE tracks SET disk_mtime = ?, disk_size = ?, disk_mark = ? WHERE id = ? AND path = ?", (stt.st_mtime, stt.st_size, mark, track_id, str(path)))
            prepare(lyrics.digest(found))
            self._flush(conn, [(track_id, path, stt, meta, sig, found, mark)], count=False)
            row = conn.execute("SELECT artist FROM tracks WHERE id = ?", (track_id,)).fetchone()
            if row:
                artists.unify(conn, row["artist"])

    def _flush(self, conn, pending: list[tuple], count: bool = True) -> None:
        if not pending:
            return
        added = updated = 0
        fresh: list[int] = []
        now = utcnow()
        with nullcontext() if conn.in_transaction else db.transaction(conn):
            # Id nadajemy sami: SQLite dałby nowemu utworowi numer usuniętego, a z nim miejsce na cudzych listach.
            next_id = conn.execute("SELECT MAX(COALESCE((SELECT MAX(id) FROM tracks), 0), "
                                   "COALESCE((SELECT MAX(id) FROM gone_tracks), 0)) + 1").fetchone()[0]
            for track_id, path, stt, m, sig, found, mark in pending:
                # Od początku skanu mogło się to zmienić: plik wgrany przez stronę ma już swój wiersz, a skasowanego przez nią już nie ma.
                if row := conn.execute("SELECT * FROM tracks WHERE path = ?", (str(path),)).fetchone():
                    track_id = row["id"]
                elif not path.exists():
                    continue
                row = row or conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
                seen = (stt.st_mtime, stt.st_size)
                # Zapis poprawek w pliku (filewrites.py) trwa albo skończył się po naszym odczycie. Nowy stan jest już w bazie lub zaraz w niej będzie.
                if count and row and (conn.execute("SELECT 1 FROM file_writes WHERE track_id = ? AND state != 'done'", (row["id"],)).fetchone()
                                      or (row["disk_mtime"] is not None and seen != on_disk(row) and _stat(path) == on_disk(row))):
                    continue
                ours = bool(row) and row["disk_mtime"] is not None and (seen == on_disk(row) or mark == row["disk_mark"])
                back = None if row else conn.execute("SELECT fingerprint FROM gone_tracks WHERE id = ?", (track_id,)).fetchone()
                changed = seen != on_disk(row) if row else bool(back and back["fingerprint"] != mark)
                values = dict(
                    path=str(path), mtime=stt.st_mtime, size=stt.st_size, title=m.title,
                    artist=m.artist, album=m.album, genre=m.genre, file_genre=m.genre, year=m.year,
                    track_no=m.track_no, duration=m.duration, bitrate=m.bitrate,
                    sample_rate=m.sample_rate, format=path.suffix.lower().lstrip("."),
                    has_cover=int(m.has_cover), sort_title=fold(m.title), sort_artist=fold(m.artist),
                    main_artist=main_artist(m.artist), own_artist=None,
                    folder=str(path.parent),
                    song_key=song_key(m.title), lyrics_sig=sig, fingerprint=mark,
                    disk_mtime=None, disk_size=None, disk_mark=None,
                )
                if ours:     # to samo nagranie z nowym opisem, także przeniesione w inne miejsce
                    values |= {"mtime": row["mtime"], "size": row["size"], "fingerprint": row["fingerprint"],
                               "disk_mtime": stt.st_mtime, "disk_size": stt.st_size, "disk_mark": mark}
                if track_id is None or conn.execute("SELECT 1 FROM tracks WHERE id = ?", (track_id,)).fetchone() is None:
                    if track_id is None:
                        track_id, next_id = next_id, next_id + 1
                        fresh.append(track_id)
                    else:  # wrócił po usunięciu: to samo id przywraca go na listach i w ulubionych
                        conn.execute("DELETE FROM gone_tracks WHERE id = ?", (track_id,))
                    values["id"], values["added_at"] = track_id, now
                    cols = ", ".join(values)
                    marks = ", ".join(f":{k}" for k in values)
                    conn.execute(f"INSERT INTO tracks({cols}) VALUES({marks})", values)
                    added += 1
                else:
                    sets = ", ".join(f"{k}=:{k}" if k != "genre" else "genre=COALESCE(nav_genre, :genre)" for k in values)
                    conn.execute(f"UPDATE tracks SET {sets} WHERE id=:id", {**values, "id": track_id})
                    updated += 1
                edits.overlay(conn, track_id, scanned=True, changed=changed)
                if changed:
                    lyrics.follow_file(conn, track_id, found)
                if not self._store_lyrics(conn, track_id, found):  # zapis tekstu sam odświeża indeks
                    search.index_track(conn, track_id)
            visibility.arrived(conn, fresh)
        if count:
            with self.state._lock:
                self.state.added += added
                self.state.updated += updated
        pending.clear()

    def _flush_lyrics(self, conn, pending: list[tuple]) -> None:
        if not pending:
            return
        with db.transaction(conn):
            for track_id, sig, found in pending:
                self._store_lyrics(conn, track_id, found)
                conn.execute("UPDATE tracks SET lyrics_sig = ? WHERE id = ?", (sig, track_id))
        pending.clear()

    @staticmethod
    def _store_lyrics(conn, track_id: int, found: lyrics.Lyrics | None) -> bool:
        if found and conn.execute("SELECT 1 FROM lyrics WHERE track_id = ? AND written = ?", (track_id, lyrics.digest(found))).fetchone():
            return False     # nasz własny zapis; w bazie jest dokładniejszy, z końcami wersów
        if found:
            return lyrics.save(conn, track_id, found[0], source="file", lines=found[1])
        return lyrics.delete(conn, track_id, source="file")
