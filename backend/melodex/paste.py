"""Lista z wklejonego spisu: wiersze napisane przez człowieka („3. Ed Sheeran – Perfect 4:23”) -> utwory z katalogu. Kontrakt: docs/API.md, „Lista z wklejonego spisu”.

Pewne trafienie od razu wskazuje utwór. Gdy pasuje kilka albo w wierszu jest literówka, oddajemy propozycje, a wybiera człowiek.
"""
from __future__ import annotations

import re
import sqlite3
from collections import Counter
from typing import Callable

from .matching import Library
from .text import _key, fold, main_artist, song_key

MAX_LINES, LINE_MAX, CHOICES = 300, 300, 6
CLOSE, LIKELY = 0.6, 0.85         # od tylu podobieństwa proponujemy utwór i od tylu sami go wskazujemy
OWN = 0.5                         # tyle z samego tytułu musi się zgadzać: inne piosenki tego wykonawcy to nie propozycja
COMMON = 0.2                      # kawałek słowa obecny w tylu opisach katalogu niczego nie rozróżnia

_FRONT = re.compile(r"^(?:\s|[-–—•*·▪►>]+\s+|#?\d{1,3}\s*[.):]+(?=\s|\D)|\[?\d{1,2}:\d{2}(?::\d{2})?\]?\s+[-–—]?)+")
_LENGTH = re.compile(r"\s*[-–—]?\s*[(\[]?\b\d{1,2}:\d{2}(?::\d{2})?[)\]]?\s*$")
_SPLIT = re.compile(r"\s+[-–—|/]+\s+|\s*[\t;]\s*|\s+[–—]|[–—]\s+")
_QUOTES = " \"'„”“«»‚’`,."


def clean_line(line: str) -> str:
    text = _LENGTH.sub("", _FRONT.sub("", " \t".join(p.strip() for p in line.split("\t"))))
    return " ".join(text.replace("\t", " - ").split()).strip()


def readings(text: str) -> list[tuple[str, str]]:
    """Możliwe (wykonawca, tytuł), od najbardziej prawdopodobnego. Ludzie piszą w obu kolejnościach."""
    out = []
    for whole in dict.fromkeys((text, text.split(":", 1)[-1])):       # „Pierwszy taniec: Perfect – Ed Sheeran”
        parts = [p.strip(_QUOTES) for p in _SPLIT.split(whole) if p and p.strip(_QUOTES)]
        if len(parts) > 1:
            head, tail = parts[0], " - ".join(parts[1:])
            out += [(head, tail), (tail, head)]
            if len(parts) > 2:
                out += [(parts[-1], " - ".join(parts[:-1])), (parts[0], parts[1])]
        out.append(("", whole.strip(_QUOTES)))
    return [r for r in dict.fromkeys(out) if r[1]]


def _grams(text: str) -> set[str]:
    """Trójki liter każdego słowa: literówka psuje tylko kilka z nich, a kolejność słów nie ma znaczenia."""
    return {w[i:i + 3] for word in re.findall(r"\w+", fold(text)) for w in (f" {word} ",) for i in range(len(w) - 2)}


class Reader:
    def __init__(self, conn: sqlite3.Connection):
        self.library = Library(conn)
        self.cores: dict[str, list[int]] = {}
        for r in self.library.rows:
            if core := song_key(r["title"]):
                self.cores.setdefault(core, []).append(r["id"])
        self._index: dict[str, list[int]] | None = None

    def exact(self, artist: str, title: str) -> list[int]:
        lib = self.library
        if artist:
            if found := lib.by_tags(artist, title):
                return found[:1]                          # kopie tego samego nagrania; pierwsza jak przy imporcie z pliku
            who = _key(main_artist(artist))
            return [i for i in self.cores.get(song_key(title) or "", ()) if who and who in _key(lib.by_id[i]["artist"])]
        return lib.titles.get(_key(title), []) or self.cores.get(song_key(title) or "", [])

    def similar(self, text: str, read: list[tuple[str, str]]) -> list[tuple[float, int]]:
        if self._index is None:
            self._index = {}
            for r in self.library.rows:
                for g in _grams(f"{r['artist']} {r['title']}"):
                    self._index.setdefault(g, []).append(r["id"])
        mine = _grams(text)
        most = max(50, COMMON * len(self.library.rows))
        hits = Counter(i for g in mine if len(ids := self._index.get(g, ())) <= most for i in ids)
        titles = [_grams(t) for _, t in read]
        out = []
        for track_id, _ in hits.most_common(60):
            r = self.library.by_id[track_id]
            title, both = _grams(r["title"]), _grams(f"{r['artist']} {r['title']}")
            own = max((2 * len(t & title) / (len(t) + len(title)) for t in titles if t and title), default=0)
            own = max(own, len(mine & title) / len(title) if title and len(mine) > 3 else 0)
            score = 0.8 * len(mine & both) / len(mine) + 0.2 * own
            if own >= OWN and score >= CLOSE:
                out.append((round(score, 3), track_id))
        return sorted(out, key=lambda x: (-x[0], x[1]))[:CHOICES]

    def read(self, line: str) -> dict | None:
        """None: w tym wierszu nie ma utworu (pusty albo nagłówek, np. „Do tańca:”)."""
        text = clean_line(line)
        if not _key(text) or text.endswith(":"):
            return None
        possible = readings(text)
        artist, title = possible[0]
        for a, t in possible:
            if found := self.exact(a, t):
                return {"text": text, "artist": a or None, "title": t, "choice": found[0] if len(found) == 1 else None, "tracks": found[:CHOICES]}
        near = self.similar(text, possible)
        sure = bool(near) and near[0][0] >= LIKELY and (len(near) == 1 or near[0][0] > near[1][0])
        return {"text": text, "artist": artist or None, "title": title, "choice": near[0][1] if sure else None, "tracks": [i for _, i in near]}


def read(conn: sqlite3.Connection, lines: list[str], out: Callable[[sqlite3.Row], dict]) -> list[dict]:
    reader = Reader(conn)
    items = [x for x in map(reader.read, lines) if x]
    return [{**x, "tracks": [out(reader.library.by_id[i]) for i in x["tracks"]]} for x in items]
