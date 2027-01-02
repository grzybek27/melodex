"""Odczyt metadanych i okładek przez mutagen (bez dekodowania audio)."""
from __future__ import annotations

import base64
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import mutagen
from mutagen.aac import AAC
from mutagen.flac import Picture
from mutagen.id3 import ID3
from mutagen.mp4 import MP4
from mutagen.wave import WAVE

from . import lyrics
from .text import clean_tag, resolve_artist_title

log = logging.getLogger(__name__)

UNKNOWN_ARTIST = "Nieznany wykonawca"
# Podbij przy każdej zmianie reguł parsowania: skaner raz przeczyta ponownie wszystkie pliki
# (bez tego niezmienione pliki — ten sam mtime — zachowałyby stare metadane).
PARSER_VERSION = 9  # v9: opisy ID3 w plikach WAV i AAC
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
    lyrics: lyrics.Lyrics | None = field(default=None, repr=False)  # tekst z tagów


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
    ext = path.suffix.lower()
    try:
        # Plik AAC z tagiem ID3 mutagen bierze za MP3, więc jego rodzaj podajemy sami.
        easy = AAC(path) if ext == ".aac" else mutagen.File(path, easy=True)
    except Exception as exc:  # uszkodzone pliki nie mogą zatrzymać skanu
        log.warning("Nie można odczytać tagów %s: %s", path, exc)

    raw = raw_tags(path)
    tags = easy.tags if easy is not None else None
    if ext in (".wav", ".aac") and isinstance(raw, ID3):
        tags = _easy(raw)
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
        has_cover=(_embedded_cover(path, raw) or _folder_cover(path)) is not None,
        lyrics=lyrics.from_tags(raw),
    )


def _easy(raw: ID3) -> dict[str, list[str]]:
    """Podstawowe pola ID3 w plikach, dla których mutagen nie ma uproszczonych tagów (WAV, AAC)."""
    names = {"title": "TIT2", "artist": "TPE1", "albumartist": "TPE2", "album": "TALB", "date": "TDRC", "tracknumber": "TRCK"}
    found = {k: [str(x) for x in raw[f].text] for k, f in names.items() if f in raw}
    return found | ({"genre": raw["TCON"].genres} if "TCON" in raw else {})


def raw_tags(path: Path):
    """Tagi w oryginalnym formacie pliku (okładka i tekst piosenki), None gdy ich nie ma."""
    ext = path.suffix.lower()
    try:
        if ext == ".wav":
            return WAVE(path).tags
        if ext in (".mp3", ".aac"):
            return ID3(path)
        if ext == ".m4a":
            return MP4(path).tags
        return mutagen.File(path)  # FLAC, Ogg: okładka FLAC leży poza tagami
    except Exception as exc:
        log.debug("Tagi %s: %s", path, exc)
        return None


def embedded_lyrics(path: Path) -> lyrics.Lyrics | None:
    return lyrics.from_tags(raw_tags(path))


def _embedded_cover(path: Path, raw) -> bytes | None:
    if raw is None:
        return None
    ext = path.suffix.lower()
    try:
        if ext in (".mp3", ".wav", ".aac"):
            pics = raw.getall("APIC")
            # Preferuj okładkę przednią (type 3), potem cokolwiek.
            pics.sort(key=lambda p: 0 if p.type == 3 else 1)
            return pics[0].data if pics else None
        if ext == ".flac":
            pics = raw.pictures
            return pics[0].data if pics else None
        if ext == ".m4a":
            covr = raw.get("covr")
            return bytes(covr[0]) if covr else None
        blocks = (raw.tags or {}).get("metadata_block_picture")
        if blocks:
            return Picture(base64.b64decode(blocks[0])).data
    except Exception as exc:
        log.debug("Okładka %s: %s", path, exc)
    return None


def cover_bytes(path: Path) -> bytes | None:
    """Okładka wbudowana, a gdy jej brak — cover.jpg/folder.jpg obok pliku."""
    return _embedded_cover(path, raw_tags(path)) or _folder_cover(path)


def _folder_cover(path: Path) -> bytes | None:
    for name in FOLDER_COVERS:
        candidate = path.parent / name
        if candidate.is_file():
            try:
                return candidate.read_bytes()
            except OSError:
                return None
    return None
