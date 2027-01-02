"""Kosz na pliki z biblioteki. Kontrakt: docs/API.md, „Zapisywanie w plikach”.

Do kosza trafia scalona kopia (merges.py), której główny utwór ma swój plik na dysku, utwór, który administrator sam usunął ze sklepu,
albo plik zastąpiony lepszym (fileswap.py). Kosz to ukryty folder w tym samym folderze
biblioteki albo podfolder w miejscu, które wybrał administrator; skaner żadnego z nich nie czyta. Przeniesienie jest zawsze zmianą nazwy na tym
samym dysku: kiedy się nie da, jest odmowa, a nie kopiowanie. Każdy wpis pamięta, gdzie leży jego plik, więc zmiana miejsca niczego nie rusza.
Na zawsze usuwa dopiero osobna, potwierdzona decyzja administratora.
"""
from __future__ import annotations

import errno
import json
import logging
import os
import secrets
import sqlite3
from pathlib import Path

from . import artists, db, folderprobe, merges, search, uploads
from .config import SKIP_DIRS, TRASH_DIRS, in_trash, is_within
from .filewrites import FileService, Problem, _hash, _mark, explain
from .scanner import _inside, fingerprint, on_disk, unmounted, utcnow
from .uploads import Refused

log = logging.getLogger(__name__)

FOLDER, CHOSEN = TRASH_DIRS          # w folderze biblioteki | w miejscu wybranym przez administratora
NAME_BYTES = 200
APART = "Kosz {} jest na innym dysku niż {}, a Melodex nie kopiuje plików między dyskami. Wybierz kosz na tym samym dysku albo udziale co muzyka."
KNOWN = ("mtime", "size", "fingerprint", "disk_mtime", "disk_size", "disk_mark")
COPY, TRACK, SWAP = "copy", "track", "swap"


def copies(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Scalone kopie, które mają jeszcze plik w bibliotece, ostatnio scalone pierwsze."""
    return conn.execute("SELECT c.*, m.into_id, m.at AS merged_at FROM main.track_merges m JOIN main.tracks c ON c.id = m.track_id "
                        "JOIN main.tracks w ON w.id = m.into_id ORDER BY m.at DESC, c.id").fetchall()


def whole(rows: list[sqlite3.Row]) -> str:
    return _hash([[r["id"], r["into_id"]] for r in rows])


def _known_mark(entry: sqlite3.Row) -> str | None:
    known = json.loads(entry["known"])
    return known["disk_mark"] or known["fingerprint"]


def _reachable(entry: sqlite3.Row) -> bool:
    """Czy widać dysk z koszem, czyli czy brak pliku znaczy, że naprawdę go nie ma. Odłączony udział zostawia pusty folder na innym dysku."""
    folder, home = Path(entry["file"]).parent, Path(entry["path"]).parent
    if folder.is_dir():
        return True
    while not folder.is_dir() and folder != folder.parent:
        folder = folder.parent
    return home.is_dir() and folderprobe.one_disk(home, folder)


def survivor(conn: sqlite3.Connection, entry: sqlite3.Row) -> sqlite3.Row | None:
    """Utwór, który został w sklepie zamiast tej kopii. Sam też mógł trafić do kosza jako kopia jeszcze innego."""
    wanted, seen = entry["into_id"], set() if entry["kind"] == SWAP else {entry["track_id"]}
    while wanted is not None and wanted not in seen:
        seen.add(wanted)
        wanted = merges.current(conn, wanted)
        if row := conn.execute("SELECT * FROM main.tracks WHERE id = ?", (wanted,)).fetchone():
            return row
        further = conn.execute("SELECT into_id FROM file_trash WHERE track_id = ? AND kind = 'copy' ORDER BY id DESC", (wanted,)).fetchone()
        if further is None:
            return None
        wanted = further[0]
    return None


class Trash:
    def __init__(self, files: FileService, broken):
        self.files, self.broken = files, broken        # broken(conn) -> numery utworów z uszkodzonymi plikami
        self.swapped = None                            # fileswap.Swap kończy i cofa wpisy „swap”
        files.settlers.append(self._settle_all)

    # --- miejsce ----------------------------------------------------------------------------

    def where(self, conn: sqlite3.Connection, look: bool) -> dict:
        """Dokąd trafią następne pliki. `look`: czy sprawdzić teraz wybrany folder i to, które foldery biblioteki leżą na jego dysku."""
        place, libraries = db.get_setting(conn, uploads.TRASH), [str(d) for d in self.files._dirs(conn)]
        if not place:
            return {"folder": None, "places": [str(Path(d, FOLDER)) for d in libraries], "problem": None, "apart": []}

        def check() -> tuple:
            try:
                if problem := self._problem(Path(place)):
                    return problem, []
                return None, [d for d in libraries if os.path.isdir(d) and not folderprobe.one_disk(d, place)]
            except OSError as exc:
                return str(explain(exc)), []
        problem, apart = folderprobe.timed(check, (f"Folder {place} nie odpowiada. Sprawdź, czy komputer z tym udziałem działa.", [])) if look else (None, [])
        return {"folder": place, "places": [str(Path(place, CHOSEN))], "problem": problem, "apart": apart}

    def _problem(self, place: Path) -> str | None:
        if not place.is_dir():
            return f"Nie ma teraz folderu {place}. Sprawdź, czy udział sieciowy jest podłączony, albo wybierz inny kosz."
        if os.path.realpath(place) != str(place) or not is_within(place, self.files.settings.allowed_roots):
            return f"Folder {place} prowadzi teraz w inne miejsce. Wybierz kosz jeszcze raz."
        return None

    def choose(self, conn: sqlite3.Connection, raw: str | None) -> None:
        """Nowe miejsce kosza; None to znowu ukryty folder w bibliotece. Pliki, które już są w koszu, zostają, gdzie były."""
        place = str(self._validated(conn, Path(raw))) if raw else None
        db.set_setting(conn, uploads.TRASH, place)

    def _validated(self, conn: sqlite3.Connection, folder: Path) -> Path:
        if not folder.is_absolute() or not is_within(folder, self.files.settings.allowed_roots):
            raise Refused(f"Folder poza dozwolonymi lokalizacjami: {folder}", 422)
        place = Path(os.path.realpath(folder))
        if not place.is_dir():
            raise Refused(f"Folder nie istnieje: {folder}", 422)
        if in_trash(place) or any(p.startswith(".") or p in SKIP_DIRS for p in place.parts):
            raise Refused("To folder na pliki systemu albo samego Melodexa. Wybierz inny.", 422)
        uploaded, libraries = uploads.load(conn)["folder"], [str(d) for d in self.files._dirs(conn)]
        if uploaded and _inside(str(place), [Path(os.path.realpath(uploaded))]):
            raise Refused("To folder na wgrane utwory. Wybierz inny.", 422)
        if str(place) in map(os.path.realpath, libraries):
            raise Refused(f"W folderze {place} jest Twoja muzyka. Wybierz inny folder, może być także podfolder, albo zostaw kosz domyślny.", 422)

        def attempt() -> str | None:
            state = folderprobe.check([(str(place), None)], write=True)[0]
            if state["state"] != "ok":
                return " ".join(filter(None, (state["message"], state["help"])))
            try:
                target = self._made(place)
                there = [d for d in libraries if os.path.isdir(d)]
                if there and not any([folderprobe.joined(d, target) for d in there]):
                    return APART.format(place, "Twoja muzyka")
            except Problem as exc:
                return str(exc)
            except OSError as exc:
                return str(explain(exc))
            return None
        if problem := folderprobe.timed(attempt, "Ten folder nie odpowiada. Sprawdź, czy komputer z tym udziałem działa."):
            raise Refused(problem, 422)
        return place

    @staticmethod
    def _made(place: Path) -> Path:
        target = place / CHOSEN
        target.mkdir(exist_ok=True)
        if os.path.realpath(target) != str(target):
            raise Problem(f"Folder {target} prowadzi w inne miejsce. Wybierz kosz jeszcze raz.", True)
        return target

    def _target(self, conn: sqlite3.Connection, path: Path) -> Path:
        """Folder, do którego wolno teraz przenieść ten plik. Powstaje tylko na dysku, na którym leży sam plik."""
        place = db.get_setting(conn, uploads.TRASH)
        if place:
            if problem := self._problem(Path(place)):
                raise Problem(problem, True)
            if not folderprobe.one_disk(path.parent, place):
                raise Problem(APART.format(place, "ten plik"))
            return self._made(Path(place))
        root = max((d for d in self.files._dirs(conn) if d in path.parents), key=lambda d: len(d.parts), default=None)
        if root is None:
            raise Problem("Ten plik leży poza folderami biblioteki.")
        (root / FOLDER).mkdir(exist_ok=True)
        return root / FOLDER

    # --- do kosza ---------------------------------------------------------------------------

    def _safe(self, conn: sqlite3.Connection, row: sqlite3.Row | None, *others: Path) -> None:
        """Plik, który zostaje, jest na dysku, da się go czytać i nie jest tym samym plikiem co kopia."""
        gone = Problem("Plik, który ma zostać, zniknął albo zmienił się od ostatniego skanu. Melodex nie ruszy ostatniego pliku nagrania.")
        if row is None:
            raise gone
        try:
            self.files.examine(conn, row)
        except Problem as exc:
            raise (exc if exc.stop else gone) from exc
        try:
            path = Path(row["path"])
            if fingerprint(path, path.stat().st_size) != (row["disk_mark"] or row["fingerprint"] or fingerprint(path, path.stat().st_size)):
                raise gone
            if any(os.path.samefile(path, o) for o in others):
                raise Problem("To ten sam plik pod drugą nazwą, więc Melodex go nie rusza.")
        except OSError as exc:
            raise gone from exc
        if row["id"] in self.broken(conn):
            raise Problem("Plik, który miał zostać, jest uszkodzony. Scal te utwory odwrotnie albo go wymień.")

    def move(self, conn: sqlite3.Connection, track_id: int) -> int:
        """Numer wpisu w koszu."""
        row = conn.execute("SELECT c.*, m.into_id FROM main.track_merges m JOIN main.tracks c ON c.id = m.track_id WHERE m.track_id = ?", (track_id,)).fetchone()
        if row is None:
            raise Problem("Ten utwór nie jest już scaloną kopią.")
        keep = conn.execute("SELECT * FROM main.tracks WHERE id = ?", (row["into_id"],)).fetchone()
        path = Path(row["path"])
        self.files.examine(conn, row)
        self._safe(conn, keep, path)
        return self._carry(conn, row, COPY, row["into_id"], lambda file: self._safe(conn, keep, file))

    def discard(self, conn: sqlite3.Connection, track_id: int) -> int:
        """Dowolny utwór znika ze sklepu, a jego plik trafia do kosza. To, co ludzie mają na listach i w ulubionych, czeka na jego powrót."""
        if conn.execute(f"SELECT 1 FROM ({merges.ACTIVE}) WHERE track_id = ?", (track_id,)).fetchone():
            return self.move(conn, track_id)
        row = conn.execute("SELECT * FROM main.tracks WHERE id = ?", (track_id,)).fetchone()
        if row is None:
            raise Problem("Tego utworu nie ma już w bibliotece.")
        self.files.examine(conn, row)
        return self._carry(conn, row, TRACK, None, lambda file: None)

    @staticmethod
    def remember(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
        """To, co znika z bazy razem z utworem, a czego nie da się odczytać z pliku."""
        words = conn.execute("SELECT * FROM lyrics WHERE track_id = ? AND source != 'file'", (row["id"],)).fetchone()
        return {**{k: row[k] for k in KNOWN}, "plays": row["plays"], "downloads": row["downloads"], "added_at": row["added_at"], "lyrics": dict(words) if words else None}

    def place(self, conn: sqlite3.Connection, path: Path) -> Path:
        """Wolna nazwa w koszu dla tego pliku."""
        stem = path.stem.encode()[:NAME_BYTES].decode("utf-8", "ignore")
        try:
            return self._target(conn, path) / f"{secrets.token_hex(4)}-{stem}{path.suffix}"
        except OSError as exc:
            raise explain(exc) from exc

    def enter(self, conn: sqlite3.Connection, row: sqlite3.Row, kind: str, into: int | None, file: Path, **more) -> int:
        """Wpis powstaje, zanim cokolwiek ruszy się na dysku. W transakcji wołającego."""
        return conn.execute("INSERT INTO file_trash(track_id, kind, into_id, path, file, title, artist, size, at, state, known) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, 'moving', ?)",
                            (row["id"], kind, into, row["path"], str(file), row["title"], row["artist"], on_disk(row)[1], utcnow(),
                             json.dumps({**self.remember(conn, row), **more}))).lastrowid

    def _carry(self, conn: sqlite3.Connection, row: sqlite3.Row, kind: str, into: int | None, look) -> int:
        path = Path(row["path"])
        file = self.place(conn, path)
        with db.transaction(conn):
            entry = self.enter(conn, row, kind, into, file)
        try:
            os.rename(path, file)
            look(file)        # ostatnie spojrzenie, zanim kopia zniknie z katalogu
        except BaseException as exc:
            self._back(conn, entry, path, file)
            if isinstance(exc, OSError) and exc.errno == errno.EXDEV:
                raise Problem(APART.format(file.parent, "ten plik")) from exc
            raise (explain(exc) if isinstance(exc, OSError) else exc) from exc
        self._settle(conn, entry)
        return entry

    def _back(self, conn: sqlite3.Connection, entry: int, path: Path, file: Path) -> None:
        try:
            if os.path.lexists(file) and not os.path.lexists(path):
                os.rename(file, path)
            self._settle(conn, entry)
        except OSError as exc:
            log.warning("Przenoszenie do kosza przerwane, dokończy je następna próba (%s): %s", path, exc)

    # --- z kosza ----------------------------------------------------------------------------

    def _entry(self, conn: sqlite3.Connection, entry: int) -> sqlite3.Row:
        e = conn.execute("SELECT * FROM file_trash WHERE id = ? AND state = 'trashed'", (entry,)).fetchone()
        if e is None:
            raise Problem("Tego pliku nie ma już w koszu.")
        if unmounted(conn, e["path"]):
            raise Problem("Folder z muzyką jest teraz niedostępny. Sprawdź, czy udział sieciowy działa.", True)
        if not _reachable(e):
            raise Problem(f"Folder kosza {Path(e['file']).parent} jest teraz niedostępny. Sprawdź, czy udział sieciowy działa.")
        return e

    def restore(self, conn: sqlite3.Connection, entry: int) -> None:
        e = self._entry(conn, entry)
        if e["kind"] == SWAP:
            return self.swapped.undo(conn, e)
        path, file = Path(e["path"]), Path(e["file"])
        if not any(d in path.parents for d in self.files._dirs(conn)):
            raise Problem("Folder, z którego pochodzi ten plik, nie należy już do biblioteki.")
        if os.path.lexists(path):
            raise Problem("Na dawnym miejscu tego pliku jest już inny plik.")
        if not file.is_file():
            raise Problem("Pliku nie ma już w koszu na dysku.")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with db.transaction(conn):
                conn.execute("UPDATE file_trash SET state = 'restoring' WHERE id = ?", (entry,))
            os.rename(file, path)
        except OSError as exc:
            self._quietly(conn, entry)
            if exc.errno == errno.EXDEV:
                raise Problem("Kosz i dawne miejsce tego pliku są teraz na dwóch różnych dyskach. Podłącz udział tak jak wcześniej albo przenieś plik ręcznie.") from exc
            raise explain(exc) from exc
        self._settle(conn, entry)

    def delete(self, conn: sqlite3.Connection, entry: int) -> None:
        e = self._entry(conn, entry)
        file = Path(e["file"])
        if file.exists():           # pliku skasowanego już ręcznie nie ma czego pilnować, zostaje tylko wpis
            mark = _known_mark(e)
            if file.is_symlink() or (mark and _mark(file) != mark):
                raise Problem("W koszu leży pod tą nazwą inny plik niż ten, który przeniósł Melodex. Usuń go ręcznie.")
            if e["kind"] != TRACK:      # ten utwór administrator usunął świadomie i nic go nie zastępuje
                self._safe(conn, survivor(conn, e), file)
        with db.transaction(conn):
            conn.execute("UPDATE file_trash SET state = 'deleting' WHERE id = ?", (entry,))
        try:
            file.unlink(missing_ok=True)
        except OSError as exc:
            self._quietly(conn, entry)
            raise explain(exc) from exc
        self._settle(conn, entry)

    # --- rozstrzyganie, co się stało ----------------------------------------------------------

    def _quietly(self, conn: sqlite3.Connection, entry: int) -> None:
        try:
            self._settle(conn, entry)
        except OSError as exc:
            log.warning("Kosz: %s", exc)

    def _settle_all(self, conn: sqlite3.Connection) -> None:
        for r in conn.execute("SELECT id FROM file_trash WHERE state != 'trashed'").fetchall():
            self._quietly(conn, r["id"])

    def _settle(self, conn: sqlite3.Connection, entry: int) -> None:
        """Ustala po plikach, jak skończyła się zmiana, i zapisuje to w bazie. OSError, gdy dysk nie odpowiada."""
        e = conn.execute("SELECT * FROM file_trash WHERE id = ?", (entry,)).fetchone()
        if unmounted(conn, e["path"]):
            raise OSError("folder biblioteki jest niedostępny")
        if e["kind"] == SWAP and e["state"] != "deleting":
            return self.swapped.settle(conn, e)
        path, here = Path(e["path"]), _mark(Path(e["file"])) is not None
        if e["state"] == "moving" and here:
            with db.transaction(conn):
                conn.execute("UPDATE file_trash SET state = 'trashed' WHERE id = ?", (entry,))
                if not os.path.lexists(path) and conn.execute("DELETE FROM main.tracks WHERE id = ? AND path = ?", (e["track_id"], e["path"])).rowcount:
                    search.unindex(conn, e["track_id"])
                    artists.unify(conn, e["artist"])
            return
        if here:
            with db.transaction(conn):
                conn.execute("UPDATE file_trash SET state = 'trashed' WHERE id = ?", (entry,))
            return
        if e["state"] == "restoring" and path.is_file():
            track_id = self.files.scanner.add(path)
            known = json.loads(e["known"])
            words = known.pop("lyrics", None)
            st = path.stat()
            size = known["size"] if known["disk_mtime"] is None else known["disk_size"]
            mark = known["disk_mark"] or known["fingerprint"]
            if track_id == e["track_id"] and st.st_size == size and mark == fingerprint(path, st.st_size):   # wracają też gotowe wyniki, np. tonacje
                with db.transaction(conn):
                    conn.execute(f"UPDATE main.tracks SET {', '.join(f'{k} = :{k}' for k in KNOWN)} WHERE id = :id", {**known, "id": track_id})
                    cleared = conn.execute("SELECT MAX(at) FROM stats_backup").fetchone()[0]
                    if "plays" in known and not (cleared and cleared > e["at"]):       # po wyczyszczeniu statystyk stare liczby nie wracają
                        conn.execute("UPDATE main.tracks SET plays = plays + ?, downloads = downloads + ? WHERE id = ?", (known["plays"], known["downloads"], track_id))
                    if "added_at" in known:
                        conn.execute("UPDATE main.tracks SET added_at = ? WHERE id = ?", (known["added_at"], track_id))
                    if words:
                        words["track_id"] = track_id
                        conn.execute(f"INSERT OR REPLACE INTO lyrics({', '.join(words)}) VALUES({', '.join(f':{k}' for k in words)})", words)
                        conn.execute("UPDATE main.tracks SET has_lyrics = ? WHERE id = ?", (int(bool(words["text"])), track_id))
                        search.index_track(conn, track_id)
        if not path.is_file() and not _reachable(e):
            raise OSError("folder kosza jest niedostępny")
        with db.transaction(conn):
            conn.execute("DELETE FROM file_trash WHERE id = ?", (entry,))

    # --- lista --------------------------------------------------------------------------------

    @staticmethod
    def listed(conn: sqlite3.Connection, limit: int, offset: int) -> dict:
        total, size = conn.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM file_trash WHERE state = 'trashed'").fetchone()
        items = []
        for e in conn.execute("SELECT * FROM file_trash WHERE state = 'trashed' ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall():
            keep = survivor(conn, e)
            items.append({"id": e["id"], "kind": e["kind"], "title": e["title"], "artist": e["artist"], "path": e["path"], "file": e["file"], "size": e["size"], "at": e["at"],
                          "kept": {"id": keep["id"], "title": keep["title"], "artist": keep["artist"], "path": keep["path"]} if keep else None})
        return {"total": total, "bytes": size, "items": items}
