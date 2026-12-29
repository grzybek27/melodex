"""Porządki w opisach: podejrzane tytuły i wykonawcy z gotową poprawką. Kontrakt: docs/API.md.

Reguły czytają tylko bazę: niczego nie wysyłają do internetu i same nic nie zmieniają. Wykonawcę poznajemy po tym, że ma w bibliotece inne utwory.
Zatwierdzone propozycje to zwykłe poprawki (edits.py), więc pliki zostają bez zmian, a każdą da się cofnąć.
"""
from __future__ import annotations

import re
import secrets
import sqlite3
import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from typing import NamedTuple

from . import db, edits
from .accounts import iso
from .metadata import UNKNOWN_ARTIST
from .text import clean, fold, main_artist

UNKNOWN, SWAPPED, LEFTOVER = "unknown", "swapped", "leftover"
KINDS = (UNKNOWN, SWAPPED, LEFTOVER)
NAME_WORDS = 6   # najdłuższa nazwa wykonawcy szukana w tytule

_WORD = re.compile(r"[^\W_]+")
_EDGE = " \t-–—:|·•,.~_"
# Za nazwą stoi drugi wykonawca: „Akcent & Boys …”. Reszta nie jest wtedy samym tytułem.
_JOINED = re.compile(r"\s*(?:[&+,/]|(?:feat|ft|featuring|vs|x|i|and|oraz)\b)", re.IGNORECASE)
_JOINT = re.compile(r"[/,;&]")   # „A/B/C” to lista wykonawców, a nie tytuł
# Dopiski, których nie zdejmuje już text.clean(). „Tekst” i „audio” bywają też słowem z tytułu, więc te są niepewne.
_FILE = re.compile(r"\.(?:mp3|mp4|m4a|flac|wav|ogg|opus|aac)$", re.IGNORECASE)
_KBPS = re.compile(r"\s*[(\[]?\s*\b\d{2,3}\s?kbps\b\s*[)\]]?", re.IGNORECASE)
_RESOLUTION = re.compile(r"\s*\b(?:(?:full\s*)?h[dq]\s*)?(?:480|720|1080|1440|2160)p\b|\s*\bfull\s*hd\b", re.IGNORECASE)
_OFFICIAL = re.compile(r"\s*(?:[|/]+\s*)?\b(?:official|oficjalny)\s+(?:(?:music|lyrics?|hd|4k|boa)\s+)*(?:video|videoclip|mv|audio|clip|klip|visuali[sz]er|teledysk|boa)\b(?:\s*[|/].*)?", re.IGNORECASE)
_DASH = re.compile(r"\s*[-–—:]\s*(?=\S)")
_EMPTY = re.compile(r"\s*[(\[{]\s*[)\]}]|\s*[(\[{]\s*$")
_WEAK = re.compile(r"\s+(?:tekst(?:\s+piosenki)?|(?:audio|video)\s*[)\]])$", re.IGNORECASE)

Words = tuple[str, ...]


class Suggestion(NamedTuple):
    track_id: int
    kind: str
    sure: bool
    artist: str
    title: str


def _words(text: str) -> Words:
    return tuple(_WORD.findall(fold(text)))


def _marks(text: str) -> int:
    return sum(c.isalpha() and not c.isascii() for c in text)


class _Library:
    """Kto jest wykonawcą, a co tytułem, według całej biblioteki."""

    def __init__(self, rows: list[Mapping]):
        self.titles: dict[Words, dict[Words, str]] = defaultdict(dict)    # wykonawca -> tytuł -> najlepsza pisownia tytułu
        self.artists: dict[Words, set[Words]] = defaultdict(set)          # tytuł -> wykonawcy
        self.entries: Counter = Counter()                                 # (wykonawca, tytuł) -> liczba utworów
        names: dict[Words, Counter] = defaultdict(Counter)
        for r in rows:
            if r["artist"] == UNKNOWN_ARTIST:
                continue
            name = r["main_artist"] or main_artist(r["artist"])
            who, what = _words(name), _words(r["title"])
            if not who or not what:
                continue
            names[who][name] += 1
            self.entries[who, what] += 1
            self.artists[what].add(who)
            if what not in self.titles[who] or _marks(r["title"]) > _marks(self.titles[who][what]):
                self.titles[who][what] = r["title"]
        self.names = {who: found.most_common(1)[0][0] for who, found in names.items()}

    def songs(self, who: Words, without: Words = ()) -> int:
        """Ile różnych tytułów ma ten wykonawca, nie licząc wpisów, które same wyglądają na zamienione."""
        return sum(t != without and who not in self.titles.get(t, ()) for t in self.titles.get(who, ()))


def _spelled(lib: _Library, who: Words, title: str) -> str:
    """Ten sam tytuł z polskimi znakami, jeśli wykonawca ma już taki utwór."""
    known = lib.titles.get(who, {}).get(_words(title))
    return known if known and _marks(known) > _marks(title) else title


def _leftover(artist: str, title: str) -> tuple[bool, str]:
    """(czy to na pewno dopisek, tytuł bez dopisków)."""
    out = title
    for junk in (_FILE, _KBPS, _RESOLUTION, _OFFICIAL, _EMPTY):
        out = junk.sub("", out)
    if out != title:
        out = clean(out)
    if out.casefold().startswith(artist.casefold()) and (head := _DASH.match(out, len(artist))):   # wykonawca powtórzony w tytule
        out = out[head.end():]
    short = _WEAK.sub("", out)
    if not _words(short):
        return False, title
    return short == out, short


def _unknown(lib: _Library, title: str) -> tuple[bool, str, str] | None:
    """Wykonawca wpisany na początku tytułu: „Akcent Krolowa Nocy”."""
    found = list(_WORD.finditer(title))
    parts = [(fold(m[0]), m) for m in found]
    if any(not _WORD.fullmatch(w) for w, _ in parts):
        return None
    for n in range(min(NAME_WORDS, len(parts) - 1), 0, -1):
        who = tuple(w for w, _ in parts[:n])
        if who not in lib.names:
            continue
        end = parts[n - 1][1].end()
        rest = title[end:].strip(_EDGE)
        songs = lib.songs(who)
        if not rest or not songs or _JOINED.match(title[end:]) or len("".join(who)) < 3:
            return None
        same = _words(rest) in lib.titles[who]
        many = songs >= 2 and n >= 2 or songs >= 4 and len(who[0]) >= 4
        rivals = sum(lib.songs(a, who) > 0 for a in lib.artists.get(who, ()))   # to także czyjś tytuł, np. „Perfect”
        return same or many and songs >= 3 * rivals, lib.names[who], _spelled(lib, who, rest)
    same = [who for who in lib.artists.get(_words(title), ()) if lib.songs(who)] if len(found) > 1 else []
    return (False, lib.names[same[0]], _spelled(lib, same[0], title)) if len(same) == 1 else None


def _swapped(lib: _Library, artist: str, title: str) -> tuple[bool, str, str] | None:
    """Tytuł jest wykonawcą, a wykonawca tytułem."""
    a, t = _words(artist), _words(title)
    if not a or not t or a == t or t not in lib.names:
        return None
    pair = a in lib.titles.get(t, ())
    right, wrong = lib.songs(t, a), lib.songs(a, t)
    if pair:
        if right == wrong:   # rozstrzyga częstszy zapis, potem ten z polskimi znakami; przy remisie proponujemy oba, do wyboru
            right, wrong = lib.entries[t, a], lib.entries[a, t]
            if right == wrong:
                right, wrong = _marks(lib.names[t] + lib.titles[t][a]), _marks(artist + title)
            return (False, lib.names[t], _spelled(lib, t, artist)) if right >= wrong else None
        if right < wrong:
            return None
        return wrong == 0, lib.names[t], _spelled(lib, t, artist)
    if right < 2 or wrong or _JOINT.search(artist):
        return None
    return False, lib.names[t], artist


def suggest(rows: Iterable[Mapping]) -> list[Suggestion]:
    """Propozycje dla utworów (id, artist, main_artist, title, edited). Utwory `edited` nie dostają propozycji, ale uczą, kto jest wykonawcą."""
    rows = list(rows)
    lib, out = _Library(rows), []
    for r in rows:
        if r["edited"]:
            continue
        artist = r["artist"]
        certain, title = _leftover(artist, r["title"])
        kind, found = (UNKNOWN, _unknown(lib, title)) if artist == UNKNOWN_ARTIST else (SWAPPED, _swapped(lib, artist, title))
        if not found:
            kind, found = LEFTOVER, (certain, artist, title)
        if found[1:] != (artist, r["title"]):
            out.append(Suggestion(r["id"], kind, *found))
    return out


# --- baza ---------------------------------------------------------------------------

BATCHES = 20             # tyle ostatnich zatwierdzeń da się cofnąć, każde przez dobę (edits.UNDO_FOR)
_UNDO = "tidy_undo"      # [{"id", "at", "values": {id utworu: {pole: wartość}}, "before": jak w edits.save_each()}], najnowsze na końcu


class Item(NamedTuple):
    """Zatwierdzana propozycja: opis, który widział administrator, i ten, który ma być."""
    track_id: int
    old: tuple[str, str]   # (wykonawca, tytuł)
    new: tuple[str, str]


def pending(conn: sqlite3.Connection) -> tuple[list[tuple[Suggestion, sqlite3.Row]], int]:
    """(propozycje z obecnym opisem, najpierw pewne; ile odrzucono)."""
    rows = conn.execute("SELECT id, artist, main_artist, title, EXISTS(SELECT 1 FROM track_edits e WHERE e.track_id = t.id AND e.field IN ('title', 'artist')) AS edited "
                        "FROM tracks t ORDER BY id").fetchall()
    skips = {tuple(r) for r in conn.execute("SELECT track_id, artist, title FROM tidy_skips")}
    by_id, found, skipped = {r["id"]: r for r in rows}, [], 0
    for s in suggest(rows):
        if (s.track_id, s.artist, s.title) in skips:
            skipped += 1
        else:
            found.append((s, by_id[s.track_id]))
    found.sort(key=lambda x: (not x[0].sure, fold(x[0].artist), fold(x[0].title), x[0].track_id))
    return found, skipped


def _batches(conn: sqlite3.Connection) -> list[dict]:
    since = iso(time.time() - edits.UNDO_FOR)
    return [b for b in db.get_setting(conn, _UNDO) or [] if b["at"] > since]


def last_batch(conn: sqlite3.Connection) -> dict | None:
    return (_batches(conn) or [None])[-1]


def approve(conn: sqlite3.Connection, items: list[Item]) -> tuple[int, int, str | None]:
    """(ile poprawiono, ile pominięto, bo opis zmienił się w międzyczasie albo utwór zniknął, identyfikator do cofnięcia)."""
    with db.transaction(conn):
        values, stale = {}, 0
        for item in items:
            row = conn.execute("SELECT artist, title FROM tracks WHERE id = ?", (item.track_id,)).fetchone()
            if row is None or tuple(row) != item.old:
                stale += 1
            elif due := {f: new for f, old, new in zip(("artist", "title"), item.old, item.new) if new != old}:
                values[item.track_id] = due
        if not values:
            return 0, stale, None
        at, before = edits.save_each(conn, values)
        batch = {"id": secrets.token_hex(8), "at": at, "values": {str(i): v for i, v in values.items()}, "before": before}
        db.set_setting(conn, _UNDO, [*_batches(conn), batch][-BATCHES:])
        return len(values), stale, batch["id"]


def undo(conn: sqlite3.Connection, token: str) -> tuple[int, int]:
    """(ile utworów wróciło, ile pominięto, bo poprawiono je później). KeyError, gdy tego zatwierdzenia nie da się cofnąć."""
    with db.transaction(conn):
        batches = {b["id"]: b for b in _batches(conn)}
        batch = batches.pop(token)
        out = edits.restore_each(conn, batch["at"], batch["before"], batch["values"])
        db.set_setting(conn, _UNDO, list(batches.values()))
        return out


def skip(conn: sqlite3.Connection, items: list[Item]) -> None:
    with db.transaction(conn):
        conn.executemany("INSERT OR IGNORE INTO tidy_skips(track_id, artist, title) SELECT id, ?, ? FROM tracks WHERE id = ?", [(*i.new, i.track_id) for i in items])


def unskip(conn: sqlite3.Connection) -> None:
    with db.transaction(conn):
        conn.execute("DELETE FROM tidy_skips")
