"""Okładki (skalowane, z cache), waveform (ffmpeg, z cache), strumieniowanie z Range."""
from __future__ import annotations

import io
import json
import logging
import os
import re
import subprocess
import threading
from array import array
from pathlib import Path
from typing import Iterator

from PIL import Image

from . import metadata

log = logging.getLogger(__name__)

COVER_SIZES = (64, 128, 300, 600, 1000)
CHUNK = 64 * 1024
_ffmpeg_slots = threading.BoundedSemaphore(2)  # maks. 2 dekodowania naraz — nie zabijamy CPU


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def snap_size(size: int) -> int:
    """Zaokrągla w górę do jednego z COVER_SIZES — ogranicza liczbę wariantów w cache."""
    for s in COVER_SIZES:
        if size <= s:
            return s
    return COVER_SIZES[-1]


def cover_version(track) -> str:
    """Zmienia się razem z okładką: część adresu, więc przeglądarka może ją trzymać długo."""
    return track["cover_edit"] or str(_changed(track))


def _changed(track) -> int:
    """Kiedy zmienił się plik. Po zapisie poprawek (filewrites.py) może mieć inną okładkę, choć nagranie jest to samo."""
    return int(track["disk_mtime"] if "disk_mtime" in track.keys() and track["disk_mtime"] else track["mtime"])


def cover_jpeg(track: dict, size: int, cache_dir: Path, edits_dir: Path | None = None) -> bytes | None:
    """Okładka utworu. Przesłana przez administratora leży w `edits_dir`; gdy jej pliku brakuje, zostaje ta z utworu."""
    size = snap_size(size)
    sent = edits_dir / f"{track['cover_edit']}.jpg" if edits_dir and track["cover_edit"] else None
    if sent and not sent.is_file():
        log.warning("Brak pliku okładki %s", sent)
        sent = None
    # Przesłana okładka bywa wspólna dla wielu utworów, więc jej miniatura nie zależy od utworu.
    cached = cache_dir / (f"0_e{track['cover_edit']}_{size}.jpg" if sent else f"{track['id']}_{_changed(track)}_{size}.jpg")
    if cached.is_file():
        return cached.read_bytes()
    raw = sent.read_bytes() if sent else metadata.cover_bytes(Path(track["path"]))
    if not raw:
        return None
    try:
        with Image.open(io.BytesIO(raw)) as im:
            im = im.convert("RGB")
            w, h = im.size
            side = min(w, h)  # kadr do kwadratu (zrzuty z YouTube bywają 16:9)
            im = im.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
            if side > size:
                im = im.resize((size, size), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=85, optimize=True, progressive=True)
    except Exception as exc:
        log.warning("Uszkodzona okładka w %s: %s", track["path"], exc)
        return None
    data = buf.getvalue()
    _atomic_write(cached, data)
    return data


def waveform(track: dict, points: int, cache_dir: Path) -> dict:
    cached = cache_dir / f"{track['id']}_{int(track['mtime'])}_{points}.json"
    if cached.is_file():
        return json.loads(cached.read_text())
    with _ffmpeg_slots:
        if cached.is_file():  # ktoś policzył, gdy czekaliśmy w kolejce
            return json.loads(cached.read_text())
        proc = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-i", track["path"],
             "-ac", "1", "-ar", "4000", "-f", "s16le", "-acodec", "pcm_s16le", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120, check=False,
        )
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(proc.stderr.decode(errors="replace").strip()[:300] or "ffmpeg: brak danych")
    samples = array("h")
    samples.frombytes(proc.stdout[: len(proc.stdout) // 2 * 2])
    n = len(samples)
    step = max(1, n // points)
    peaks = []
    for i in range(points):
        chunk = samples[i * step:(i + 1) * step]
        peaks.append(max(max(chunk), -min(chunk)) if chunk else 0)
    top = max(peaks) or 1
    result = {
        "peaks": [round(p / top, 3) for p in peaks],
        "duration": track["duration"] or round(n / 4000, 3),
    }
    _atomic_write(cached, json.dumps(result).encode())
    return result


# --- Range ---------------------------------------------------------------------

_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


class RangeNotSatisfiable(Exception):
    pass


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """Zwraca (start, end) włącznie, None gdy nagłówek brak/nieobsługiwany (-> 200 całość)."""
    if not header:
        return None
    m = _RANGE.match(header.strip())
    if not m:
        return None  # np. multi-range: RFC pozwala zignorować i wysłać całość
    start_s, end_s = m.groups()
    if start_s == "" and end_s == "":
        return None
    if start_s == "":  # sufiks: ostatnie N bajtów
        length = int(end_s)
        if length == 0:
            raise RangeNotSatisfiable
        return max(0, size - length), size - 1
    start = int(start_s)
    end = int(end_s) if end_s else size - 1
    if start >= size or end < start:
        raise RangeNotSatisfiable
    return start, min(end, size - 1)


def iter_file(path: Path, start: int, end: int) -> Iterator[bytes]:
    with open(path, "rb") as f:
        f.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            data = f.read(min(CHUNK, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data
