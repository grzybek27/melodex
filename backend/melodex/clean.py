"""Wersja utworu z wyciszonymi słowami: wokal milknie w wybranych miejscach, a podkład gra dalej.

analyse() ustala, gdzie są niechciane treści. Szuka ich w słowach rozpoznanych ze śpiewu (te mają czasy) i w tekście utworu,
który układa obok rozpoznania, żeby znaleźć jego miejsce w nagraniu. Czego nie da się umiejscowić, trafia do `lost`, nigdy nie znika po cichu.
CleanService przygotowuje plik: najpierw czasy słów, bo gdy nic nie znajdzie, nie trzeba kilkunastu minut rozdzielania, potem ścieżki i miks (mixes.py).
Zlecenia leżą w tabeli `clean_jobs`, więc restart ich nie gubi.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections import Counter
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from . import asr, content_rules as rules, db, demo, edits, mixes, pitch, stems
from .scanner import utcnow
from .text import fold

log = logging.getLogger(__name__)

VULGAR = rules.BITS["vulgar"]
BEFORE, AFTER = 0.25, 0.05   # zapas wokół słowa: rozpoznanie podaje czasy zwykle o 0,1 s za późno (tools/content/CZASY.md)
JOIN = 0.3                   # krótszej przerwy między wyciszeniami nie warto odsłaniać
WORD_GAP = 6.0               # w takiej najwyżej przerwie szukamy słowa, którego rozpoznanie nie usłyszało
SHORT_GAP = 0.25             # w krótszej przerwie żadne słowo się nie mieści
LINE_MAX = 15.0              # dłuższy „wers” to źle ułożone teksty
MAX_TOKENS = 2500            # dłuższych tekstów nie układamy obok siebie
MAX_SAME = 200_000           # tyle par jednakowych słów difflib porównuje jeszcze szybko
SAME = 0.5                   # tyle wspólnego czasu i to jest to samo miejsce
POLL, IDLE = 3.0, 60.0
OFFLINE_LIMIT = 30 * 60


class Place(NamedTuple):
    start: float
    end: float
    kind: str
    text: str
    source: str              # word | line | manual


@dataclass(frozen=True)
class Analysis:
    """`lost`: treści, o których wiemy, ale nie wiemy, kiedy padają: (rodzaj, linijka)."""
    checked: bool
    reason: str | None       # no_text | language, gdy nie sprawdzono
    timed: bool              # są czasy słów tego nagrania
    places: tuple[Place, ...] = ()
    skipped: tuple[Place, ...] = ()
    lost: tuple[tuple[str, str], ...] = ()

    def found(self, mask: int) -> list[str]:
        have = {p.kind for p in self.places} | {kind for kind, _ in self.lost}
        return [k for k, bit in rules.BITS.items() if mask & bit and k in have]

    def unplaced(self, mask: int) -> int:
        return sum(bool(mask & rules.BITS[kind]) for kind, _ in self.lost)

    def spans(self, mask: int, duration: float | None) -> tuple[tuple[float, float], ...]:
        """Kiedy wokal ma milczeć: z zapasem, po kolei i bez zachodzenia na siebie."""
        out: list[list[float]] = []
        for p in sorted(p for p in self.places if mask & rules.BITS[p.kind]):
            a, b = max(0.0, p.start - BEFORE), p.end + AFTER
            b = min(b, duration) if duration else b
            if b <= a:
                continue
            if out and a - out[-1][1] < JOIN:
                out[-1][1] = max(out[-1][1], b)
            else:
                out.append([a, b])
        return tuple((round(a, 3), round(b, 3)) for a, b in out)


def _same(a: float, b: float, c: float, d: float) -> bool:
    return min(b, d) - max(a, c) >= SAME * max(0.01, b - a, d - c)    # względem dłuższego, żeby słowo nie zniknęło w szerokim zgadywaniu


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

    def when(self, line: int, start: int = 0, end: int = 1 << 30) -> tuple[float, float] | None:
        """Czas słów z kawałka linijki; None, gdy rozpoznanie nie daje na to odpowiedzi."""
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
        if not found or sure < len(mine) / 2:
            return None
        a, b = min(x for x, _ in found), max(x for _, x in found)
        return (a, b) if b - a <= LINE_MAX else None


def _decided(text: str) -> tuple[list[rules.Hit], set[str]]:
    hits = rules.find(text)
    return hits, set(rules.kinds(text, hits))


@lru_cache(maxsize=64)
def analyse(text: str, language: str | None, lines_json: str | None, words_json: str | None, manual: int | None, edits_json: str | None) -> Analysis:
    """`manual`: rodzaje ustalone przez administratora (bity) albo None. Wynik zależy tylko od argumentów, więc zostaje w pamięci."""
    heard = [line for line in json.loads(words_json or "[]") if line]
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
        if h.kind != "vulgar":      # pojedyncze słowo nie usuwa sensu
            add(line[0][0], line[-1][1], h.kind, heard_lines[h.line], "line")
            continue
        mine = []
        for w in line:
            if at < h.end and at + len(w[2]) > h.start:
                mine.append(w)
            at += len(w[2]) + 1
        if mine:
            add(mine[0][0], mine[-1][1], h.kind, " ".join(w[2] for w in mine), "word")

    lost: dict[tuple, tuple[str, str]] = {}
    aligned = _Aligned(lines, [tuple(w) for line in heard for w in line]) if any(h.kind in kinds for h in hits) else None
    for h in hits:
        if h.kind not in kinds:
            continue
        line, word = lines[h.line], h.kind == "vulgar"
        when = aligned.when(h.line, h.start, h.end) if word else aligned.when(h.line)
        if when:
            add(*when, h.kind, line[h.start:h.end] if word else line, "word" if word else "line")
        elif timed_lines and timed_lines[h.line]["end"] > timed_lines[h.line]["start"]:
            add(timed_lines[h.line]["start"], timed_lines[h.line]["end"], h.kind, line, "line")
        else:
            lost[(h.kind, h.line, h.start) if word else (h.kind, h.line)] = (h.kind, line.strip())

    skip = [tuple(x) for x in own["skip"]]
    skipped = [p for p in places if any(k == p.kind and _same(a, b, p.start, p.end) for a, b, k in skip)]
    places = [p for p in places if p not in skipped] + [Place(a, b, k, "", "manual") for a, b, k in own["add"]]
    done = {tuple(x) for x in own["done"]}
    left = [x for x in lost.values() if x not in done]
    # Administrator oznaczył rodzaj, którego automat nie widzi: wiemy, że coś jest, ale nie wiemy gdzie.
    known = {p.kind for p in places} | {p.kind for p in skipped} | {k for k, _ in lost.values()}
    left += [(k, "") for k in rules.KINDS if manual is not None and k in kinds - known and (k, "") not in done]

    sung = text or "\n".join(heard_lines)
    checked = manual is not None or bool(places or left) or bool(sung) and (bool(kinds) or rules.known_language(sung, language))
    return Analysis(checked, None if checked else "language" if sung else "no_text", words_json is not None, tuple(sorted(places)), tuple(sorted(skipped)), tuple(left))


# --- przygotowywanie pliku -------------------------------------------------------------------

REASON = {"no_text": "nie mamy tekstu tego utworu", "language": "umiemy sprawdzać tylko teksty po polsku i angielsku"}
OLD_STEMS = "Kontener separacji nie podaje czasów słów. Zaktualizuj go w Ustawieniach, w kategorii System."
NO_PLACE = "W tekście są takie treści, ale nie wiadomo, w którym miejscu nagrania."
OFFLINE = "Kontener separacji jest niedostępny."
GONE = "Kontener separacji był zbyt długo niedostępny."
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
        return analyse(text["text"] if text else "", text["language"] if text else None, text["lines"] if text else None,
                       self._marked(conn, "track_words", "lines", track), manual[0] if manual else None, self._marked(conn, "clean_edits", "places", track))

    def spec(self, conn: sqlite3.Connection, track, spec: mixes.Spec) -> mixes.Spec:
        a = self.analysis(conn, track)
        return replace(narrow(a, spec), spans=a.spans(spec.clean, track["duration"]))

    def edits(self, conn: sqlite3.Connection, track) -> dict:
        return {"add": [], "skip": [], "done": [], **json.loads(self._marked(conn, "clean_edits", "places", track) or "{}")}

    def save_edits(self, conn: sqlite3.Connection, track, places: dict) -> None:
        if any(places.values()):
            conn.execute(f"INSERT OR REPLACE INTO clean_edits(track_id, mark, places, at) SELECT t.id, {asr._MARK}, ?, ? FROM tracks t WHERE t.id = ?",
                         (json.dumps(places, ensure_ascii=False), utcnow(), track["id"]))
        else:
            conn.execute("DELETE FROM clean_edits WHERE track_id = ?", (track["id"],))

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
        out, spans = [], a.spans(spec.clean, track["duration"])
        if not a.timed:
            why = self._words_problem(conn, track)
            if why is None:
                out.append("words")
            elif not spans:         # bez czasów słów wystarczą czasy wersów
                raise Problem(why)
        elif not spans:
            raise Problem(NO_PLACE if a.checked else unknown(a))
        job = self.worker.job(track)
        if job is None or job["status"] != "ready":
            if not track["duration"] or track["duration"] > cfg["max_minutes"] * 60:
                raise Problem(f"Separacja działa dla utworów do {cfg['max_minutes']} min.")
            out.append("stems")
        elif not self.worker.status().get("mix"):
            raise Problem("Kontener separacji wymaga aktualizacji.")
        else:
            self._backing(job, spec)
        return out

    def _backing(self, job: dict, spec: mixes.Spec) -> None:
        if spec.levelled and not (spec.backing in job["files"] and self.worker.status().get("mix_level")):
            raise Problem(NO_LEVEL)

    # --- stan i zlecenie -------------------------------------------------------------------

    def state(self, conn: sqlite3.Connection, track, spec: mixes.Spec, *, may_order: bool, shared: bool = True) -> dict:
        """status: unchecked | clean (nic nie znaleziono) | none | queued | processing | ready | error.
        Czasy słów i rozdzielenie są wspólne dla całego utworu, więc bez `shared=False` widać też postęp zlecenia innego wyboru rodzajów."""
        a, mask, name = self.analysis(conn, track), spec.clean, spec.name
        spec = replace(narrow(a, spec), spans=a.spans(mask, track["duration"]))    # zlecenie zostaje pod nazwą, pod którą je złożono (name)
        out = {"name": spec.name, "label": spec.label, "status": "none", "step": None, "progress": 0, "queue_position": 0, "found": a.found(mask), "present": a.found(rules.ALL),
               "muted": len(spec.spans), "unplaced": a.unplaced(mask), "missing": [], "can_order": False, "message": None}
        file = mixes.status(self.files, track, spec, None) if spec.spans else None
        if file and file.status == "ready":
            return {**out, "status": "ready", "progress": 1, "version": mixes.version(spec)}
        if file and file.status in ("queued", "processing"):
            return {**out, "status": file.status, "step": "mix", "progress": round(file.progress, 3)}
        orders = dict(conn.execute("SELECT name, error FROM clean_jobs WHERE track_id = ?", (track["id"],)).fetchall())
        if name in orders and orders[name] is None:
            return {**out, "status": "queued", **self._steps.get((track["id"], name), {})}
        if a.checked and not out["found"]:
            return {**out, "status": "clean"}
        # Są czasy słów, a miejsca nie ma: trwające zlecenie tego nie zmieni, więc od razu widać powód.
        if shared and not (a.timed and not spec.spans) and (step := self.running(conn, track["id"])):
            return {**out, "status": "queued", **step, "shared": True}
        out["status"] = "none" if a.checked else "unchecked"
        if not a.checked:
            out["message"] = unknown(a)
        try:
            out["missing"] = self.missing(conn, track, a, spec)
            out["can_order"] = may_order or not out["missing"]
            if a.checked:
                out["message"] = "Wersja z wyciszonymi słowami nie jest jeszcze przygotowana." + ("" if out["can_order"] else " Może ją przygotować administrator.")
        except (Problem, stems.Offline, stems.WorkerError) as exc:
            why = str(exc) if isinstance(exc, Problem) else OFFLINE
            out["message"] = f"{out['message']} {why}" if out["message"] and out["message"] != why else why
        # Niepowodzenie ma znaczenie, dopóki tego kroku brakuje. Drogie kroki są wspólne, więc cudze widzi ten, kto może je ponowić.
        errors = [orders.get(name), *(orders.values() if may_order else ())] if out["missing"] else ()
        failed = next(filter(None, errors), None)
        if file or failed:
            return {**out, "status": "error", "message": file.error if file else failed}
        return out

    def running(self, conn: sqlite3.Connection, track_id: int) -> dict | None:
        """Postęp drogiego kroku (words | stems) z dowolnego zlecenia tego utworu."""
        for (name,) in conn.execute("SELECT name FROM clean_jobs WHERE track_id = ? AND error IS NULL", (track_id,)):
            step = self._steps.get((track_id, name), {"step": "words"})
            if step["step"] != "mix":
                return step
        return None

    @staticmethod
    def _finished(conn: sqlite3.Connection, track_id: int, name: str) -> None:
        """Usuwa zlecenie, a z nim nieudane próby innych wyborów: drogie kroki są wspólne i właśnie się udały."""
        conn.execute("DELETE FROM clean_jobs WHERE track_id = ? AND (name = ? OR error IS NOT NULL)", (track_id, name))

    def order(self, conn: sqlite3.Connection, track, spec: mixes.Spec) -> None:
        """Robi brakujące kroki po kolei; gdy brakuje tylko miksu, zleca go od razu. Wyjątki: Problem, Offline, TooBusy."""
        a = self.analysis(conn, track)
        if a.checked and not a.found(spec.clean):
            return
        if not self.missing(conn, track, a, spec):
            self._mix(conn, track, spec)
            self._finished(conn, track["id"], spec.name)
            return
        self._steps.pop((track["id"], spec.name), None)
        conn.execute("INSERT INTO clean_jobs(track_id, name) VALUES(?, ?) ON CONFLICT DO UPDATE SET error = NULL, asked_words = 0, asked_stems = 0 "
                     "WHERE error IS NOT NULL", (track["id"], spec.name))
        self._wake.set()

    def _mix(self, conn: sqlite3.Connection, track, spec: mixes.Spec) -> pitch.Job:
        return mixes.request(self.files, self.worker, edits.in_file(conn, track), self.spec(conn, track, spec), None)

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
        rows = conn.execute("SELECT * FROM clean_jobs WHERE error IS NULL").fetchall()
        for row in rows:
            key = (row["track_id"], row["name"])
            try:
                done = self._advance(conn, row)
                self._offline.pop(key, None)
                if done:
                    self._finished(conn, *key)
                    self._steps.pop(key, None)
            except stems.WorkerError as exc:
                if exc.status == 429:                   # pełna kolejka: czeka, aż się zwolni
                    self._offline.pop(key, None)
                elif exc.status not in (503, 507) or self._too_long(key):
                    self._fail(conn, key, exc.detail)
            except stems.Offline:
                if self._too_long(key):
                    self._fail(conn, key, GONE)
            except pitch.TooBusy:
                pass
            except Problem as exc:
                self._fail(conn, key, str(exc))
            except Exception as exc:
                log.warning("Wersja z wyciszeniami %s/%s nieudana: %s", *key, exc)
                self._fail(conn, key, "Nie udało się przygotować tej wersji.")
        return bool(rows)

    def _too_long(self, key: tuple[int, str]) -> bool:
        """Czy kontener nie działa już od OFFLINE_LIMIT."""
        return time.monotonic() - self._offline.setdefault(key, time.monotonic()) > OFFLINE_LIMIT

    def _fail(self, conn: sqlite3.Connection, key: tuple[int, str], message: str) -> None:
        conn.execute("UPDATE clean_jobs SET error = ? WHERE track_id = ? AND name = ?", (message, *key))
        self._steps.pop(key, None)
        self._offline.pop(key, None)

    def _advance(self, conn: sqlite3.Connection, row) -> bool:
        track, spec, key = conn.execute("SELECT * FROM tracks WHERE id = ?", (row["track_id"],)).fetchone(), mixes.parse(row["name"]), (row["track_id"], row["name"])
        words = self.lyrics.state(conn, track)      # przed analizą: rozpoznanie skończone pomiędzy wyglądałoby na nieudane
        a = self.analysis(conn, track)
        if not self.settings(conn)["enabled"]:
            raise Problem("Separacja jest wyłączona.")

        def show(step: str, job) -> bool:
            self._steps[key] = {"step": step, "status": "processing" if job["status"] == "processing" else "queued",
                                "progress": round(job["progress"], 3), "queue_position": job["queue_position"]}
            return False

        def asked(column: str) -> None:
            conn.execute(f"UPDATE clean_jobs SET {column} = 1 WHERE track_id = ? AND name = ?", key)

        waiting = {"status": "queued", "progress": 0.0, "queue_position": 0}
        spans = a.spans(spec.clean, track["duration"])
        if not a.timed and (not a.checked or a.found(spec.clean)):
            why = None if row["asked_words"] else self._words_problem(conn, track)
            if words["status"] in ("queued", "processing") and asr.config(conn)["enabled"]:
                self.worker.status()        # wyłączony kontener: Offline i OFFLINE_LIMIT, inaczej zlecenie czekałoby bez końca
                conn.execute("UPDATE asr_jobs SET manual = MAX(manual, 1) WHERE track_id = ? AND state = 'waiting'", (track["id"],))   # nie czeka za biblioteką
                return show("words", words)
            if row["asked_words"]:
                why = "Nie udało się rozpoznać czasów słów."
            if why is None:
                self.lyrics.order_words(conn, track)
                asked("asked_words")
                return show("words", waiting)
            if not spans:
                raise Problem(why)
        if not spans:
            return True             # nie ma czego wyciszać albo nie wiadomo gdzie; powód podaje na bieżąco state()
        job = self.worker.job(track)
        if job is None or job["status"] == "error":
            if row["asked_stems"]:
                raise Problem((job or {}).get("error") or "Rozdzielanie zostało przerwane.")
            show("stems", waiting)  # zanim kontener przyjmie utwór, bo kolejka bywa pełna
            self.worker.order(edits.in_file(conn, track))
            asked("asked_stems")
            return False
        if job["status"] != "ready":
            return show("stems", job)
        self._backing(job, spec)
        file = self._mix(conn, track, spec)
        if file.status == "error":
            raise Problem(file.error)
        self._steps[key] = {"step": "mix", "status": file.status, "progress": round(file.progress, 3), "queue_position": 0}
        return file.status == "ready"

    # --- demo -----------------------------------------------------------------------------------

    def demo(self, conn: sqlite3.Connection, demos: demo.DemoService, track: dict, plan: demo.Plan, semitones: int, mask: int = VULGAR, *, order: bool) -> tuple[str, Path | None, dict]:
        """Fragment demo bez wybranych treści. (status, plik, {muted, unplaced, message, version}); plain = zwykłe demo jest w porządku, refused = nie wiadomo, co wyciszyć.
        Dema słucha się bez konta, a rodzajów można zaznaczyć dowolnie dużo, więc powstaje sam fragment, nigdy plik całego utworu."""
        a = self.analysis(conn, track)
        spans, lost = a.spans(mask, track["duration"]), a.unplaced(mask)
        inside = tuple(s for s in spans if s[1] > plan.start and s[0] < plan.start + plan.duration)
        info = {"muted": len(inside), "unplaced": lost, "message": None}
        if a.checked and not lost and not inside:
            return "plain", None, info
        if not spans:
            return "refused", None, {**info, "message": NO_PLACE if a.checked else unknown(a)}
        spec = replace(narrow(a, mixes.Spec(0, (100, 100), mask)), spans=spans)
        info["version"] = mixes.version(replace(spec, spans=inside))        # wybory różniące się dopiero poza fragmentem mają wspólny plik
        variant = f"clean-{info['version']}"
        if path := demos.ready(track, plan, semitones, variant):
            return "ready", path, info
        name = demos.path_for(track, plan, semitones, variant).name
        if self._cuts.get(name) != "processing":
            whole = mixes.status(self.files, track, spec, None)             # gotowy plik działa też wtedy, gdy ścieżek już nie ma
            source = whole.out_path if whole and whole.status == "ready" else None
            try:
                blocked = source is None and bool(self.missing(conn, track, a, spec))
            except (Problem, stems.Offline, stems.WorkerError):
                blocked = True
            if blocked:
                return "refused", None, {**info, "message": "Wersja bez wybranych treści nie jest jeszcze przygotowana."}
            if order:
                self._cut(demos, track, plan, semitones, variant, inside, source, name)
        return self._cuts.get(name) or "none", None, info

    def _cut(self, demos: demo.DemoService, track: dict, plan: demo.Plan, semitones: int, variant: str, spans: tuple, source: Path | None, name: str) -> None:
        def work() -> None:
            try:
                with self._cutting, demos.temp(track) as tmp:       # po jednym, bo każdy potrzebuje na chwilę pliku z całymi ścieżkami
                    if source is None:
                        mixes.fragment(self.worker, track, spans, plan.start, plan.duration, tmp)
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
