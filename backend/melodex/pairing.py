"""„Co pasuje do tego utworu”: co zagrać następne, czyli zgodna tonacja (keys.py) i podobne tempo (bpm.py).

Bez losowości: te same dane dają tę samą kolejność. Nic nie zostaje w pamięci, więc poprawka tonacji albo tempa działa od razu.
(Moduł matching.py to co innego: odnajduje w bibliotece pozycje wczytanych list.)
"""
from __future__ import annotations

import sqlite3
from collections import Counter

from . import bpm, categories, keys, text
from .keys import Key
from .metadata import UNKNOWN_ARTIST

PACES = {"same": 1.0, "half": 0.5, "double": 2.0}     # utwory 64 i 128 uderzeń na minutę idą równo
SPREAD = 0.06        # o tyle najwyżej różni się tempo
STEP = 0.02          # mniejszej różnicy nie słychać, więc przy równych rozstrzyga gatunek i popularność
PER_ARTIST = 2

# Tonacja obowiązująca (poprawka administratora albo wynik dla obecnego pliku) i czy jest pewna.
_FRESH = f"(k.manual_tonic IS NOT NULL OR (k.mtime = t.mtime AND k.version = {keys.ANALYSIS_VERSION}))"
_SURE = f"(k.manual_tonic IS NOT NULL OR k.confidence >= {keys.SURE})"
_TONIC, _MODE = "COALESCE(k.manual_tonic, k.tonic)", "COALESCE(k.manual_mode, k.mode)"


def compatible(key: Key) -> dict[Key, str]:
    """Ta sama tonacja, równoległa (te same dźwięki: a-moll i C-dur) i dwie sąsiednie na kole kwintowym (różnica jednego dźwięku)."""
    tonic, mode = key
    parallel = ((tonic + 3) % 12, "major") if mode == "minor" else ((tonic + 9) % 12, "minor")
    return {key: "same", parallel: "relative", ((tonic + 7) % 12, mode): "near", ((tonic + 5) % 12, mode): "near"}


def key_of(conn: sqlite3.Connection, track_id: int) -> tuple[Key, bool] | None:
    """(tonacja, czy pewna); None = jeszcze nierozpoznana."""
    r = conn.execute(f"SELECT {_TONIC} AS tonic, {_MODE} AS mode, {_SURE} AS sure FROM tracks t JOIN track_keys k ON k.track_id = t.id "
                     f"WHERE t.id = ? AND {_FRESH}", (track_id,)).fetchone()
    return r and ((r["tonic"], r["mode"]), bool(r["sure"]))


def ready(conn: sqlite3.Connection) -> int:
    """Ile utworów ma pewną tonację i pewne tempo: tylko z nich wybieramy podpowiedzi."""
    return conn.execute(f"SELECT COUNT(*) FROM track_keys k JOIN tracks t ON t.id = k.track_id WHERE {_FRESH} AND {_SURE} AND t.bpm_state >= {bpm.CERTAIN}").fetchone()[0]


def _song(r: sqlite3.Row) -> tuple:
    """Wersje jednej piosenki mają ten sam rdzeń tytułu, a bez niego (krótki tytuł) liczy się cały tytuł tego wykonawcy."""
    return (r["song_key"],) if r["song_key"] else (text.fold(r["main_artist"] or r["artist"]), r["sort_title"])


def find(conn: sqlite3.Connection, track: sqlite3.Row, key: Key | None, tempo: float | None, limit: int) -> dict[int, dict]:
    """{id: powód} od najlepszego. `key` i `tempo` to pewne cechy utworu; None = tej nie bierzemy pod uwagę, także u innych."""
    if key is None and tempo is None:
        return {}
    paces = [(name, tempo * n, tempo * n * (1 - SPREAD), tempo * n * (1 + SPREAD)) for name, n in PACES.items()] if tempo else [(None,) * 4]
    fits = [(name, *other) for other, name in compatible(key).items()] if key else [(None,) * 3]
    genre = track["genre"] if track["genre"] and categories.has_name(track["genre"]) else None
    in_time, in_key = f"t.bpm BETWEEN p.low AND p.high AND t.bpm_state >= {bpm.CERTAIN}", f"f.tonic = {_TONIC} AND f.mode = {_MODE} AND {_SURE}"
    # CROSS JOIN zachowuje kolejność tabel: najpierw to, co zawęża, a do szerokich wierszy utworów po indeksie tempa albo po id.
    if key is None:
        source = f"paces p CROSS JOIN tracks t ON {in_time} CROSS JOIN fits f"
    elif tempo is None:
        source = f"paces p CROSS JOIN track_keys k CROSS JOIN fits f ON {in_key} CROSS JOIN tracks t ON t.id = k.track_id AND {_FRESH}"
    else:
        source = f"paces p CROSS JOIN tracks t ON {in_time} CROSS JOIN track_keys k ON k.track_id = t.id AND {_FRESH} CROSS JOIN fits f ON {in_key}"
    rows = conn.execute(
        f"WITH paces(pace, beats, low, high) AS (VALUES {', '.join(['(?, ?, ?, ?)'] * len(paces))}), "
        f"fits(relation, tonic, mode) AS (VALUES {', '.join(['(?, ?, ?)'] * len(fits))}) "
        f"SELECT t.id, t.artist, t.main_artist, t.song_key, t.sort_title, t.bpm, p.pace, f.relation, f.tonic, f.mode FROM {source} WHERE t.id <> ? "
        "ORDER BY f.relation <> 'same', p.pace <> 'same', CAST(ABS(t.bpm / p.beats - 1) / ? AS INTEGER), COALESCE(t.genre = ?, 0) DESC, t.plays + 2 * t.downloads DESC, t.id",
        [x for row in (*paces, *fits) for x in row] + [track["id"], STEP, genre])
    out, songs, per_artist = {}, {_song(track)}, Counter()
    for r in rows:
        who, song = r["main_artist"] or r["artist"], _song(r)
        if song in songs or (who != UNKNOWN_ARTIST and per_artist[who] >= PER_ARTIST):
            continue
        songs.add(song)
        per_artist[who] += 1
        out[r["id"]] = {"key": keys._key_out(r["tonic"], r["mode"]), "relation": r["relation"], "bpm": r["bpm"] if tempo else None, "pace": r["pace"]}
        if len(out) == limit:
            break
    return out
