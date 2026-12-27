"""Czego szukają klienci: wyszukiwania, które nic nie znalazły. Kontrakt: docs/API.md, „Czego szukają klienci”.

W bazie jest tylko fraza, dzień i liczba. Nie ma i nie może tu być konta, adresu IP, sesji ani godziny.
Zgłasza strona, gdy ktoś skończył pisać, a serwer sam sprawdza, że wyników nie ma.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import timedelta

from . import db, processing, search, trends

FEATURE = "missing-searches"
PERIODS = {"7": 7, "30": 30, "90": 90, "365": 365}
KEEP_DAYS = 365
LENGTH = (2, 80)
ROWS_MAX, NEW_A_DAY = 5000, 300     # także po zalaniu śmieciami tabela zostaje mała, a jeden dzień nie wypycha reszty
# Numer telefonu albo inny długi numer, adres e-mail, link: to nie są tytuły, a mogą kogoś wskazać.
_PRIVATE = re.compile(r"@|://|\bwww\.|(?:\d[\s().+/-]*){7,}", re.I)
_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")


def enabled(conn: sqlite3.Connection) -> bool:
    return db.get_setting(conn, "missing", {}).get("enabled", True)


def set_enabled(conn: sqlite3.Connection, on: bool) -> None:
    with db.transaction(conn):
        db.set_setting(conn, "missing", {"enabled": on})


def features(conn: sqlite3.Connection, admin: bool) -> list[str]:
    """Podpowiedź dla strony, czy w ogóle zgłaszać; i tak pilnuje tego `record`."""
    return [FEATURE] if not admin and enabled(conn) else []


def phrase(q: str) -> str | None:
    """Fraza w postaci do zapisania albo None, gdy to nie jest zwykłe szukanie utworu."""
    text = " ".join(_CONTROL.sub("", re.sub(r'["„”“]', " ", q)).lower().split())
    if not LENGTH[0] <= len(text) <= LENGTH[1] or _PRIVATE.search(text) or not any(c.isalpha() for c in text):
        return None
    query = search.parse(text)
    return None if query.filters or query.incomplete or query.matches_nothing else text


def found(conn: sqlite3.Connection, text: str) -> int:
    """Ile utworów daje dziś ta fraza w zwykłej wyszukiwarce."""
    on = processing.features(conn)
    return search.Search(search.parse(text, on["content"], on["bpm"]), [], []).total(conn)


def record(conn: sqlite3.Connection, q: str) -> bool:
    """Dolicza zapytanie bez wyników. Kto pyta, sprawdza trasa; tu ta wiadomość nie dochodzi."""
    if not enabled(conn) or (text := phrase(q)) is None or found(conn, text):
        return False
    day = trends.today().isoformat()
    with db.transaction(conn):
        if conn.execute("UPDATE missing_searches SET count = count + 1 WHERE phrase = ? AND day = ?", (text, day)).rowcount:
            return True
        if conn.execute("SELECT COUNT(*) FROM missing_searches WHERE day = ?", (day,)).fetchone()[0] >= NEW_A_DAY:
            return False
        conn.execute("INSERT INTO missing_searches(phrase, day, count) VALUES(?, ?, 1)", (text, day))
        # Ponad limit najpierw znikają najstarsze jednorazowe.
        conn.execute("DELETE FROM missing_searches WHERE (phrase, day) IN (SELECT phrase, day FROM missing_searches ORDER BY count > 1, day LIMIT "
                     "max(0, (SELECT COUNT(*) FROM missing_searches) - ?))", (ROWS_MAX,))
        return True


def _since(days: int) -> str:
    return (trends.today() - timedelta(days=days - 1)).isoformat()


def prune(conn: sqlite3.Connection) -> None:
    """Raz na jakiś czas z trends.tick, w jego transakcji."""
    conn.execute("DELETE FROM missing_searches WHERE day < ?", (_since(KEEP_DAYS),))


def page(conn: sqlite3.Connection, period: str, limit: int, offset: int) -> tuple[int, list[dict]]:
    since = _since(PERIODS[period])
    total = conn.execute("SELECT COUNT(DISTINCT phrase) FROM missing_searches WHERE day >= ?", (since,)).fetchone()[0]
    rows = conn.execute("SELECT phrase, SUM(count) AS count, MAX(day) AS last FROM missing_searches WHERE day >= ? GROUP BY phrase "
                        "ORDER BY SUM(count) DESC, MAX(day) DESC, phrase LIMIT ? OFFSET ?", (since, limit, offset)).fetchall()
    return total, [{**dict(r), "found": found(conn, r["phrase"])} for r in rows]


def delete(conn: sqlite3.Connection, text: str | None) -> int:
    """Jedna fraza z całego czasu albo wszystko (None)."""
    with db.transaction(conn):
        return conn.execute("DELETE FROM missing_searches WHERE ? IS NULL OR phrase = ?", (text, text)).rowcount
