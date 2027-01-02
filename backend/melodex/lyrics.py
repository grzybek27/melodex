"""Teksty piosenek: odczyt z plików (tagi, .lrc, .txt) i zapis w bazie. Decyzja D31 w docs/DECYZJE.md.

Pełny tekst nie wychodzi przez publiczne API: na zewnątrz trafia tylko krótki fragment pasujący do zapytania (search.py).
`save` i `delete` to także styk z rozpoznawaniem głosu (source "asr") i poprawkami administratora ("manual").
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import unicodedata
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import db, search
from .config import is_within

log = logging.getLogger(__name__)

SOURCES = ("asr", "file", "manual")   # rosnące pierwszeństwo: źródło nie nadpisuje ważniejszego
SIDECARS = (".lrc", ".txt")       # w kolejności pierwszeństwa, oba przed tagami
MAX_FILE = 256 * 1024
MAX_CHARS = 100_000
MIN_WORDS = 3                     # mniej różnych słów to podpis lub reklama, nie tekst piosenki
PAUSE = 1.5                       # dłuższa cisza po wersie trafia do pliku jako pusty wers
LAST_LINE = 5.0                   # .lrc nie podaje końca ostatniego wersu
# Podbij przy zmianie reguł odczytu: skaner raz przeczyta teksty ze wszystkich plików jeszcze raz.
RULES_VERSION = 1

_URL = re.compile(r"(?:https?://|www\.|\b[\w-]+\.(?:pl|com|net|org|eu|info|tv|ru|me|cc|de|fm)\b)", re.IGNORECASE)
_WORD = re.compile(r"[^\W\d_]+")
_PLACEHOLDER = re.compile(r"(?:no lyrics|lyrics not|lyrics un|instrumental|brak tekstu|utwor instrumentalny)", re.IGNORECASE)
_STAMP = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_META_LINE = re.compile(r"\[\s*[a-z#][^\]:]*:.*\]\s*", re.IGNORECASE)   # [ar:…], [by:…]
_OFFSET = re.compile(r"\[\s*offset\s*:\s*([+-]?\d{1,6})\s*\]", re.IGNORECASE)
_WORD_STAMP = re.compile(r"<\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?>")

Lines = list[dict]
Lyrics = tuple[str, Lines | None]


# --- zapis ----------------------------------------------------------------------

def save(conn: sqlite3.Connection, track_id: int, text: str, *, source: str, lines: Lines | None = None,
         model: str | None = None, language: str | None = None) -> bool:
    """Zapisuje tekst i odświeża indeks. Tekstu z ważniejszego źródła nie nadpisuje (False).

    Pusty tekst: dla „asr” i „manual” zapisuje wynik „brak śpiewu” (utwór nie ma tekstu, ale był sprawdzony),
    dla „file” znaczy brak tekstu w pliku, czyli to samo co delete().
    """
    if source not in SOURCES:
        raise ValueError(f"nieznane źródło tekstu: {source}")
    text = unicodedata.normalize("NFC", text or "").replace("\x00", "").strip()[:MAX_CHARS]
    if not text and source == "file":
        delete(conn, track_id, source=source)
        return False
    with _transaction(conn):
        if conn.execute("SELECT 1 FROM tracks WHERE id = ?", (track_id,)).fetchone() is None:
            return False  # utwór zniknął w trakcie rozpoznawania
        cur = conn.execute(
            "INSERT INTO lyrics(track_id, text, lines, source, model, language, updated_at) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(track_id) DO UPDATE SET text=excluded.text, lines=excluded.lines, source=excluded.source, "
            "model=excluded.model, language=excluded.language, updated_at=excluded.updated_at, written=NULL "
            "WHERE excluded.source = 'manual' OR lyrics.source = 'asr' OR (excluded.source = 'file' AND lyrics.source = 'file')",
            (track_id, text, json.dumps(lines, ensure_ascii=False) if lines and text else None, source, model, language,
             datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
        if cur.rowcount == 0:
            return False
        _refresh(conn, track_id, bool(text))
    return True


def delete(conn: sqlite3.Connection, track_id: int, *, source: str) -> bool:
    """Usuwa tekst z podanego źródła; tekst z innego źródła zostaje (False).

    Po usunięciu poprawki („manual”) najbliższy skan przywraca tekst z pliku.
    """
    if source not in SOURCES:
        raise ValueError(f"nieznane źródło tekstu: {source}")
    with _transaction(conn):
        if conn.execute("DELETE FROM lyrics WHERE track_id = ? AND source = ?", (track_id, source)).rowcount == 0:
            return False
        if source == "manual":
            conn.execute("UPDATE main.tracks SET lyrics_sig = NULL WHERE id = ?", (track_id,))
        _refresh(conn, track_id, False)
    return True


def digest(found: Lyrics | None) -> str | None:
    """Skrót tekstu odczytanego z pliku: poznajemy po nim własny zapis."""
    return hashlib.sha256(json.dumps([found[0], found[1]], ensure_ascii=False).encode()).hexdigest()[:32] if found else None


def follow_file(conn: sqlite3.Connection, track_id: int, found: Lyrics | None) -> None:
    """Ktoś zmienił plik po naszym zapisie. Inny tekst w pliku jest nowszy niż ten z bazy, ale samo jego zniknięcie z pliku nie kasuje pracy administratora."""
    row = conn.execute("SELECT text, written FROM lyrics WHERE track_id = ? AND written IS NOT NULL", (track_id,)).fetchone()
    if row is None or row["written"] == digest(found):
        return
    if found is None or found[0].split() == row["text"].split():    # np. inny program wyrzucił czasy wersów
        conn.execute("UPDATE lyrics SET written = ? WHERE track_id = ?", (digest(found), track_id))
        return
    conn.execute("DELETE FROM lyrics WHERE track_id = ?", (track_id,))
    _refresh(conn, track_id, False)


def restore(conn: sqlite3.Connection, track: sqlite3.Row, roots: list[Path]) -> bool:
    """Po usunięciu poprawki tekst z pliku wraca od razu, bez czekania na skan."""
    from . import metadata      # metadata importuje ten moduł
    path = Path(track["path"])
    try:
        _, texts = signature([p for p in map(path.with_suffix, SIDECARS) if p.is_file()], roots)
        found = from_files(texts, lambda: metadata.embedded_lyrics(path))
    except Exception as exc:    # pliku nie ma albo jest uszkodzony: zajmie się nim skan
        log.debug("Tekst z pliku %s: %s", path, exc)
        return False
    return bool(found) and save(conn, track["id"], found[0], source="file", lines=found[1])


def _refresh(conn: sqlite3.Connection, track_id: int, has_lyrics: bool) -> None:
    conn.execute("UPDATE main.tracks SET has_lyrics = ? WHERE id = ?", (int(has_lyrics), track_id))
    search.index_track(conn, track_id)


def _transaction(conn: sqlite3.Connection):
    return nullcontext(conn) if conn.in_transaction else db.transaction(conn)


# --- odczyt z plików --------------------------------------------------------------

def signature(sidecars: list[Path], roots: list[Path]) -> tuple[str, list[Path]]:
    """(podpis do wykrywania zmian, pliki do odczytu). Plik audio pilnuje już `mtime` w tabeli utworów."""
    parts, usable = [str(RULES_VERSION)], []
    for path in sorted(sidecars, key=lambda p: SIDECARS.index(p.suffix.lower())):
        try:
            st = path.stat()
        except OSError:
            continue
        if path.is_file() and is_within(path, roots):  # dowiązanie poza bibliotekę pomijamy
            parts.append(f"{path.suffix}:{st.st_mtime}:{st.st_size}")
            usable.append(path)
    return "|".join(parts), usable


def from_files(sidecars: list[Path], embedded: Callable[[], Lyrics | None]) -> Lyrics | None:
    for path in sidecars:
        try:
            if path.stat().st_size > MAX_FILE:
                log.warning("Za duży plik z tekstem, pominięto: %s", path)
                continue
            raw = decode(path.read_bytes())
        except OSError as exc:
            log.warning("Nie można odczytać tekstu %s: %s", path, exc)
            continue
        found = parse_lrc(raw) if path.suffix.lower() == ".lrc" else plain(raw)
        if found:
            return found
    return embedded()


def decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    if len(data) % 2 == 0 and data.count(0) > len(data) // 4:  # UTF-16 bez znacznika
        return data.decode("utf-16-le" if data[1::2].count(0) >= data[::2].count(0) else "utf-16-be", "replace")
    return data.decode("cp1250", "replace")


def plain(text: str) -> Lyrics | None:
    """Zwykły tekst bez reklam. Znaczniki czasu wklejone do .txt lub tagu też są obsłużone."""
    if _STAMP.search(text):
        return parse_lrc(text)
    text = "\n".join(line.strip() for line in _split(text) if not _URL.search(line))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return (text, None) if _is_lyrics(text) else None


def typed(raw: str) -> Lyrics | None:
    """Tekst wklejony przez administratora: zwykły albo w formacie LRC, z czasami wersów."""
    return plain(raw.lstrip("\ufeff"))


def parse_lrc(raw: str) -> Lyrics | None:
    offset = _OFFSET.search(raw)
    shift = int(offset[1]) / 1000 if offset else 0.0
    timed: list[tuple[float, str]] = []
    loose: list[str] = []
    for line in _split(raw):
        stamps = []
        at = 0
        while m := _STAMP.match(line, at):
            stamps.append(int(m[1]) * 60 + int(m[2]) + (float(f"0.{m[3]}") if m[3] else 0.0))
            at = m.end()
        text = _WORD_STAMP.sub("", line[at:]).strip()
        if _URL.search(text) or (not stamps and _META_LINE.fullmatch(text)):
            continue
        timed += [(max(0.0, s - shift), text) for s in stamps]
        if not stamps:
            loose.append(text)
    if not timed:
        return plain("\n".join(loose)) if loose else None
    timed.sort(key=lambda x: x[0])
    return _timed(timed)


def _stamp(seconds: float) -> str:
    n = max(0, round(seconds * 100))
    return f"[{n // 6000:02d}:{n // 100 % 60:02d}.{n % 100:02d}]"


def pauses(lines: Lines) -> list[tuple[float, str]]:
    """Wersy z początkami, a tam, gdzie po wersie jest przerwa, i po ostatnim, także jego koniec jako pusty wers."""
    out: list[tuple[float, str]] = []
    for x, after in zip(lines, [*lines[1:], None]):
        out.append((x["start"], x["text"]))
        if after is None or after["start"] - x["end"] > PAUSE:
            out.append((max(x["end"], x["start"]), ""))
    return out


def to_lrc(lines: Lines) -> str:
    return "\n".join(_stamp(at) + text for at, text in pauses(lines))


def _timed(timed: list[tuple[float, str]]) -> Lyrics | None:
    """Pusty wers kończy poprzedni (przerwa instrumentalna)."""
    ends = [t for t, _ in timed[1:]] + [timed[-1][0] + LAST_LINE]
    lines = [{"start": round(s, 3), "end": round(e, 3), "text": t} for (s, t), e in zip(timed, ends) if t]
    text = "\n".join(x["text"] for x in lines)
    return (text, lines) if _is_lyrics(text) else None


def _split(text: str) -> list[str]:
    return text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _is_lyrics(text: str) -> bool:
    words = {w.lower() for w in _WORD.findall(text) if len(w) > 1}
    return len(words) >= (10 if _PLACEHOLDER.match(text) else MIN_WORDS)


def from_tags(tags) -> Lyrics | None:
    """Tekst z surowych tagów mutagen: ID3 (USLT, SYLT), Vorbis (LYRICS, UNSYNCEDLYRICS), MP4 (©lyr)."""
    if not tags:
        return None
    try:
        if hasattr(tags, "getall"):  # ID3
            for frame in tags.getall("SYLT"):
                # Format 2 = milisekundy, typ 1 = tekst piosenki; inne formaty liczą ramki MPEG.
                if frame.format == 2 and frame.type == 1 and (found := _from_sylt(frame.text)):
                    return found
            candidates = [str(frame.text) for frame in tags.getall("USLT")]
        else:
            candidates = [str(v) for key in ("lyrics", "unsyncedlyrics", "\xa9lyr") for v in _values(tags, key)]
        found = [x for c in candidates if len(c) <= MAX_FILE and (x := plain(c))]
        return max(found, key=lambda x: len(x[0])) if found else None
    except Exception as exc:  # uszkodzony tag nie może zatrzymać skanu
        log.debug("Tekst w tagach: %s", exc)
        return None


def _values(tags, key: str) -> list:
    try:
        return tags.get(key) or []
    except (KeyError, ValueError):  # Vorbis nie przyjmuje kluczy spoza ASCII
        return []


def _from_sylt(entries) -> Lyrics | None:
    """SYLT bywa podzielony na sylaby; nowy wers zaczyna się znakiem końca linii."""
    timed: list[tuple[float, str]] = []
    for text, ms in entries:
        if timed and not text.startswith(("\n", "\r")) and any(t.startswith(("\n", "\r")) for t, _ in entries):
            timed[-1] = (timed[-1][0], timed[-1][1] + text)
        else:
            timed.append((ms / 1000, text))
    timed = [(s, " ".join(t.split())) for s, t in timed if not _URL.search(t)]
    return _timed(timed) if timed else None
