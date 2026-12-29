"""Ukryte utwory, premiery i utwory tylko dla grup kont. Kontrakt: docs/API.md, „Ukrywanie i premiery”.

Wiersz w `hidden_tracks` znaczy: ten utwór widzi tylko administrator. `until` to chwila premiery (UTC), a NULL to „dopóki sam nie pokażę”.
Wiersze w `track_groups` znaczą: ten utwór widzą tylko administrator i członkowie wymienionych grup. Gdy jest i jedno, i drugie, do premiery
nie widzi go nikt, a potem tylko te grupy.

Połączenie słuchacza dostaje tymczasowy widok `tracks`, który zasłania tabelę o tej samej nazwie. Ukryty utwór znika więc z każdego zapytania,
także z takiego, przy którym nikt o ukrywaniu nie pomyślał. Zapis do tabeli na takim połączeniu wymaga pełnej nazwy: main.tracks.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections.abc import Sequence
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


class NoGroup(Exception):
    """Którejś z wybranych grup już nie ma."""


ADMIN = object()   # administrator bez konta: dawna sesja z samym hasłem


# --- kto co widzi -------------------------------------------------------------------

def any_hidden(conn: sqlite3.Connection) -> bool:
    return bool(conn.execute("SELECT EXISTS (SELECT 1 FROM hidden_tracks)").fetchone()[0])


def any_limited(conn: sqlite3.Connection) -> bool:
    return bool(conn.execute("SELECT EXISTS (SELECT 1 FROM main.track_groups)").fetchone()[0])


def narrows(conn: sqlite3.Connection) -> bool:
    """Czy ktokolwiek widzi mniej niż całą bibliotekę. Sklep, który z tego nie korzysta, nic nie płaci."""
    return any_hidden(conn) or any_limited(conn) or merges.any_merged(conn)


def only_visible(conn: sqlite3.Connection, account: sqlite3.Row | object | None) -> None:
    """Od tej chwili to połączenie zna tylko te utwory, które widzi `account`: wiersz konta, None (gość) albo ADMIN.
    Scalonych kopii (merges.py) nie widzi nikt, a pozostałych ograniczeń nie ma tylko administrator. Ponowne wywołanie zmienia konto.

    `unseen` to numery reszty: dla zapytań, które czytają listy albo historię bez tabeli utworów. Na innych połączeniach to pusta tabela.
    """
    for view in ("tracks", "unseen", "track_groups"):
        conn.execute(f"DROP VIEW IF EXISTS temp.{view}")
    without = [merges.ACTIVE] if merges.any_merged(conn) else []
    if account is not ADMIN and (account is None or account["role"] != "admin"):
        if any_hidden(conn):
            without.append("SELECT track_id FROM main.hidden_tracks")
        if any_limited(conn):
            group = account["group_id"] if account is not None else None
            mine = f" WHERE track_id NOT IN (SELECT track_id FROM main.track_groups WHERE group_id = {int(group)})" if group else ""
            without.append(f"SELECT track_id FROM (SELECT DISTINCT track_id FROM main.track_groups{mine})")
            conn.execute("CREATE TEMP VIEW track_groups AS SELECT * FROM main.track_groups WHERE 0")   # dla kogo są utwory, wie tylko administrator
    if without:
        without = " UNION ALL ".join(without)
        conn.execute(f"CREATE TEMP VIEW tracks AS SELECT * FROM main.tracks WHERE id NOT IN ({without})")
        conn.execute(f"CREATE TEMP VIEW unseen AS {without}")


def private(conn: sqlite3.Connection, track_id: int) -> bool:
    """Czy utworu nie widzą wszyscy. Jego okładki nie może wtedy zapamiętać żaden pośrednik."""
    return bool(conn.execute("SELECT ?1 IN (SELECT track_id FROM main.hidden_tracks) OR ?1 IN (SELECT track_id FROM main.track_groups)", (track_id,)).fetchone()[0])


def groups_of(conn: sqlite3.Connection, track_ids: list[int]) -> dict[int, list[dict]]:
    """{id: [{"id", "name"}]} tylko dla utworów przypisanych do grup. Na połączeniu słuchacza zawsze puste."""
    out: dict[int, list[dict]] = {}
    for r in conn.execute("SELECT x.track_id, g.id, g.name FROM track_groups x JOIN account_groups g ON g.id = x.group_id "
                          "WHERE x.track_id IN (SELECT value FROM json_each(?)) ORDER BY g.id", (json.dumps(track_ids),)):
        out.setdefault(r["track_id"], []).append({"id": r["id"], "name": r["name"]})
    return out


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


def _chosen(conn: sqlite3.Connection, group_ids: Sequence[int]) -> list[int]:
    wanted = sorted(set(group_ids))
    if len(conn.execute("SELECT id FROM account_groups WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(wanted),)).fetchall()) < len(wanted):
        raise NoGroup()
    return wanted


def _assigned(conn: sqlite3.Connection, track_ids: list[int]) -> dict[int, list[int]]:
    return {i: [g["id"] for g in found] for i, found in groups_of(conn, track_ids).items()}


def _unknown(conn: sqlite3.Connection, track_ids: list[int]) -> set[int]:
    """Te, których ogół słuchaczy nie zna: po pokazaniu wszystkim będą nowością."""
    return {r[0] for r in conn.execute(
        "SELECT t.id FROM tracks t LEFT JOIN hidden_tracks h ON h.track_id = t.id WHERE t.id IN (SELECT value FROM json_each(?)) "
        "AND (h.fresh OR t.id IN (SELECT track_id FROM track_groups WHERE fresh) OR (h.track_id IS NULL AND t.added_at > ?))",
        (json.dumps(track_ids), iso(time.time() - NOTICED.total_seconds())))}


def _assign(conn: sqlite3.Connection, track_ids: list[int], group_ids: list[int], unknown: set[int]) -> None:
    conn.execute("DELETE FROM track_groups WHERE track_id IN (SELECT value FROM json_each(?))", (json.dumps(track_ids),))
    now = utcnow()
    conn.executemany("INSERT INTO track_groups(track_id, group_id, fresh, at) VALUES(?, ?, ?, ?)", [(i, g, i in unknown, now) for i in track_ids for g in group_ids])


def hide(conn: sqlite3.Connection, track_ids: list[int], until: str | None = None, group_ids: Sequence[int] = ()) -> int:
    """Ukrywa utwory, a z `until` planuje premierę: dla wszystkich albo tylko dla grup. Zwraca, ile utworów się zmieniło."""
    with db.transaction(conn):
        ids, groups, now = _present(conn, track_ids), _chosen(conn, group_ids), utcnow()
        before, assigned = of(conn, ids), _assigned(conn, ids)
        changed = [i for i in ids if before.get(i) != {"premiere": until, "waiting": False} or assigned.get(i, []) != groups]
        unknown = _unknown(conn, changed)
        conn.executemany("INSERT INTO hidden_tracks(track_id, until, at, fresh) VALUES(?, ?, ?, ?) "
                         "ON CONFLICT(track_id) DO UPDATE SET until = excluded.until, at = excluded.at, fresh = excluded.fresh", [(i, until, now, 2 * (i in unknown)) for i in changed])
        _assign(conn, changed, groups, unknown)
        return len(changed)


def limit(conn: sqlite3.Connection, track_ids: list[int], group_ids: list[int]) -> int:
    """Od razu widzą je tylko członkowie tych grup. Zwraca, ile utworów się zmieniło."""
    with db.transaction(conn):
        ids, groups = _present(conn, track_ids), _chosen(conn, group_ids)
        if not groups:
            raise NoGroup()
        hidden, assigned = of(conn, ids), _assigned(conn, ids)
        changed = [i for i in ids if i in hidden or assigned.get(i, []) != groups]
        unknown = _unknown(conn, changed)
        _publish(conn, [i for i in changed if i in hidden], utcnow())
        _assign(conn, changed, groups, unknown)
        return len(changed)


def show(conn: sqlite3.Connection, track_ids: list[int]) -> int:
    """Pokazuje utwory wszystkim od razu."""
    with db.transaction(conn):
        ids, now = _present(conn, track_ids), utcnow()
        hidden, limited = of(conn, ids), _assigned(conn, ids)
        changed, for_all = [i for i in ids if i in hidden or i in limited], list(limited)
        _news(conn, list(_unknown(conn, for_all)), for_all, now)
        _assign(conn, for_all, [], set())
        _publish(conn, changed, now)
        return len(changed)


def _news(conn: sqlite3.Connection, fresh: list[int], track_ids: list[int], now: str) -> None:
    """`fresh`: dla patrzących to nowość, więc dodane teraz. Odpowiedź na zgłoszenie czekała razem z utworem, więc też jest z tej chwili."""
    conn.execute("UPDATE main.tracks SET added_at = ? WHERE id IN (SELECT value FROM json_each(?))", (now, json.dumps(fresh)))
    conn.execute("UPDATE requests SET updated_at = ? WHERE track_id IN (SELECT value FROM json_each(?)) AND id IN (SELECT request_id FROM request_votes WHERE news)", (now, json.dumps(track_ids)))


def _publish(conn: sqlite3.Connection, track_ids: list[int], now: str) -> None:
    """Zdejmuje ukrycie. Po premierze, a także gdy słuchacze utworu nie znali, jest dla nich nowością: dodany teraz. Ukryty na chwilę i odwołana premiera nie zmieniają daty.

    Teraz, a nie o godzinie premiery: kto sprawdził nowości między jedną a drugą chwilą, ten inaczej nigdy by się o nim nie dowiedział.
    """
    rows = conn.execute("SELECT track_id, fresh OR COALESCE(until <= ?, 0) AS news FROM hidden_tracks WHERE track_id IN (SELECT value FROM json_each(?))", (now, json.dumps(track_ids))).fetchall()
    _news(conn, [r["track_id"] for r in rows if r["news"]], [r["track_id"] for r in rows], now)
    conn.executemany("DELETE FROM hidden_tracks WHERE track_id = ?", [(r["track_id"],) for r in rows])


def group_gone(conn: sqlite3.Connection, group_id: int) -> None:
    """groups.delete(), w swojej transakcji. Utwory, które widziała tylko ta grupa, zostają ukryte, także te z zaplanowaną premierą: nie mogą pokazać się wszystkim."""
    conn.execute("INSERT INTO hidden_tracks(track_id, until, at, fresh) SELECT track_id, NULL, ?, 2 * fresh FROM track_groups WHERE group_id = ? "
                 "AND track_id NOT IN (SELECT track_id FROM track_groups WHERE group_id != ?) "
                 "ON CONFLICT(track_id) DO UPDATE SET until = NULL, at = excluded.at", (utcnow(), group_id, group_id))
    conn.execute("DELETE FROM track_groups WHERE group_id = ?", (group_id,))


def arrived(conn: sqlite3.Connection, track_ids: list[int]) -> None:
    """Skaner, w swojej transakcji: nowe utwory. Czekają ukryte, jeśli tak chce administrator, a nowy plik ukrytego utworu albo utworu tylko dla grup dostaje to samo co on."""
    if not track_ids:
        return
    same, everything, now = _restricted_already(conn, track_ids), settings(conn)["hide_new"], utcnow()
    hidden = of(conn, list(same.values()))
    for i in track_ids:
        old = hidden.get(same.get(i))
        if everything or old:
            until = old and old["premiere"]
            conn.execute("INSERT OR IGNORE INTO hidden_tracks(track_id, until, at, fresh) VALUES(?, ?, ?, ?)", (i, until, now, 2 if until else 1))
        if i in same:
            conn.execute("INSERT OR IGNORE INTO track_groups(track_id, group_id, fresh, at) SELECT ?, group_id, 1, ? FROM track_groups WHERE track_id = ?", (i, now, same[i]))


def _names(title: str, artist: str) -> set[tuple[str, str]]:
    """Dwa utwory są tym samym, gdy mają wspólny tytuł albo jego rdzeń i tego samego głównego wykonawcę."""
    who = _key(main_artist(artist))
    return {(name, who) for name in (fold(title), song_key(title)) if name}


def _restricted_already(conn: sqlite3.Connection, new: list[int]) -> dict[int, int]:
    """{nowy utwór: ten sam utwór, który jest już ukryty albo tylko dla grup}. Bez tego poprawiony plik pod inną nazwą zobaczyliby wszyscy.

    Decydują wersje, które są w bibliotece, a gdy nie ma żadnej, ta usunięta ostatnio.
    """
    if not any_hidden(conn) and not any_limited(conn):
        return {}
    chosen, found, present = json.dumps(new), {}, set()
    # Wygrywa ostatni: najpierw utwory dla grup, potem ukryte od najbliższej premiery, a na końcu te „dopóki sam nie pokażę”.
    for r in conn.execute("SELECT n.id, n.title, n.artist, o.id AS old, o.title AS title2, o.artist AS artist2, "
                          "h.track_id IS NOT NULL OR o.id IN (SELECT track_id FROM track_groups) AS restricted FROM tracks n "
                          "JOIN tracks o ON (o.song_key = n.song_key OR o.sort_title = n.sort_title) AND o.id NOT IN (SELECT value FROM json_each(?1)) "
                          "LEFT JOIN hidden_tracks h ON h.track_id = o.id WHERE n.id IN (SELECT value FROM json_each(?1)) "
                          "ORDER BY h.track_id IS NOT NULL, h.until IS NULL, h.until, o.id", (chosen,)):
        if _names(r["title"], r["artist"]) & _names(r["title2"], r["artist2"]):
            present.add(r["id"])
            if r["restricted"]:
                found[r["id"]] = r["old"]
    restricted = "(SELECT track_id FROM hidden_tracks UNION SELECT track_id FROM track_groups)"
    gone = [(r["id"], _names(r["title"], r["artist"])) for r in conn.execute(
        f"SELECT id, title, artist FROM gone_tracks WHERE id IN {restricted} ORDER BY id DESC LIMIT 1000")]
    for n in conn.execute("SELECT id, title, artist FROM tracks WHERE id IN (SELECT value FROM json_each(?))", (chosen,)) if gone else ():
        mine = _names(n["title"], n["artist"])
        last = next((g for g in gone if mine & g[1]), None) if n["id"] not in present else None
        if last and not any(mine & _names(r["title"], r["artist"]) for r in conn.execute(
                f"SELECT title, artist FROM gone_tracks WHERE id > ? AND id NOT IN {restricted}", (last[0],))):
            found[n["id"]] = last[0]
    return found


def publish_due(conn: sqlite3.Connection) -> int:
    """Premiery, których chwila już minęła. Gdy pliku akurat nie ma w bibliotece, premiera czeka na jego powrót."""
    due = "SELECT h.track_id FROM hidden_tracks h JOIN tracks t ON t.id = h.track_id WHERE h.until <= ?"
    if not conn.execute(f"SELECT EXISTS ({due})", (utcnow(),)).fetchone()[0]:
        return 0
    with db.transaction(conn):
        now = utcnow()
        ids = [r[0] for r in conn.execute(due, (now,))]
        _publish(conn, ids, now)
        return len(ids)


# --- lista w Ustawieniach -----------------------------------------------------------------

def waiting(conn: sqlite3.Connection) -> int:
    """Nowe utwory, o których administrator jeszcze nie zdecydował: sprawa na Pulpicie."""
    return conn.execute("SELECT COUNT(*) FROM hidden_tracks h JOIN tracks t ON t.id = h.track_id WHERE h.fresh = 1").fetchone()[0]


def listed(conn: sqlite3.Connection, limit: int, offset: int, group_id: int | None = None) -> tuple[dict, list[int]]:
    """({total, planned, limited}, id utworów): nowe do decyzji, najbliższe premiery, a potem reszta od ostatnio zmienionych. Z `group_id` tylko te dla niej."""
    source = ("FROM tracks t LEFT JOIN hidden_tracks h ON h.track_id = t.id LEFT JOIN (SELECT track_id, MAX(at) AS at FROM track_groups GROUP BY track_id) g ON g.track_id = t.id "
              "WHERE " + ("t.id IN (SELECT track_id FROM track_groups WHERE group_id = :group)" if group_id else "t.id IN (SELECT track_id FROM hidden_tracks UNION SELECT track_id FROM track_groups)"))
    values = {"group": group_id, "limit": limit, "offset": offset}
    r = conn.execute(f"SELECT COUNT(*) AS total, COUNT(h.until) AS planned, COALESCE(SUM(h.track_id IS NULL), 0) AS limited {source}", values).fetchone()
    ids = [x[0] for x in conn.execute(f"SELECT t.id {source} ORDER BY COALESCE(h.fresh = 1, 0) DESC, h.until IS NULL, h.until, COALESCE(h.at, g.at) DESC, t.id DESC LIMIT :limit OFFSET :offset", values)]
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
