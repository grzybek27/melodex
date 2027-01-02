"""Czy Melodex może zmieniać pliki w folderach biblioteki, a jeśli nie, to dlaczego i co z tym zrobić (filewrites.py)."""
from __future__ import annotations

import errno
import os
import re
import secrets
import shutil
import threading
from contextlib import suppress
from pathlib import Path

from .filewrites import BUSY, DISK_GONE, FULL, SPARE
from .scanner import TEMP

WAIT = 4.0                                        # tyle czekamy na folder; zerwany udział sieciowy potrafi milczeć minutami
SERVICE = ("/mnt", "/media", "/music")            # ReadWritePaths w install/melodex-install.sh
HELP = {
    "missing": "Sprawdź, czy udział sieciowy albo dysk jest podłączony.",
    "stuck": "Sprawdź, czy komputer z muzyką działa, i spróbuj ponownie.",
    "full": "Zwolnij miejsce na tym dysku.",
}


def check(folders: list[tuple[str, str | None]], *, write: bool) -> list[dict]:
    """`folders`: (folder biblioteki, folder któregoś z jego utworów). `write`: próbny plik naprawdę powstaje, zmienia nazwę i znika."""
    found: dict[int, dict] = {}

    def look(i: int, folder: str, inner: str | None) -> None:
        found[i] = _check(folder, inner, write)

    threads = [threading.Thread(target=look, args=(i, *f), daemon=True) for i, f in enumerate(folders)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(WAIT)
    return [found.get(i) or _out(f, "stuck", "Folder nie odpowiada.") for i, (f, _) in enumerate(folders)]


def _out(folder: str, state: str, message: str | None = None, help: str | None = None) -> dict:
    return {"path": folder, "state": state, "message": message, "help": help or HELP.get(state)}


def _check(folder: str, inner: str | None, write: bool) -> dict:
    try:
        with os.scandir(folder) as entries:
            empty = next(entries, None) is None
        if empty and inner:
            return _out(folder, "missing", "Folder jest teraz pusty.")
        for d in dict.fromkeys(x for x in (folder, inner) if x and os.path.isdir(x)):
            if os.statvfs(d).f_flag & getattr(os, "ST_RDONLY", 1):
                return _readonly(folder)
            if not os.access(d, os.W_OK | os.X_OK):
                return _denied(folder, d)
            if shutil.disk_usage(d).free < SPARE:
                return _out(folder, "full", "Na tym dysku brakuje miejsca.")
            if write:
                _try(Path(d))
    except OSError as exc:
        if exc.errno == errno.EROFS:
            return _readonly(folder)
        if exc.errno in (errno.ENOENT, errno.ENOTDIR):
            return _out(folder, "missing", "Folderu teraz nie ma.")
        if exc.errno in DISK_GONE:
            return _out(folder, "stuck", "Folder nie odpowiada.")
        if exc.errno in FULL:
            return _out(folder, "full", "Na tym dysku brakuje miejsca.")
        if exc.errno in BUSY or exc.errno == errno.EPERM:
            return _denied(folder, folder)
        return _out(folder, "error", f"Próba zapisu się nie udała: {exc.strerror or type(exc).__name__}.")
    return _out(folder, "ok")


def one_disk(a: str | Path, b: str | Path) -> bool:
    """Czy między tymi folderami da się przenieść plik samą zmianą nazwy. Ten sam udział podłączony dwa razy to dla systemu dwa dyski,
    choć numer urządzenia jest wtedy ten sam, dlatego liczy się też punkt podłączenia."""
    return os.stat(a).st_dev == os.stat(b).st_dev and _mount(a) == _mount(b)


def _mount(path: str | Path) -> str | None:
    real, best = os.path.realpath(path), None
    with suppress(OSError):
        for line in Path("/proc/self/mountinfo").read_text("utf-8", "surrogateescape").splitlines():
            number, point = line.split(" ", 5)[0], re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split(" ", 5)[4])
            if (real == point or real.startswith(point.rstrip("/") + "/")) and (best is None or len(point) >= len(best[0])):
                best = point, number         # przy kilku podłączeniach w tym samym miejscu widać ostatnie
    return best and best[1]


def timed(look, late):
    """Wynik `look()` albo `late`, gdy dysk nie odpowiada na czas."""
    out = []
    t = threading.Thread(target=lambda: out.append(look()), daemon=True)
    t.start()
    t.join(WAIT)
    return out[0] if out else late


def joined(library: str, place: Path) -> bool:
    """Próba przeniesienia prawdziwego pliku próbnego z folderu biblioteki do kosza. Folder, w którym nie da się pisać, ocenia samo położenie."""
    name = f"{TEMP}{secrets.token_hex(8)}-k"
    a, b = Path(library, name), place / name
    try:
        if not one_disk(library, place):
            return False
        try:
            a.touch(exist_ok=False)
            os.rename(a, b)
        except OSError as exc:
            return exc.errno != errno.EXDEV
        return True
    except OSError:                          # folder biblioteki jest teraz niedostępny; powie o tym jego własny stan
        return False
    finally:
        for p in (a, b):
            with suppress(OSError):
                p.unlink()


def _try(folder: Path) -> None:
    """Dokładnie to, co robi zapis: nowy plik, zamiana jednego drugim i usunięcie."""
    name = secrets.token_hex(8)
    a, b = (folder / f"{TEMP}{name}-{x}" for x in "ab")
    try:
        for p in (a, b):
            with open(p, "xb") as f:
                f.write(b"melodex")
                f.flush()
                os.fsync(f.fileno())
        os.replace(a, b)
    finally:
        for p in (a, b):
            with suppress(FileNotFoundError):
                p.unlink()


def _readonly(folder: str) -> dict:
    if not any(folder == r or folder.startswith(r + "/") for r in SERVICE):
        return _out(folder, "readonly", "Melodex może tu tylko czytać.",
                    f"Usługa Melodexa zapisuje tylko w folderach w {', '.join(SERVICE[:-1])} i {SERVICE[-1]}. Podłącz muzykę w jednym z nich.")
    return _out(folder, "readonly", "Folder jest podłączony tylko do odczytu.",
                "Na serwerze Proxmox wyłącz „Read-only” przy tym folderze w zasobach kontenera (w pliku ustawień to „ro=1”), a potem uruchom kontener ponownie. "
                "Jeśli folder jest udziałem sieciowym, sprawdź też, czy sam udział nie jest podłączony tylko do odczytu.")


def _denied(folder: str, place: str) -> dict:
    uid, gid = _on_host("uid_map", os.getuid()), _on_host("gid_map", os.getgid())
    where = "" if place == folder else f" (np. w {place})"
    return _out(folder, "denied", f"Melodex nie ma prawa zapisu w tym folderze{where}.",
                f"Na serwerze Proxmox Melodex to użytkownik {uid} i grupa {gid}. Przy udziale sieciowym wpisz w opcjach podłączenia uid={uid},gid={gid}, "
                "a przy zwykłym dysku daj temu użytkownikowi prawo zapisu.")


def _on_host(name: str, inside: int) -> int:
    """Numer użytkownika widziany z serwera Proxmox: kontenery nieuprzywilejowane mają przesunięte numery."""
    with suppress(OSError, ValueError):
        for line in Path("/proc/self", name).read_text("ascii").splitlines():
            first, outside, count = map(int, line.split())
            if first <= inside < first + count:
                return outside + inside - first
    return inside
