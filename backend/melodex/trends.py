"""Statystyki w czasie: dzienne liczniki całego sklepu. Kontrakt: docs/API.md, „Statystyki w czasie”.

Liczniki nie mają żadnego powiązania z kontem, a najkrótszy okres, który da się obejrzeć z podziałem na utwory, to 7 dni.
Dzień liczy się w strefie serwera. Wiersz w `daily_totals` znaczy „tego dnia zbieraliśmy dane”: dzień bez wiersza (wyłączone zbieranie,
wyłączony serwer, dane utracone przy przywracaniu kopii) to brak danych, a nie zero.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

from . import db
from .metadata import UNKNOWN_ARTIST

log = logging.getLogger("melodex")

PERIODS = {"7": 7, "30": 30, "90": 90, "12m": None}  # None = dwanaście miesięcy kalendarzowych razem z bieżącym; poza nimi okresem jest miesiąc, np. "2026-11"
KEEP = (12, 24, 60, None)                            # miesiące; None = bez końca
DEFAULTS = {"enabled": True, "keep_months": 24}
KINDS = ("plays", "demos", "downloads")              # demos to część plays
ACCOUNTS = ("new_accounts", "active_accounts")
RESET = {"plays": "plays", "demos": "plays", "downloads": "downloads"}  # który licznik kasuje daną kolumnę
ENOUGH = 0.9                                         # taka część okresu musi mieć dane, żeby porównanie było uczciwe
TOP = 10
TICK = 600


def today() -> date:
    return datetime.now().date()  # strefa serwera, jak 'localtime' w SQLite


def settings(conn: sqlite3.Connection) -> dict:
    return {**DEFAULTS, **db.get_setting(conn, "trends", {})}


# --- zapis ----------------------------------------------------------------------

def _open_day(conn: sqlite3.Connection) -> str | None:
    """Dzisiejszy dzień, gdy zbieranie jest włączone."""
    if not settings(conn)["enabled"]:
        return None
    day = today().isoformat()
    conn.execute("INSERT OR IGNORE INTO daily_totals(day) VALUES(?)", (day,))
    return day


def count(conn: sqlite3.Connection, track_ids: Iterable[int], *, plays: int = 0, demos: int = 0, downloads: int = 0) -> None:
    """W transakcji, która zwiększa też licznik utworu."""
    if day := _open_day(conn):
        conn.executemany(
            "INSERT INTO daily_tracks(day, track_id, plays, demos, downloads) VALUES(?, ?, ?, ?, ?) ON CONFLICT(day, track_id) DO UPDATE SET "
            "plays = plays + excluded.plays, demos = demos + excluded.demos, downloads = downloads + excluded.downloads",
            [(day, i, plays, demos, downloads) for i in track_ids])


def new_account(conn: sqlite3.Connection) -> None:
    if day := _open_day(conn):
        conn.execute("UPDATE daily_totals SET new_accounts = new_accounts + 1 WHERE day = ?", (day,))


def active(conn: sqlite3.Connection, user_id: int) -> None:
    """Przed zapisem nowego `last_active`: konto liczy się raz dziennie, a nigdzie nie zostaje, które to było."""
    if day := _open_day(conn):
        conn.execute("UPDATE daily_totals SET active_accounts = active_accounts + 1 WHERE day = :day AND EXISTS "
                     "(SELECT 1 FROM users WHERE id = :id AND COALESCE(date(last_active, 'localtime'), '') < :day)", {"day": day, "id": user_id})


def tick(conn: sqlite3.Connection) -> None:
    """Zaznacza dzień bez żadnego ruchu i usuwa dane starsze, niż administrator chce trzymać."""
    from . import list_trash, missing, reports  # importują ten moduł

    with db.transaction(conn):
        _open_day(conn)
        if keep := settings(conn)["keep_months"]:
            oldest = _month(today(), keep).isoformat()
            conn.execute("DELETE FROM daily_tracks WHERE day < ?", (oldest,))
            conn.execute("DELETE FROM daily_tracks_backup WHERE day < ?", (oldest,))
            conn.execute("DELETE FROM daily_totals WHERE day < ?", (oldest,))
        missing.prune(conn)
        reports.prune(conn)
        list_trash.prune(conn)


def reset(conn: sqlite3.Connection, plays: bool, downloads: bool) -> None:
    """Część czyszczenia statystyk (stats_api), w jego transakcji. Liczby kont zostają."""
    chosen = {"p": plays, "d": downloads}
    conn.execute("DELETE FROM daily_tracks_backup")
    conn.execute("INSERT INTO daily_tracks_backup SELECT day, track_id, plays * :p, demos * :p, downloads * :d FROM daily_tracks", chosen)
    conn.execute("UPDATE daily_tracks SET plays = plays * (1 - :p), demos = demos * (1 - :p), downloads = downloads * (1 - :d)", chosen)
    conn.execute("DELETE FROM daily_tracks WHERE plays = 0 AND downloads = 0")


def undo_reset(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO daily_tracks SELECT day, track_id, plays, demos, downloads FROM daily_tracks_backup WHERE plays > 0 OR downloads > 0 "
                 "ON CONFLICT(day, track_id) DO UPDATE SET "
                 "plays = plays + excluded.plays, demos = demos + excluded.demos, downloads = downloads + excluded.downloads")
    conn.execute("DELETE FROM daily_tracks_backup")


class Ticker:
    """Wątek w tle: `tick` po starcie i co TICK sekund."""

    def __init__(self, db_path: Path):
        self.db_path, self._stop = db_path, threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._loop, name="melodex-trends", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                with db.closing(db.connect(self.db_path)) as conn:
                    tick(conn)
            except sqlite3.Error as exc:  # np. zajęta baza; następna próba za chwilę
                log.warning("Statystyki w czasie: %s", exc)
            self._stop.wait(TICK)


# --- odczyt ---------------------------------------------------------------------

class Span(NamedTuple):
    """Okres i ten, z którym go porównujemy."""
    start: date
    end: date
    before: date
    before_end: date


def _month(day: date, back: int) -> date:
    """Pierwszy dzień miesiąca sprzed `back` miesięcy (ujemne: następnego)."""
    at = day.year * 12 + day.month - 1 - back
    return date(at // 12, at % 12 + 1, 1)


def _year_before(day: date) -> date:
    return day.replace(year=day.year - 1, day=28) if (day.month, day.day) == (2, 29) else day.replace(year=day.year - 1)


def span(period: str) -> Span:
    """Rok i miesiąc, które jeszcze trwają, porównujemy z tymi samymi dniami poprzedniego."""
    now = today()
    if period not in PERIODS:
        start = date.fromisoformat(f"{period}-01")
        before, last, before_last = _month(start, 1), _month(start, -1) - timedelta(days=1), start - timedelta(days=1)
        return Span(start, last, before, before_last) if last <= now else Span(start, now, before, min(before + (now - start), before_last))
    if days := PERIODS[period]:
        start = now - timedelta(days=days - 1)
        return Span(start, now, start - timedelta(days=days), start - timedelta(days=1))
    start = _month(now, 11)
    return Span(start, now, _year_before(start), _year_before(now))


def months(conn: sqlite3.Connection) -> list[str]:
    """Miesiące, z których są jakieś dane, od najnowszego."""
    return [r[0] for r in conn.execute("SELECT DISTINCT substr(day, 1, 7) FROM daily_totals ORDER BY 1 DESC")]


def _dates(start: date, end: date) -> list[date]:
    return [start + timedelta(days=n) for n in range((end - start).days + 1)]


def _cleared(conn: sqlite3.Connection) -> dict | None:
    """Ostatnie czyszczenie statystyk, którego nie cofnięto."""
    r = conn.execute("SELECT MAX(at) AS at, date(MAX(at), 'localtime') AS day, SUM(plays) > 0 AS plays, SUM(downloads) > 0 AS downloads FROM stats_backup").fetchone()
    return {"at": r["at"], "day": r["day"], "plays": bool(r["plays"]), "downloads": bool(r["downloads"])} if r["at"] else None


def _daily(conn: sqlite3.Connection, start: date, end: date, cleared: dict | None) -> dict[str, dict]:
    """Dzień → wartości. Brak dnia albo None = brak danych: nie zbieraliśmy ich albo zostały wyczyszczone."""
    span = (start.isoformat(), end.isoformat())
    out = {r["day"]: {**{k: 0 for k in KINDS}, "new_accounts": r["new_accounts"], "active_accounts": r["active_accounts"]}
           for r in conn.execute("SELECT * FROM daily_totals WHERE day BETWEEN ? AND ?", span)}
    now = today().isoformat()
    if start.isoformat() <= now <= end.isoformat() and settings(conn)["enabled"]:
        out.setdefault(now, dict.fromkeys(KINDS + ACCOUNTS, 0))
    for r in conn.execute("SELECT day, SUM(plays) AS plays, SUM(demos) AS demos, SUM(downloads) AS downloads FROM daily_tracks "
                          "WHERE day BETWEEN ? AND ? GROUP BY day", span):
        if r["day"] in out:
            out[r["day"]].update({k: r[k] for k in KINDS})
    for day, values in out.items():
        for kind, counter in RESET.items():
            if cleared and cleared[counter] and day < cleared["day"]:
                values[kind] = None
    return out


def _sum(daily: dict[str, dict], days: list[date], kind: str) -> tuple[float | int | None, int]:
    """(wartość, z ilu dni). Aktywne konta to średnia dzienna: suma liczyłaby tę samą osobę wiele razy."""
    known = [v for d in days if (v := daily.get(d.isoformat(), {}).get(kind)) is not None]
    if not known:
        return None, 0
    return (round(sum(known) / len(known), 1) if kind == "active_accounts" else sum(known)), len(known)


def report(conn: sqlite3.Connection, period: str) -> dict:
    start, end, before, before_end = span(period)
    cleared = _cleared(conn)
    daily = {**_daily(conn, before, before_end, cleared), **_daily(conn, start, end, cleared)}
    now, earlier = _dates(start, end), _dates(before, before_end)
    if period != "12m":
        groups = [[d] for d in now]
    else:
        groups = [[d for d in now if (d.year, d.month) == (m.year, m.month)] for m in (_month(end, n) for n in range(11, -1, -1))]
    totals = {}
    for kind in KINDS + ACCOUNTS:
        value, have = _sum(daily, now, kind)
        previous, had = _sum(daily, earlier, kind)
        fair = have >= ENOUGH * len(now) and had >= ENOUGH * len(earlier)
        totals[kind] = {"value": value, "previous": previous if fair else None}
    since = conn.execute("SELECT MIN(day) FROM daily_totals").fetchone()[0] or (today().isoformat() if settings(conn)["enabled"] else None)
    return {
        "period": period, "from": start.isoformat(), "to": end.isoformat(), "since": since, "enabled": settings(conn)["enabled"], "months": months(conn),
        "days": len(now), "days_with_data": sum(d.isoformat() in daily for d in now),
        "cleared": cleared if cleared and cleared["day"] > start.isoformat() else None,
        "series": [{"from": g[0].isoformat(), "to": g[-1].isoformat(), "days_with_data": sum(d.isoformat() in daily for d in g), **{k: _sum(daily, g, k)[0] for k in KINDS + ACCOUNTS}} for g in groups],
        "totals": totals,
        "tracks": {k: tracks(conn, period, k, TOP) for k in ("plays", "downloads")},
        "artists": {k: _artists(conn, start, end, k) for k in ("plays", "downloads")},
    }


_FROM = ("FROM daily_tracks d LEFT JOIN tracks t ON t.id = d.track_id LEFT JOIN gone_tracks g ON g.id = d.track_id WHERE d.day BETWEEN ? AND ?")


def tracks(conn: sqlite3.Connection, period: str, kind: str, limit: int = -1) -> list[dict]:
    """Utwory według `kind` (plays | downloads). Usunięty z biblioteki zachowuje nazwę, ale ma available: false."""
    start, end = span(period)[:2]
    order = {"plays": "plays DESC, downloads DESC", "downloads": "downloads DESC, plays DESC"}[kind]
    having = f"SUM(d.{kind}) > 0" if limit > 0 else "SUM(d.plays) + SUM(d.downloads) > 0"
    rows = conn.execute(
        "SELECT d.track_id AS id, t.id IS NOT NULL AS available, COALESCE(t.title, g.title) AS title, COALESCE(t.artist, g.artist) AS artist, "
        f"SUM(d.plays) AS plays, SUM(d.demos) AS demos, SUM(d.downloads) AS downloads {_FROM} GROUP BY d.track_id HAVING {having} "
        f"ORDER BY {order}, d.track_id LIMIT ?", (start.isoformat(), end.isoformat(), limit))
    return [{**dict(r), "available": bool(r["available"])} for r in rows]


def _artists(conn: sqlite3.Connection, start: date, end: date, kind: str) -> list[dict]:
    assert kind in KINDS
    return [dict(r) for r in conn.execute(
        f"SELECT COALESCE(t.main_artist, t.artist, g.artist) AS name, SUM(d.{kind}) AS count, MAX(t.id) IS NOT NULL AS available {_FROM} "
        f"GROUP BY name HAVING count > 0 AND name IS NOT NULL AND name <> ? ORDER BY count DESC, name LIMIT {TOP}",
        (start.isoformat(), end.isoformat(), UNKNOWN_ARTIST))]


def days(conn: sqlite3.Connection, period: str) -> list[tuple[str, dict]]:
    """Dzień po dniu do arkusza, także przy dwunastu miesiącach; pusty słownik = brak danych."""
    start, end = span(period)[:2]
    daily = _daily(conn, start, end, _cleared(conn))
    return [(d.isoformat(), daily.get(d.isoformat(), {})) for d in _dates(start, end)]
