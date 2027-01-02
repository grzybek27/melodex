"""Podmiana pliku utworu na lepszy. Kontrakt: docs/API.md, „Podmiana pliku”.

Utwór zostaje ten sam: numer, listy, ulubione, oceny, liczniki i opis. Zmienia się tylko plik. Dawny trafia do kosza (filetrash.py),
więc podmianę da się cofnąć: dawny plik wraca, a tamten ląduje w koszu. Nowy plik powstaje najpierw w całości obok, na tym samym dysku,
a obie zmiany nazw poprzedza wpis w bazie, z którego settle() po nagłym wyłączeniu poznaje, co się stało.
"""
from __future__ import annotations

import errno
import json
import logging
import os
import secrets
import shutil
import sqlite3
import threading
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from . import db, edits, lyrics, metadata, uploads
from .filetrash import SWAP, Trash
from .filewrites import FileService, Problem, _mark, _sync, explain
from .scanner import TEMP, fingerprint
from .uploads import Refused

log = logging.getLogger(__name__)

WAITING = "podmiana"             # podfolder danych: pliki przesłane, których administrator jeszcze nie zatwierdził
LENGTH = 2.0                     # sekundy różnicy, od której ostrzegamy, że to może być inne nagranie
LOSSLESS = {"flac", "wav"}


class Swap:
    def __init__(self, files: FileService, trash: Trash) -> None:
        self.files, self.trash = files, trash
        trash.swapped = self

    def replace(self, conn: sqlite3.Connection, track_id: int, source: Path) -> int:
        """`source`: sprawdzony plik poza biblioteką. Zostaje, gdzie jest; sprząta go ten, kto go tam położył."""
        row = conn.execute("SELECT * FROM main.tracks WHERE id = ?", (track_id,)).fetchone()
        if row is None:
            raise Problem("Tego utworu nie ma już w bibliotece.")
        path = Path(row["path"])
        st = self.files.examine(conn, row)
        ext = source.suffix.lower()
        target = path if path.suffix.lower() == ext else path.with_suffix(ext)
        self._free(conn, row, target)
        size = source.stat().st_size
        self.files._room(path.parent, size, 0)
        temp = self.files._temp(target)
        try:
            self._copy(source, temp, st)
            if (mark := fingerprint(temp, size)) != fingerprint(source, size):
                raise Problem("Nowy plik nie zapisał się poprawnie, więc nic nie zostało zmienione.")
            return self._exchange(conn, row, temp, target, mark, None)
        except OSError as exc:
            raise explain(exc) from exc
        finally:
            if _quiet_mark(temp) is not None and not conn.execute("SELECT 1 FROM file_trash WHERE kind = ? AND state != 'trashed' AND track_id = ?", (SWAP, track_id)).fetchone():
                with suppress(OSError):
                    temp.unlink()

    def undo(self, conn: sqlite3.Connection, e: sqlite3.Row) -> None:
        """Dawny plik wraca na swoje miejsce, a ten, który go zastąpił, trafia do kosza."""
        row = conn.execute("SELECT * FROM main.tracks WHERE id = ?", (e["track_id"],)).fetchone()
        if row is None:
            raise Problem("Tego utworu nie ma teraz w bibliotece.")
        file, known = Path(e["file"]), json.loads(e["known"])
        if not file.is_file():
            raise Problem("Pliku nie ma już w koszu na dysku.")
        self.files.examine(conn, row)
        mark = known["disk_mark"] or known["fingerprint"] or _mark(file)
        if _mark(file) != mark:
            raise Problem("W koszu leży pod tą nazwą inny plik niż ten, który przeniósł Melodex.")
        # Plik mógł w tym czasie dostać inną nazwę; wtedy dawny wraca pod nią, a nie pod starą.
        now = Path(row["path"])
        target = now if now.suffix.lower() == file.suffix.lower() else now.with_suffix(file.suffix)
        self._free(conn, row, target)
        try:
            self._exchange(conn, row, file, target, mark, e["id"])
        except OSError as exc:
            raise explain(exc) from exc

    @staticmethod
    def _free(conn: sqlite3.Connection, row: sqlite3.Row, target: Path) -> None:
        if str(target) != row["path"] and (os.path.lexists(target) or conn.execute("SELECT 1 FROM main.tracks WHERE path = ?", (str(target),)).fetchone()):
            raise Problem(f"W tym folderze jest już plik {target.name}, więc nowy nie ma się gdzie zmieścić.")

    @staticmethod
    def _copy(source: Path, temp: Path, st: os.stat_result) -> None:
        with open(source, "rb") as src, open(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644), "wb") as out:
            while chunk := src.read(1024 * 1024):
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        for step in (lambda: os.chown(temp, -1, st.st_gid), lambda: os.chown(temp, st.st_uid, -1), lambda: os.chmod(temp, st.st_mode & 0o777)):
            with suppress(OSError):      # udział sieciowy często nie zna właścicieli
                step()

    def _exchange(self, conn: sqlite3.Connection, row: sqlite3.Row, new: Path, target: Path, mark: str, back: int | None) -> int:
        """Oba pliki leżą już na tym samym dysku, więc zostają dwie zmiany nazw. `back`: wpis w koszu, z którego wraca `new`."""
        path = Path(row["path"])
        out = self.trash.place(conn, path)
        said = {f: row["own_artist"] or row["artist"] if f == "artist" else row[f] for f in edits.FIELDS}
        with db.transaction(conn):
            entry = self.trash.enter(conn, row, SWAP, row["id"], out, swap={
                "to": str(target), "from": str(new), "mark": mark, "back": back, "said": said, "has_lyrics": bool(row["has_lyrics"])})
        try:
            os.rename(path, out)
            os.rename(new, target)
            _sync(path.parent)
        except OSError as exc:
            self._finish(conn, entry)
            if not self._done(conn, entry):
                if exc.errno == errno.EXDEV:
                    raise Problem("Kosz i ten plik są na dwóch różnych dyskach, więc nic nie zostało zmienione.") from exc
                raise
            return entry
        self._finish(conn, entry)
        if not self._done(conn, entry):
            raise Problem("Ktoś zmienił te pliki w trakcie podmiany, więc wszystko zostało po staremu.")
        return entry

    @staticmethod
    def _done(conn: sqlite3.Connection, entry: int) -> bool:
        return conn.execute("SELECT 1 FROM file_trash WHERE id = ? AND state IN ('settling', 'trashed')", (entry,)).fetchone() is not None

    def _finish(self, conn: sqlite3.Connection, entry: int) -> None:
        self.settle(conn, conn.execute("SELECT * FROM file_trash WHERE id = ?", (entry,)).fetchone())

    # --- rozstrzyganie, co się stało ----------------------------------------------------------

    def settle(self, conn: sqlite3.Connection, e: sqlite3.Row) -> None:
        """Kończy podmianę albo zostawia wszystko po staremu. W katalogu zawsze jest potem plik, który naprawdę leży na miejscu."""
        s, path, out = json.loads(e["known"])["swap"], Path(e["path"]), Path(e["file"])
        new, target = Path(s["from"]), Path(s["to"])
        if e["state"] == "moving":
            if _mark(out) is None:                 # dawnego pliku nikt nie ruszył
                return self._forget(conn, e, new, s["back"])
            if _mark(target) != s["mark"]:
                if _mark(new) == s["mark"] and not os.path.lexists(target):
                    os.rename(new, target)
                elif not os.path.lexists(path):
                    os.rename(out, path)
                    return self._forget(conn, e, new, s["back"])
                else:
                    raise OSError(errno.EEXIST, "w miejscu utworu leży już inny plik")
            with db.transaction(conn):
                conn.execute("UPDATE main.tracks SET path = ?, folder = ?, mtime = 0, disk_mtime = NULL, disk_size = NULL, disk_mark = NULL WHERE id = ?",
                             (str(target), str(target.parent), e["track_id"]))
                conn.execute("UPDATE file_trash SET state = 'settling' WHERE id = ?", (e["id"],))
                if s["back"]:
                    conn.execute("DELETE FROM file_trash WHERE id = ?", (s["back"],))
        if conn.execute("SELECT 1 FROM main.tracks WHERE id = ? AND path = ?", (e["track_id"], str(target))).fetchone() and target.is_file():
            self.files.scanner.add(target)
            self._describe(conn, e["track_id"], out, s)
        with db.transaction(conn):
            conn.execute("UPDATE file_trash SET state = 'trashed' WHERE id = ?", (e["id"],))

    @staticmethod
    def _forget(conn: sqlite3.Connection, e: sqlite3.Row, new: Path, back: int | None) -> None:
        if back is None and new.name.startswith(TEMP):
            with suppress(OSError):
                new.unlink(missing_ok=True)
        with db.transaction(conn):
            conn.execute("DELETE FROM file_trash WHERE id = ?", (e["id"],))

    def _describe(self, conn: sqlite3.Connection, track_id: int, old: Path, s: dict) -> None:
        """Opis, okładka i tekst zostają takie, jakie były. Z nowego pliku bierzemy tylko to, czego dotąd brakowało."""
        row = conn.execute("SELECT * FROM main.tracks WHERE id = ?", (track_id,)).fetchone()
        now = {f: row["own_artist"] or row["artist"] if f == "artist" else row[f] for f in edits.FIELDS}
        changes = {f: v for f, v in s["said"].items() if v is not None and v != now[f]}
        try:
            tags = metadata.raw_tags(old)
            if not row["cover_edit"] and (raw := metadata._embedded_cover(old, tags)) and raw != metadata._embedded_cover(Path(row["path"]), metadata.raw_tags(Path(row["path"]))):
                if jpg := edits.make_cover(raw):
                    changes[edits.COVER] = edits.store_cover(self.files.settings.cover_edits, track_id, jpg)
            words = lyrics.from_tags(tags) if s["has_lyrics"] and not row["has_lyrics"] else None
        except Exception as exc:           # uszkodzony dawny plik to częsty powód podmiany
            log.warning("Okładka i tekst z podmienionego pliku %s: %s", old, exc)
            words = None
        if changes:
            edits.save(conn, track_id, changes)
        if words:
            lyrics.save(conn, track_id, words[0], source="manual", lines=words[1])


def _quiet_mark(path: Path) -> str | None:
    try:
        return _mark(path)
    except OSError:
        return None


# --- pliki czekające na decyzję --------------------------------------------------------------

@dataclass
class Waiting(uploads.Upload):
    track_id: int = 0
    ready: bool = False
    at: float = field(default_factory=time.time)


class Waitings:
    """Przesłane pliki leżą w katalogu danych, poza biblioteką, i znikają po podmianie, po rezygnacji, po dobie albo po restarcie."""

    def __init__(self, files: FileService) -> None:
        self.files, self.folder = files, files.settings.data_dir / WAITING
        self._lock = threading.Lock()
        self._all: dict[str, Waiting] = {}

    def sweep(self, age: float = uploads.KEEP) -> None:
        with self._lock:
            for w in [w for w in self._all.values() if time.time() - w.at > age]:
                self._all.pop(w.id).drop()
            known = {w.path.name for w in self._all.values()}
            for p in self.folder.glob("*") if self.folder.is_dir() else ():
                if p.name not in known:
                    with suppress(OSError):
                        p.unlink()

    def begin(self, track_id: int, name: str, size: int) -> Waiting:
        ext = os.path.splitext(uploads.safe_name(name))[1]
        if size <= 0:
            raise Refused("Ten plik jest pusty", 422)
        if size > uploads.MAX_FILE:
            raise Refused(f"Plik jest za duży. Jeden może mieć najwyżej {uploads.size_text(uploads.MAX_FILE)}.", 422)
        self.sweep()
        self.folder.mkdir(parents=True, exist_ok=True)
        if size > shutil.disk_usage(self.folder).free - uploads.RESERVE:
            raise Refused("W kontenerze Melodexa brakuje miejsca na ten plik.", space=True)
        key = secrets.token_hex(16)
        w = Waiting(key, name, size, self.folder / f"{key}{ext}", track_id=track_id)
        w.path.touch(exist_ok=False)
        with self._lock:
            self._all[key] = w
        return w

    def find(self, key: str) -> Waiting:
        with self._lock:
            w = self._all.get(key)
        if w is None or not w.path.is_file():
            raise Refused(uploads.UNKNOWN, 404)
        w.at = time.time()
        return w

    def drop(self, key: str) -> None:
        with self._lock:
            w = self._all.pop(key, None)
        if w:
            with w.lock:
                w.owner = None
                w.drop()

    def compare(self, conn: sqlite3.Connection, w: Waiting) -> dict:
        """Dawny i nowy plik obok siebie, z ostrzeżeniami. Nieodtwarzalnego nie da się zatwierdzić."""
        if w.received != w.size:
            raise Refused("Plik nie dotarł jeszcze w całości", received=w.received)
        row = conn.execute("SELECT * FROM main.tracks WHERE id = ?", (w.track_id,)).fetchone()
        if row is None:
            raise Refused("Tego utworu nie ma już w bibliotece.", 404)
        try:
            meta = metadata.read(w.path)
        except Exception as exc:
            raise Refused(uploads.UNREADABLE, 422) from exc
        if not meta.duration or not uploads.playable(w.path, meta.duration):
            raise Refused(uploads.UNREADABLE, 422)
        mark, form = fingerprint(w.path, w.size), w.path.suffix[1:]
        if mark in (row["fingerprint"], row["disk_mark"]):
            raise Refused("To dokładnie ten sam plik, który już jest w sklepie.", 422)
        old = {k: row[k] for k in ("format", "bitrate", "sample_rate", "duration", "title", "artist")} | {"size": row["disk_size"] or row["size"]}
        new = {"format": form, "bitrate": meta.bitrate, "sample_rate": meta.sample_rate, "duration": meta.duration, "title": meta.title, "artist": meta.artist, "size": w.size}
        warnings = []
        if row["duration"] and abs(row["duration"] - meta.duration) > LENGTH:
            warnings.append("length")
        if row["format"] in LOSSLESS and form not in LOSSLESS:
            warnings.append("lossy")
        elif row["format"] not in LOSSLESS and form not in LOSSLESS and (meta.bitrate or 0) < (row["bitrate"] or 0):
            warnings.append("bitrate")
        elsewhere = conn.execute("SELECT id, title, artist FROM main.tracks WHERE ? IN (fingerprint, disk_mark) AND id != ?", (mark, row["id"])).fetchone()
        w.ready = True
        return {"id": w.id, "track_id": row["id"], "old": old, "new": new, "warnings": warnings, "same_as": dict(elsewhere) if elsewhere else None}
