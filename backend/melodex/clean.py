"""Wersja utworu z wyciszonymi słowami: wokal milknie w wybranych miejscach, a podkład gra dalej.

analyse() ustala, gdzie są niechciane treści. Szuka ich w słowach rozpoznanych ze śpiewu (te mają czasy) i w tekście utworu,
który układa obok rozpoznania, żeby znaleźć jego miejsce w nagraniu. Czego nie da się umiejscowić, trafia do `lost`, nigdy nie znika po cichu.
CleanService przygotowuje plik: najpierw czasy słów, bo gdy nic nie znajdzie, nie trzeba kilkunastu minut rozdzielania, potem ścieżki i miks (mixes.py).
Zlecenia leżą w tabeli `clean_jobs`, więc restart ich nie gubi. Kontener separacji po swoim restarcie nie pamięta kolejki, dlatego
zgubioną pracę zlecamy jeszcze raz. Tego, co administrator sam usunął z kolejki, już nie (drop).
"""
from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import threading
import time
from collections import Counter
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import Callable, NamedTuple

from . import asr, content_rules as rules, db, demo, edits, mixes, pitch, stems
from .scanner import utcnow
from .text import fold

log = logging.getLogger(__name__)

VULGAR = rules.BITS["vulgar"]
BEFORE, AFTER = 0.25, 0.05   # zapas wokół słowa: rozpoznanie podaje czasy zwykle o 0,1 s za późno (tools/content/CZASY.md)
JOIN = 0.3                   # krótszej przerwy między wyciszeniami nie warto odsłaniać
NO_LENGTH, GUESS = 0.05, 0.3   # słowo krótsze niż NO_LENGTH ma źle zmierzony koniec, więc przyjmujemy GUESS
WORD_GAP = 6.0               # w takiej najwyżej przerwie szukamy słowa, którego rozpoznanie nie usłyszało
SHORT_GAP = 0.25             # w krótszej przerwie żadne słowo się nie mieści
LINE_MAX = 15.0              # dłuższy „wers” to źle ułożone teksty
MAX_TOKENS = 2500            # dłuższych tekstów nie układamy obok siebie
MAX_SAME = 200_000           # tyle par jednakowych słów difflib porównuje jeszcze szybko
SAME = 0.5                   # tyle wspólnego czasu i to jest to samo miejsce
POLL, IDLE = 3.0, 60.0
OFFLINE_LIMIT = 30 * 60
STEM_TRIES = 3               # tyle razy wysyłamy utwór do rozdzielenia, gdy kontener go gubi
MIX_TRIES, MIX_PAUSE = 3, 60.0   # tyle razy i nie częściej robimy sam plik, zanim uznamy, że się nie da
REFUSAL_PAUSE = 20.0         # tyle nie wysyłamy następnych utworów, gdy kontener odmówił przyjęcia
SPARE = 99                   # w asked_stems: wersja robiona przy okazji. Nikt o nią nie prosił, więc drogich kroków nie zaczyna
PREPARED = mixes.Spec(0, (100, 100), rules.ALL)   # tę wersję robimy na zapas: o nią proszą goście i konta bez własnych ustawień
FULL = 0.95                  # tak wypełniony limit miejsca kończy pracę na zapas; dalej nowe pliki wypychałyby dopiero co zrobione
MIN_FREE = 1024 ** 3         # tyle na dysku zostawiamy dla reszty Melodexa
SURVEY = 0.3                 # s; tyle najwyżej jedno pytanie „ile zostało” czyta teksty, resztę sprawdzą następne
REVIEW = 1.0                 # s; tyle najwyżej jedna strona przeglądu czyta teksty
WAITING = {"status": "queued", "progress": 0.0, "queue_position": 0}
REDO = "clean_redo"          # ustawienie: utwory w trakcie rozdzielania (id: czy miały już ścieżki i kiedy one powstały), których pliki z wyciszeniami trzeba potem zrobić jeszcze raz


class Place(NamedTuple):
    start: float
    end: float
    kind: str
    text: str
    source: str              # word (słowo albo wyrażenie) | line (cały wers, gdy nie wiadomo, kiedy pada samo słowo) | manual


@dataclass(frozen=True)
class Analysis:
    """`lost`: treści, o których wiemy, ale nie wiemy, kiedy padają: (rodzaj, linijka)."""
    checked: bool
    reason: str | None       # no_text | language, gdy nie sprawdzono
    timed: bool              # są czasy słów tego nagrania
    places: tuple[Place, ...] = ()
    skipped: tuple[Place, ...] = ()
    lost: tuple[tuple[str, str], ...] = ()
    length: float = 0.0      # ile trwa nagranie; 0 = nie wiadomo

    def found(self, mask: int) -> list[str]:
        have = {p.kind for p in self.places} | {kind for kind, _ in self.lost}
        return [k for k, bit in rules.BITS.items() if mask & bit and k in have]

    def unplaced(self, mask: int) -> int:
        return sum(bool(mask & rules.BITS[kind]) for kind, _ in self.lost)

    def spans(self, mask: int) -> tuple[tuple[float, float], ...]:
        """Kiedy wokal ma milczeć: z zapasem, po kolei i bez zachodzenia na siebie. Tekst z dłuższej wersji utworu może mieć miejsca po końcu nagrania."""
        out: list[list[float]] = []
        for p in sorted(p for p in self.places if mask & rules.BITS[p.kind] and not 0 < self.length < p.start):
            a, b = max(0.0, p.start - BEFORE), p.end + AFTER
            if out and a - out[-1][1] < JOIN:
                out[-1][1] = max(out[-1][1], b)
            else:
                out.append([a, b])
        return tuple((round(a, 3), round(b, 3)) for a, b in out)


def _same(a: float, b: float, c: float, d: float) -> bool:
    return min(b, d) - max(a, c) >= SAME * max(0.01, b - a, d - c)    # względem dłuższego, żeby słowo nie zniknęło w szerokim zgadywaniu


def _end(start: float, end: float) -> float:
    return end if end - start >= NO_LENGTH else round(start + GUESS, 3)


def _key(word: str) -> str:
    return "".join(c for c in fold(word) if c.isascii() and c.isalnum())


def _tokens(lines: list[str]) -> list[tuple[int, int, int, str]]:
    """(linijka, od, do, słowo bez znaków); same znaki przestankowe odpadają."""
    out = []
    for n, line in enumerate(lines):
        at = 0
        for word in line.split():
            at = line.index(word, at)
            if key := _key(word):
                out.append((n, at, at + len(word), key))
            at += len(word)
    return out


class _Aligned:
    """Tekst ułożony obok rozpoznanych słów."""

    def __init__(self, lines: list[str], words: list[tuple[float, float, str]]):
        self.tokens, self.words = _tokens(lines), [w for w in words if _key(w[2])]
        mine, heard = [t[3] for t in self.tokens], [_key(w[2]) for w in self.words]
        count = Counter(heard)
        # Tekst z samych powtórzeń („la la la”) difflib porównywałby minutami; wtedy pomija najczęstsze słowa.
        same = sum(count[key] for key in mine)
        self.ops = SequenceMatcher(None, mine, heard, autojunk=same > MAX_SAME).get_opcodes() if heard and max(len(mine), len(heard)) <= MAX_TOKENS else []

    def when(self, line: int, start: int = 0, end: int = 1 << 30, *, share: float = 1.0) -> tuple[float, float] | None:
        """Czas słów z kawałka linijki; None, gdy rozpoznanie nie daje na to odpowiedzi. `share`: jaką część tych słów trzeba znaleźć."""
        mine = [i for i, (n, a, b, _) in enumerate(self.tokens) if n == line and a < end and b > start]
        found, sure = [], 0
        for tag, i1, i2, j1, j2 in self.ops if mine else ():
            lo, hi = max(mine[0], i1), min(mine[-1] + 1, i2)
            if lo >= hi:
                continue
            if tag == "equal" or i2 - i1 == j2 - j1 == 1:   # to samo słowo albo jedno przesłyszane
                found.append((self.words[j1 + lo - i1][0], self.words[j1 + hi - 1 - i1][1]))
                sure += hi - lo
            elif j1 and j2 < len(self.words):               # inna liczba słów: od pewnego słowa przed do pewnego po
                a, b = self.words[j1 - 1][1], self.words[j2][0]
                if b - a < SHORT_GAP:                           # rozpoznanie skleiło słowo z sąsiednim
                    a, b = self.words[j1 - 1][0], self.words[j2][1]
                if b - a <= WORD_GAP:
                    found.append((a, b))
                    sure += hi - lo
        if not found or sure < len(mine) * share:
            return None
        a, b = min(x for x, _ in found), max(x for _, x in found)
        return (a, b) if b - a <= LINE_MAX else None


def _decided(text: str) -> tuple[list[rules.Hit], set[str]]:
    hits = rules.find(text)
    return hits, set(rules.kinds(text, hits))


@lru_cache(maxsize=64)
def analyse(text: str, language: str | None, lines_json: str | None, words_json: str | None, manual: int | None, edits_json: str | None, own: int = 0) -> Analysis:
    """`manual`: rodzaje ustalone przez administratora (bity) albo None. `own`: numer własnego słownika (rules.revision()). Wynik zależy tylko od argumentów, więc zostaje w pamięci."""
    # Końce poprawiamy przy każdym słowie: źle zmierzone bywa zwłaszcza ostatnie w wersie, a ono też ma zniknąć.
    heard = [[(a, _end(a, b), word) for a, b, word in line] for line in json.loads(words_json or "[]") if line]
    heard_lines = [" ".join(w[2] for w in line) for line in heard]
    lines = text.split("\n") if text else []
    timed_lines = json.loads(lines_json or "[]")
    if len(timed_lines) != len(lines):
        timed_lines = []
    own = {**{"add": [], "skip": [], "done": []}, **json.loads(edits_json or "{}")}

    (hits, decided), (heard_hits, heard_decided) = _decided(text), _decided("\n".join(heard_lines))
    kinds = decided | heard_decided if manual is None else {k for k, bit in rules.BITS.items() if manual & bit}
    places: list[Place] = []

    def add(start: float, end: float, kind: str, quote: str, source: str) -> None:
        if not any(p.kind == kind and _same(p.start, p.end, start, end) for p in places):
            places.append(Place(start, end, kind, quote, source))

    for h in heard_hits:
        if h.kind not in kinds:
            continue
        line, at = heard[h.line], 0
        mine = []
        for w in line:
            if at < h.end and at + len(w[2]) > h.start:
                mine.append(w)
            at += len(w[2]) + 1
        if mine:
            add(mine[0][0], mine[-1][1], h.kind, " ".join(w[2] for w in mine), "word")

    lost: dict[tuple, tuple[str, str]] = {}
    aligned = _Aligned(lines, [w for line in heard for w in line]) if any(h.kind in kinds for h in hits) else None
    for h in hits:
        if h.kind not in kinds:
            continue
        line = lines[h.line]
        # Milknie samo słowo albo wyrażenie. Cały wers tylko wtedy, gdy nie wiadomo, w którym miejscu wersu ono pada.
        if when := aligned.when(h.line, h.start, h.end):
            add(*when, h.kind, line[h.start:h.end], "word")
        elif len(line[h.start:h.end].split()) > 1 and (when := aligned.when(h.line, share=0.5)):
            add(*when, h.kind, line, "line")
        elif timed_lines and timed_lines[h.line]["end"] > timed_lines[h.line]["start"]:
            add(timed_lines[h.line]["start"], timed_lines[h.line]["end"], h.kind, line, "line")
        else:
            lost[h.kind, h.line, h.start] = (h.kind, line.strip())

    skip = [(a, _end(a, b), k) for a, b, k in own["skip"]]
    # Dawniej inne rodzaje niż wulgaryzmy milkły całymi wersami. Pominięty wtedy wers dalej pomija słowa, które w nim są.
    skipped = [p for p in places if any(k == p.kind and (_same(a, b, p.start, p.end) or k != "vulgar" and a <= p.start and p.end <= b) for a, b, k in skip)]
    places = [p for p in places if p not in skipped] + [Place(a, b, k, "", "manual") for a, b, k in own["add"]]
    done = {tuple(x) for x in own["done"]}
    left = [x for x in lost.values() if x not in done]
    # Administrator oznaczył rodzaj, którego automat nie widzi: wiemy, że coś jest, ale nie wiemy gdzie.
    known = {p.kind for p in places} | {p.kind for p in skipped} | {k for k, _ in lost.values()}
    left += [(k, "") for k in rules.KINDS if manual is not None and k in kinds - known and (k, "") not in done]

    sung = text or "\n".join(heard_lines)
    checked = manual is not None or bool(places or left) or bool(sung) and (bool(kinds) or rules.known_language(sung, language))
    return Analysis(checked, None if checked else "language" if sung else "no_text", words_json is not None, tuple(sorted(places)), tuple(sorted(skipped)), tuple(left),
                    max((line[-1][1] for line in heard), default=0.0))


# --- przygotowywanie pliku -------------------------------------------------------------------

REASON = {"no_text": "nie mamy tekstu tego utworu", "language": "umiemy sprawdzać tylko teksty po polsku i angielsku"}
OLD_STEMS = "Kontener separacji nie podaje czasów słów. Zaktualizuj go w Ustawieniach, w kategorii System."
NO_PLACE = "W tekście są takie treści, ale nie wiadomo, w którym miejscu nagrania."
OFFLINE = "Kontener separacji jest niedostępny."
GONE = "Kontener separacji był zbyt długo niedostępny."
UNREADABLE = "Nie udało się odczytać pliku utworu."
PAUSED = "Kolejka kontenera separacji jest wstrzymana."
REMOVED = "Usunięto z kolejki."
NO_LEVEL = "Ten utwór nie ma wyrównanego podkładu. Wybierz oryginalny albo rozdziel go ponownie."


def unknown(a: Analysis) -> str:
    return f"Nie wiemy, co jest w tekście: {REASON[a.reason]}."


def narrow(a: Analysis, spec: mixes.Spec) -> mixes.Spec:
    """Tylko rodzaje, które mają w tym utworze swoje miejsce. Zaznaczenie pozostałych niczego nie wycisza, więc nie ma z tego osobnego pliku ani nazwy."""
    found = sum(rules.BITS[k] for k in {p.kind for p in a.places} if spec.clean & rules.BITS[k])
    return replace(spec, clean=found) if found else spec


class Problem(Exception):
    """Powód, dla którego pliku nie da się teraz przygotować; tekst dla ludzi."""


class CleanService:
    def __init__(self, db_path: Path, worker: stems.StemsClient, lyrics: asr.AsrService, files: pitch.PitchService):
        self.db_path, self.worker, self.lyrics, self.files = db_path, worker, lyrics, files
        self._wake, self._stop = threading.Event(), threading.Event()
        self._steps: dict[tuple[int, str], dict] = {}      # postęp zleceń do pokazania; odtwarza się sam po restarcie
        self._offline: dict[tuple[int, str], float] = {}
        self._tries: dict[tuple[int, str], tuple[int, float]] = {}      # ile razy robiliśmy sam plik i od kiedy wolno znowu
        self._status: dict | None = None                   # stan kontenera, czytany najwyżej raz na obieg pętli
        self._refused: tuple[float, stems.WorkerError | None] = (0.0, None)    # ostatnia odmowa kontenera i do kiedy obowiązuje następne utwory
        self.on_redo = lambda track_id: True               # utwór ma nowe ścieżki: usuwa dema z poprzednich; False, gdy któreś jeszcze powstaje
        lyrics.on_cancel = lambda conn, track_id: self.drop(conn, lambda i: i == track_id, "words")
        self.run = lambda conn: None                       # processing.Scope, gdy trwa przygotowywanie na zapas
        self.on_done = lambda track, seconds, ok: None
        self._begun: dict[int, float] = {}                 # utwory zaczęte na zapas i kiedy
        self._seen: tuple[str, set[int]] = ("", set())     # przebieg i utwory, które już w nim były: nieudanych nie powtarza bez końca
        self._wanted: dict[int, tuple[str, set[str] | None]] = {}      # z czego wynika potrzebny plik i jego możliwe mixes.muted(); None = nie ma czego wyciszać
        self._cuts: dict[str, str] = {}                    # wycinane fragmenty demo: processing | error
        self._lock, self._cutting = threading.Lock(), threading.Lock()

    # --- co wiadomo o utworze -----------------------------------------------------------

    @staticmethod
    def _marked(conn: sqlite3.Connection, table: str, column: str, track) -> str | None:
        row = conn.execute(f"SELECT {column} FROM {table} WHERE track_id = ? AND mark IN (?, ?)",
                           (track["id"], track["fingerprint"] or "", f"size:{track['size']}")).fetchone()
        return row[0] if row else None

    def analysis(self, conn: sqlite3.Connection, track) -> Analysis:
        text = conn.execute("SELECT text, lines, language FROM lyrics WHERE track_id = ?", (track["id"],)).fetchone()
        manual = conn.execute("SELECT kinds FROM content_manual WHERE track_id = ?", (track["id"],)).fetchone()
        a = analyse(text["text"] if text else "", text["language"] if text else None, text["lines"] if text else None,
                    self._marked(conn, "track_words", "lines", track), manual[0] if manual else None, self._marked(conn, "clean_edits", "places", track), rules.revision())
        # Długość z tagów bywa zaniżona (MP3 o zmiennym bitrate bez nagłówka), a wtedy słowa z końca utworu zostałyby słyszalne.
        measured = conn.execute("SELECT seconds FROM track_demos WHERE track_id = ? AND mtime = ?", (track["id"], track["mtime"])).fetchone()
        return replace(a, length=max(track["duration"], a.length, measured and measured[0] or 0) if track["duration"] else 0.0)

    def spec(self, conn: sqlite3.Connection, track, spec: mixes.Spec) -> mixes.Spec:
        return self.fit(conn, track, self.analysis(conn, track), spec)

    def fit(self, conn: sqlite3.Connection, track, a: Analysis, spec: mixes.Spec) -> mixes.Spec:
        """Zlecenie z miejscami wyciszeń i brzegami według włącznika „Wygładzanie”.
        Po jego zmianie gotowy plik z poprzednimi brzegami dalej służy, gdy nie ma już ścieżek: nowy wymagałby rozdzielania od nowa."""
        want, other = (replace(narrow(a, spec), spans=a.spans(spec.clean), fade=fade) for fade in self._fades(conn))
        if not want.spans:
            return replace(want, fade=mixes.FADE)
        if self._made(track, want) or not self._made(track, other):
            return want
        try:
            return want if stems.usable(self.worker.job(track)) else other
        except (stems.Offline, stems.WorkerError):
            return other

    @staticmethod
    def _fades(conn: sqlite3.Connection) -> tuple[float, float]:
        """(wybrane, drugie)"""
        return (mixes.SMOOTH, mixes.FADE) if db.get_setting(conn, "features", {}).get("clean_smooth", False) else (mixes.FADE, mixes.SMOOTH)

    def _made(self, track, spec: mixes.Spec) -> bool:
        return any((file := mixes.status(self.files, track, s, None)) and file.status == "ready" for s in {spec, replace(spec, semitones=0)} if not s.problem)

    def edits(self, conn: sqlite3.Connection, track) -> dict:
        """`ok`: miejsca sprawdzone w przeglądzie; na wyciszenia nie wpływają."""
        return {"add": [], "skip": [], "done": [], "ok": [], **json.loads(self._marked(conn, "clean_edits", "places", track) or "{}")}

    def save_edits(self, conn: sqlite3.Connection, track, places: dict) -> None:
        if any(places.values()):
            conn.execute(f"INSERT OR REPLACE INTO clean_edits(track_id, mark, places, at) SELECT t.id, {asr._MARK}, ?, ? FROM tracks t WHERE t.id = ?",
                         (json.dumps(places, ensure_ascii=False), utcnow(), track["id"]))
        else:
            conn.execute("DELETE FROM clean_edits WHERE track_id = ?", (track["id"],))

    # --- przegląd całej biblioteki ----------------------------------------------------------

    def review(self, conn: sqlite3.Connection, mask: int, after: tuple[int, int] | None, limit: int) -> tuple[list[tuple[sqlite3.Row, list[Place]]], tuple[int, int] | None]:
        """Wyciszenia automatu, których nikt jeszcze nie sprawdził, od najczęściej słuchanych utworów: ([(utwór, miejsca)], skąd dalej).
        Czyta teksty najwyżej przez REVIEW s, więc bywa mniej niż `limit` miejsc; koniec jest dopiero wtedy, gdy nie ma skąd dalej."""
        out, count, until = [], 0, time.monotonic() + REVIEW
        plays, last = after or (1 << 62, 0)
        rows = conn.execute("SELECT t.* FROM tracks t JOIN track_words w ON w.track_id = t.id WHERE t.content >= 0 AND t.content & ? AND (t.plays < ? OR t.plays = ? AND t.id > ?) "
                            "ORDER BY t.plays DESC, t.id", (mask, plays, plays, last))
        for track in rows:
            if count >= limit or last and (plays, last) != after and time.monotonic() > until:      # choć jeden utwór, żeby zawsze iść dalej
                return out, (plays, last)
            plays, last = track["plays"], track["id"]
            fine = self.edits(conn, track)["ok"]
            places = [p for p in self.analysis(conn, track).places if p.source != "manual" and rules.BITS[p.kind] & mask
                      and not any(k == p.kind and _same(a, b, p.start, p.end) for a, b, k in fine)]
            if places:
                out.append((track, places))
                count += len(places)
        return out, None

    def untimed(self, conn: sqlite3.Connection, mask: int) -> int:
        """Utwory z takimi treściami, które pokażą się w przeglądzie dopiero po rozpoznaniu czasów słów."""
        return conn.execute("SELECT COUNT(*) FROM tracks t WHERE t.content >= 0 AND t.content & ? AND NOT EXISTS (SELECT 1 FROM track_words w WHERE w.track_id = t.id)", (mask,)).fetchone()[0]

    def decide(self, conn: sqlite3.Connection, track, place: tuple[float, float, str], verdict: str) -> None:
        """keep: miejsce jest w porządku | remove: nie wyciszaj go | undo: cofa jedno i drugie."""
        start, end, kind = place
        with db.transaction(conn):
            own = self.edits(conn, track)
            for name in ("ok", "skip"):
                own[name] = [x for x in own[name] if not (x[2] == kind and _same(x[0], x[1], start, end))]
            if verdict != "undo":
                own["ok" if verdict == "keep" else "skip"].append([start, end, kind])
            self.save_edits(conn, track, own)

    # --- czego brakuje --------------------------------------------------------------------

    @staticmethod
    def settings(conn: sqlite3.Connection) -> dict:
        return {**stems.DEFAULTS, **db.get_setting(conn, "stems", {})}

    def _words_problem(self, conn: sqlite3.Connection, track) -> str | None:
        """Czemu nie da się zdobyć czasów słów; None, gdy się da."""
        cfg = asr.config(conn)
        if not cfg["enabled"]:
            return "Rozpoznawanie tekstu jest wyłączone."
        if not track["duration"] or track["duration"] > cfg["max_minutes"] * 60:
            return f"Rozpoznawanie tekstu działa dla utworów do {cfg['max_minutes']} min."
        if not self.lyrics.ready():
            return "Rozpoznawanie tekstu jest niedostępne."
        return None if self.worker.status().get("lyrics_words") else OLD_STEMS

    def missing(self, conn: sqlite3.Connection, track, a: Analysis, spec: mixes.Spec) -> list[str]:
        """Drogie kroki przed samym miksem: words | stems. Problem, gdy któregoś nie da się wykonać."""
        cfg = self.settings(conn)
        if not cfg["enabled"]:
            raise Problem("Separacja jest wyłączona.")
        out, spans = [], a.spans(spec.clean)
        if self._base(track, self.fit(conn, track, a, spec)):
            return out
        worker = self.worker.status()
        if not a.timed:
            why = self._words_problem(conn, track)
            if why is None:
                out.append("words")
            elif not spans:         # bez czasów słów wystarczą czasy wersów
                raise Problem(why)
        elif not spans:
            raise Problem(NO_PLACE if a.checked else unknown(a))
        if not worker.get("mix"):       # zanim zacznie rozdzielać, bo bez tego nie zrobimy pliku
            raise Problem("Kontener separacji wymaga aktualizacji.")
        job = self.worker.job(track)
        if stems.usable(job):
            self._backing(job, spec)
        elif not track["duration"] or track["duration"] > cfg["max_minutes"] * 60:
            raise Problem(f"Separacja działa dla utworów do {cfg['max_minutes']} min.")
        else:
            out.append("stems")
        return out

    def _base(self, track, spec: mixes.Spec) -> Path | None:
        """Gotowy plik w oryginalnej tonacji. Inną da się zrobić z niego, gdy kontener usunął już ścieżki albo jest wyłączony."""
        file = mixes.status(self.files, track, replace(spec, semitones=0), None) if spec.semitones and spec.spans else None
        return file.out_path if file and file.status == "ready" else None

    def _backing(self, job: dict, spec: mixes.Spec) -> None:
        if spec.levelled and not (spec.backing in job["files"] and self.worker.status().get("mix_level")):
            raise Problem(NO_LEVEL)

    # --- stan i zlecenie -------------------------------------------------------------------

    def state(self, conn: sqlite3.Connection, track, spec: mixes.Spec, *, may_order: bool, shared: bool = True) -> dict:
        """status: unchecked | clean (nic nie znaleziono) | none | queued | processing | ready | error.
        Czasy słów i rozdzielenie są wspólne dla całego utworu, więc bez `shared=False` widać też postęp zlecenia innego wyboru rodzajów."""
        a, mask, name = self.analysis(conn, track), spec.clean, spec.name
        spec = self.fit(conn, track, a, spec)    # zlecenie zostaje pod nazwą, pod którą je złożono (name)
        out = {"name": spec.name, "label": spec.label, "status": "none", "step": None, "progress": 0, "queue_position": 0, "found": a.found(mask), "present": a.found(rules.ALL),
               "muted": len(spec.spans), "unplaced": a.unplaced(mask), "missing": [], "can_order": False, "message": None}
        file = mixes.status(self.files, track, spec, None) if spec.spans else None
        if file and file.status == "ready":
            return {**out, "status": "ready", "progress": 1, "version": mixes.version(spec)}
        if file and file.status in ("queued", "processing"):
            return {**out, "status": file.status, "step": "mix", "progress": round(file.progress, 3)}
        orders = dict(conn.execute("SELECT name, error FROM clean_jobs WHERE track_id = ?", (track["id"],)).fetchall())
        # Zlecenie innego wyboru rodzajów, z którego wyjdzie ten sam plik, jest też tym zleceniem.
        same = [n for n, error in orders.items() if error is None and (n == name or (p := mixes.parse(n)) and narrow(a, p) == replace(spec, spans=(), fade=mixes.FADE))]
        if same:
            return {**out, "status": "queued", **self._steps.get((track["id"], name if name in same else same[0]), {})}
        if a.checked and not out["found"]:
            return {**out, "status": "clean"}
        # Są czasy słów, a miejsca nie ma: trwające zlecenie tego nie zmieni, więc od razu widać powód. Tonacja z gotowego pliku też na nie nie czeka.
        if shared and not (a.timed and not spec.spans) and not self._base(track, spec) and (step := self.running(conn, track["id"])):
            return {**out, "status": "queued", **step, "shared": True}
        out["status"] = "none" if a.checked else "unchecked"
        if not a.checked:
            out["message"] = unknown(a)
        try:
            out["missing"] = self.missing(conn, track, a, spec)
        except (Problem, stems.Offline, stems.WorkerError) as exc:
            why = str(exc) if isinstance(exc, Problem) else OFFLINE
            return {**out, "message": f"{out['message']} {why}" if out["message"] and out["message"] != why else why}
        out["can_order"] = may_order or not out["missing"]
        if a.checked:
            out["message"] = "Wersja z wyciszonymi słowami nie jest jeszcze przygotowana." + ("" if out["can_order"] else " Może ją przygotować administrator.")
        # Niepowodzenie ma znaczenie, dopóki brakuje tego, co się nie udało. Drogie kroki są wspólne, a ich błąd widzi tylko ten, kto może je ponowić.
        if not out["missing"]:
            errors = [file and file.error]
        else:
            errors = [orders.get(name), *orders.values()] if may_order else []
        failed = next(filter(None, errors), None)
        return {**out, "status": "error", "message": failed} if failed else out

    def running(self, conn: sqlite3.Connection, track_id: int) -> dict | None:
        """Postęp drogiego kroku (words | stems) z dowolnego zlecenia tego utworu."""
        for (name,) in conn.execute("SELECT name FROM clean_jobs WHERE track_id = ? AND error IS NULL", (track_id,)):
            step = self._steps.get((track_id, name), {"step": "words"})
            if step["step"] != "mix":
                return step
        return None

    @staticmethod
    def _finished(conn: sqlite3.Connection, track_id: int, name: str, whole: bool = True) -> None:
        """Usuwa zlecenie, a przy `whole` także nieudane próby innych wyborów: drogie kroki są wspólne i właśnie się udały."""
        conn.execute("DELETE FROM clean_jobs WHERE track_id = ? AND (name = ? OR ? AND error IS NOT NULL)", (track_id, name, whole))

    def order(self, conn: sqlite3.Connection, track, spec: mixes.Spec) -> None:
        """Robi brakujące kroki po kolei; gdy brakuje tylko miksu, zleca go od razu. Wyjątki: Problem, Offline, TooBusy."""
        a = self.analysis(conn, track)
        if a.checked and not a.found(spec.clean):
            return
        if not self.missing(conn, track, a, spec):
            self._mix(conn, track, spec)
            self._finished(conn, track["id"], spec.name, whole=not self._base(track, self.spec(conn, track, spec)))     # tonacja z gotowego pliku nie potrzebowała drogich kroków
            return
        self._forget((track["id"], spec.name))
        conn.execute("INSERT INTO clean_jobs(track_id, name) VALUES(?, ?) ON CONFLICT DO UPDATE SET error = NULL, asked_words = 0, asked_stems = 0 "
                     "WHERE error IS NOT NULL", (track["id"], spec.name))
        self._wake.set()

    def _mix(self, conn: sqlite3.Connection, track, spec: mixes.Spec) -> pitch.Job:
        whole = self.spec(conn, track, spec)
        return mixes.request(self.files, self.worker, edits.in_file(conn, track), whole, None, self._base(track, whole))

    def _default(self, conn: sqlite3.Connection, track) -> None:
        """O wersję bez wszystkich rodzajów proszą słuchacze bez własnych ustawień i goście. Kontener kiedyś usunie ścieżki, więc ta wersja powstaje, póki są."""
        spec = PREPARED
        whole, key = self.spec(conn, track, spec), (track["id"], spec.name)
        file = mixes.status(self.files, track, whole, None) if whole.spans else None
        if whole.spans and not (file and file.status == "ready"):
            self._steps[key] = {"step": "mix", **WAITING}
            conn.execute("INSERT INTO clean_jobs(track_id, name, asked_stems) VALUES(?, ?, ?) ON CONFLICT DO UPDATE SET error = NULL, asked_words = 0, asked_stems = excluded.asked_stems "
                         "WHERE error IS NOT NULL", (*key, SPARE))

    def drop(self, conn: sqlite3.Connection, which: Callable[[int], bool], *steps: str) -> None:
        """Administrator usuwa z kolejki te kroki (words | stems) podanych utworów, więc zlecenia, które na nie czekają, nie mogą wysłać ich od nowa."""
        for key in [tuple(row) for row in conn.execute("SELECT track_id, name FROM clean_jobs WHERE error IS NULL")]:
            if which(key[0]) and self._steps.get(key, {"step": steps[0]})["step"] in steps:
                self._fail(conn, key, REMOVED)

    def redo(self, conn: sqlite3.Connection, track_id: int, job: dict) -> None:
        """Ktoś zlecił rozdzielenie (`job`). Gotowe pliki z wyciszeniami powstały z poprzednich ścieżek: grają do końca pracy, a potem trzeba je zrobić od nowa."""
        with db.transaction(conn):
            db.set_setting(conn, REDO, {**db.get_setting(conn, REDO, {}), str(track_id): [stems.usable(job), job.get("created")]})
        self.resume(conn, track_id)

    def resume(self, conn: sqlite3.Connection, track_id: int) -> None:
        """Ktoś ponowił nieudaną pracę w kolejce albo zlecił rozdzielenie w panelu ścieżek, więc nieudane zlecenia idą dalej. Usunięte z kolejki nie wracają."""
        conn.execute("UPDATE clean_jobs SET error = NULL, asked_words = 0, asked_stems = IIF(asked_stems = ?, asked_stems, 0) WHERE track_id = ? AND error IS NOT NULL AND error != ?",
                     (SPARE, track_id, REMOVED))
        self._wake.set()

    @staticmethod
    def forgive(conn: sqlite3.Connection, track_id: int) -> None:
        """Nowe rozpoznanie tekstu: dawne niepowodzenia przestają się liczyć. Zlecenia same nie wracają, bo po rozpoznaniu ruszyłoby długie rozdzielanie, o które nikt teraz nie prosił."""
        conn.execute("DELETE FROM clean_jobs WHERE track_id = ? AND error IS NOT NULL", (track_id,))

    # --- na zapas (processing.py mówi, kiedy) ----------------------------------------------------

    def _waiting(self, conn: sqlite3.Connection) -> list[sqlite3.Row]:
        """Utwory z niepożądanymi treściami bez gotowej wersji, od najczęściej słuchanych. Nieudane czekają, aż ktoś ponowi je ręcznie."""
        files: dict[tuple[int, int], set[str]] = {}
        for path, _ in self.files._files(self.files.cache_dir):
            if m := mixes.PREPARED.match(path.name):
                files.setdefault((int(m[1]), int(m[2])), set()).add(m[3])
        rows = conn.execute(
            "SELECT t.*, t.content || ' ' || t.mtime || ' ' || t.size || ' ' || IFNULL(t.duration, '') || ' ' || IFNULL(l.updated_at, '') || ' ' || IFNULL(w.at, '') || ' ' || "
            "IFNULL(w.mark, '') || ' ' || IFNULL(e.places, '') || ' ' || IFNULL(m.kinds, '') || ' ' || IFNULL(d.seconds, '') AS stamp "
            "FROM tracks t LEFT JOIN lyrics l ON l.track_id = t.id LEFT JOIN track_words w ON w.track_id = t.id LEFT JOIN clean_edits e ON e.track_id = t.id "
            "LEFT JOIN content_manual m ON m.track_id = t.id LEFT JOIN track_demos d ON d.track_id = t.id "
            "WHERE t.content & ? AND NOT EXISTS (SELECT 1 FROM clean_jobs j WHERE j.track_id = t.id AND j.name = ? AND j.error IS NOT NULL) ORDER BY t.plays DESC, t.id",
            (rules.ALL, PREPARED.name)).fetchall()
        busy = {r[0] for r in conn.execute("SELECT track_id FROM clean_jobs WHERE name = ? AND error IS NULL", (PREPARED.name,))}
        scope, out, until = self.run(conn), [], time.monotonic() + SURVEY
        done = self._seen[1] - busy if scope and self._seen[0] == scope.id else set()
        for r in rows:
            have = files.get((r["id"], int(r["mtime"])), set())
            known, stamp = self._wanted.get(r["id"]), f"{rules.revision()} {r['stamp']}"
            if known is None or known[0] != stamp:
                if time.monotonic() > until:        # duża biblioteka po restarcie: na razie wystarczy, że jakiś plik jest
                    known = ("", have)
                else:
                    known = self._wanted[r["id"]] = (stamp, self._version(conn, r))
            if known[1] is not None and not known[1] & have and r["id"] not in done:
                out.append(r)
        return out

    def _version(self, conn: sqlite3.Connection, track) -> set[str] | None:
        """Wystarcza plik z dowolnymi brzegami: po przełączeniu „Wygładzania” noc nie robi całej biblioteki od nowa, a nowy powstaje przy pierwszym odtworzeniu."""
        a = self.analysis(conn, track)
        spans = a.spans(rules.ALL)
        if not spans:
            return None if a.timed or not a.found(rules.ALL) else set()       # bez czasów słów dopiero rozpoznanie powie, gdzie są
        return {mixes.muted(replace(narrow(a, PREPARED), spans=spans, fade=fade)) for fade in (mixes.FADE, mixes.SMOOTH)}

    def left(self, conn: sqlite3.Connection, since: str = "") -> int:
        """Zawsze z całej biblioteki, bo takie treści są też w dawno dodanych utworach."""
        return len(self._waiting(conn))

    def space(self, conn: sqlite3.Connection) -> dict:
        """Miejsce na te wersje; `needs`: ile mniej więcej zajmie reszta (plik jest podobnej wielkości co utwór)."""
        used = self.files.kept_usage()
        return {"files": used["kept_files"], "used_bytes": used["kept_bytes"], "limit_bytes": self.files.kept_limit, "needs_bytes": sum(r["size"] for r in self._waiting(conn))}

    def room(self) -> bool:
        try:
            free = shutil.disk_usage(self.files.cache_dir).free
        except OSError:
            return False
        return free > MIN_FREE and self.files.kept_usage()["kept_bytes"] < self.files.kept_limit * FULL

    def ready(self) -> bool:
        """Czy kontener separacji umie teraz wszystko, czego potrzeba od rozpoznania słów po gotowy plik."""
        try:
            status = self.worker.status()
        except (stems.Offline, stems.WorkerError):
            return False
        return bool(status.get("mix") and status.get("lyrics_words")) and self.lyrics.ready()

    def again(self, conn: sqlite3.Connection, *, every: bool) -> None:
        """Początek przebiegu: wracają utwory, którym przeszkodził wyłączony kontener albo odłączony dysk z muzyką, a na ręczne polecenie (`every`) wszystkie nieudane. Usunięte z kolejki nie wracają."""
        conn.execute("DELETE FROM clean_jobs WHERE name = ? AND error IS NOT NULL AND error != ? AND (? OR error IN (?, ?))", (PREPARED.name, REMOVED, every, GONE, UNREADABLE))

    def wake(self) -> None:
        self._wake.set()

    def _feed(self, conn: sqlite3.Connection) -> bool:
        """Następny utwór na zapas, po jednym i tylko wtedy, gdy nikt nie czeka na swoją wersję. True, gdy jest co robić."""
        scope = self.run(conn)
        if scope is None:
            return False
        if self._seen[0] != scope.id:
            self._seen = scope.id, set()
        track = next(iter(self._waiting(conn)), None)
        if track is None or not self.room():
            return False
        if time.monotonic() < self._refused[0] or not self.ready():
            return True
        self._seen[1].add(track["id"])
        error = None
        try:
            self.missing(conn, track, self.analysis(conn, track), PREPARED)
        except Problem as exc:
            error = str(exc)
        except (stems.Offline, stems.WorkerError):
            self._seen[1].discard(track["id"])
            return True
        conn.execute("INSERT INTO clean_jobs(track_id, name, error) VALUES(?, ?, ?) ON CONFLICT DO NOTHING", (track["id"], PREPARED.name, error))
        self._begun[track["id"]] = time.monotonic()
        self._report(conn, (track["id"], PREPARED.name))
        return True

    def _report(self, conn: sqlite3.Connection, key: tuple[int, str]) -> None:
        """Skończony utwór na zapas idzie do licznika i średniego czasu."""
        if key[1] != PREPARED.name or key[0] not in self._begun:
            return
        row = conn.execute("SELECT error FROM clean_jobs WHERE track_id = ? AND name = ?", key).fetchone()
        if row and row[0] is None:
            return
        seconds, track = time.monotonic() - self._begun.pop(key[0]), conn.execute("SELECT * FROM tracks WHERE id = ?", (key[0],)).fetchone()
        if track:
            self.on_done(track, None if row else seconds, row is None)

    # --- pętla --------------------------------------------------------------------------------

    def start(self) -> None:
        threading.Thread(target=self._loop, name="melodex-clean", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            wait = IDLE
            try:
                with db.closing(db.connect(self.db_path)) as conn:
                    wait = POLL if self.step(conn) else IDLE
            except Exception:       # np. zajęta baza; pętla ma przeżyć pojedynczy błąd
                log.exception("Wersje z wyciszeniami: błąd pętli")
            self._wake.wait(wait)
            self._wake.clear()

    def step(self, conn: sqlite3.Connection) -> bool:
        """Jeden obieg po wszystkich zleceniach; True, gdy jest na co czekać."""
        redone = self._redone(conn)
        keys, self._status = [tuple(r) for r in conn.execute("SELECT track_id, name FROM clean_jobs WHERE error IS NULL")], None
        for key in keys:
            # Obieg bywa długi, bo wysyła całe pliki, a administrator może w tym czasie usunąć zlecenie albo złożyć je od nowa.
            row = conn.execute("SELECT * FROM clean_jobs WHERE track_id = ? AND name = ? AND error IS NULL", key).fetchone()
            if row is None:
                continue
            try:
                done = self._advance(conn, row)
                self._offline.pop(key, None)
                if done:
                    self._finished(conn, *key)
                    self._forget(key)
            except stems.WorkerError as exc:
                if exc.status == 429:                   # pełna kolejka: czeka, aż się zwolni
                    self._offline.pop(key, None)
                elif exc.status not in (503, 507) or self._too_long(key):
                    self._fail(conn, key, exc.detail)
                else:
                    self._hold(key, exc.detail)
            except stems.Offline:
                if self._too_long(key):
                    self._fail(conn, key, GONE)
                else:
                    self._hold(key, OFFLINE)
            except pitch.TooBusy:       # pełna kolejka plików: rozdzielanie jest skończone, brakuje tylko pliku
                self._steps[key] = {"step": "mix", **WAITING}
            except Problem as exc:
                self._fail(conn, key, str(exc))
            except OSError as exc:
                log.warning("Wersja z wyciszeniami %s/%s: nie można odczytać utworu: %s", *key, exc)
                self._fail(conn, key, UNREADABLE)
            except Exception as exc:
                log.warning("Wersja z wyciszeniami %s/%s nieudana: %s", *key, exc)
                self._fail(conn, key, "Nie udało się przygotować tej wersji.")
        for track_id in list(self._begun):      # także usunięte z kolejki albo ukończone razem z cudzym zleceniem
            self._report(conn, (track_id, PREPARED.name))
        if conn.execute("SELECT 1 FROM clean_jobs WHERE error IS NULL LIMIT 1").fetchone():
            return True
        return self._feed(conn) or bool(keys) or redone

    def _redone(self, conn: sqlite3.Connection) -> bool:
        """Usuwa pliki z wyciszeniami utworów, które mają już nowe ścieżki. True, gdy na któreś jeszcze czekamy."""
        waiting = False
        for track_id, made in db.get_setting(conn, REDO, {}).items():
            had, before = made if isinstance(made, list) else (made is not None, made)      # wpis sprzed aktualizacji to sama data poprzednich ścieżek
            track = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
            try:
                job = self.worker.job(track) if track else None
            except (stems.Offline, stems.WorkerError):
                waiting = True
                continue
            # Bez ścieżek nie byłoby z czego zrobić plików, a po nieudanym rozdzielaniu kontener oddaje poprzednie, z tą samą datą.
            fresh = stems.usable(job) and (job.get("created") is None or job["created"] != before)
            # Dema sprzed pierwszego rozdzielenia powstały z samych fragmentów, więc zostają.
            if job and job["status"] in ("queued", "processing") or fresh and (self._making(track) or had and not self.on_redo(track["id"])):
                waiting = True
                continue
            with db.transaction(conn):
                db.set_setting(conn, REDO, {i: x for i, x in db.get_setting(conn, REDO, {}).items() if i != track_id})
            if fresh and self.files.discard(track, mixes.MUTED):
                self._default(conn, track)
        return waiting

    def _making(self, track) -> bool:
        """Czy powstaje właśnie plik albo demo z wyciszeniami. Zaczęte przed końcem rozdzielania ma w sobie poprzednie ścieżki, więc trzeba je usunąć dopiero, gdy będzie gotowe."""
        return self.files.making(track, mixes.MUTED) or any(state == "processing" and name.startswith(f"{track['id']}_") for name, state in list(self._cuts.items()))

    def _too_long(self, key: tuple[int, str]) -> bool:
        """Czy kontener nie działa już od OFFLINE_LIMIT."""
        return time.monotonic() - self._offline.setdefault(key, time.monotonic()) > OFFLINE_LIMIT

    def _hold(self, key: tuple[int, str], why: str) -> None:
        """Zlecenie czeka na coś innego niż kolej: postęp zostaje, a obok widać powód."""
        step = self._steps.get(key) or {"step": "words", **WAITING}
        self._steps[key] = {**step, "message": f"{why.rstrip('.')}. Próbuję dalej."}

    def _forget(self, key: tuple[int, str]) -> None:
        for known in (self._steps, self._offline, self._tries):
            known.pop(key, None)

    def _fail(self, conn: sqlite3.Connection, key: tuple[int, str], message: str) -> None:
        conn.execute("UPDATE clean_jobs SET error = ? WHERE track_id = ? AND name = ? AND error IS NULL", (message, *key))
        self._forget(key)

    def _send(self, track) -> None:
        """Wysyła utwór do rozdzielenia. Pełna kolejka albo brak miejsca zatrzyma też następne, więc przez chwilę nie wysyłamy całych plików na próżno."""
        until, refusal = self._refused
        if refusal and time.monotonic() < until:
            raise stems.WorkerError(refusal.status, refusal.detail)
        try:
            self.worker.order(track)
        except stems.WorkerError as exc:
            if exc.status in (429, 503, 507):
                self._refused = time.monotonic() + REFUSAL_PAUSE, exc
            raise

    def _worker_status(self) -> dict:
        if self._status is None:
            self._status = self.worker.status()
        return self._status

    def _advance(self, conn: sqlite3.Connection, row) -> bool:
        track, spec, key = conn.execute("SELECT * FROM tracks WHERE id = ?", (row["track_id"],)).fetchone(), mixes.parse(row["name"]), (row["track_id"], row["name"])
        words = self.lyrics.state(conn, track)      # przed analizą: rozpoznanie skończone pomiędzy wyglądałoby na nieudane
        a = self.analysis(conn, track)
        if not self.settings(conn)["enabled"]:
            raise Problem("Separacja jest wyłączona.")

        def show(step: str, job) -> bool:
            queued = job["status"] != "processing"
            self._steps[key] = {"step": step, "status": "queued" if queued else "processing", "progress": round(job["progress"], 3), "queue_position": job["queue_position"],
                                **({"message": PAUSED} if queued and (self._worker_status().get("config") or {}).get("paused") else {})}
            return False

        def asked(column: str, times: int) -> None:
            conn.execute(f"UPDATE clean_jobs SET {column} = ? WHERE track_id = ? AND name = ?", (times, *key))

        spans, spare = a.spans(spec.clean), row["asked_stems"] == SPARE
        if not a.timed and not spare and (not a.checked or a.found(spec.clean)):
            self._worker_status()       # wyłączony kontener: Offline i OFFLINE_LIMIT, a nie od razu błąd ani czekanie bez końca
            sent = row["asked_words"] and self._marked(conn, "asr_jobs", "state", track) is not None    # plik podmieniony w trakcie: poprzednie rozpoznanie go nie dotyczy
            why = None if sent else self._words_problem(conn, track)
            if words["status"] in ("queued", "processing") and asr.config(conn)["enabled"]:
                if refused := self.lyrics.refusal(track["id"]):
                    raise refused
                conn.execute("UPDATE asr_jobs SET manual = MAX(manual, 1) WHERE track_id = ? AND state = 'waiting'", (track["id"],))   # nie czeka za biblioteką
                if not sent:
                    asked("asked_words", 1)     # zlecone wcześniej przez kogoś innego: niepowodzenie dotyczy też tego zlecenia
                return show("words", words)
            if sent:
                why = "Nie udało się rozpoznać czasów słów."
            if why is None:
                self.lyrics.order_words(conn, track)
                asked("asked_words", 1)
                return show("words", WAITING)
            if not spans:
                raise Problem(why)
        if not spans:
            return True             # nie ma czego wyciszać albo nie wiadomo gdzie; powód podaje na bieżąco state()
        file = mixes.status(self.files, track, self.spec(conn, track, spec), None)
        if file is None or file.status == "error":      # gotowy i powstający plik nie potrzebuje już ścieżek
            job, tries = self.worker.job(track), row["asked_stems"]
            if job is None or job["status"] == "error":
                if spare:
                    conn.execute("DELETE FROM clean_jobs WHERE track_id = ? AND name = ? AND asked_stems = ?", (*key, SPARE))
                    self._forget(key)
                    return False
                if job is None and self._steps.get(key, {}).get("step") == "mix":
                    raise Problem("Ścieżki tego utworu usunięto, zanim powstał plik.")
                # Błąd to wynik pracy, a brak zadania znaczy tylko, że kontener się zrestartował i zgubił kolejkę.
                if job and tries or tries >= STEM_TRIES:
                    raise Problem((job or {}).get("error") or "Rozdzielanie zostało przerwane.")
                show("stems", WAITING)  # zanim kontener przyjmie utwór, bo kolejka bywa pełna
                if conn.execute("SELECT 1 FROM clean_jobs WHERE track_id = ? AND name = ? AND error IS NULL", key).fetchone():      # przed chwilą mogło zniknąć z kolejki
                    self._send(edits.in_file(conn, track))
                    asked("asked_stems", tries + 1)
                return False
            if not stems.usable(job):
                if not tries:
                    asked("asked_stems", 1)
                return show("stems", job)
            self._backing(job, spec)
            tries, again = self._tries.get(key, (0, 0.0))
            if file:        # brak miejsca czy przerwa w pracy kontenera mija po chwili, a reszta powtarzałaby się bez końca
                if tries >= MIX_TRIES:
                    raise Problem(file.error)
                if time.monotonic() < again:
                    self._steps[key] = {"step": "mix", **WAITING}
                    self._hold(key, file.error)
                    return False
            file = self._mix(conn, track, spec)
            self._tries[key] = tries + 1, time.monotonic() + MIX_PAUSE
        self._steps[key] = {"step": "mix", "status": "processing" if file.status == "processing" else "queued", "progress": round(file.progress, 3), "queue_position": 0}
        if file.status != "ready":
            return False
        self._default(conn, track)
        return True

    # --- demo -----------------------------------------------------------------------------------

    def demo(self, conn: sqlite3.Connection, demos: demo.DemoService, track: dict, plan: demo.Plan, semitones: int, mask: int = VULGAR, *, order: bool) -> tuple[str, Path | None, dict]:
        """Fragment demo bez niepożądanych treści. (status, plik, {muted, unplaced, message, version}); plain = zwykłe demo jest w porządku, refused = nie wiadomo, co wyciszyć.
        Dema słucha się bez konta, a rodzajów można zaznaczyć dowolnie dużo, więc powstaje sam fragment, nigdy plik całego utworu."""
        a = self.analysis(conn, track)
        spans, lost = a.spans(mask), a.unplaced(mask)
        inside = tuple(s for s in spans if s[1] > plan.start and s[0] < plan.start + plan.duration)
        info = {"muted": len(inside), "unplaced": lost, "message": None}
        if a.checked and not lost and not inside:
            return "plain", None, info
        if not spans:
            return "refused", None, {**info, "message": NO_PLACE if a.checked else unknown(a)}
        spec = self.fit(conn, track, a, mixes.Spec(0, (100, 100), mask))

        def finished(fade: float) -> Path | None:
            info["version"] = mixes.version(replace(spec, spans=inside, fade=fade))        # wybory różniące się dopiero poza fragmentem mają wspólny plik
            return demos.ready(track, plan, semitones, f"clean-{info['version']}")

        if path := finished(spec.fade):
            return "ready", path, info
        variant = f"clean-{info['version']}"
        name = demos.path_for(track, plan, semitones, variant).name
        if self._cuts.get(name) != "processing":
            whole = mixes.status(self.files, track, spec, None)             # gotowy plik działa też wtedy, gdy ścieżek już nie ma
            source = whole.out_path if whole and whole.status == "ready" else None
            try:
                blocked = source is None and bool(self.missing(conn, track, a, spec))
            except (Problem, stems.Offline, stems.WorkerError):
                blocked = True
            if blocked:
                if path := finished(self._fades(conn)[1]):          # fragment sprzed zmiany „Wygładzania”
                    return "ready", path, info
                return "refused", None, {**info, "message": "Wersja bez niepożądanych treści nie jest jeszcze przygotowana."}
            if order:
                self._cut(demos, track, plan, semitones, variant, inside, spec.fade, source, name)
        return self._cuts.get(name) or "none", None, info

    def _cut(self, demos: demo.DemoService, track: dict, plan: demo.Plan, semitones: int, variant: str, spans: tuple, fade: float, source: Path | None, name: str) -> None:
        def work() -> None:
            try:
                with self._cutting, demos.temp(track) as tmp:       # po jednym, bo każdy potrzebuje na chwilę pliku z całymi ścieżkami
                    if source is None:
                        mixes.fragment(self.worker, track, spans, plan.start, plan.duration, tmp, fade)
                    demos.render(track, plan, semitones, variant, source=source or tmp, start=plan.start if source else 0.0)
                self._cuts.pop(name, None)
            except Exception as exc:
                log.warning("Demo z wyciszeniami %s nieudane: %s", name, exc)
                self._cuts[name] = "error"

        with self._lock:
            if self._cuts.get(name) == "processing":
                return
            if list(self._cuts.values()).count("processing") >= demo.MAX_PENDING:
                raise pitch.TooBusy()
            self._cuts[name] = "processing"
        threading.Thread(target=work, name="melodex-clean-demo", daemon=True).start()
