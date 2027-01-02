"""Porządek w albumach: ten sam album zapisany na kilka sposobów, różne okładki w jednym albumie, złe numery utworów. Kontrakt: docs/API.md.

Album rozpoznajemy po nazwie i wykonawcy. Albumy różnych wykonawców o tym samym tytule to różne albumy. Składankę poznajemy po folderze,
w którym wszystko należy do jednego albumu, i nigdy nie jesteśmy jej pewni. Nic nie zmienia się samo: zatwierdzone poprawki to zwykłe edits.py.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import sqlite3
import threading
from collections import Counter, defaultdict
from contextlib import suppress
from pathlib import Path

from . import db, edits, media, metadata
from .config import Settings
from .metadata import UNKNOWN_ARTIST
from .text import fold

log = logging.getLogger(__name__)

SETTING = "albums"                 # {"enabled": bool, "covers": bool}; covers: administrator zlecił porównywanie, więc po skanie porównujemy też nowe
SPELLING, COVERS, NUMBERS = "spelling", "covers", "numbers"
KINDS = (SPELLING, COVERS, NUMBERS)
HISTORY = edits.History("albums_undo", 20)

# Jak w web/js/components/albums.js: wpisy programów i stron zamiast nazwy albumu.
_JUNK = re.compile(r"(unknown( album)?|untitled( album)?|no album|none|null|undefined|n a|album|singles?|singiel|brak( albumu)?|bez (albumu|nazwy|tytulu)|nieznany( album)?|"
                   r"various( artists)?|rozni( wykonawcy)?|soundcloud|youtube|spotify|track|mp3)")
_SITE = re.compile(r"https?:|www\.|[a-z0-9-]\.(com|net|org|info|pl|ru|eu|to|cc|fm|biz)\b", re.IGNORECASE)
_WORDS = re.compile(r"[^\W_]+")
_ROMAN = re.compile(r"[ivx]+")
_FILE_NO = re.compile(r"(?:\d{1,2}[-.])?(0\d{1,2}(?=\W|_)|\d{1,3}(?=\s*[-._)]))")   # „03 - Tytuł”, „1-03 Tytuł”
_FILE_NO_LOOSE = re.compile(r"(\d{1,3})\s")                                          # „12 Tytuł”, ale też „50 Cent”
_ANYONE = {"various artists", "various", "va", "rozni wykonawcy", "rozni"}            # nie wykonawca, tylko brak jednego
NEAR_MAX = 300                                                                       # przy większej liczbie albumów wykonawcy literówek nie szukamy


# --- rozpoznawanie albumu ---------------------------------------------------------------

def key(name: str | None) -> str:
    """Ten sam album mimo innej wielkości liter, interpunkcji i polskich znaków; "" = brak nazwy albo wpis, który nią nie jest."""
    raw = (name or "").strip()
    words = " ".join(_WORDS.findall(fold(raw)))
    if _JUNK.fullmatch(words) or _SITE.search(raw):
        return ""
    return words or re.sub(r"[-–—_.,?*#/\\\s]", "", raw)


def _tight(k: str) -> str:
    """„Hands Up” i „HandsUp” to jedno, ale „1 2” i „12” już nie."""
    return k if re.search(r"\d", k) else k.replace(" ", "")


def _number(token: str) -> bool:
    return token.isdigit() or len(token) == 1 or bool(_ROMAN.fullmatch(token))


def typo(a: str, b: str) -> bool:
    """Czy klucze różnią się najwyżej literówką. Numer, część i pojedyncza litera („Vol. 2”, „II”, „B”) muszą być takie same."""
    x, y = a.split(), b.split()
    short = min(len(_tight(a)), len(_tight(b)))
    if short < 6 or [t for t in x if _number(t)] != [t for t in y if _number(t)] or any(re.search(r"\d", t) for t in {*x} ^ {*y}):
        return False
    return 0 < _distance(a, b, limit := 1 if short < 12 else 2) <= limit


def _distance(a: str, b: str, limit: int) -> int:
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    before, row = None, list(range(len(b) + 1))
    for i, c in enumerate(a, 1):
        now = [i]
        for j, d in enumerate(b, 1):
            cost = min(row[j] + 1, now[-1] + 1, row[j - 1] + (c != d))
            if before and i > 1 and j > 1 and c == b[j - 2] and a[i - 2] == d:   # przestawione sąsiednie litery
                cost = min(cost, before[j - 2] + 1)
            now.append(cost)
        if min(now) > limit:
            return limit + 1
        before, row = row, now
    return row[-1]


class _Sets:
    """Zbiory rozłączne."""

    def __init__(self):
        self.up: dict = {}

    def root(self, x):
        while (y := self.up.get(x, x)) != x:
            x = y
        return x

    def join(self, a, b) -> None:
        a, b = self.root(a), self.root(b)
        if a != b:
            self.up[max(a, b)] = min(a, b)


def _rows(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for r in conn.execute("SELECT id, title, artist, main_artist, album, track_no, path, song_key, has_cover, cover_edit, mtime FROM tracks "
                          "WHERE album IS NOT NULL AND album != '' ORDER BY id"):
        if k := key(r["album"]):
            folder = os.path.dirname(r["path"])
            who = fold(r["main_artist"] or r["artist"])
            if r["artist"] == UNKNOWN_ARTIST or who in _ANYONE:
                who = f"?{folder}"
            out.append({**dict(r), "key": k, "folder": folder, "node": (who, _tight(k))})
    return out


def _albums(rows: list[dict]) -> list[list[dict]]:
    """Utwory podzielone na albumy: wykonawca i nazwa, a składanka także przez wspólny folder."""
    sets, folders = _Sets(), defaultdict(list)
    for r in rows:
        folders[r["folder"]].append(r)
    for inside in folders.values():
        nodes = {r["node"] for r in inside}
        if len(inside) >= 3 and len(nodes) > 1 and len({n[1] for n in nodes}) == 1:   # cały folder to jeden album
            first = min(nodes)
            for n in nodes:
                sets.join(first, n)
    groups = defaultdict(list)
    for r in rows:
        groups[sets.root(r["node"])].append(r)
    return list(groups.values())


def _mark(*parts) -> str:
    return hashlib.sha1(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _people(tracks: list[dict]) -> list[str]:
    return [a for a, _ in Counter(r["main_artist"] or r["artist"] for r in tracks).most_common()]


def _issue(kind: str, mark: str, sure: bool, tracks: list[dict], name: str, **more) -> dict:
    return {"id": mark, "kind": kind, "sure": sure, "album": name, "artists": _people(tracks), "tracks": tracks, **more}


def _best_name(tracks: list[dict]) -> tuple[str, list[tuple[str, int]]]:
    """(najlepsza pisownia, wszystkie z liczbą utworów). Najczęstsza; przy remisie z polskimi znakami i ze zwykłą wielkością liter."""
    names = Counter(r["album"].strip() for r in tracks)
    marks = lambda n: sum(c.isalpha() and not c.isascii() for c in n)  # noqa: E731
    order = sorted(names, key=lambda n: (-names[n], -marks(n), n.isupper() or n.islower(), -len(n), n))
    return order[0], [(n, names[n]) for n in order]


# --- pisownia ---------------------------------------------------------------------------

def _spelling(groups: list[list[dict]]) -> list[dict]:
    by_artist, near = defaultdict(list), _Sets()
    for i, g in enumerate(groups):
        for who in {r["node"][0] for r in g}:
            if not who.startswith("?"):
                by_artist[who].append(i)
    for mine in by_artist.values():
        for at, i in enumerate(mine if len(mine) <= NEAR_MAX else []):
            for j in mine[at + 1:]:
                if typo(groups[i][0]["key"], groups[j][0]["key"]):
                    near.join(i, j)
    joined, parts = defaultdict(list), Counter()
    for i, g in enumerate(groups):
        joined[near.root(i)] += g
        parts[near.root(i)] += 1
    out = []
    for root, tracks in joined.items():
        name, names = _best_name(tracks)
        if len(names) < 2:
            continue
        one = len({r["node"][0] for r in tracks}) == 1
        out.append(_issue(SPELLING, _mark(SPELLING, sorted(n for n, _ in names), sorted({r["node"][0] for r in tracks})), one and parts[root] == 1, tracks, name,
                          names=[{"name": n, "count": c} for n, c in names]))
    return out


# --- okładki ------------------------------------------------------------------------------

SIDE = 12


def version(track) -> str:
    return f"1:{media.cover_version(track)}"


def mark_of(image: bytes | None) -> bytes | None:
    """Okładka pomniejszona do SIDE×SIDE: tyle wystarcza, żeby poznać ten sam obraz w innym rozmiarze i jakości."""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(image or b"")) as im:
            return im.convert("RGB").resize((SIDE, SIDE), Image.BOX).tobytes()
    except Exception:
        return None


def _clusters(tracks: list[dict], marks: dict[int, bytes]) -> list[list[dict]]:
    """Utwory z takim samym obrazem razem, najliczniejsze pierwsze."""
    import numpy as np
    known = [r for r in tracks if r["id"] in marks]
    unique = {marks[r["id"]]: None for r in known}
    if len(unique) < 2:
        return [known] if known else []
    pics = np.frombuffer(b"".join(unique), np.uint8).reshape(len(unique), -1, 3).astype(np.float32)
    grey = pics.mean(axis=2)
    grey -= grey.mean(axis=1, keepdims=True)
    size = np.linalg.norm(grey, axis=1)
    sets = _Sets()
    for i in range(len(pics) - 1):
        off = np.abs(pics[i + 1:] - pics[i]).mean(axis=(1, 2))
        like = grey[i + 1:] @ grey[i] / np.maximum(size[i + 1:] * size[i], 1e-3)
        for j in np.flatnonzero((off <= 4) | (off <= 25) & (like >= 0.92)):
            sets.join(i, i + 1 + int(j))
    place, groups = {m: i for i, m in enumerate(unique)}, defaultdict(list)
    for r in known:
        groups[sets.root(place[marks[r["id"]]])].append(r)
    return sorted(groups.values(), key=lambda g: (-len(g), g[0]["id"]))


def _marks(conn: sqlite3.Connection, rows: list[dict]) -> dict[int, bytes | None]:
    """Obrazy policzone dla obecnych okładek."""
    now = {r["id"]: version(r) for r in rows if r["has_cover"]}
    return {r["track_id"]: r["mark"] for r in conn.execute("SELECT track_id, version, mark FROM cover_marks") if now.get(r["track_id"]) == r["version"]}


def _covers(groups: list[list[dict]], marks: dict[int, bytes | None]) -> list[dict]:
    out, good = [], {i: m for i, m in marks.items() if m}
    for tracks in groups:
        found = _clusters(tracks, good) if len(tracks) > 1 else []
        if len(found) < 2:
            continue
        most = len(found[0])
        mark = _mark(COVERS, sorted({r["node"] for r in tracks}), sorted([hashlib.sha1(good[r["id"]]).hexdigest() for g in found for r in g[:1]]))
        out.append(_issue(COVERS, mark, most >= 3 and most >= 2 * (sum(map(len, found)) - most), tracks, _best_name(tracks)[0],
                          covers=[{"track_id": g[0]["id"], "ids": [r["id"] for r in g]} for g in found], bare=sum(not r["has_cover"] for r in tracks)))
    return out


# --- numery -------------------------------------------------------------------------------

def _file_numbers(tracks: list[dict]) -> dict[int, int]:
    """{utwór: numer z początku nazwy pliku}. Sama liczba i spacja to numer dopiero wtedy, gdy tak nazywa się większość plików."""
    names = {r["id"]: os.path.basename(r["path"]) for r in tracks}
    loose = {i: int(m[1]) for i, n in names.items() if (m := _FILE_NO.match(n) or _FILE_NO_LOOSE.match(n))}
    if len(set(loose.values())) < max(3, len(tracks) / 2):
        loose = {i: int(m[1]) for i, n in names.items() if (m := _FILE_NO.match(n))}
    return {i: n for i, n in loose.items() if n}


def _numbers(groups: list[list[dict]]) -> list[dict]:
    """Każdy folder osobno, bo druga płyta albumu zaczyna numery od nowa."""
    out = []
    for group in groups:
        folders = defaultdict(list)
        for r in group:
            folders[r["folder"]].append(r)
        for folder, tracks in folders.items():
            if len(tracks) > 1 and (found := _check(tracks)):
                repeated, gaps, guess = found
                order = sorted(tracks, key=lambda r: (r["track_no"] or guess.get(r["id"]) or 10**6, fold(r["title"]), r["id"]))
                mark = _mark(NUMBERS, folder, sorted((r["id"], r["track_no"]) for r in tracks))
                without = [r["id"] for r in tracks if not r["track_no"]]
                out.append(_issue(NUMBERS, mark, bool(guess) and not repeated and all(i in guess for i in without), order, _best_name(tracks)[0],
                                  repeated=repeated, missing=gaps, suggested=guess))
    return out


def _check(tracks: list[dict]) -> tuple[list[int], list[int], dict[int, int]] | None:
    """(powtórzone numery, luki, {utwór: proponowany numer}) albo None, gdy numery są w porządku."""
    by_no = defaultdict(list)
    for r in tracks:
        by_no[r["track_no"]].append(r)
    without = by_no.pop(None, [])
    # Dwa pliki z tym samym utworem to powtórka, a nie zły numer.
    repeated = sorted(n for n, rs in by_no.items() if len({r["song_key"] or fold(r["title"]) for r in rs}) > 1)
    if len(repeated) >= 3 and len(repeated) * 2 >= len(by_no) and repeated[:3] == [1, 2, 3]:    # dwie płyty w jednym folderze
        repeated = []
    top = max(by_no, default=0)
    gaps = [n for n in range(1, top) if n not in by_no] if len(by_no) >= 3 and len(by_no) * 2 >= top else []
    wrong = without + [r for n in repeated for r in by_no[n]]
    said, guess = _file_numbers(tracks), {}
    free = Counter(said.get(r["id"]) for r in wrong)
    for r in wrong:
        n = said.get(r["id"])
        if n and free[n] == 1 and n != r["track_no"] and n not in by_no:
            guess[r["id"]] = n
    if not by_no and not guess:   # album bez żadnych numerów i bez podpowiedzi: nie ma czego poprawiać
        return None
    return (repeated, gaps, guess) if without or repeated or gaps else None


# --- wszystko razem -------------------------------------------------------------------------

def issues(conn: sqlite3.Connection) -> tuple[list[dict], int]:
    """(co jest do przejrzenia, najpierw pewne; ile uznano za „to nie pomyłka”)."""
    rows = _rows(conn)
    groups = _albums(rows)
    found = [*_spelling(groups), *_covers(groups, _marks(conn, rows)), *_numbers(groups)]
    skips = {r[0] for r in conn.execute("SELECT mark FROM album_skips")}
    fixable = lambda i: i["kind"] != NUMBERS or bool(i["suggested"] or i["repeated"] or any(not r["track_no"] for r in i["tracks"]))  # noqa: E731
    left = sorted((i for i in found if i["id"] not in skips), key=lambda i: (KINDS.index(i["kind"]), not i["sure"], not fixable(i), fold(i["artists"][0]), fold(i["album"]), i["id"]))
    return left, len(found) - len(left)


class Choice:
    """Zatwierdzana poprawka: `id` z listy i to, co wybrał administrator."""

    def __init__(self, mark: str, name: str | None = None, track_id: int | None = None, numbers: dict[int, int | None] | None = None):
        self.id, self.name, self.track_id, self.numbers = mark, name, track_id, numbers


class NoCover(Exception):
    """Nie udało się odczytać wybranej okładki."""


def copy_cover(conn: sqlite3.Connection, folder: Path, track_id: int) -> str:
    """Nazwa okładki tego utworu, gotowej dla innych utworów. NoCover, gdy utwór jej nie ma albo plik jest nieczytelny."""
    row = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
    if row is None or not row["has_cover"]:
        raise NoCover
    if row["cover_edit"] and edits.cover_path(folder, row["cover_edit"]).is_file():
        return row["cover_edit"]
    data = edits.make_cover(metadata.cover_bytes(Path(row["path"])) or b"")
    if data is None:
        raise NoCover
    return edits.store_cover(folder, None, data)


def approve(conn: sqlite3.Connection, settings: Settings, choices: list[Choice]) -> tuple[int, int, str | None]:
    """(ilu utworom coś zmieniono, ile poprawek pominięto, bo album zmienił się w międzyczasie, identyfikator do cofnięcia)."""
    files = {c.track_id: copy_cover(conn, settings.cover_edits, c.track_id) for c in choices if c.track_id}   # przed transakcją, bo czyta pliki
    try:
        with db.transaction(conn):
            known, values, stale = {i["id"]: i for i in issues(conn)[0]}, defaultdict(dict), 0
            for c in choices:
                issue = known.get(c.id)
                due = _due(issue, c, files) if issue else None
                if due is None:
                    stale += 1
                    continue
                for track_id, change in due.items():
                    values[track_id] |= change
            return len(values), stale, HISTORY.save(conn, dict(values)) if values else None
    finally:
        edits.drop_cover(conn, settings.cover_edits, settings.cover_cache, *files.values())   # tylko te, których nikt nie dostał


def _due(issue: dict, c: Choice, files: dict[int, str]) -> dict[int, dict] | None:
    """{utwór: {pole: wartość}}; None, gdy wybór nie pasuje do tego, co jest teraz."""
    tracks = {r["id"]: r for r in issue["tracks"]}
    if issue["kind"] == SPELLING and c.name:
        return {i: {"album": c.name} for i, r in tracks.items() if r["album"] != c.name}
    if issue["kind"] == COVERS and c.track_id:
        same = next((x["ids"] for x in issue["covers"] if c.track_id in x["ids"]), None)
        return None if same is None else {i: {"cover": files[c.track_id]} for i in tracks if i not in same}
    if issue["kind"] == NUMBERS and c.numbers is not None and c.numbers.keys() <= tracks.keys():
        return {i: {"track_no": n} for i, n in c.numbers.items() if tracks[i]["track_no"] != n}
    return None


def undo(conn: sqlite3.Connection, settings: Settings, token: str) -> tuple[int, int]:
    """(ile utworów wróciło, ile pominięto, bo poprawiono je później). KeyError, gdy tego zatwierdzenia nie da się cofnąć."""
    with db.transaction(conn):
        batch = next((b for b in HISTORY.batches(conn) if b["id"] == token), {"values": {}})
        out = HISTORY.undo(conn, token)
    edits.drop_cover(conn, settings.cover_edits, settings.cover_cache, *{v["cover"] for v in batch["values"].values() if "cover" in v})
    return out


def skip(conn: sqlite3.Connection, marks: list[str]) -> None:
    with db.transaction(conn):
        conn.executemany("INSERT OR IGNORE INTO album_skips(mark) VALUES(?)", [(m,) for m in marks])


def unskip(conn: sqlite3.Connection) -> None:
    with db.transaction(conn):
        conn.execute("DELETE FROM album_skips")


# --- porównywanie okładek w tle ----------------------------------------------------------------

def config(conn: sqlite3.Connection) -> dict:
    return {"enabled": True, "covers": False, **db.get_setting(conn, SETTING, {})}


class CoverService:
    """Jeden wątek czyta okładki albumów i zapisuje ich pomniejszenia. Przerwany zaczyna potem tam, gdzie skończył."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._lock, self._stop = threading.Lock(), threading.Event()
        self._run: dict | None = None                 # {"done", "total"}
        self._thread: threading.Thread | None = None
        self._failed: dict[int, str] = {}             # pliki, których nie było pod ręką; spróbujemy na następne polecenie

    def _save(self, conn: sqlite3.Connection, **changes: bool) -> None:
        with self._lock, db.transaction(conn):
            db.set_setting(conn, SETTING, {**config(conn), **changes})

    def switch(self, conn: sqlite3.Connection, on: bool) -> None:
        self._save(conn, enabled=on)
        if not on:
            self.stop()

    def compare(self, conn: sqlite3.Connection, on: bool = True) -> None:
        self._save(conn, covers=on)
        if on:
            self._failed.clear()
            self._start(conn)
        else:
            self.stop()

    def after_scan(self) -> None:
        try:
            with db.closing(db.connect(self.settings.db_path)) as conn:
                cfg = config(conn)
                if cfg["enabled"] and cfg["covers"]:
                    self._start(conn)
        except sqlite3.Error as exc:       # to tylko dodatek do skanu
            log.warning("Porównywanie okładek: %s", exc)

    def waiting(self, conn: sqlite3.Connection) -> list[dict]:
        """Utwory z albumów, których okładek jeszcze nie znamy. Sama okładka nie ma z czym się różnić."""
        rows = _rows(conn)
        known = _marks(conn, rows)
        return [r for g in _albums(rows) if sum(bool(r["has_cover"]) for r in g) > 1 for r in g if r["has_cover"] and r["id"] not in known]

    def state(self, conn: sqlite3.Connection) -> dict:
        with self._lock:
            if self._run is not None:      # w trakcie bez przeglądania całej biblioteki
                return {"running": True, **self._run, "waiting": self._run["total"] - self._run["done"], "failed": len(self._failed)}
        todo = self.waiting(conn)
        failed = sum(self._failed.get(r["id"]) == version(r) for r in todo)
        return {"running": False, "done": 0, "total": 0, "waiting": len(todo) - failed, "failed": failed}

    def _start(self, conn: sqlite3.Connection) -> None:
        todo = self.waiting(conn)
        with self._lock:
            if self._run is not None or not todo:
                return
            self._stop.clear()
            self._run = {"done": 0, "total": len(todo)}
            self._thread = threading.Thread(target=self._work, args=(todo,), name="melodex-albums", daemon=True)
            self._thread.start()

    def stop(self, wait: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(wait)

    def _work(self, todo: list[dict]) -> None:
        S, batch = self.settings, []
        try:
            with db.closing(db.connect(S.db_path)) as conn:
                for r in todo:
                    if self._stop.wait(0.005):         # reszta serwera i dysk sieciowy też muszą mieć czas
                        break
                    image = None
                    with suppress(OSError):
                        image = media.cover_jpeg(r, 64, S.cover_cache, S.cover_edits)
                    if image is None and not os.path.isfile(r["path"]):     # odłączony dysk to nie brak okładki
                        self._failed[r["id"]] = version(r)
                    else:
                        batch.append((r["id"], version(r), mark_of(image)))
                    if len(batch) >= 50:
                        self._store(conn, batch)
                    with self._lock:
                        self._run["done"] += 1
                self._store(conn, batch)
        except Exception:
            log.exception("Porównywanie okładek przerwane")
        finally:
            with self._lock:
                self._run = None

    @staticmethod
    def _store(conn: sqlite3.Connection, batch: list[tuple]) -> None:
        if batch:
            with db.transaction(conn):
                conn.executemany("INSERT OR REPLACE INTO cover_marks(track_id, version, mark) SELECT id, ?2, ?3 FROM tracks WHERE id = ?1", batch)
        batch.clear()
