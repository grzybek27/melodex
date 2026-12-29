"""Ukryte utwory i premiery. Kontrakt: docs/API.md, „Ukrywanie i premiery”.

Wiersz w `hidden_tracks` znaczy: ten utwór widzi tylko administrator. `until` to chwila premiery (UTC), a NULL to „dopóki sam nie pokażę”.

Połączenie słuchacza dostaje tymczasowy widok `tracks`, który zasłania tabelę o tej samej nazwie. Ukryty utwór znika więc z każdego zapytania,
także z takiego, przy którym nikt o ukrywaniu nie pomyślał. Zapis do tabeli na takim połączeniu wymaga pełnej nazwy: main.tracks.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import db, merges
from .accounts import iso, utcnow
from .text import _key, fold, main_artist, song_key

log = logging.getLogger("melodex")

SETTING = "visibility"
DEFAULTS = {"hide_new": False}      # nowe pliki czekają ukryte, aż administrator je pokaże
FARTHEST = timedelta(days=5 * 366)  # dalsza premiera to pomyłka w roku
NOTICED = timedelta(days=1)         # utwór widoczny krócej przed ukryciem jest dla słuchaczy dalej nieznany
CHECK = 20                          # sekundy; o tyle najwyżej spóźni się premiera


class Gone(Exception):
    """Któregoś z wybranych utworów nie ma już w bibliotece."""


# --- kto co widzi -------------------------------------------------------------------

def any_hidden(conn: sqlite3.Connection) -> bool:
    return bool(conn.execute("SELECT EXISTS (SELECT 1 FROM hidden_tracks)").fetchone()[0])


def only_visible(conn: sqlite3.Connection, *, admin: bool = False) -> None:
    """Od tej chwili to połączenie nie zna ukrytych utworów ani scalonych kopii (merges.py), a administratora tylko kopii.
    Bez jednych i drugich nic nie robi, więc sklep, który z tego nie korzysta, nic nie płaci.

    `unseen` to ich numery: dla zapytań, które czytają listy albo historię bez tabeli utworów. Na innych połączeniach to pusta tabela.
    """
    without = [*(["SELECT track_id FROM main.hidden_tracks"] if not admin and any_hidden(conn) else []), *([merges.ACTIVE] if merges.any_merged(conn) else [])]
    if without:
        without = " UNION ALL ".join(without)
        conn.execute(f"CREATE TEMP VIEW IF NOT EXISTS tracks AS SELECT * FROM main.tracks WHERE id NOT IN ({without})")
        conn.execute(f"CREATE TEMP VIEW IF NOT EXISTS unseen AS {without}")


def of(conn: sqlite3.Connection, track_ids: list[int]) -> dict[int, dict]:
    """{id: {"premiere": chwila albo None, "waiting": nowy, o którym administrator jeszcze nie zdecydował}} tylko dla ukrytych."""
    rows = conn.execute("SELECT track_id, until, fresh FROM hidden_tracks WHERE track_id IN (SELECT value FROM json_each(?))", (json.dumps(track_ids),))
    return {r["track_id"]: {"premiere": r["until"], "waiting": r["fresh"] == 1} for r in rows}


def stamp(conn: sqlite3.Connection) -> int:
    """Do klucza wyników trzymanych w pamięci: inny dla administratora niż dla słuchacza i inny po ukryciu lub pokazaniu utworu."""
    return hash(conn.execute("SELECT group_concat(track_id) FROM unseen").fetchone()[0])


# --- ustawienia -----------------------------------------------------------------------

def settings(conn: sqlite3.Connection) -> dict:
    return {**DEFAULTS, **db.get_setting(conn, SETTING, {})}


def save_settings(conn: sqlite3.Connection, changes: dict) -> dict:
    with db.transaction(conn):
        db.set_setting(conn, SETTING, {**settings(conn), **changes})
    return settings(conn)


# --- zmiany -----------------------------------------------------------------------------

def moment(value: datetime, now: datetime | None = None) -> str:
    """Chwila premiery do zapisu. ValueError z opisem, gdy się nie nadaje."""
    now = now or datetime.now(timezone.utc)
    if value.tzinfo is None:
        raise ValueError("Data premiery musi mieć strefę czasową")
    at = value.astimezone(timezone.utc)
    if at <= now:
        raise ValueError("Ta chwila już minęła. Wybierz późniejszą albo pokaż utwór od razu")
    if at - now > FARTHEST:
        raise ValueError("Premiera może być najdalej za 5 lat")
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def _present(conn: sqlite3.Connection, track_ids: list[int]) -> list[int]:
    ids = list(dict.fromkeys(track_ids))
    found = {r[0] for r in conn.execute("SELECT id FROM tracks WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(ids),))}
    if len(found) < len(ids):
        raise Gone()
    return ids


def hide(conn: sqlite3.Connection, track_ids: list[int], until: str | None = None) -> int:
    """Ukrywa utwory, a z `until` planuje premierę. Zwraca, ile utworów się zmieniło."""
    with db.transaction(conn):
        ids, now = _present(conn, track_ids), utcnow()
        before, recent = of(conn, ids), iso(time.time() - NOTICED.total_seconds())
        changed = [i for i in ids if before.get(i) != {"premiere": until, "waiting": False}]
        conn.executemany("INSERT INTO hidden_tracks(track_id, until, at, fresh) SELECT id, ?, ?, 2 * (added_at > ?) FROM tracks WHERE id = ? "
                         "ON CONFLICT(track_id) DO UPDATE SET until = excluded.until, at = excluded.at, fresh = 2 * (hidden_tracks.fresh > 0)",
                         [(until, now, recent, i) for i in changed])
        return len(changed)


def show(conn: sqlite3.Connection, track_ids: list[int]) -> int:
    """Pokazuje utwory od razu."""
    with db.transaction(conn):
        return _publish(conn, _present(conn, track_ids), utcnow())


def _publish(conn: sqlite3.Connection, track_ids: list[int], now: str) -> int:
    """Po premierze, a także gdy słuchacze utworu nie znali, jest dla nich nowością: dodany teraz. Ukryty na chwilę i odwołana premiera nie zmieniają daty.

    Teraz, a nie o godzinie premiery: kto sprawdził nowości między jedną a drugą chwilą, ten inaczej nigdy by się o nim nie dowiedział.
    """
    chosen = json.dumps(track_ids)
    conn.execute("UPDATE main.tracks SET added_at = ?1 WHERE id IN (SELECT track_id FROM hidden_tracks WHERE (fresh OR until <= ?1) "
                 "AND track_id IN (SELECT value FROM json_each(?2)))", (now, chosen))
    # Odpowiedź na zgłoszenie czekała razem z utworem, więc jest z tej chwili.
    conn.execute("UPDATE requests SET updated_at = ? WHERE track_id IN (SELECT track_id FROM hidden_tracks WHERE track_id IN (SELECT value FROM json_each(?))) "
                 "AND id IN (SELECT request_id FROM request_votes WHERE news)", (now, chosen))
    return conn.execute("DELETE FROM hidden_tracks WHERE track_id IN (SELECT value FROM json_each(?))", (chosen,)).rowcount


def arrived(conn: sqlite3.Connection, track_ids: list[int]) -> None:
    """Skaner, w swojej transakcji: nowe utwory. Czekają ukryte, jeśli tak chce administrator albo gdy to nowy plik ukrytego utworu."""
    if not track_ids:
        return
    same, everything, now = _hidden_already(conn, track_ids), settings(conn)["hide_new"], utcnow()
    conn.executemany("INSERT OR IGNORE INTO hidden_tracks(track_id, until, at, fresh) VALUES(?, ?, ?, ?)",
                     [(i, same.get(i), now, 2 if same.get(i) else 1) for i in track_ids if everything or i in same])


def _names(title: str, artist: str) -> set[tuple[str, str]]:
    """Dwa utwory są tym samym, gdy mają wspólny tytuł albo jego rdzeń i tego samego głównego wykonawcę."""
    who = _key(main_artist(artist))
    return {(name, who) for name in (fold(title), song_key(title)) if name}


def _hidden_already(conn: sqlite3.Connection, new: list[int]) -> dict[int, str | None]:
    """{nowy utwór: premiera}, gdy ten sam utwór jest już ukryty. Bez tego poprawiony plik pod inną nazwą pokazałby go przed premierą.

    Decydują wersje, które są w bibliotece, a gdy nie ma żadnej, ta usunięta ostatnio.
    """
    if not any_hidden(conn):
        return {}
    chosen, found, present = json.dumps(new), {}, set()
    for r in conn.execute("SELECT n.id, n.title, n.artist, o.title AS title2, o.artist AS artist2, h.track_id AS hidden, h.until FROM tracks n "
                          "JOIN tracks o ON (o.song_key = n.song_key OR o.sort_title = n.sort_title) AND o.id NOT IN (SELECT value FROM json_each(?1)) "
                          "LEFT JOIN hidden_tracks h ON h.track_id = o.id WHERE n.id IN (SELECT value FROM json_each(?1)) ORDER BY h.until IS NULL, h.until", (chosen,)):
        if _names(r["title"], r["artist"]) & _names(r["title2"], r["artist2"]):
            present.add(r["id"])
            if r["hidden"]:
                found[r["id"]] = r["until"]      # wygrywa ostatni: najpóźniejsza premiera, a przed nią „dopóki sam nie pokażę”
    gone = [(r["id"], _names(r["title"], r["artist"]), r["until"]) for r in conn.execute(
        "SELECT g.id, g.title, g.artist, h.until FROM hidden_tracks h JOIN gone_tracks g ON g.id = h.track_id ORDER BY g.id DESC LIMIT 1000")]
    for n in conn.execute("SELECT id, title, artist FROM tracks WHERE id IN (SELECT value FROM json_each(?))", (chosen,)) if gone else ():
        mine = _names(n["title"], n["artist"])
        last = next((g for g in gone if mine & g[1]), None) if n["id"] not in present else None
        if last and not any(mine & _names(r["title"], r["artist"]) for r in conn.execute(
                "SELECT title, artist FROM gone_tracks WHERE id > ? AND id NOT IN (SELECT track_id FROM hidden_tracks)", (last[0],))):
            found[n["id"]] = last[2]
    return found


def publish_due(conn: sqlite3.Connection) -> int:
    """Premiery, których chwila już minęła. Gdy pliku akurat nie ma w bibliotece, premiera czeka na jego powrót."""
    due = "SELECT h.track_id FROM hidden_tracks h JOIN tracks t ON t.id = h.track_id WHERE h.until <= ?"
    if not conn.execute(f"SELECT EXISTS ({due})", (utcnow(),)).fetchone()[0]:
        return 0
    with db.transaction(conn):
        now = utcnow()
        return _publish(conn, [r[0] for r in conn.execute(due, (now,))], now)


# --- lista w Ustawieniach -----------------------------------------------------------------

def waiting(conn: sqlite3.Connection) -> int:
    """Nowe utwory, o których administrator jeszcze nie zdecydował: sprawa na Pulpicie."""
    return conn.execute("SELECT COUNT(*) FROM hidden_tracks h JOIN tracks t ON t.id = h.track_id WHERE h.fresh = 1").fetchone()[0]


def listed(conn: sqlite3.Connection, limit: int, offset: int) -> tuple[dict, list[int]]:
    """({total, planned}, id utworów): nowe do decyzji, najbliższe premiery, a potem reszta od ostatnio ukrytych."""
    source = "FROM hidden_tracks h JOIN tracks t ON t.id = h.track_id"
    r = conn.execute(f"SELECT COUNT(*) AS total, COUNT(h.until) AS planned {source}").fetchone()
    ids = [x[0] for x in conn.execute(f"SELECT h.track_id {source} ORDER BY h.fresh = 1 DESC, h.until IS NULL, h.until, h.at DESC, h.track_id DESC LIMIT ? OFFSET ?", (limit, offset))]
    return dict(r), ids


class Premieres:
    """Wątek w tle, który pokazuje utwory w chwili premiery."""

    def __init__(self, db_path: Path):
        self.db_path, self._stop = db_path, threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._loop, name="melodex-premieres", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                with db.closing(db.connect(self.db_path)) as conn:
                    if n := publish_due(conn):
                        log.info("Premiera: pokazane utwory: %d", n)
            except sqlite3.Error as exc:   # np. zajęta baza; następna próba za chwilę
                log.warning("Premiery: %s", exc)
            self._stop.wait(CHECK)
