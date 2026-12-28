"""Panel użytkownika: historia i własne statystyki, obserwowani wykonawcy, polecane, zapamiętane tonacje. Kontrakt: docs/KONTA.md."""
from __future__ import annotations

import math
import sqlite3
import time
from collections import defaultdict
from datetime import date, datetime, timedelta

from . import categories, db, prefs, sonic
from .accounts import iso, utcnow
from .metadata import UNKNOWN_ARTIST

HISTORY_MAX = 20_000
REPEAT = 10                  # sekundy; ponowione żądanie to nie drugi odsłuch
LISTENED_WINDOW = 12 * 3600
NO_DURATION = 600            # utwór bez znanej długości: przyjmujemy 10 min
MAX_FOLLOWS = 2000
RECENT_DAYS = 14             # niedawno słuchanych nie polecamy
PER_ARTIST = 3
SEEDS, SEED_NEIGHBOURS = 10, 40   # z tylu najbardziej lubianych utworów bierzemy podobnie brzmiące
ARTIST = "COALESCE(t.main_artist, t.artist)"  # tak samo grupuje GET /api/artists


# --- historia -------------------------------------------------------------------

def record(conn: sqlite3.Connection, user: sqlite3.Row | None, kind: str, track_ids: list[int]) -> None:
    """`kind`: play | download. Gość i konto z wyłączonym zapisem nie zostawiają śladu."""
    if user is None or not user["history_on"]:
        return
    now = time.time()
    with db.transaction(conn):
        conn.executemany(
            "INSERT INTO history(user_id, track_id, kind, at) SELECT u.id, :track, :kind, :now FROM users u "
            "WHERE u.id = :user AND u.history_on AND NOT EXISTS (SELECT 1 FROM history "
            "WHERE user_id = :user AND track_id = :track AND kind = :kind AND at > :since)",
            [{"user": user["id"], "track": i, "kind": kind, "now": iso(now), "since": iso(now - REPEAT)} for i in track_ids])
        conn.execute("DELETE FROM history WHERE user_id = :user AND id <= "
                     "(SELECT id FROM history WHERE user_id = :user ORDER BY id DESC LIMIT 1 OFFSET :max)",
                     {"user": user["id"], "max": HISTORY_MAX})


def listened(conn: sqlite3.Connection, user: sqlite3.Row, track_id: int, seconds: float) -> None:
    if not user["history_on"]:
        return
    conn.execute(
        "UPDATE history SET seconds = MIN(seconds + ?, 2 * COALESCE((SELECT duration FROM tracks WHERE id = history.track_id), ?)) "
        "WHERE id = (SELECT id FROM history WHERE user_id = ? AND track_id = ? AND kind = 'play' AND at >= ? ORDER BY id DESC LIMIT 1)",
        (seconds, NO_DURATION, user["id"], track_id, iso(time.time() - LISTENED_WINDOW)))


def history(conn: sqlite3.Connection, user_id: int, kind: str | None, limit: int, offset: int) -> tuple[int, list[sqlite3.Row]]:
    where, params = ("h.user_id = ? AND h.kind = ?", [user_id, kind]) if kind else ("h.user_id = ?", [user_id])
    where += " AND h.track_id NOT IN (SELECT track_id FROM unseen)"
    total = conn.execute(f"SELECT COUNT(*) FROM history h WHERE {where}", params).fetchone()[0]
    return total, conn.execute(
        "SELECT h.id, h.kind, h.at, h.track_id, COALESCE(t.title, g.title) AS title, COALESCE(t.artist, g.artist) AS artist FROM history h "
        f"LEFT JOIN tracks t ON t.id = h.track_id LEFT JOIN gone_tracks g ON g.id = h.track_id WHERE {where} "
        "ORDER BY h.id DESC LIMIT ? OFFSET ?", [*params, limit, offset]).fetchall()


def clear_history(conn: sqlite3.Connection, user_id: int, entry_id: int | None = None) -> None:
    conn.execute("DELETE FROM history WHERE user_id = :user AND (:id IS NULL OR id = :id)", {"user": user_id, "id": entry_id})


def set_history(conn: sqlite3.Connection, user_id: int, on: bool) -> None:
    conn.execute("UPDATE users SET history_on = ? WHERE id = ?", (on, user_id))


def _months_back(day: date, n: int) -> date:
    at = day.year * 12 + day.month - 1 - n
    return date(at // 12, at % 12 + 1, 1)


def stats(conn: sqlite3.Connection, user_id: int, days: int, today: date | None = None) -> dict:
    """`days`: 30 = dzień po dniu; 365 = dwanaście miesięcy razem z bieżącym; 0 = wszystkie miesiące. `tracks` to pary (id, plays)."""
    today = today or datetime.now().date()  # strefa serwera, jak 'localtime' w SQLite
    local = "date(h.at, 'localtime')"
    if days == 30:
        start, bucket = today - timedelta(days=29), local
    else:
        start, bucket = _months_back(today, 11) if days else date.min, f"substr({local}, 1, 7) || '-01'"
    where, params = f"h.user_id = ? AND {local} >= ?", (user_id, start.isoformat())
    plays, downloads, seconds = conn.execute(
        "SELECT COALESCE(SUM(h.kind = 'play'), 0), COALESCE(SUM(h.kind = 'download'), 0), COALESCE(SUM(h.seconds), 0) "
        f"FROM history h WHERE {where}", params).fetchone()
    where += " AND h.kind = 'play'"
    found = {r[0]: (r[1], r[2]) for r in conn.execute(
        f"SELECT {bucket} AS b, COUNT(*), SUM(h.seconds) FROM history h WHERE {where} GROUP BY b", params)}
    if days == 30:
        buckets = [start + timedelta(days=n) for n in range(30)]
    else:
        first = start if days else date.fromisoformat(min(found)) if found else None
        months = (today.year - first.year) * 12 + today.month - first.month if first else -1
        buckets = [_months_back(today, n) for n in range(months, -1, -1)]
    artists = conn.execute(
        "SELECT COALESCE(t.main_artist, t.artist, g.artist) AS name, COUNT(*) AS plays FROM history h LEFT JOIN tracks t ON t.id = h.track_id "
        f"LEFT JOIN gone_tracks g ON g.id = h.track_id WHERE {where} AND COALESCE(t.main_artist, t.artist, g.artist) <> ? "
        "GROUP BY name ORDER BY plays DESC, MAX(h.id) DESC LIMIT 10", (*params, UNKNOWN_ARTIST))
    tracks = conn.execute(f"SELECT h.track_id, COUNT(*) AS plays FROM history h JOIN tracks t ON t.id = h.track_id WHERE {where} "
                          "GROUP BY h.track_id ORDER BY plays DESC, MAX(h.id) DESC LIMIT 10", params)
    return {"plays": plays, "downloads": downloads, "seconds": round(seconds),
            "days": [{"date": b.isoformat(), "plays": found.get(b.isoformat(), (0, 0))[0],
                      "seconds": round(found.get(b.isoformat(), (0, 0))[1])} for b in buckets],
            "artists": [dict(r) for r in artists], "tracks": [(r["track_id"], r["plays"]) for r in tracks]}


# --- dane do GET /api/me/library ---------------------------------------------------

def library(conn: sqlite3.Connection, user_id: int) -> dict:
    pairs = lambda table, column: {str(r[0]): r[1] for r in conn.execute(  # noqa: E731
        f"SELECT x.track_id, x.{column} FROM {table} x JOIN tracks t ON t.id = x.track_id WHERE x.user_id = ?", (user_id,))}
    return {"following": [r[0] for r in conn.execute("SELECT artist FROM follows WHERE user_id = ? ORDER BY artist", (user_id,))],
            "keys": pairs("user_keys", "semitones"), "ratings": pairs("ratings", "value")}


def set_key(conn: sqlite3.Connection, user_id: int, track_id: int, semitones: int) -> bool:
    """0 usuwa. False, gdy nie ma takiego utworu."""
    if semitones == 0:
        conn.execute("DELETE FROM user_keys WHERE user_id = ? AND track_id = ?", (user_id, track_id))
        return True
    return conn.execute("INSERT OR REPLACE INTO user_keys(user_id, track_id, semitones) SELECT ?, id, ? FROM tracks WHERE id = ?",
                        (user_id, semitones, track_id)).rowcount > 0


# --- obserwowani ------------------------------------------------------------------

class TooMany(Exception):
    """Limit obserwowanych wykonawców."""


def follow(conn: sqlite3.Connection, user_id: int, artist: str) -> bool:
    """False, gdy w bibliotece nie ma takiego wykonawcy."""
    now = utcnow()
    with db.transaction(conn):
        if conn.execute(f"SELECT 1 FROM tracks t WHERE {ARTIST} = ? LIMIT 1", (artist,)).fetchone() is None:
            return False
        conn.execute("INSERT OR IGNORE INTO follows(user_id, artist, since, seen) VALUES(?, ?, ?, ?)", (user_id, artist, now, now))
        if conn.execute("SELECT COUNT(*) FROM follows WHERE user_id = ?", (user_id,)).fetchone()[0] > MAX_FOLLOWS:
            raise TooMany()
    return True


def unfollow(conn: sqlite3.Connection, user_id: int, artist: str) -> None:
    conn.execute("DELETE FROM follows WHERE user_id = ? AND artist = ?", (user_id, artist))


def following(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """Najpierw wykonawcy z nowymi utworami. Zostają także ci, których pliki zniknęły."""
    out = {r["artist"]: {"artist": r["artist"], "track_count": 0, "new_count": 0, "cover_track_ids": []} for r in
           conn.execute("SELECT artist FROM follows WHERE user_id = ?", (user_id,))}
    for r in conn.execute(f"SELECT f.artist, t.id, t.has_cover, t.added_at > f.seen AS new FROM tracks t "
                          f"JOIN follows f ON f.user_id = ? AND f.artist = {ARTIST} ORDER BY t.added_at DESC, t.id DESC", (user_id,)):
        if entry := out.get(r["artist"]):
            entry["track_count"] += 1
            entry["new_count"] += r["new"]
            if r["has_cover"] and len(entry["cover_track_ids"]) < 4:
                entry["cover_track_ids"].append(r["id"])
    return sorted(out.values(), key=lambda e: (e["new_count"] == 0, e["artist"].casefold()))


def followed_new(conn: sqlite3.Connection, user_id: int, limit: int, offset: int) -> tuple[int, list[sqlite3.Row]]:
    # CROSS JOIN ustala kolejność: jedno przejście po utworach zamiast przejścia dla każdego obserwowanego (50 tys. utworów: 6 s).
    source = f"FROM tracks t CROSS JOIN follows f ON f.user_id = ? AND f.artist = {ARTIST} WHERE t.added_at > f.since"
    return conn.execute(f"SELECT COUNT(*) {source}", (user_id,)).fetchone()[0], conn.execute(
        f"SELECT t.* {source} ORDER BY t.added_at DESC, t.id DESC LIMIT ? OFFSET ?", (user_id, limit, offset)).fetchall()


def unseen_count(conn: sqlite3.Connection, user_id: int) -> int:
    """Nowe utwory obserwowanych od ostatniego obejrzenia. Strona pyta co minutę, stąd warunek z MIN: zwykle nic go nie spełnia."""
    return conn.execute(f"SELECT COUNT(*) FROM tracks t CROSS JOIN follows f ON f.user_id = ?1 AND f.artist = {ARTIST} "
                        "WHERE t.added_at > (SELECT MIN(seen) FROM follows WHERE user_id = ?1) AND t.added_at > f.seen", (user_id,)).fetchone()[0]


def unseen_artists(conn: sqlite3.Connection, user_id: int, since: str, limit: int) -> list[sqlite3.Row]:
    """To samo w podziale na wykonawców (artist, n, newest), bez dodanych przed `since`; najświeższe pierwsze."""
    return conn.execute(f"SELECT f.artist, COUNT(*) AS n, MAX(t.added_at) AS newest FROM tracks t CROSS JOIN follows f ON f.user_id = ?1 AND f.artist = {ARTIST} "
                        "WHERE t.added_at > (SELECT MIN(seen) FROM follows WHERE user_id = ?1) AND t.added_at > f.seen AND t.added_at >= ?2 "
                        "GROUP BY f.artist ORDER BY newest DESC, f.artist LIMIT ?3", (user_id, since, limit)).fetchall()


def mark_seen(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute("UPDATE follows SET seen = ? WHERE user_id = ?", (utcnow(), user_id))


# --- polecane ---------------------------------------------------------------------

# Ile znaczy pojedynczy utwór: ulubiony 3, dodany do listy 2, ocena od -3 do 3, odsłuch 1 (do 5), pobranie 2.
_SIGNALS = """
SELECT track_id, 3.0 AS weight FROM favorites WHERE user_id = :user
UNION ALL SELECT track_id, 2 FROM list_items WHERE added_by = :user
UNION ALL SELECT track_id, (value - 3) * 1.5 FROM ratings WHERE user_id = :user
UNION ALL SELECT track_id, MIN(SUM(kind = 'play'), 5) + 2 * MAX(kind = 'download') FROM history WHERE user_id = :user GROUP BY track_id
"""


def _sounding_alike(conn: sqlite3.Connection, liked: dict[int, float]) -> tuple[dict[int, tuple[float, str]], list[int]]:
    """({id utworu: (0-1, tytuł najbliższego z lubianych)}, lubiane bez świeżej odpowiedzi). Tylko z pamięci, bez czekania na Navidrome."""
    top = sorted((i for i, w in liked.items() if w > 0), key=lambda i: (-liked[i], -i))
    if not top or not sonic.available(conn):
        return {}, []
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM tracks WHERE nav_id IS NOT NULL AND id IN (SELECT value FROM json_each(?))", (str(top),))}
    seeds = [i for i in top if i in rows][:SEEDS]
    known = sonic.cached(conn, seeds) if seeds else {}
    total, closest = defaultdict(float), {}
    for i in seeds:
        for track_id, similarity in sonic.neighbours(conn, rows[i], known.get(i, ([], False))[0], SEED_NEIGHBOURS):
            total[track_id] += similarity * math.sqrt(liked[i] / liked[top[0]])
            if similarity > closest.get(track_id, (0, ""))[0]:
                closest[track_id] = similarity, rows[i]["title"]
    best = max(total.values(), default=0)
    return ({i: (v / best, closest[i][1]) for i, v in total.items() if i in closest},
            [i for i in seeds if not known.get(i, ([], False))[1]])


def recommended(conn: sqlite3.Connection, user_id: int, limit: int) -> tuple[list[tuple[int, str, str | None]], list[int]]:
    """([(id utworu, "similar" | "artist" | "chosen" | "genre" | "popular", nazwa)], utwory do dopytania w Navidrome).

    Bez losowości: ta sama historia daje te same polecane.
    """
    params = {"user": user_id, "recent": iso(time.time() - RECENT_DAYS * 86400)}
    artists, genres, liked = defaultdict(float), defaultdict(float), {}
    for r in conn.execute(f"SELECT t.id, {ARTIST} AS artist, t.genre, SUM(s.weight) AS weight FROM ({_SIGNALS}) s "
                          "JOIN tracks t ON t.id = s.track_id GROUP BY t.id", params):
        liked[r["id"]] = r["weight"]
        artists[r["artist"]] += r["weight"]
        if r["genre"] and categories.has_name(r["genre"]):
            genres[r["genre"]] += r["weight"]
    for r in conn.execute("SELECT artist FROM follows WHERE user_id = ?", (user_id,)):
        artists[r["artist"]] += 5
    chosen = set(prefs.genres(conn, user_id))  # wskazane wprost, więc działają też na koncie bez historii
    for name in chosen:
        genres[name] += 5
    artists.pop(UNKNOWN_ARTIST, None)

    def scaled(weights: dict) -> dict:
        top = max(weights.values(), default=0)
        return {k: math.log1p(w) / math.log1p(top) if w > 0 else -1.0 if w < 0 else 0.0 for k, w in weights.items()}

    by_artist, by_genre = scaled(artists), scaled(genres)
    rows = conn.execute(
        f"SELECT t.id, {ARTIST} AS artist, t.genre, t.song_key, t.plays + 2 * t.downloads AS uses, t.rating_score FROM tracks t "
        "WHERE t.id NOT IN (SELECT track_id FROM favorites WHERE user_id = :user) "
        "AND t.id NOT IN (SELECT track_id FROM ratings WHERE user_id = :user AND value <= 2) "
        "AND t.id NOT IN (SELECT track_id FROM history WHERE user_id = :user AND at >= :recent)", params).fetchall()
    top_uses = math.log1p(max((r["uses"] for r in rows), default=0)) or 1.0

    alike, missing = _sounding_alike(conn, liked)
    scored = []
    for r in rows:
        a, g = by_artist.get(r["artist"], 0.0), by_genre.get(r["genre"], 0.0)
        popular = 0.3 * math.log1p(r["uses"]) / top_uses + 0.1 * ((r["rating_score"] or 3.5) - 3.5)
        s, liked_title = alike.get(r["id"], (0.0, None))
        reason = ("similar", liked_title) if s > 0 and a >= 0 else ("artist", r["artist"]) if a > 0 else ("chosen" if r["genre"] in chosen else "genre", r["genre"]) if g > 0 else ("popular", None)
        scored.append((-(2.5 * s + 2 * a + g + popular), r["id"], r, reason))
    scored.sort(key=lambda s: s[:2])

    out, per_artist, songs = [], defaultdict(int), set()
    for _score, track_id, r, reason in scored:
        song = (r["artist"], r["song_key"] or track_id)
        if song in songs or (r["artist"] != UNKNOWN_ARTIST and per_artist[r["artist"]] >= PER_ARTIST):
            continue  # druga wersja tego samego utworu nic nowego nie poleca
        songs.add(song)
        per_artist[r["artist"]] += 1
        out.append((track_id, *reason))
        if len(out) == limit:
            break
    return out, missing
