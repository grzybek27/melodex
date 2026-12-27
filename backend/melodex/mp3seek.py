"""Dokładne przewijanie MP3 o zmiennym bitrate.

Przeglądarka przewija taki plik według tabeli z nagłówka Xing: 100 punktów na cały utwór, więc słychać
miejsce odległe nawet o sekundę od paska. Te same ramki w MP4 mają dokładny spis położeń. Nagłówek MP4
liczymy w locie, a dźwięk idzie prosto z oryginału: bez przekodowania i bez plików na dysku.
"""
from __future__ import annotations

import mmap
import struct
from functools import lru_cache
from pathlib import Path
from typing import Iterator, NamedTuple

from . import media

MEDIA_TYPE = "audio/mp4"
MAX_BYTES = 500 * 1024 * 1024
MIN_FRAMES = 20
_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}
_KBPS1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_KBPS2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)


class Indexed(NamedTuple):
    head: bytes     # wszystko przed dźwiękiem, razem z nagłówkiem mdat
    start: int      # wycinek oryginalnego pliku
    end: int

    @property
    def size(self) -> int:
        return len(self.head) + self.end - self.start


def _frame(b, at: int) -> tuple[int, int, int, int, bool] | None:
    """(długość, kb/s, próbkowanie, próbek, mono) ramki warstwy III albo None."""
    if at + 4 > len(b) or b[at] != 0xFF or b[at + 1] & 0xE0 != 0xE0:
        return None
    version, layer = b[at + 1] >> 3 & 3, b[at + 1] >> 1 & 3
    kbps, rate = b[at + 2] >> 4, b[at + 2] >> 2 & 3
    if version == 1 or layer != 1 or kbps in (0, 15) or rate == 3:
        return None
    hz, first = _RATES[version][rate], version == 3
    rate_kbps = (_KBPS1 if first else _KBPS2)[kbps]
    return ((144 if first else 72) * rate_kbps * 1000 // hz + (b[at + 2] >> 1 & 1), rate_kbps, hz,
            1152 if first else 576, b[at + 3] >> 6 == 3)


def _confirmed(b, at: int, f: tuple) -> bool:
    after = _frame(b, at + f[0])
    return after is not None and after[2:4] == f[2:4]


def _find(b, start: int, stop: int, like: tuple) -> int | None:
    """Początek pewnej ramki tego samego rodzaju między start a stop."""
    at = b.find(b"\xff", start, stop)
    while at >= 0:
        f = _frame(b, at)
        if f and f[2:4] == like[2:4] and _confirmed(b, at, f):
            return at
        at = b.find(b"\xff", at + 1, stop)
    return None


def _info(b, at: int, size: int, samples: int, mono: bool) -> tuple[bool, int]:
    """(czy to ramka opisu Xing/Info, ile próbek na początku dodał koder)."""
    tag = at + 4 + ((17 if mono else 32) if samples == 1152 else (9 if mono else 17))
    if b[tag:tag + 4] not in (b"Xing", b"Info"):
        return bytes(b[at + 36:at + 40]) == b"VBRI", 0
    flags = struct.unpack(">I", b[tag + 4:tag + 8])[0]
    lame = tag + 8 + 4 * (flags & 1) + 4 * (flags >> 1 & 1) + 100 * (flags >> 2 & 1) + 4 * (flags >> 3 & 1)
    if lame + 24 > at + size or b[lame:lame + 4] not in (b"LAME", b"Lavf", b"Lavc"):
        return True, 0
    return True, (b[lame + 21] << 4 | b[lame + 22] >> 4) + 529   # 529: opóźnienie samego dekodera


def _box(kind: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I4s", len(body) + 8, kind) + body


def _u32(*values: int) -> bytes:
    return struct.pack(f">{len(values)}I", *values)


def _header(sizes: list[int], chunks: list[tuple[int, int]], hz: int, samples: int, mono: bool, delay: int, payload: int) -> bytes:
    """`chunks`: (położenie względem początku danych, liczba ramek)."""
    total, matrix = len(sizes) * samples, _u32(0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
    delay = min(delay, total - 1)
    channels = 1 if mono else 2
    config = b"\x04\x0d\x6b\x15\0\0\0" + _u32(320000, sum(sizes) * 8 * hz // total)       # 0x6B: MP3
    esds = _box(b"esds", _u32(0), b"\x03", bytes([3 + len(config) + 3]), b"\0\0\0", config, b"\x06\x01\x02")
    entry = _box(b"mp4a", b"\0" * 6, struct.pack(">H8xHHHHI", 1, channels, 16, 0, 0, hz << 16), esds)
    runs = [(i, n) for i, (_, n) in enumerate(chunks, 1) if i == 1 or n != chunks[i - 2][1]]
    ftyp = _box(b"ftyp", b"isom", _u32(512), b"isomiso2mp41")

    def moov(base: int) -> bytes:
        table = _box(b"stbl", _box(b"stsd", _u32(0, 1), entry), _box(b"stts", _u32(0, 1, len(sizes), samples)),
                     _box(b"stsc", _u32(0, len(runs)), *(_u32(i, n, 1) for i, n in runs)),
                     _box(b"stsz", _u32(0, 0, len(sizes), *sizes)),
                     _box(b"stco", _u32(0, len(chunks), *(base + at for at, _ in chunks))))
        media_box = _box(b"mdia", _box(b"mdhd", _u32(0, 0, 0, hz, total), b"\x55\xc4\0\0"),
                         _box(b"hdlr", _u32(0, 0), b"soun", b"\0" * 12, b"audio\0"),
                         _box(b"minf", _box(b"smhd", _u32(0, 0)), _box(b"dinf", _box(b"dref", _u32(0, 1), _box(b"url ", _u32(1)))), table))
        track = _box(b"trak", _box(b"tkhd", _u32(3, 0, 0, 1, 0, total - delay, 0, 0, 0, 0x01000000), matrix, _u32(0, 0)),
                     _box(b"edts", _box(b"elst", _u32(0, 1, total - delay, delay, 0x10000))), media_box)
        return _box(b"moov", _box(b"mvhd", _u32(0, 0, 0, hz, total - delay, 0x10000, 0x01000000, 0, 0), matrix, _u32(0, 0, 0, 0, 0, 0, 2)), track)

    base = len(ftyp) + len(moov(0)) + 8
    return ftyp + moov(base) + struct.pack(">I4s", payload + 8, b"mdat")


def _scan(b) -> Indexed | None:
    at = 0
    if b[:3] == b"ID3":
        at = 10 + (b[6] << 21 | b[7] << 14 | b[8] << 7 | b[9]) + (10 if b[5] & 0x10 else 0)
    sizes, chunks, kbps = [], [], set()
    kind = begin = None
    delay, end, limit = 0, at, len(b)
    while at < limit:
        f = _frame(b, at)
        if f and kind and f[2:4] != kind[:2]:
            f = None
        if f and not _confirmed(b, at, f):
            # Sam nagłówek trafia się też w śmieciach. Ramkę bez następnej uznajemy tylko, gdy przylega do poprzedniej
            # i nic pewnego nie zaczyna się w jej środku (ostatnia przed przerwą albo ostatnia w pliku).
            if at != end or not kind or _find(b, at + 1, at + f[0], f) is not None:
                f = None
        if f is None:
            at = b.find(b"\xff", at + 1)
            if at < 0:
                break
            continue
        if at + f[0] > limit:
            break  # ucięta ostatnia ramka
        if kind is None:
            kind = f[2:]
            info, delay = _info(b, at, f[0], f[3], f[4])
            if info:
                at = end = at + f[0]
                continue
        if begin is None:
            begin = at
        if at == end and chunks:
            chunks[-1][1] += 1
        else:
            chunks.append([at - begin, 1])
        sizes.append(f[0])
        kbps.add(f[1])
        at = end = at + f[0]
    if len(sizes) < MIN_FRAMES or len(kbps) < 2:
        return None  # stały bitrate przeglądarka przewija dokładnie sama
    hz, samples, mono = kind
    return Indexed(_header(sizes, [(p, n) for p, n in chunks], hz, samples, mono, delay, end - begin), begin, end)


@lru_cache(maxsize=32)
def _cached(path: str, _mtime: int, size: int) -> Indexed | None:
    if not 0 < size <= MAX_BYTES:
        return None
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as b:
        return _scan(b)


def index(path: Path) -> Indexed | None:
    """Opis pliku do dokładnego przewijania; None, gdy nie jest potrzebny albo pliku nie da się opisać."""
    st = path.stat()
    try:
        return _cached(str(path), st.st_mtime_ns, st.st_size)
    except (IndexError, struct.error, ValueError):
        return None


def read(path: Path, idx: Indexed, start: int, end: int) -> Iterator[bytes]:
    """Bajty start…end (włącznie) złożonego pliku."""
    n = len(idx.head)
    if start < n:
        yield idx.head[start:end + 1]
    if end >= n:
        yield from media.iter_file(path, idx.start + max(0, start - n), idx.start + end - n)
