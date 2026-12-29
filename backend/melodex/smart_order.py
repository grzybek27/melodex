"""Najlepsza kolejność listy: sąsiednie utwory mają zgodną tonację i podobne tempo, a całość płynie równo, przyspiesza albo zwalnia.

Kontrakt: docs/API.md, „Najlepsza kolejność listy”. Zgodność znaczy tu to samo co w „Co pasuje do tego utworu” (pairing.py).
Bez losowości: ta sama lista daje zawsze tę samą kolejność, i nigdy nie gorszą od obecnej.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import bpm, keys, pairing
from .keys import Key

PACES = ("even", "rising", "falling")
MAX_ITEMS = 500
CHUNK = 500
PULL = -1e4          # „koszt” trzymający pierwszy utwór na początku
ALMOST = 0.02        # o tyle tempo może się cofnąć przy „coraz szybciej”: tego nie słychać
ROUNDS = 40


@dataclass(frozen=True)
class Song:
    id: int                          # pozycja na liście
    key: Key | None = None
    tempo: float | None = None
    artist: str = ""
    sure: bool = True                # czy tonacja i tempo, które znamy, są pewne


def load(conn: sqlite3.Connection, rows: list[sqlite3.Row], by_key: bool, by_tempo: bool) -> list[Song]:
    """Cechy utworów z listy. Niepewne też bierzemy: utwór i tak musi gdzieś stanąć, a w podglądzie jest oznaczony."""
    found: dict[int, sqlite3.Row] = {}
    ids = [r["track_id"] for r in rows]
    for at in range(0, len(ids), CHUNK):
        part = ids[at:at + CHUNK]
        for r in conn.execute(f"SELECT t.id, t.bpm, t.bpm_state, COALESCE(t.main_artist, t.artist) AS artist, CASE WHEN {pairing._FRESH} THEN {pairing._TONIC} END AS tonic, "
                              f"{pairing._MODE} AS mode, {pairing._SURE} AS key_sure FROM tracks t LEFT JOIN track_keys k ON k.track_id = t.id "
                              f"WHERE t.id IN ({','.join('?' * len(part))})", part):
            found[r["id"]] = r
    out = []
    for row in rows:
        r = found.get(row["track_id"])
        if r is None:                # plik zniknął z biblioteki
            out.append(Song(row["item_id"]))
            continue
        key = (r["tonic"], r["mode"]) if by_key and r["tonic"] is not None else None
        tempo = r["bpm"] if by_tempo and r["bpm"] else None
        out.append(Song(row["item_id"], key, tempo, r["artist"] or "", (key is None or bool(r["key_sure"])) and (tempo is None or r["bpm_state"] >= bpm.CERTAIN)))
    return out


def without_key(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    """Utwory z listy, których tonacji jeszcze nie znamy, z plikiem na miejscu."""
    ids, out = [r["track_id"] for r in rows], []
    for at in range(0, len(ids), CHUNK):
        part = ids[at:at + CHUNK]
        out += conn.execute(f"SELECT t.* FROM tracks t LEFT JOIN track_keys k ON k.track_id = t.id WHERE t.id IN ({','.join('?' * len(part))}) AND NOT COALESCE({pairing._FRESH}, 0)", part)
    return [r for r in out if Path(r["path"]).is_file()]


def _place(key: Key) -> int:
    """Miejsce na kole kwintowym; tonacje równoległe (a-moll i C-dur) stoją w tym samym."""
    tonic, mode = key
    return (tonic if mode == "major" else tonic + 3) * 7 % 12


def _tables(songs: list[Song]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(koszt tonacji, różnica temp w oktawach, czy przejście pasuje) dla każdej pary: wiersz gra przed kolumną."""
    n = len(songs)
    known = np.array([s.key is not None for s in songs])
    place = np.array([_place(s.key) if s.key else 0 for s in songs])
    minor = np.array([bool(s.key and s.key[1] == "minor") for s in songs])
    away = np.abs(place[:, None] - place[None, :])
    away = np.minimum(away, 12 - away)
    other = minor[:, None] != minor[None, :]
    both = known[:, None] & known[None, :]
    in_key = both & ((away + other) <= 1)
    tone = np.where(in_key, 0.15 * (away + other), 0.5 + 0.08 * away)
    tone = np.where(both, tone, 0.6)

    timed = np.array([s.tempo is not None for s in songs])
    level = np.array([np.log2(s.tempo) if s.tempo else 0.0 for s in songs])
    apart = np.where(timed[:, None] & timed[None, :], level[None, :] - level[:, None], np.nan)
    reach = np.log2(1 + pairing.SPREAD)
    near = np.nanmin(np.abs(np.stack([apart, apart - 1, apart + 1])), axis=0) if n else apart
    in_time = np.nan_to_num(near, nan=9.0) <= reach + 1e-9
    paired = timed[:, None] & timed[None, :]
    return tone, apart, (in_key | ~both) & (in_time | ~paired) & (both | paired)      # cecha nieznana nie przekreśla przejścia, jeśli zgadza się druga


def _costs(songs: list[Song], pace: str) -> tuple[np.ndarray, np.ndarray]:
    tone, apart, fits = _tables(songs)
    unit = np.log2(1 + pairing.SPREAD)
    if pace == "even":
        near = np.minimum(np.abs(apart), np.minimum(np.abs(apart - 1), np.abs(apart + 1)) + 0.02)      # 64 i 128 idą równo
        time = 0.5 * near / unit
    else:
        step = apart if pace == "rising" else -apart
        back = -step > np.log2(1 + ALMOST)
        time = np.where(step >= 0, 0.5 * step / unit, np.where(back, 2 + 3 * -step / unit, 0.0))
    who = np.array([s.artist for s in songs], dtype=object)
    again = (who[:, None] == who[None, :]) & (who != "")[:, None]
    return tone + np.nan_to_num(time, nan=1.5) + 0.5 * ~fits + 0.3 * again, fits


def _cost(table: np.ndarray, tour: np.ndarray) -> float:
    return float(table[tour, np.roll(tour, -1)].sum())


def _nearest(table: np.ndarray, start: int) -> np.ndarray:
    n = len(table)
    left, tour = np.ones(n, bool), [0, start]
    left[[0, start]] = False
    for _ in range(n - 2):
        row = np.where(left, table[tour[-1]], np.inf)
        tour.append(int(row.argmin()))
        left[tour[-1]] = False
    return np.array(tour)


def _move(table: np.ndarray, tour: np.ndarray) -> tuple[np.ndarray, bool]:
    """Przenosi grupy 1–3 utworów tam, gdzie pasują lepiej."""
    better = False
    for size in (1, 2, 3):
        i = 1
        while i + size <= len(tour):
            seg, rest = tour[i:i + size], np.concatenate([tour[:i], tour[i + size:]])
            before, after = rest[i - 1], rest[i % len(rest)]
            gain = table[before, seg[0]] + table[seg[-1], after] - table[before, after]
            following = np.roll(rest, -1)
            extra = table[rest, seg[0]] + table[seg[-1], following] - table[rest, following]
            at = int(extra.argmin())
            if extra[at] < gain - 1e-9:
                tour, better = np.concatenate([rest[:at + 1], seg, rest[at + 1:]]), True
            i += 1
    return tour, better


def _turn(table: np.ndarray, tour: np.ndarray) -> tuple[np.ndarray, bool]:
    """Odwraca fragmenty (2-opt); tylko gdy kierunek nie ma znaczenia."""
    better = False
    for i in range(1, len(tour) - 1):
        ends = tour[i + 1:]
        after = np.append(tour[i + 2:], tour[0])
        delta = table[tour[i - 1], ends] + table[tour[i], after] - table[tour[i - 1], tour[i]] - table[ends, after]
        j = int(delta.argmin())
        if delta[j] < -1e-9:
            tour = tour.copy()
            tour[i:i + 2 + j] = tour[i:i + 2 + j][::-1]
            better = True
    return tour, better


def _solve(cost: np.ndarray, pace: str, keep_first: bool, by_tempo: np.ndarray) -> list[int]:
    """Kolejność o małym koszcie. Miejsce 0 to pusty węzeł, który zamyka drogę w pętlę: jego sąsiadami są początek i koniec listy."""
    n = len(cost)
    table = np.zeros((n + 1, n + 1))
    table[1:, 1:] = cost
    np.fill_diagonal(table, 1e6)
    turns = pace == "even"
    if keep_first:
        table[0, 1] = PULL
        if turns:
            table[1, 0] = PULL
    now = np.arange(n + 1)
    starts = [1] if keep_first else sorted({1, *(int(x) + 1 for x in by_tempo[np.linspace(0, n - 1, min(n, 6)).astype(int)])})
    tours = [now, np.concatenate([[0], by_tempo + 1]), *(_nearest(table, s) for s in starts)]
    tours.sort(key=lambda t: _cost(table, t))
    best = now
    for tour in tours[:3]:
        for _ in range(ROUNDS):
            tour, moved = _move(table, tour)
            tour, turned = _turn(table, tour) if turns else (tour, False)
            if not moved and not turned:
                break
        if keep_first and tour[1] != 1:              # pętla równo dobra w obie strony
            tour = np.concatenate([[0], tour[:0:-1]])
        if _cost(table, tour) < _cost(table, best) - 1e-9:
            best = tour
    return [int(x) - 1 for x in best[1:]]


def arrange(songs: list[Song], pace: str = "even", keep_first: bool = False) -> dict:
    """{order: id pozycji, unknown: ile ich stoi na końcu, before, after: ile przejść pasuje, of: ile jest przejść}.
    Utwory, o których nic nie wiadomo (a przy „coraz szybciej” i „coraz wolniej” także bez tempa), zostają na końcu w obecnej kolejności."""
    can = lambda s: s.tempo is not None if pace != "even" else s.key is not None or s.tempo is not None  # noqa: E731
    place = [i for i, s in enumerate(songs) if can(s) or (keep_first and i == 0)]
    rest = [i for i in range(len(songs)) if i not in set(place)]
    if len(place) > 2 or (len(place) == 2 and not keep_first):
        chosen = [songs[i] for i in place]
        cost, _ = _costs(chosen, pace)
        tempos = np.array([s.tempo or 0.0 for s in chosen])
        by_tempo = np.argsort(-tempos if pace == "falling" else tempos, kind="stable")
        if keep_first:
            by_tempo = np.concatenate([[0], by_tempo[by_tempo != 0]])
        place = [place[i] for i in _solve(cost, pace, keep_first, by_tempo)]
    order = place + rest
    fits = _tables(songs)[2] if songs else np.zeros((0, 0), bool)
    count = lambda way: int(sum(fits[a, b] for a, b in zip(way, way[1:])))  # noqa: E731
    return {"order": [songs[i].id for i in order], "unknown": sum(not can(songs[i]) for i in rest),
            "before": count(range(len(songs))), "after": count(order), "of": max(0, len(songs) - 1)}


def describe(song: Song) -> dict:
    return {"item_id": song.id, "key": keys._key_out(*song.key) if song.key else None, "bpm": song.tempo, "sure": song.sure}
