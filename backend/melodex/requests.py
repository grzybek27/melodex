"""Zgłoszenia brakujących utworów: jedno zgłoszenie na utwór, a kolejne osoby dokładają głos. Kontrakt: docs/API.md."""
from __future__ import annotations

import sqlite3

from . import accounts, db, spotify
from .text import _key, fold, main_artist, song_key

STATUSES = ("new", "talks", "added", "rejected")
NAME_MAX, NOTE_MAX, MAX_VOTES = 200, 500, 200
_VOTERS = 50  # tyle głosów z uwagami widzi administrator przy jednym zgłoszeniu


def enabled(conn: sqlite3.Connection) -> bool:
    return bool(db.get_setting(conn, "accounts", {}).get("requests", True))


def links_on(conn: sqlite3.Connection) -> bool:
    """Pole na link do Spotify; bez niego serwer nie łączy się ze Spotify."""
    return bool(db.get_setting(conn, "accounts", {}).get("request_links", True))


def look_up(text: str) -> tuple[str, str | None, str]:
    """(numer, tytuł, stan) do zapisania. ValueError z komunikatem, gdy link jest zły albo nie ma takiego utworu."""
    ref = spotify.reference(text)
    try:
        title = spotify.title(ref)
    except spotify.Unavailable:
        return ref, None, "unknown"
    if title is None and spotify.is_playlist(ref):
        raise spotify.Bad("Spotify nie pokazuje takiej playlisty. Sprawdź link i to, czy playlista nie jest prywatna.")
    if title is None:
        raise spotify.Bad("W Spotify nie ma takiego utworu. Skopiuj link jeszcze raz.")
    return ref, title, "ok"


def set_link(conn: sqlite3.Connection, request_id: int, link: tuple[str, str | None, str] | None, *, replace: bool = False) -> None:
    """Pierwszy działający link zostaje; `replace` to decyzja administratora."""
    conn.execute(f"UPDATE requests SET spotify_id = ?, spotify_title = ?, spotify_state = ? WHERE id = ?{'' if replace else SPARE}", (*(link or (None, None, None)), request_id))
    if link and link[1] and spotify.is_playlist(link[0]):
        _name(conn, request_id, link[1])


def _name(conn: sqlite3.Connection, request_id: int, title: str) -> None:
    """Playlista zgłoszona, gdy Spotify milczało, dostaje swoją nazwę."""
    conn.execute("UPDATE requests SET title = ? WHERE id = ? AND title = ?", (title[:NAME_MAX], request_id, PLAYLIST))


PLAYLIST = "Playlista ze Spotify"   # nazwa, dopóki Spotify nie poda prawdziwej
SPARE = " AND (spotify_id IS NULL OR spotify_state <> 'ok')"


def recheck(db_path, limit: int = 5) -> None:
    """Linki, których nie udało się sprawdzić, bo Spotify nie odpowiadało. Bez transakcji w trakcie pytania."""
    with db.closing(db.connect(db_path)) as conn:
        if not links_on(conn):
            return
        for r in conn.execute("SELECT id, spotify_id FROM requests WHERE spotify_state = 'unknown' ORDER BY id DESC LIMIT ?", (limit,)).fetchall():
            try:
                title = spotify.title(r["spotify_id"])
            except spotify.Unavailable:
                return
            conn.execute("UPDATE requests SET spotify_title = ?, spotify_state = ? WHERE id = ? AND spotify_id = ?", (title, "ok" if title else "missing", r["id"], r["spotify_id"]))
            if title and spotify.is_playlist(r["spotify_id"]):
                _name(conn, r["id"], title)


def key_of(title: str, artist: str) -> str:
    """Po tym poznajemy to samo zgłoszenie: bez wielkości liter, znaków diakrytycznych, interpunkcji i „feat.”."""
    part = lambda s: _key(s) or fold(s).strip()  # noqa: E731 — tytuł z samych znaków („???”) też ma klucz
    return f"{part(title)}|{part(main_artist(artist)) if artist else ''}"


# Głosy zablokowanych kont się nie liczą; nowe zgłoszenie bez głosów jest niewidoczne.
_VOTES = "(SELECT COUNT(*) FROM request_votes v JOIN users u ON u.id = v.user_id AND u.blocked = 0 WHERE v.request_id = r.id)"
# Utwór ze zgłoszenia jest jeszcze ukryty: czekający dostaną odpowiedź razem z nim, a do tego czasu widzą „w rozmowach” (requests_api.out).
_WAITS = "COALESCE(r.track_id IN (SELECT track_id FROM unseen), 0)"
_SELECT = (f"SELECT r.*, {_WAITS} AS waits, {_VOTES} AS votes, EXISTS (SELECT 1 FROM request_votes v WHERE v.request_id = r.id AND v.user_id = :viewer) AS voted, "
           "t.id AS live_track, t.title AS track_title, t.artist AS track_artist FROM requests r LEFT JOIN tracks t ON t.id = r.track_id")
_VISIBLE = "(votes > 0 OR status <> 'new')"


def get(conn: sqlite3.Connection, request_id: int, viewer: int | None) -> sqlite3.Row | None:
    return conn.execute(f"{_SELECT} WHERE r.id = :id", {"id": request_id, "viewer": viewer}).fetchone()


def by_key(conn: sqlite3.Connection, key: str, viewer: int | None) -> sqlite3.Row | None:
    return conn.execute(f"{_SELECT} WHERE r.key = :key", {"key": key, "viewer": viewer}).fetchone()


class TooMany(Exception):
    pass


class InCatalogue(Exception):
    def __init__(self, track_id: int):
        self.track_id = track_id


def _vote(conn: sqlite3.Connection, row: sqlite3.Row, user_id: int, note: str | None) -> None:
    if row["status"] == "added" and row["live_track"]:
        raise InCatalogue(row["live_track"])
    if not row["voted"] and conn.execute("SELECT COUNT(*) FROM request_votes WHERE user_id = ?", (user_id,)).fetchone()[0] >= MAX_VOTES:
        raise TooMany
    conn.execute("INSERT INTO request_votes(request_id, user_id, note, created_at, news) VALUES(?, ?, ?, ?, ?) "
                 "ON CONFLICT(request_id, user_id) DO UPDATE SET note = COALESCE(excluded.note, note)", (row["id"], user_id, note, accounts.utcnow(), row["waits"]))


def submit(conn: sqlite3.Connection, user_id: int, title: str, artist: str, note: str | None, playlist: str | None = None) -> tuple[int, bool]:
    """(id, czy powstało nowe). Istniejące zgłoszenie dostaje głos. Playlistę (`playlist`: jej „playlist:<numer>”) poznajemy po numerze, a nie po nazwie."""
    key, now = playlist or key_of(title, artist), accounts.utcnow()
    with db.transaction(conn):
        row, created = by_key(conn, key, user_id), False
        if row is None:
            conn.execute("INSERT INTO requests(title, artist, key, created_at, updated_at) VALUES(?, ?, ?, ?, ?)", (title, artist, key, now, now))
            row, created = by_key(conn, key, user_id), True
        _vote(conn, row, user_id, note)
        return row["id"], created


def vote(conn: sqlite3.Connection, request_id: int, user_id: int) -> bool:
    with db.transaction(conn):
        row = get(conn, request_id, user_id)
        if row is None:
            return False
        _vote(conn, row, user_id, None)
        return True


def unvote(conn: sqlite3.Connection, request_id: int, user_id: int) -> None:
    conn.execute("DELETE FROM request_votes WHERE request_id = ? AND user_id = ?", (request_id, user_id))


def matches(conn: sqlite3.Connection, viewer: int, title: str, artist: str, limit: int = 5) -> list[sqlite3.Row]:
    """Podobne zgłoszenia, najbliższe pierwsze: ten sam rdzeń tytułu albo co najmniej połowa słów."""
    core, words = song_key(title) or _key(title), set(fold(title).split())
    if not core:
        return []
    who, found = _key(main_artist(artist)) if artist else "", []
    for r in conn.execute(f"SELECT * FROM ({_SELECT}) WHERE {_VISIBLE} AND status <> 'rejected' AND key NOT LIKE '{spotify.LIST}%'", {"viewer": viewer}):
        same = (song_key(r["title"]) or _key(r["title"])) == core
        common = len(words & set(fold(r["title"]).split())) / len(words)
        if same or common >= 0.5:
            found.append((same, bool(who) and _key(main_artist(r["artist"])) == who, common, r["votes"], -r["id"], r))
    return [f[-1] for f in sorted(found, key=lambda f: f[:-1], reverse=True)[:limit]]


def mine(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    return conn.execute(f"SELECT x.*, m.note, m.news, m.created_at AS voted_at FROM ({_SELECT}) x JOIN request_votes m ON m.request_id = x.id AND m.user_id = :viewer "
                        "ORDER BY m.created_at DESC, x.id DESC", {"viewer": user_id}).fetchall()


def news_count(conn: sqlite3.Connection, user_id: int) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM request_votes v JOIN requests r ON r.id = v.request_id WHERE v.user_id = ? AND v.news AND NOT {_WAITS}", (user_id,)).fetchone()[0]


def news(conn: sqlite3.Connection, user_id: int, since: str, limit: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT r.id, r.title, r.artist, r.status, r.reply, r.updated_at FROM request_votes v JOIN requests r ON r.id = v.request_id "
                        f"WHERE v.user_id = ? AND v.news AND NOT {_WAITS} AND r.updated_at >= ? ORDER BY r.updated_at DESC, r.id DESC LIMIT ?", (user_id, since, limit)).fetchall()


def mark_seen(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute(f"UPDATE request_votes SET news = 0 WHERE user_id = ? AND news AND request_id NOT IN (SELECT r.id FROM requests r WHERE {_WAITS})", (user_id,))


def withheld(conn: sqlite3.Connection) -> set[int]:
    """Zgłoszenia, których utwór jest ukryty (tylko na połączeniu słuchacza)."""
    return {r[0] for r in conn.execute(f"SELECT r.id FROM requests r WHERE {_WAITS}")}


# --- administrator ----------------------------------------------------------------

def page(conn: sqlite3.Connection, viewer: int | None, status: str | None, q: str, sort: str, limit: int, offset: int, playable: bool = False) -> tuple[int, list[sqlite3.Row], dict[str, int]]:
    """(liczba pasujących, strona wyników, liczba zgłoszeń w każdym statusie). `playable`: do odsłuchu, czyli z działającym linkiem, a bez `status` tylko te, które czekają."""
    rows = conn.execute(f"SELECT * FROM ({_SELECT}) WHERE {_VISIBLE} ORDER BY {'votes DESC, id DESC' if sort == 'votes' else 'id DESC'}", {"viewer": viewer}).fetchall()
    counts = {s: sum(r["status"] == s for r in rows) for s in STATUSES}
    words = fold(q).split()
    rows = [r for r in rows if (not status or r["status"] == status) and all(w in fold(f"{r['title']} {r['artist']}") for w in words)]
    if playable:
        rows = [r for r in rows if r["spotify_id"] and r["spotify_state"] != "missing" and (status or r["status"] in ("new", "talks"))]
    return len(rows), rows[offset:offset + limit], counts


def voters(conn: sqlite3.Connection, request_id: int) -> list[sqlite3.Row]:
    """Najpierw głosy z uwagami."""
    return conn.execute("SELECT u.name, v.note, v.created_at FROM request_votes v JOIN users u ON u.id = v.user_id AND u.blocked = 0 "
                        "WHERE v.request_id = ? ORDER BY v.note IS NULL, v.created_at DESC LIMIT ?", (request_id, _VOTERS)).fetchall()


def candidate(conn: sqlite3.Connection, row: sqlite3.Row) -> sqlite3.Row | None:
    """Utwór z katalogu, który wygląda na zgłoszony: ten sam rdzeń tytułu i wykonawca."""
    core = song_key(row["title"])
    if spotify.is_playlist(row["spotify_id"]) or not core or row["status"] == "added":
        return None
    who = _key(main_artist(row["artist"])) if row["artist"] else ""
    for t in conn.execute("SELECT id, title, artist, main_artist FROM tracks WHERE song_key = ? ORDER BY id LIMIT 200", (core,)):
        if not who or _key(t["main_artist"] or t["artist"]) == who:
            return t
    return None


def wanted_artists(conn: sqlite3.Connection, limit: int) -> list[dict]:
    """Popyt na wykonawcę: ile różnych osób czeka na choć jeden jego utwór. Tylko zgłoszenia nowe i w rozmowach."""
    found: dict[str, dict] = {}
    for r in conn.execute("SELECT r.id, r.artist, v.user_id FROM requests r JOIN request_votes v ON v.request_id = r.id JOIN users u ON u.id = v.user_id AND u.blocked = 0 "
                          "WHERE r.status IN ('new', 'talks') AND r.artist <> '' ORDER BY r.id"):
        name = main_artist(r["artist"])
        a = found.setdefault(_key(name) or fold(name), {"artist": name, "people": set(), "requests": set()})
        a["people"].add(r["user_id"])
        a["requests"].add(r["id"])
    out = [{"artist": a["artist"], "people": len(a["people"]), "requests": len(a["requests"])} for a in found.values()]
    return sorted(out, key=lambda a: (-a["people"], -a["requests"], fold(a["artist"])))[:limit]


class Taken(Exception):
    """Takie zgłoszenie już jest; `args[0]` to jego id."""


KEEP = object()


def update(conn: sqlite3.Connection, request_id: int, changes: dict, admin_id: int | None = None, link=KEEP) -> bool:
    """`changes`: dowolne z title, artist, status, track_id, reply. Utwór ma tylko zgłoszenie „dodane”. `link`: wynik look_up() albo None = usuń.
    Nowy status, utwór albo odpowiedź to nowość dla czekających (poza tym, kto ją wpisał); poprawka nazwy nie."""
    with db.transaction(conn):
        row = conn.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
        if row is None:
            return False
        new = {**{k: row[k] for k in ("title", "artist", "status", "track_id", "reply")}, **changes}
        if new["status"] != "added":
            new["track_id"] = None
        ref = row["spotify_id"] if link is KEEP else link and link[0]
        key = ref if spotify.is_playlist(ref) else key_of(new["title"], new["artist"])
        if other := conn.execute("SELECT id FROM requests WHERE key = ? AND id <> ?", (key, request_id)).fetchone():
            raise Taken(other["id"])
        conn.execute("UPDATE requests SET title = ?, artist = ?, status = ?, track_id = ?, reply = ?, key = ?, updated_at = ? WHERE id = ?",
                     (new["title"], new["artist"], new["status"], new["track_id"], new["reply"], key, accounts.utcnow(), request_id))
        if link is not KEEP:
            set_link(conn, request_id, link, replace=True)
        if any(new[k] != row[k] for k in ("status", "track_id", "reply")):
            conn.execute("UPDATE request_votes SET news = 1 WHERE request_id = ? AND user_id IS NOT ?", (request_id, admin_id))
        return True


def merge(conn: sqlite3.Connection, source: int, target: int) -> bool:
    """Głosy przechodzą na `target` (jeden na osobę), a `source` znika."""
    with db.transaction(conn):
        if source == target or conn.execute("SELECT COUNT(*) FROM requests WHERE id IN (?, ?)", (source, target)).fetchone()[0] != 2:
            return False
        conn.execute("INSERT INTO request_votes(request_id, user_id, note, created_at, news) SELECT ?, user_id, note, created_at, news FROM request_votes WHERE request_id = ? "
                     "ON CONFLICT(request_id, user_id) DO UPDATE SET note = COALESCE(note, excluded.note), news = MAX(news, excluded.news)", (target, source))
        old = conn.execute("SELECT spotify_id, spotify_title, spotify_state FROM requests WHERE id = ?", (source,)).fetchone()
        lists = [spotify.is_playlist(r[0]) for r in conn.execute("SELECT spotify_id FROM requests WHERE id IN (?, ?)", (source, target))]
        if old["spotify_id"] and old["spotify_state"] != "missing" and not any(lists):      # playlista ma swój numer w kluczu, więc jej link się nie zmienia
            conn.execute(f"UPDATE requests SET spotify_id = ?, spotify_title = ?, spotify_state = ? WHERE id = ?{SPARE}", (*old, target))
        conn.execute("DELETE FROM requests WHERE id = ?", (source,))
        conn.execute("UPDATE requests SET updated_at = ? WHERE id = ?", (accounts.utcnow(), target))
        return True


def delete(conn: sqlite3.Connection, request_id: int) -> None:
    conn.execute("DELETE FROM requests WHERE id = ?", (request_id,))
