"""ZIP generowany w locie — bez plików tymczasowych (200 × 10 MB nie zmieści się w rootfs)."""
from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Iterable, Iterator

from . import tagcopy
from .media import CHUNK


class _Sink:
    """Obiekt „plikopodobny” bez seek/tell — zipfile przełącza się wtedy na tryb strumieniowy."""

    def __init__(self) -> None:
        self.buf = bytearray()

    def write(self, data) -> int:
        self.buf += data
        return len(data)

    def flush(self) -> None:
        pass

    def drain(self) -> bytes:
        out = bytes(self.buf)
        self.buf.clear()
        return out


def stream_zip(entries: Iterable[tuple[Path, str, tagcopy.Changes | None]]) -> Iterator[bytes]:
    """entries: (ścieżka na dysku, nazwa w archiwum, poprawiony opis). MP3/FLAC już są skompresowane -> STORED."""
    sink = _Sink()
    with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
        for path, arcname, changes in entries:
            src = tagcopy.FileSource(path)
            copy = tagcopy.make(src, changes) if changes else None
            with zf.open(arcname, "w", force_zip64=True) as dst:
                for chunk in copy.stream() if copy else src.stream(0, src.size - 1):
                    dst.write(chunk)
                    if len(sink.buf) >= CHUNK:
                        yield sink.drain()
            yield sink.drain()
    yield sink.drain()  # katalog centralny


def unique_names(names: Iterable[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for name in names:
        key = name.casefold()
        if key in seen:
            seen[key] += 1
            stem, dot, ext = name.rpartition(".")
            name = f"{stem} ({seen[key]}).{ext}" if dot else f"{name} ({seen[key]})"
        else:
            seen[key] = 1
        out.append(name)
    return out
