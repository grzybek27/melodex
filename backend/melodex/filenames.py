"""Nazwy plików z opisu: „Wykonawca - Tytuł.mp3”. Kontrakt: docs/API.md, „Nazwy plików”.

Plik zmienia tylko nazwę i zostaje w swoim folderze. Działa po włączeniu, tylko dla zatwierdzonych utworów, a każdą zmianę da się cofnąć.
Pliki .lrc i .txt o tej samej nazwie idą razem z utworem, bo po nazwie skaner poznaje, czyj to tekst.

`file_renames` zna każdą zmianę, zanim ruszy się cokolwiek na dysku. Po nagłym wyłączeniu settle() patrzy, pod którą nazwą leży plik,
i dopasowuje do tego katalog. Czy nazwa jest wolna, mówi lista plików folderu bez względu na wielkość liter: tak samo patrzą Windows i Samba.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import unicodedata
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from . import db, lyrics, merges, search, uploads
from .config import is_within
from .filewrites import FileService, Problem, _hash, _sync, explain
from .metadata import UNKNOWN_ARTIST
from .scanner import fingerprint, unmounted, utcnow

log = logging.getLogger(__name__)

SETTING = "filenames"            # {"on": bool}
_NUMBER = re.compile(r" \(\d+\)$")


def enabled(conn: sqlite3.Connection) -> bool:
    return bool(db.get_setting(conn, SETTING, {}).get("on"))


def switch(conn: sqlite3.Connection, on: bool) -> None:
    db.set_setting(conn, SETTING, {"on": on})


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def wanted(row: sqlite3.Row) -> str | None:
    """Nazwa bez rozszerzenia, jaką plik powinien mieć według opisu. None, gdy już ją ma (także z numerem) albo nie wiadomo, kto śpiewa."""
    if row["artist"] == UNKNOWN_ARTIST:
        return None
    path = Path(row["path"])
    said = re.sub(r"[\\/]", "-", f"{row['artist']} - {row['title']}")
    stem = os.path.splitext(uploads.safe_name(said + path.suffix))[0]
    now = unicodedata.normalize("NFC", path.stem)
    return None if now == stem or _NUMBER.sub("", now) == stem else stem


@dataclass
class Proposal:
    row: sqlite3.Row
    stem: str
    name: str = ""                # z numerem, jeśli taka nazwa jest już zajęta

    @property
    def mark(self) -> str:
        return _hash([self.row["id"], self.row["path"], self.stem])


def proposals(conn: sqlite3.Connection, only: int | None = None) -> list[Proposal]:
    """Utwory, których plik nazywa się inaczej niż opis, folderami. Bez scalonych kopii: ich nikt w sklepie nie widzi."""
    one, args = ("", ()) if only is None else (" AND t.id = ?", (only,))
    dirs = [Path(d) for d in db.get_setting(conn, "library_dirs", [])]
    found = []
    for r in conn.execute(f"SELECT t.* FROM tracks t WHERE t.id NOT IN ({merges.ACTIVE}){one}", args):
        if (stem := wanted(r)) and is_within(Path(os.path.dirname(r["path"])), dirs):
            found.append(Proposal(r, stem))
    return sorted(found, key=lambda p: _fold(p.row["path"]))


def whole(items: list[Proposal]) -> str:
    return _hash([p.mark for p in items])


def name_page(conn: sqlite3.Connection, items: list[Proposal]) -> list[Proposal]:
    """Dopisuje pełne nazwy do pokazania. Ostatnie słowo ma dysk w chwili zmiany, więc numer w nawiasie może wyjść inny."""
    taken: dict[str, set[str]] = {}
    for p in items:
        folder = os.path.dirname(p.row["path"])
        if folder not in taken:
            taken[folder] = {_fold(os.path.basename(r[0])) for r in conn.execute("SELECT path FROM main.tracks WHERE folder = ?", (folder,))}
        mine, ext = _fold(os.path.basename(p.row["path"])), Path(p.row["path"]).suffix
        p.name = next(n for n in _names(p.stem, ext) if _fold(n) == mine or _fold(n) not in taken[folder])
        taken[folder].add(_fold(p.name))
    return items


def _names(stem: str, ext: str):
    yield f"{stem}{ext}"
    for n in range(2, 100_000):
        yield f"{stem} ({n}){ext}"


def _listing(folder: Path) -> set[str]:
    """Nazwy tak, jak naprawdę stoją na dysku: samo pytanie o plik na udziale sieciowym nie odróżnia wielkości liter."""
    try:
        return set(os.listdir(folder))
    except (FileNotFoundError, NotADirectoryError):
        return set()


def _texts(names: set[str], stem: str) -> list[str]:
    return sorted(n for n in names if os.path.splitext(n)[0] == stem and os.path.splitext(n)[1].lower() in lyrics.SIDECARS)


class Renamer:
    def __init__(self, files: FileService) -> None:
        self.files = files
        files.settlers.append(self._settle_all)

    # --- zmiana nazwy -----------------------------------------------------------------------

    def rename(self, conn: sqlite3.Connection, track_id: int, mark: str) -> None:
        found = proposals(conn, track_id)
        if not found:
            raise Problem("Ten plik ma już nazwę zgodną z opisem albo nie ma go w bibliotece.")
        if found[0].mark != mark:
            raise Problem("Opis albo plik zmienił się po zatwierdzeniu. Sprawdź nową nazwę jeszcze raz.")
        row, path = found[0].row, Path(found[0].row["path"])
        st = self._ready(conn, row)
        try:
            names = _listing(path.parent)
            texts = self._own_texts(names, path)
            own = {_fold(path.name), *map(_fold, texts)}
            others = {_fold(n) for n in names} - own
            others |= {_fold(os.path.basename(r[0])) for r in conn.execute("SELECT path FROM main.tracks WHERE folder = ? AND id != ?", (str(path.parent), track_id))}
            # Wolna musi być też nazwa tekstu: inaczej utwór przejąłby cudzy.
            name = next(n for n in _names(found[0].stem, path.suffix)
                        if not any(_fold(os.path.splitext(n)[0] + e) in others for e in (path.suffix, *lyrics.SIDECARS)))
            old_mark = row["fingerprint"] or fingerprint(path, st.st_size)
        except OSError as exc:
            raise explain(exc) from exc
        stem = os.path.splitext(name)[0]
        with db.transaction(conn):
            # Po skrócie skan trwający w tej chwili pozna, że to ten sam plik.
            conn.execute("UPDATE main.tracks SET fingerprint = ? WHERE id = ? AND fingerprint IS NULL", (old_mark, track_id))
            entry = conn.execute("INSERT INTO file_renames(track_id, old, new, texts, title, artist, at, state) VALUES(?, ?, ?, ?, ?, ?, ?, 'moving')",
                                 (track_id, str(path), str(path.with_name(name)), json.dumps([[t, stem + os.path.splitext(t)[1]] for t in texts], ensure_ascii=False),
                                  row["title"], row["artist"], utcnow())).lastrowid
        self._move(conn, entry, path, path.with_name(name))

    def undo(self, conn: sqlite3.Connection, entry: int) -> None:
        e = conn.execute("SELECT * FROM file_renames WHERE id = ? AND state = 'done'", (entry,)).fetchone()
        if e is None:
            raise Problem("Tej zmiany nie ma już na liście.")
        row = conn.execute("SELECT * FROM main.tracks WHERE id = ?", (e["track_id"],)).fetchone()
        if row is None:
            raise Problem("Tego utworu nie ma teraz w bibliotece.")
        if row["path"] != e["new"]:
            raise Problem("Ten plik ma już inną nazwę albo leży w innym miejscu, więc Melodex go nie rusza.")
        self._ready(conn, row)
        old, new = Path(e["old"]), Path(e["new"])
        try:
            names = _listing(new.parent)
        except OSError as exc:
            raise explain(exc) from exc
        texts = [[a, b] for a, b in json.loads(e["texts"]) if b in names]
        others = {_fold(n) for n in names} - {_fold(new.name), *(_fold(b) for _, b in texts)}
        others |= {_fold(os.path.basename(r[0])) for r in conn.execute("SELECT path FROM main.tracks WHERE folder = ? AND id != ?", (str(old.parent), row["id"]))}
        if _fold(old.name) in others or any(_fold(a) in others for a, _ in texts):
            raise Problem("Pod dawną nazwą jest już inny plik.")
        with db.transaction(conn):
            conn.execute("UPDATE file_renames SET state = 'undoing', at = ? WHERE id = ?", (utcnow(), entry))
        self._move(conn, entry, new, old)

    def _ready(self, conn: sqlite3.Connection, row: sqlite3.Row) -> os.stat_result:
        st = self.files.examine(conn, row)
        if conn.execute("SELECT 1 FROM file_writes WHERE track_id = :id AND state != 'done' UNION SELECT 1 FROM file_trash WHERE track_id = :id AND state != 'trashed' "
                        "UNION SELECT 1 FROM file_renames WHERE track_id = :id AND state != 'done'", {"id": row["id"]}).fetchone():
            raise Problem("Poprzednia zmiana tego pliku jeszcze się nie skończyła. Spróbuj za chwilę.")
        return st

    @staticmethod
    def _own_texts(names: set[str], path: Path) -> list[str]:
        texts = _texts(names, path.stem)
        if texts and any(n != path.name and os.path.splitext(n)[0] == path.stem and n not in texts and os.path.splitext(n)[1].lower() in uploads.AUDIO_EXTENSIONS for n in names):
            raise Problem("Obok jest drugie nagranie o tej samej nazwie i oba korzystają z jednego pliku z tekstem, więc Melodex ich nie rusza.")
        return texts

    def _move(self, conn: sqlite3.Connection, entry: int, source: Path, target: Path) -> None:
        try:
            os.rename(source, target)
            _sync(source.parent)
        except OSError as exc:
            with suppress(OSError):
                if self._settle(conn, entry):        # błąd przyszedł, choć zmiana się udała
                    return
            raise explain(exc) from exc
        try:
            if not self._settle(conn, entry):
                raise Problem("Ten dysk nie przyjął nowej nazwy, więc została dawna.")
        except OSError as exc:
            raise Problem("Nazwa utworu jest już zmieniona, ale pliku z tekstem nie udało się jeszcze przenieść. Melodex spróbuje ponownie sam.") from exc

    # --- rozstrzyganie, co się stało ----------------------------------------------------------

    def _settle_all(self, conn: sqlite3.Connection) -> None:
        for r in conn.execute("SELECT id, new FROM file_renames WHERE state != 'done'").fetchall():
            try:
                self._settle(conn, r["id"])
            except OSError as exc:
                log.warning("Przerwana zmiana nazwy %s czeka, aż dysk odpowie: %s", r["new"], exc)

    def _settle(self, conn: sqlite3.Connection, entry: int) -> bool:
        """True, gdy plik ma nazwę, o którą chodziło. OSError, gdy dysk nie odpowiada: wtedy zapytamy później.
        Stany: moving -> texts -> done, a przy cofaniu undoing -> untexts i koniec wpisu."""
        e = conn.execute("SELECT * FROM file_renames WHERE id = ?", (entry,)).fetchone()
        if unmounted(conn, e["new"]):
            raise OSError("folder biblioteki jest niedostępny")
        back = e["state"] in ("undoing", "untexts")
        source, target = (Path(e["new"]), Path(e["old"])) if back else (Path(e["old"]), Path(e["new"]))
        if e["state"] in ("moving", "undoing"):
            names = _listing(target.parent)
            if target.name not in names or source.name in names:
                with db.transaction(conn):
                    conn.execute("UPDATE file_renames SET state = 'done' WHERE id = ?" if back else "DELETE FROM file_renames WHERE id = ?", (entry,))
                return False
            with db.transaction(conn):
                # Skan, który akurat trwał, mógł wziąć plik pod nową nazwą za nowy utwór.
                for (twin,) in conn.execute("SELECT id FROM main.tracks WHERE path = ? AND id != ?", (str(target), e["track_id"])).fetchall():
                    conn.execute("DELETE FROM main.tracks WHERE id = ?", (twin,))
                    search.unindex(conn, twin)
                if conn.execute("UPDATE main.tracks SET path = ?, folder = ? WHERE id = ? AND path = ?", (str(target), str(target.parent), e["track_id"], str(source))).rowcount:
                    search.index_track(conn, e["track_id"])
                conn.execute("UPDATE file_renames SET state = ? WHERE id = ?", ("untexts" if back else "texts", entry))
        names = _listing(target.parent)
        for a, b in json.loads(e["texts"]):
            a, b = (b, a) if back else (a, b)
            if a in names and b not in names:
                os.rename(target.with_name(a), target.with_name(b))
        with db.transaction(conn):
            conn.execute("DELETE FROM file_renames WHERE id = ?" if back else "UPDATE file_renames SET state = 'done' WHERE id = ?", (entry,))
        return True

    # --- historia ------------------------------------------------------------------------------

    @staticmethod
    def history(conn: sqlite3.Connection, limit: int, offset: int) -> dict:
        total = conn.execute("SELECT COUNT(*) FROM file_renames WHERE state = 'done'").fetchone()[0]
        rows = conn.execute("SELECT r.*, t.path AS now FROM file_renames r LEFT JOIN main.tracks t ON t.id = r.track_id WHERE r.state = 'done' ORDER BY r.id DESC LIMIT ? OFFSET ?", (limit, offset))
        return {"total": total, "items": [{"id": r["id"], "track_id": r["track_id"] if r["now"] else None, "title": r["title"], "artist": r["artist"], "at": r["at"],
                                           "folder": os.path.dirname(r["new"]), "old": os.path.basename(r["old"]), "new": os.path.basename(r["new"]), "can_undo": r["now"] == r["new"]} for r in rows]}

    @staticmethod
    def forget(conn: sqlite3.Connection) -> None:
        with db.transaction(conn):
            conn.execute("DELETE FROM file_renames WHERE state = 'done'")
