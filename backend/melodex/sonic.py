"""Podobne brzmienie: Navidrome z wtyczką analizy dźwięku (AudioMuse-AI), rozszerzenie OpenSubsonic „sonicSimilarity”.

Melodex rozmawia tylko z Navidrome, przez to samo połączenie co gatunki. Odpowiedzi zostają w bazie (sonic_similar) jako
identyfikatory z Navidrome, a na nasze utwory zamieniamy je przy odczycie: dodany później plik pojawi się bez nowego zapytania.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path

from . import accounts, db, navidrome

log = logging.getLogger(__name__)

COUNT = 500                  # biblioteki bywają różne, więc bierzemy zapas; Navidrome odpowiada na tyle w niecałą sekundę
FRESH = 7 * 24 * 3600
RETRY_TRACK, RETRY_SERVER = 600, 60   # po odmowie dla utworu i po awarii serwera
SLOTS, SLOT_WAIT = 2, 5      # tyle zapytań naraz; reszta nie zajmuje wątków w nieskończoność
MAX_QUEUE = 50


class Unavailable(Exception):
    """Navidrome chwilowo nie odpowiada, a nie mamy zapisanej odpowiedzi."""


class NoPath(Exception):
    """Navidrome nie zna drogi między tymi utworami, zwykle dlatego, że któryś nie jest jeszcze zanalizowany."""


def available(conn: sqlite3.Connection) -> bool:
    return bool(db.get_setting(conn, navidrome.SETTING)) and bool(db.get_setting(conn, navidrome.RESULT, {}).get("sonic"))


def cached(conn: sqlite3.Connection, track_ids: list[int]) -> dict[int, tuple[list, bool]]:
    """{id: ([[id w Navidrome, podobieństwo]], czy świeże)}"""
    limit = accounts.iso(time.time() - FRESH)
    return {r["track_id"]: (json.loads(r["matches"]), r["at"] > limit) for r in conn.execute(
        f"SELECT track_id, matches, at FROM sonic_similar WHERE track_id IN ({', '.join('?' * len(track_ids))})", track_ids)}


def neighbours(conn: sqlite3.Connection, track: sqlite3.Row, matches: list, limit: int) -> list[tuple[int, float]]:
    """Nasze utwory, po jednej wersji każdego i bez wersji pytanego utworu. Ten sam plik w dwóch folderach liczy się raz."""
    ids = [m[0] for m in matches]
    ours = {r["nav_id"]: r for r in conn.execute(
        "SELECT id, nav_id, song_key, COALESCE(main_artist, artist) AS artist FROM tracks "
        "WHERE nav_id IN (SELECT value FROM json_each(?)) ORDER BY id DESC", (json.dumps(ids),))}
    song = lambda r: (r["artist"], r["song_key"] or r["id"])  # noqa: E731
    seen, out = {song({"artist": track["main_artist"] or track["artist"], "song_key": track["song_key"], "id": track["id"]})}, []
    for nav_id, similarity in matches:
        r = ours.get(nav_id)
        if r is None or r["id"] == track["id"] or song(r) in seen:
            continue
        seen.add(song(r))
        out.append((r["id"], similarity))
        if len(out) == limit:
            break
    return out


def _ids(out: dict, limit: int) -> list[str]:
    found = (navidrome._str(navidrome._dict(navidrome._dict(m).get("entry")).get("id")) for m in navidrome._list(out.get("sonicMatch"))[:limit])
    return [i for i in found if i]


class SonicService:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._slots = threading.BoundedSemaphore(SLOTS)
        self._lock = threading.Lock()
        self._skip: dict[int | None, float] = {}   # id utworu albo None (cały serwer) -> do kiedy nie pytać
        self._queue: deque[int] = deque()
        self._working = self._stopped = False

    def stop(self) -> None:
        self._stopped = True

    # --- odczyt ----------------------------------------------------------------------

    def similar(self, conn: sqlite3.Connection, track: sqlite3.Row, limit: int) -> list[tuple[int, float]]:
        if not track["nav_id"] or not available(conn):
            return []
        matches, fresh = cached(conn, [track["id"]]).get(track["id"], (None, False))
        if not fresh:
            try:
                matches = self._fetch(conn, track["id"], track["nav_id"])
            except Unavailable:
                if matches is None:
                    raise
        return neighbours(conn, track, matches, limit)

    def path(self, conn: sqlite3.Connection, start: sqlite3.Row, end: sqlite3.Row, count: int) -> tuple[list[int], int]:
        """Droga od utworu do utworu przez coraz bardziej zbliżone brzmienie: (nasze utwory po kolei, ile utworów miała cała droga)."""
        if not available(conn) or not start["nav_id"] or not end["nav_id"] or start["nav_id"] == end["nav_id"]:
            raise NoPath()
        try:
            out = self._ask(conn, "findSonicPath", startSongId=start["nav_id"], endSongId=end["nav_id"], count=count)
        except navidrome.Refused:
            raise NoPath() from None
        ends = {start["nav_id"], end["nav_id"]}
        between = [i for i in dict.fromkeys(_ids(out, count)) if i not in ends]
        if not between:
            raise NoPath()
        while len(between) > count - 2:  # Navidrome bywa, że nie wlicza końców; ubytek w środku drogi słychać najmniej
            between.pop(len(between) // 2)
        middle = [i for i, _ in neighbours(conn, start, [[i, 0] for i in between], count) if i != end["id"]]
        return [start["id"], *middle, end["id"]], len(between) + 2

    def warm(self, track_ids: list[int]) -> None:
        """Dociąga brakujące odpowiedzi w tle, po jednej: polecane nie mogą czekać na dziesięć zapytań."""
        with self._lock:
            self._queue.extend([i for i in track_ids if i not in self._queue][:MAX_QUEUE - len(self._queue)])
            if self._working or not self._queue or self._stopped:
                return
            self._working = True
        threading.Thread(target=self._work, name="melodex-sonic", daemon=True).start()

    def _work(self) -> None:
        while True:
            with self._lock:
                if not self._queue or self._stopped:
                    self._working = False
                    return
                track_id = self._queue.popleft()
            try:
                with db.closing(db.connect(self.db_path)) as conn:
                    row = conn.execute("SELECT nav_id FROM tracks WHERE id = ?", (track_id,)).fetchone()
                    if row and row["nav_id"] and available(conn) and not cached(conn, [track_id]).get(track_id, (None, False))[1]:
                        self._fetch(conn, track_id, row["nav_id"])
            except Unavailable:
                with self._lock:
                    self._queue.clear()  # spróbuje następne wejście na polecane
            except Exception:
                log.exception("Podobne brzmienie w tle")

    # --- zapytanie do Navidrome ---------------------------------------------------------

    def _ask(self, conn: sqlite3.Connection, endpoint: str, **params) -> dict:
        """Refused przepuszcza dalej, bo znaczy co innego dla każdego zapytania."""
        if self._skip.get(None, 0) > time.monotonic():
            raise Unavailable()
        cfg = db.get_setting(conn, navidrome.SETTING)
        if cfg is None or not self._slots.acquire(timeout=SLOT_WAIT):
            raise Unavailable()
        try:
            return navidrome.call(navidrome.Server(cfg["url"], cfg["username"], cfg["salt"], cfg["token"]), endpoint, **params)
        except navidrome.Refused:
            raise
        except navidrome.NavidromeError as exc:
            log.warning("Podobne brzmienie: %s", exc)
            self._skip[None] = time.monotonic() + RETRY_SERVER
            raise Unavailable() from None
        finally:
            self._slots.release()

    def _fetch(self, conn: sqlite3.Connection, track_id: int, nav_id: str) -> list:
        if self._skip.get(track_id, 0) > time.monotonic():
            return []
        asked = (db.get_setting(conn, navidrome.SETTING) or {}).get("id")
        try:
            out = self._ask(conn, "getSonicSimilarTracks", id=nav_id, count=COUNT)
        except navidrome.Refused:  # np. utwór jeszcze niezanalizowany
            self._skip[track_id] = time.monotonic() + RETRY_TRACK
            return []
        matches = []
        for raw in map(navidrome._dict, navidrome._list(out.get("sonicMatch"))[:COUNT]):
            found = navidrome._str(navidrome._dict(raw.get("entry")).get("id"))
            if found and found != nav_id:
                matches.append([found, round(min(1.0, navidrome._number(raw.get("similarity"))), 3)])
        matches.sort(key=lambda m: -m[1])
        try:
            with db.transaction(conn):
                if (db.get_setting(conn, navidrome.SETTING) or {}).get("id") == asked:  # odpowiedź z poprzedniego serwera przepada
                    conn.execute("INSERT OR REPLACE INTO sonic_similar(track_id, matches, at) SELECT id, ?, ? FROM tracks WHERE id = ? AND nav_id = ?",
                                 (json.dumps(matches), accounts.utcnow(), track_id, nav_id))
        except sqlite3.OperationalError as exc:  # zajęta baza: odpowiedź i tak oddajemy
            log.warning("Podobne brzmienie: %s", exc)
        return matches
