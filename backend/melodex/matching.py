"""Dopasowanie opisów utworów z zewnątrz (plik z listą, Navidrome) do biblioteki: po pliku, potem po wykonawcy i tytule."""
from __future__ import annotations

import re
import sqlite3
from typing import Iterable
from urllib.parse import unquote

from .metadata import UNKNOWN_ARTIST
from .text import _GENERIC_TITLES, _key, fold, main_artist, resolve_artist_title

_SEPARATOR = re.compile(r"[\\/]+")
_FIRST_ARTIST = re.compile(r"\s*[,;|/]\s*")


def path_parts(path: str) -> tuple[str, ...]:
    """Części ścieżki od końca, bez wielkości liter i znaków diakrytycznych: ten sam plik bywa zamontowany w różnych miejscach."""
    if path[:5].lower() == "file:":
        path = unquote(path[5:])
    return tuple(fold(p) for p in reversed(_SEPARATOR.split(path.strip())) if p)


def _common(a: tuple[str, ...], b: tuple[str, ...]) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def telling(name: str) -> bool:
    """Czy sama nazwa pliku wskazuje utwór („01.mp3” i „Track 3.mp3” są w wielu folderach)."""
    letters = "".join(c for c in _key(name.rsplit(".", 1)[0]) if not c.isdigit())
    return len(letters) >= 3 and letters not in _GENERIC_TITLES


def tag_keys(artist: str, title: str) -> list[tuple[str, str]]:
    """Klucze (wykonawca, tytuł) od najdokładniejszego: pełny wykonawca, główny, pierwszy z wymienionych."""
    t = _key(title)
    if not t or artist == UNKNOWN_ARTIST:
        return []
    names = (artist, main_artist(artist), _FIRST_ARTIST.split(main_artist(artist))[0])
    return list(dict.fromkeys((a, t) for a in map(_key, names) if a))


class Library:
    """Utwory do dopasowania. Opis poprawiony przez administratora pasuje pierwszy, potem ten z pliku; `corrected=False`: tylko z pliku."""

    def __init__(self, conn: sqlite3.Connection, *, corrected: bool = True):
        self.rows = conn.execute(
            "SELECT t.id, t.path, t.title, t.artist, t.size, t.duration, t.format, COALESCE(et.file_value, t.title) AS file_title, "
            "COALESCE(ea.file_value, t.artist) AS file_artist FROM tracks t LEFT JOIN track_edits et ON et.track_id = t.id AND et.field = 'title' "
            "LEFT JOIN track_edits ea ON ea.track_id = t.id AND ea.field = 'artist' ORDER BY t.id").fetchall()
        self.by_id = {r["id"]: r for r in self.rows}
        self.files: dict[str, list[tuple[int, tuple[str, ...]]]] = {}
        self.tags: dict[tuple[str, str], list[int]] = {}
        self.titles: dict[str, list[int]] = {}
        for r in self.rows:
            parts = path_parts(r["path"])
            self.files.setdefault(parts[0], []).append((r["id"], parts))
        if corrected:
            for r in self.rows:
                self._add(r["id"], r["artist"], r["title"])
        for r in self.rows:
            if not corrected or (r["artist"], r["title"]) != (r["file_artist"], r["file_title"]):
                self._add(r["id"], r["file_artist"], r["file_title"])

    def _add(self, track_id: int, artist: str, title: str) -> None:
        for found in (*(self.tags.setdefault(key, []) for key in tag_keys(artist, title)), self.titles.setdefault(_key(title), [])):
            if track_id not in found[-1:]:
                found.append(track_id)

    def by_file(self, path: str) -> tuple[list[int], int]:
        """(utwory o tej samej nazwie pliku i najdłuższym wspólnym końcu ścieżki, liczba wspólnych części)."""
        parts = path_parts(path)
        found = [(_common(parts, mine), track_id) for track_id, mine in self.files.get(parts[0], ())] if parts else []
        best = max((n for n, _ in found), default=0)
        return [track_id for n, track_id in found if n == best], best

    def by_tags(self, artist: str, title: str) -> list[int]:
        return next((self.tags[k] for k in tag_keys(artist, title) if k in self.tags), [])

    def match(self, path: str, artist: str, title: str) -> int | None:
        """Jeden wpis importowanej listy. Gdy pasuje kilka plików i nic ich nie rozróżnia, wygrywa opis, a bez niego nic."""
        described = self._described(path, artist, title)
        files, common = self.by_file(path)
        if both := [i for i in files if i in described]:
            return both[0]
        name = path_parts(path)[0] if files else ""
        if len(files) == 1 and telling(name):
            return files[0]
        if described:
            return described[0]
        # „Album/01.mp3” z tytułem, którego nie ma w bibliotece, to inny utwór, a nie ten sam plik.
        untitled = _key(title) in ("", _key(name.rsplit(".", 1)[0]))
        return files[0] if len(files) == 1 and common > 1 and untitled else None

    def _described(self, path: str, artist: str, title: str) -> list[int]:
        if not title:
            return []
        if found := self.by_tags(artist, title):
            return found
        # Te same reguły czyszczenia, którymi biblioteka czyta swoje pliki: „ABBA - Waterloo (Official Video)”.
        clean_artist, clean_title = resolve_artist_title(title, artist or None, title)
        if found := self.by_tags(clean_artist or artist, clean_title):
            return found
        alone = self.titles.get(_key(clean_title), []) if not (artist or clean_artist) else []
        return alone if len(alone) == 1 else []


def match_entries(conn: sqlite3.Connection, entries: Iterable[tuple[str, str, str]]) -> list[int | None]:
    library = Library(conn)
    return [library.match(*entry) for entry in entries]
