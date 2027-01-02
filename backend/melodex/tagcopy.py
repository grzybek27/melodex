"""Pobierany plik z poprawionym opisem i okładką. Kopia nigdzie nie powstaje w całości: nowe są tylko tagi (w pamięci),
a dźwięk idzie prosto z oryginału, bajt w bajt. Nie potrzeba więc miejsca na dysku, a duży FLAC nie trafia do pamięci.

make() zwraca None, gdy pliku nie da się bezpiecznie opisać. Wtedy pobiera się oryginał. Zapis w bibliotece (filewrites.py) woła build(),
które mówi dlaczego, a z recipe() i restored() odtwarza plik sprzed zapisu co do bajta.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import struct
import zlib
from array import array
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator, Protocol

from mutagen import MutagenError, id3
from mutagen._util import cdata
from mutagen._vorbis import VCommentDict
from mutagen.aac import AACInfo
from mutagen.apev2 import APEv2
from mutagen.flac import FLAC, Picture
from mutagen.mp3 import MPEGInfo
from mutagen.mp4 import MP4, MP4Cover
from mutagen.ogg import OggPage
from PIL import Image

from . import lyrics, media
from .text import clean

log = logging.getLogger(__name__)

HEAD_MAX = 16 * 1024 * 1024   # tyle danych opisowych pliku trzymamy najwyżej w pamięci
PADDING = 1024
_FRONT = (0, 3)               # rodzaje obrazów, które odtwarzacze pokazują jako okładkę: „inny” i „przód”


class Unsupported(Exception):
    """Pliku nie da się bezpiecznie opisać od nowa."""


@dataclass(frozen=True)
class Words:
    """Tekst piosenki do wpisania w plik. `lines`: wersy z czasami, jak w lyrics.py."""
    text: str
    lines: list | None = None
    language: str | None = None       # „pl”, „en”…

    def tagged(self) -> str:
        """Jedno pole na tekst (Vorbis, MP4): z czasami jako LRC, bo tak czytają je odtwarzacze."""
        return lyrics.to_lrc(self.lines) if self.lines else self.text


@dataclass(frozen=True)
class Changes:
    values: dict                      # pole -> nowa wartość; None = pole ma zniknąć
    names: frozenset = frozenset()    # pola bez poprawki, dopisywane tylko wtedy, gdy plik mówi co innego niż katalog
    cover: Path | None = None         # JPEG
    words: Words | None = None

    def due(self, current: Callable[[str], object]) -> dict:
        return {f: v for f, v in self.values.items() if f not in self.names or clean(str(current(f) or "")) != v}


def _said(field: str, value, old) -> str:
    """Wartość do zwykłego pola tekstowego. „3/12” po zmianie numeru na 4 to „4/12”."""
    total = str(old or "").partition("/")[2] if field == "track_no" else ""
    return f"{value}/{total}" if total else str(value)


class Source(Protocol):
    """Oryginał: plik na dysku albo ścieżka z kontenera separacji."""
    size: int
    identity: str

    def read(self, start: int, length: int) -> bytes: ...
    def stream(self, start: int, end: int) -> Iterator[bytes]: ...   # `end` włącznie


class FileSource:
    def __init__(self, path: Path, identity: str | None = None):
        st = path.stat()
        self.path, self.size, self.identity = path, st.st_size, identity or f"{st.st_mtime_ns}-{st.st_size}"

    def read(self, start: int, length: int) -> bytes:
        with open(self.path, "rb") as f:
            f.seek(start)
            return f.read(length)

    def stream(self, start: int, end: int) -> Iterator[bytes]:
        return media.iter_file(self.path, start, end)


class _Reader(io.RawIOBase):
    """Oryginał jako zwykły plik tylko do odczytu."""

    def __init__(self, src: Source):
        self.src, self.pos = src, 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = 0) -> int:
        self.pos = offset + (0, self.pos, self.src.size)[whence]
        return self.pos

    def tell(self) -> int:
        return self.pos

    def readinto(self, buf) -> int:
        data = self.src.read(self.pos, min(len(buf), max(0, self.src.size - self.pos)))
        buf[:len(data)] = data
        self.pos += len(data)
        return len(data)


# --- gotowa kopia: na przemian nowe bajty i kawałki oryginału --------------------------------

class _Bytes:
    def __init__(self, data: bytes):
        self.data, self.size = data, len(data)

    def key(self) -> bytes:
        return self.data

    def stream(self, start: int, end: int) -> Iterator[bytes]:
        for at in range(start, end + 1, media.CHUNK):
            yield self.data[at:min(at + media.CHUNK, end + 1)]


class _Range:
    def __init__(self, src: Source, start: int, end: int):
        self.src, self.start, self.size = src, start, end - start

    def key(self) -> bytes:
        return b"%d+%d" % (self.start, self.size)

    def stream(self, start: int, end: int) -> Iterator[bytes]:
        return self.src.stream(self.start + start, self.start + end)


class _OggPages(_Range):
    """Strony Ogg z numerami przesuniętymi o `shift`, bo zmieniła się liczba stron z opisem. Rozmiary stron zostają te same."""

    def __init__(self, src: Source, start: int, end: int, serial: int, shift: int):
        super().__init__(src, start, end)
        self.serial, self.shift, self.at = serial, shift, array("Q")
        f = io.BufferedReader(_Reader(src), 1 << 16)
        pos = start
        while pos < end:  # cały plik musi być jednym ciągiem poprawnych stron
            f.seek(pos)
            head = f.read(27)
            if len(head) < 27 or head[:4] != b"OggS" or head[5] & 2 or struct.unpack_from("<I", head, 14)[0] != serial:  # 2: początek drugiego utworu w tym samym pliku
                raise Unsupported("strony Ogg")
            self.at.append(pos)
            pos += 27 + head[26] + sum(f.read(head[26]))
        if pos != end:
            raise Unsupported("ucięta strona Ogg")
        self.at.append(end)

    def key(self) -> bytes:
        return super().key() + b"#%d" % self.shift

    def stream(self, start: int, end: int) -> Iterator[bytes]:
        first, stop = self.start + start, self.start + end + 1
        i = bisect_right(self.at, first) - 1
        last, pos = bisect_left(self.at, stop), self.at[i]   # całe strony, w których leży ten zakres
        raw = bytearray()
        for chunk in self.src.stream(pos, self.at[last] - 1):
            raw += chunk
            out = bytearray()
            while i < last and len(raw) >= (size := self.at[i + 1] - self.at[i]):
                out += self._renumber(raw[:size])
                del raw[:size]
                i += 1
            if part := bytes(out[max(0, first - pos):stop - pos]):
                yield part
            pos += len(out)

    def _renumber(self, page: bytearray) -> bytes:
        page[18:22] = struct.pack("<I", (struct.unpack_from("<I", page, 18)[0] + self.shift) & 0xffffffff)
        page[22:26] = bytes(4)
        crc = ~zlib.crc32(bytes(page).translate(cdata.bitswap), -1) & 0xffffffff  # Ogg liczy CRC z odwróconą kolejnością bitów
        page[22:26] = struct.pack(">I", crc).translate(cdata.bitswap)
        return bytes(page)


class Copy:
    def __init__(self, src: Source, parts: list):
        self.parts = [p for p in parts if p.size]
        self.size = sum(p.size for p in self.parts)
        digest = hashlib.sha256(src.identity.encode())
        for p in self.parts:
            digest.update(p.key())
        self.etag = f'"{digest.hexdigest()[:32]}"'

    def stream(self, start: int = 0, end: int | None = None) -> Iterator[bytes]:
        """Bajty od `start` do `end` włącznie."""
        end = self.size - 1 if end is None else end
        pos = 0
        for p in self.parts:
            if pos <= end and pos + p.size > start:
                yield from p.stream(max(0, start - pos), min(p.size - 1, end - pos))
            pos += p.size


def make(src: Source, changes: Changes) -> Copy | None:
    try:
        return Copy(src, _parts(src, changes, _cover(changes.cover)))
    except Exception as exc:  # mutagen zgłasza przy nietypowych plikach bardzo różne wyjątki
        log.warning("Pobieranie z oryginalnym opisem, bo nie udało się wpisać nowego (%s): %s", getattr(src, "path", "ścieżka"), exc)
        return None


def build(src: Source, changes: Changes) -> Copy:
    """Jak make(), ale mówi, czego nie da się zapisać: Unsupported albo OSError."""
    cover = changes.cover.read_bytes() if changes.cover else None
    try:
        return Copy(src, _parts(src, changes, cover))
    except (Unsupported, OSError):
        raise
    except Exception as exc:
        raise Unsupported(f"{type(exc).__name__}: {exc}") from exc


# --- powrót do pliku sprzed zmian ---------------------------------------------------------------

def recipe(src: Source, copy: Copy) -> bytes:
    """To, czego nie ma w kopii: dawne opisy, i skąd w niej wziąć resztę. Z tego restored() składa oryginał."""
    steps, gaps, at, pos = [], [], 0, 0        # at: miejsce w kopii, pos: w oryginale
    for p in copy.parts:
        if isinstance(p, _Range):
            if p.start < pos:
                raise Unsupported("kolejność części pliku")
            if p.start > pos:
                gaps.append(_head(src, pos, p.start - pos))
                steps.append([len(gaps[-1])])
            steps.append([at, p.size, *((p.serial, p.shift) if isinstance(p, _OggPages) else ())])
            pos = p.start + p.size
        at += p.size
    if pos < src.size:
        gaps.append(_head(src, pos, src.size - pos))
        steps.append([len(gaps[-1])])
    head = json.dumps({"size": src.size, "copy": copy.size, "steps": steps}).encode()
    return zlib.compress(struct.pack("<I", len(head)) + head + b"".join(gaps), 6)


def restored(copy: Source, kept: bytes) -> Copy:
    data = zlib.decompress(kept)
    at = 4 + struct.unpack_from("<I", data)[0]
    head = json.loads(data[4:at])
    if copy.size != head["copy"]:
        raise Unsupported("to nie jest plik po zapisie")
    parts: list = []
    for step in head["steps"]:
        if len(step) == 1:
            parts.append(_Bytes(data[at:at + step[0]]))
            at += step[0]
        elif len(step) == 2:
            parts.append(_Range(copy, step[0], step[0] + step[1]))
        else:
            parts.append(_OggPages(copy, step[0], step[0] + step[1], step[2], -step[3]))
    out = Copy(copy, parts)
    if out.size != head["size"]:
        raise Unsupported("rozmiar po złożeniu")
    return out


def _cover(path: Path | None) -> bytes | None:
    try:
        return path.read_bytes() if path else None
    except OSError as exc:  # jak w katalogu: bez przesłanej okładki zostaje ta z pliku
        log.warning("Brak pliku okładki: %s", exc)
        return None


def _parts(src: Source, ch: Changes, cover: bytes | None) -> list:
    """Rodzaj pliku poznajemy po treści: „.mp3” bywa w środku plikiem M4A i tag na początku by go zepsuł."""
    tags, start = _read_id3(src)
    magic = src.read(start, 12)
    if magic[:4] == b"fLaC":
        return _flac(src, ch, cover, tags, start)
    if tags is None and magic[:4] == b"OggS":
        return _ogg(src, ch, cover)
    if tags is None and magic[4:8] == b"ftyp":
        return _mp4(src, ch, cover)
    if tags is None and magic[:4] == b"RIFF" and magic[8:] == b"WAVE":
        return _wav(src, ch, cover)
    if _is_mpeg(src, start):
        return _mpeg(src, ch, cover, tags, start)
    raise Unsupported("nieznany rodzaj pliku")


def _head(src: Source, start: int, length: int) -> bytes:
    if length > HEAD_MAX:
        raise Unsupported("za dużo danych opisowych")
    data = src.read(start, length)
    if len(data) != length:
        raise Unsupported("ucięty plik")
    return data


# --- ID3 (MP3, AAC, WAV) -----------------------------------------------------------

_ID3 = {"title": ("TIT2", "TSOT"), "artist": ("TPE1", "TSOP", "TXXX:ARTISTS", "TXXX:Artists"), "album": ("TALB", "TSOA"),
        "year": ("TDRC",), "genre": ("TCON",), "track_no": ("TRCK",)}


def _edit_id3(tags: id3.ID3, ch: Changes, cover: bytes | None) -> dict:
    """Wpisuje zmiany; zwraca pola, które naprawdę zmieniły tag."""
    def current(field: str):
        return next(iter(getattr(tags.get(_ID3[field][0]), "text", [])), None)

    due = ch.due(current)
    for field, value in due.items():
        old = current(field)
        for name in _ID3[field]:
            tags.delall(name)
        if value is not None:
            frame = _ID3[field][0]
            tags.add(id3.Frames[frame](encoding=3, text=[_said(field, value, old)]))
    if cover:
        keep = [p for p in tags.getall("APIC") if p.type not in _FRONT]
        used = {""}
        for p in keep:  # obrazy z takim samym opisem nadpisałyby się nawzajem
            while p.desc in used:
                p.desc += " "
            used.add(p.desc)
        tags.setall("APIC", [id3.APIC(encoding=0, mime="image/jpeg", type=3, desc="", data=cover), *keep])
    if ch.words:
        _words_id3(tags, ch.words)
    return due


_LANGUAGES = {"pl": "pol", "en": "eng", "de": "deu", "fr": "fra", "es": "spa", "it": "ita", "uk": "ukr", "ru": "rus", "cs": "ces", "sk": "slk"}


def _words_id3(tags: id3.ID3, words: Words) -> None:
    """USLT ze zwykłym tekstem dla każdego odtwarzacza, a gdy znamy czasy wersów, także SYLT."""
    lang = _LANGUAGES.get(words.language or "", "XXX")
    tags.delall("USLT")
    timings = [f for f in tags.getall("SYLT") if f.type != 1]    # 1 = tekst piosenki; np. akordy zostają
    for frame in [f for f in tags.getall("TXXX") if f.desc.lower() in _WORDS]:
        del tags[frame.HashKey]
    tags.add(id3.USLT(encoding=3, lang=lang, desc="", text=words.text))
    if words.lines:
        timings.append(id3.SYLT(encoding=3, lang=lang, format=2, type=1, desc="", text=[(text, round(at * 1000)) for at, text in lyrics.pauses(words.lines)]))
    tags.setall("SYLT", timings)


def _id3_bytes(tags: id3.ID3) -> bytes:
    """Wersja 2.4 zostaje, starsze i nowe tagi dostają 2.3, bo tę czyta każdy odtwarzacz."""
    version = 4 if tags.version[:2] == (2, 4) and tags.size else 3
    if version == 3:
        tags.update_to_v23()
    out = io.BytesIO()
    tags.save(out, v1=0, v2_version=version, v23_sep=None, padding=lambda _info: PADDING)
    return out.getvalue()


def _read_id3(src: Source) -> tuple[id3.ID3 | None, int]:
    """(tagi ID3v2 z początku pliku, gdzie się kończą). Zdarzają się dwa tagi pod rząd: liczy się pierwszy, drugi tylko go uzupełnia."""
    tags, pos = None, 0
    while len(head := src.read(pos, 10)) == 10 and head[:3] == b"ID3" and max(head[6:]) < 128:
        size = 10 + (head[6] << 21 | head[7] << 14 | head[8] << 7 | head[9]) + (10 if head[5] & 0x10 else 0)
        found = id3.ID3(io.BytesIO(_head(src, pos, size)))
        if tags is None:
            tags = found
        else:
            for key, frame in found.items():
                tags.setdefault(key, frame)
        pos += size
    return tags, pos


def _is_mpeg(src: Source, start: int) -> bool:
    """Prawdziwe ramki MP3 albo AAC (ADTS), kilka pod rząd."""
    data = src.read(start, 1 << 18)
    try:
        if data[:1] == b"\xff" and data[1] & 0xF6 == 0xF0:
            return bool(AACInfo(io.BytesIO(data)))
        return not MPEGInfo(io.BytesIO(data)).sketchy
    except MutagenError:
        return False


def _trailer(src: Source, ch: Changes, cover: bytes | None, tags: id3.ID3 | None) -> tuple[id3.ID3 | None, int, bytes, bool]:
    """Tagi z końca pliku: (`tags`, a bez nich ID3v1; gdzie kończy się dźwięk; nowy tag APEv2; czy był ID3v1)."""
    end, has_v1 = src.size, False
    last = src.read(max(0, end - 128), 128)
    if len(last) == 128 and last[:3] == b"TAG":
        end -= 128
        has_v1 = True
        if tags is None:
            tags = id3.ID3()
            for frame in (id3.ParseID3v1(last) or {}).values():
                tags.add(frame)
    ape = b""
    foot = src.read(max(0, end - 32), 32)
    if len(foot) == 32 and foot[:8] == b"APETAGEX":
        size, _, flags = struct.unpack_from("<3I", foot, 12)
        size += 32 if flags & 0x80000000 else 0
        if not 32 <= size <= end:
            raise Unsupported("tag APE")
        end -= size
        out = io.BytesIO(_head(src, end, size))
        found = APEv2(out)
        names = {"title": "Title", "artist": "Artist", "album": "Album", "year": "Year", "genre": "Genre", "track_no": "Track"}
        for field, value in ch.due(lambda f: found.get(names[f])).items():
            if names[field] in found:
                del found[names[field]]
                if value is not None:
                    found[names[field]] = str(value)
        if cover:
            for key in [k for k in found.keys() if k.lower() == "cover art (front)"]:
                del found[key]
        if ch.words and "Lyrics" in found:
            found["Lyrics"] = ch.words.tagged()
        found.save(out)
        ape = out.getvalue()
    return tags, end, ape, has_v1


def _mpeg(src: Source, ch: Changes, cover: bytes | None, tags: id3.ID3 | None, start: int) -> list:
    tags, end, ape, has_v1 = _trailer(src, ch, cover, tags)
    if end <= start:
        raise Unsupported("brak dźwięku")
    tags = tags if tags is not None else id3.ID3()
    _edit_id3(tags, ch, cover)
    v1 = id3.MakeID3v1(tags) if has_v1 else b""  # przed zapisem, który przerabia rok na postać z wersji 2.3
    return [_Bytes(_id3_bytes(tags)), _Range(src, start, end), _Bytes(ape + v1)]


# --- FLAC, Ogg Vorbis i Opus ----------------------------------------------------------

_WORDS = ("lyrics", "unsyncedlyrics", "unsynced lyrics", "syncedlyrics")
_VORBIS = {"title": ("title", "titlesort"), "artist": ("artist", "artists", "artistsort"), "album": ("album", "albumsort"),
           "year": ("date", "year"), "genre": ("genre",), "track_no": ("tracknumber",)}


def _edit_vorbis(tags: VCommentDict, ch: Changes) -> None:
    def current(field: str):
        return next((tags[k][0] for k in _VORBIS[field][:1] if k in tags), None)

    for field, value in ch.due(current).items():
        old = current(field)
        for key in _VORBIS[field]:
            if key in tags:
                del tags[key]
        if value is not None:
            tags[_VORBIS[field][0]] = [_said(field, value, old)]
    if ch.words:
        for key in _WORDS:
            if key in tags:
                del tags[key]
        tags["lyrics"] = [ch.words.tagged()]


def _picture(cover: bytes) -> Picture:
    p = Picture()
    p.type, p.mime, p.data, p.depth = 3, "image/jpeg", cover, 24
    with Image.open(io.BytesIO(cover)) as im:
        p.width, p.height = im.size
    return p


def _flac(src: Source, ch: Changes, cover: bytes | None, tags: id3.ID3 | None, start: int) -> list:
    pos, last = start + 4, False
    while not last:
        head = src.read(pos, 4)
        if len(head) < 4 or head[0] == 0xFF:
            raise Unsupported("nagłówek FLAC")
        last = bool(head[0] & 0x80)
        pos += 4 + int.from_bytes(head[1:], "big")
    sync = src.read(pos, 2)
    if len(sync) < 2 or sync[0] != 0xFF or sync[1] & 0xFE != 0xF8:  # np. obraz z błędnie zapisaną długością
        raise Unsupported("początek dźwięku FLAC")
    out = io.BytesIO(_head(src, start, pos - start))
    f = FLAC(out)
    if f.tags is None:
        f.add_tags()
    _edit_vorbis(f.tags, ch)
    if cover:
        keep = [p for p in f.pictures if p.type not in _FRONT]
        f.clear_pictures()
        for p in (_picture(cover), *keep):
            f.add_picture(p)
    out.seek(0)
    f.save(out, padding=lambda _info: PADDING)
    prefix = b""
    if tags is not None:  # niestandardowo, ale zdarza się: ID3 przed FLAC
        _edit_id3(tags, ch, cover)
        prefix = _id3_bytes(tags)
    v1, end, ape, has_v1 = _trailer(src, ch, cover, None)
    if has_v1:
        _edit_id3(v1, ch, None)
        ape += id3.MakeID3v1(v1)
    return [_Bytes(prefix + out.getvalue()), _Range(src, pos, end), _Bytes(ape)]


def _ogg(src: Source, ch: Changes, cover: bytes | None) -> list:
    f = io.BufferedReader(_Reader(src), 1 << 16)
    first = OggPage(f)
    if first.packets[0].startswith(b"\x01vorbis"):
        magic, packets_left, framing = b"\x03vorbis", 2, True
    elif first.packets[0].startswith(b"OpusHead"):
        magic, packets_left, framing = b"OpusTags", 1, False
    else:
        raise Unsupported("Ogg z innym dźwiękiem")
    pages, done, start = [], 0, first.size
    while done < packets_left:
        page = OggPage(f)
        if page.serial != first.serial or start > HEAD_MAX:
            raise Unsupported("Ogg z kilkoma strumieniami")
        pages.append(page)
        done += len(page.packets) - (not page.complete)
        start += page.size
    if len(first.packets) != 1 or done != packets_left or not pages[-1].complete:
        raise Unsupported("dźwięk na stronie z opisem")

    comment, *rest = OggPage.to_packets(pages, strict=True)
    if not comment.startswith(magic):
        raise Unsupported("brak opisu Ogg")
    data = io.BytesIO(comment[len(magic):])
    tags = VCommentDict(data, framing=framing)
    extra = data.read() if not framing else b""
    _edit_vorbis(tags, ch)
    if cover:
        keep = []
        for value in tags.get("metadata_block_picture", []):
            try:
                if Picture(base64.b64decode(value)).type in _FRONT:
                    continue
            except Exception:  # nieczytelny obraz: nie nasza sprawa, zostaje
                pass
            keep.append(value)
        for key in ("metadata_block_picture", "coverart", "coverartmime"):
            if key in tags:
                del tags[key]
        tags["metadata_block_picture"] = [base64.b64encode(_picture(cover).write()).decode(), *keep]
    comment = magic + tags.write(framing=framing) + (extra if extra[:1] and extra[0] & 1 else b"")  # dopełnienie, które Opus każe zachować
    fresh = OggPage.from_packets([comment, *rest], sequence=pages[0].sequence)
    for page in fresh:
        page.serial = first.serial
    shift = fresh[-1].sequence - pages[-1].sequence
    head = src.read(0, first.size) + b"".join(p.write() for p in fresh)
    return [_Bytes(head), _OggPages(src, start, src.size, first.serial, shift) if shift else _Range(src, start, src.size)]


# --- M4A ------------------------------------------------------------------------------

_MP4 = {"title": ("\xa9nam", "sonm"), "artist": ("\xa9ART", "soar", "----:com.apple.iTunes:ARTISTS"), "album": ("\xa9alb", "soal"),
        "year": ("\xa9day",), "genre": ("\xa9gen",), "track_no": ("trkn",)}


class _Tail(io.RawIOBase):
    """Plik, w którym zmienia się tylko część od `base`. Początek (cały dźwięk) mutagen jedynie podgląda."""

    def __init__(self, src: Source, base: int, end: int):
        self.src, self.base, self.pos = src, base, 0
        self.data = bytearray(_head(src, base, end - base))

    def readable(self) -> bool:
        return True

    def writable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = 0) -> int:
        self.pos = offset + (0, self.pos, self.base + len(self.data))[whence]
        return self.pos

    def tell(self) -> int:
        return self.pos

    def read(self, size: int = -1) -> bytes:
        end = self.base + len(self.data)
        size = max(0, end - self.pos) if size < 0 else size
        if self.pos < self.base:
            size = min(size, self.base - self.pos)
            if size > HEAD_MAX:
                raise Unsupported("odczyt dźwięku")
            out = self.src.read(self.pos, size)
        else:
            out = bytes(self.data[self.pos - self.base:self.pos - self.base + size])
        self.pos += len(out)
        return out

    def write(self, data) -> int:
        at = self.pos - self.base
        if at < 0 and data:
            raise Unsupported("zapis przed opisem")
        if data:
            self.data[at:at + len(data)] = data
            self.pos += len(data)
        return len(data)

    def truncate(self, size: int | None = None) -> int:
        size = self.pos if size is None else size
        del self.data[max(0, size - self.base):]
        return size


def _mp4(src: Source, ch: Changes, cover: bytes | None) -> list:
    atoms, pos = [], 0
    while pos + 8 <= src.size:
        head = src.read(pos, 16)
        size, name = struct.unpack_from(">I4s", head)
        if size == 1 and len(head) == 16:
            size = struct.unpack_from(">Q", head, 8)[0]
        elif size == 0:
            size = src.size - pos
        if size < 8 or pos + size > src.size:
            raise Unsupported("budowa pliku M4A")
        atoms.append((name, pos))
        pos += size
    moov, mdat = ([p for n, p in atoms if n == name] for name in (b"moov", b"mdat"))
    if len(moov) != 1 or not mdat or any(n in (b"moof", b"sidx", b"mfra") for n, _ in atoms):
        raise Unsupported("M4A w kawałkach")
    if moov[0] < mdat[0]:      # opis na początku: mutagen przesuwa położenia dźwięku o tyle, o ile urośnie
        base, end = 0, mdat[0]
    elif moov[0] > mdat[-1]:   # opis na końcu: dźwięk zostaje na swoim miejscu
        base, end = moov[0], src.size
    else:
        raise Unsupported("opis M4A między kawałkami dźwięku")
    f = _Tail(src, base, end)
    m = MP4(f)
    if m.tags is None:
        m.add_tags()
    for field, value in ch.due(lambda x: next(iter(m.tags.get(_MP4[x][0], [])), None)).items():
        total = next(iter(m.tags.get("trkn", [])), (0, 0))[1]
        for key in _MP4[field]:
            m.tags.pop(key, None)
        if value is not None:
            m.tags[_MP4[field][0]] = [(value, total) if field == "track_no" else str(value)]
    if cover:
        m.tags["covr"] = [MP4Cover(cover, MP4Cover.FORMAT_JPEG)]
    if ch.words:
        m.tags["\xa9lyr"] = [ch.words.tagged()]
    f.seek(0)
    m.save(f, padding=lambda _info: PADDING)
    return [_Range(src, 0, base), _Bytes(bytes(f.data)), _Range(src, end, src.size)]


# --- WAV ---------------------------------------------------------------------------

_INFO = {"title": b"INAM", "artist": b"IART", "album": b"IPRD", "year": b"ICRD", "genre": b"IGNR", "track_no": b"ITRK"}


def _chunks(read: Callable[[int, int], bytes], pos: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    """(nazwa, początek, koniec danych) kawałków RIFF; każdy zaczyna się od parzystej pozycji."""
    while pos + 8 <= end:
        name, size = struct.unpack("<4sI", read(pos, 8))
        if pos + 8 + size > end:
            raise Unsupported("ucięty WAV")
        yield name, pos + 8, pos + 8 + size
        pos += 8 + size + size % 2


def _chunk(name: bytes, data: bytes) -> bytes:
    return name + struct.pack("<I", len(data)) + data + b"\0" * (len(data) % 2)


def _wav(src: Source, ch: Changes, cover: bytes | None) -> list:
    found = list(_chunks(src.read, 12, src.size))
    if b"data" not in [n for n, _, _ in found]:
        raise Unsupported("WAV bez dźwięku")
    old = next(((a, b) for n, a, b in found if n in (b"id3 ", b"ID3 ")), None)
    try:
        tags = id3.ID3(io.BytesIO(_head(src, old[0], old[1] - old[0]))) if old else id3.ID3()
    except id3.ID3NoHeaderError:
        tags = id3.ID3()
    _edit_id3(tags, ch, cover)
    parts: list = []
    for name, start, end in found:
        if name in (b"id3 ", b"ID3 "):
            continue
        if name == b"LIST" and src.read(start, 4) == b"INFO":  # ten sam opis drugi raz; polskich liter i tak nie zapisze pewnie, więc poprawione pola są tylko w ID3
            info = _head(src, start, end - start)
            drop = {_INFO[f] for f in ch.values}
            kept = b"".join(_chunk(n, info[a:b]) for n, a, b in _chunks(lambda p, n: info[p:p + n], 4, len(info)) if n not in drop)
            if kept:
                parts.append(_Bytes(_chunk(b"LIST", b"INFO" + kept)))
            continue
        parts.append(_Range(src, start - 8, end))
        if (end - start) % 2:
            parts.append(_Bytes(b"\0"))
    parts.append(_Bytes(_chunk(b"id3 ", _id3_bytes(tags))))
    size = 4 + sum(p.size for p in parts)
    if size > 0xffffffff:
        raise Unsupported("WAV powyżej 4 GB")
    return [_Bytes(b"RIFF" + struct.pack("<I", size) + b"WAVE"), *parts]
