"""Odczyt metadanych i okładek przez mutagen (bez dekodowania audio)."""
from __future__ import annotations

import base64
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import mutagen
from mutagen.flac import FLAC, Picture
from mutagen.id3 import ID3
from mutagen.mp4 import MP4

from .text import clean_tag, resolve_artist_title

log = logging.getLogger(__name__)

UNKNOWN_ARTIST = "Nieznany wykonawca"
# Podbij przy każdej zmianie reguł parsowania: skaner raz przeczyta ponownie wszystkie pliki
# (bez tego niezmienione pliki — ten sam mtime — zachowałyby stare metadane).
PARSER_VERSION = 8  # v7: song_key (inne wersje utworu)
FOLDER_COVERS = ("cover.jpg", "cover.png", "folder.jpg", "folder.png", "front.jpg", "album.jpg")

_INT = re.compile(r"\d+")


@dataclass
class TrackMeta:
    title: str
    artist: str
    album: str | None
    genre: str | None
    year: int | None
    track_no: int | None
    duration: float | None
    bitrate: int | None
    sample_rate: int | None
    has_cover: bool


def _first(tags, key: str) -> str | None:
    if not tags:
        return None
    try:
        val = tags.get(key)
    except (KeyError, ValueError):
        return None
    if isinstance(val, list):
        val = val[0] if val else None
    if val is None:
        return None
    val = str(val).strip().replace("\x00", "")
    return val or None


def _first_int(text: str | None, lo: int, hi: int) -> int | None:
    if not text:
        return None
    m = _INT.search(text)
    if not m:
        return None
    n = int(m.group())
    return n if lo <= n <= hi else None


def read(path: Path) -> TrackMeta:
    easy = None
    try:
        easy = mutagen.File(path, easy=True)
    except Exception as exc:  # uszkodzone pliki nie mogą zatrzymać skanu
        log.warning("Nie można odczytać tagów %s: %s", path, exc)

    tags = easy.tags if easy is not None else None
    info = getattr(easy, "info", None)

    tag_title = _first(tags, "title")
    tag_artist = _first(tags, "artist") or _first(tags, "albumartist")
    artist, title = resolve_artist_title(path.stem, tag_artist, tag_title)
    artist = artist or UNKNOWN_ARTIST
    title = title or path.stem

    bitrate = getattr(info, "bitrate", None)
    return TrackMeta(
        title=title,
        artist=artist,
        album=clean_tag(_first(tags, "album")),
        genre=clean_tag(_first(tags, "genre")),
        year=_first_int(_first(tags, "date") or _first(tags, "year"), 1000, 2999),
        track_no=_first_int(_first(tags, "tracknumber"), 1, 9999),
        duration=round(float(info.length), 3) if info and getattr(info, "length", None) else None,
        bitrate=int(bitrate) // 1000 if bitrate else None,
        sample_rate=getattr(info, "sample_rate", None) or None,
        has_cover=cover_bytes(path) is not None,
    )


def _embedded_cover(path: Path) -> bytes | None:
    ext = path.suffix.lower()
    try:
        if ext in (".mp3", ".wav", ".aac"):
            try:
                id3 = ID3(path)
            except Exception:
                return None
            pics = id3.getall("APIC")
            # Preferuj okładkę przednią (type 3), potem cokolwiek.
            pics.sort(key=lambda p: 0 if p.type == 3 else 1)
            return pics[0].data if pics else None
        if ext == ".flac":
            pics = FLAC(path).pictures
            return pics[0].data if pics else None
        if ext == ".m4a":
            covr = (MP4(path).tags or {}).get("covr")
            return bytes(covr[0]) if covr else None
        if ext in (".ogg", ".opus"):
            f = mutagen.File(path)
            blocks = (f.tags or {}).get("metadata_block_picture") if f else None
            if blocks:
                return Picture(base64.b64decode(blocks[0])).data
    except Exception as exc:
        log.debug("Okładka %s: %s", path, exc)
    return None


def cover_bytes(path: Path) -> bytes | None:
    """Okładka wbudowana, a gdy jej brak — cover.jpg/folder.jpg obok pliku."""
    data = _embedded_cover(path)
    if data:
        return data
    for name in FOLDER_COVERS:
        candidate = path.parent / name
        if candidate.is_file():
            try:
                return candidate.read_bytes()
            except OSError:
                return None
    return None
