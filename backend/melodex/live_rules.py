"""Warunki listy, która sama się uzupełnia, i utwory, które je spełniają. Kontrakt: docs/KONTA.md.

Szuka ta sama wyszukiwarka co w katalogu (search.py, categories.py), więc warunki nie sięgają do niczyich ulubionych ani ocen.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time

from . import categories, labels, search, visibility

SORTS = {
    "new": "t.added_at DESC, t.id DESC",
    "title": "t.sort_title, t.id",
    "artist": "t.sort_artist, t.sort_title, t.id",
    "popular": "t.downloads DESC, t.plays DESC, t.id DESC",
}
LIMIT_MAX = 500
# Menu z listami wczytuje się na każdej stronie, a liczenie warunków kosztuje, więc skrót (liczba, czas, okładki) chwilę pamiętamy.
CACHE_SECONDS, CACHE_MAX = 60, 1000
_cache: dict[tuple, tuple[float, dict]] = {}


def pack(rule: dict) -> str:
    return json.dumps({k: rule[k] for k in ("q", "category", "sort", "limit")}, ensure_ascii=False)


def of_list(conn: sqlite3.Connection, list_id: int) -> dict | None:
    """Warunki listy; None dla zwykłej."""
    row = conn.execute("SELECT rule FROM lists WHERE id = ?", (list_id,)).fetchone()
    return json.loads(row["rule"]) if row and row["rule"] else None


def category_name(conn: sqlite3.Connection, cat_id: str) -> str | None:
    """Nazwa do opisu warunków; None, gdy w bibliotece nie ma już takiej kategorii."""
    if cat_id in categories.SMART_BY_ID:
        return categories.SMART_BY_ID[cat_id].name
    kind, _, value = cat_id.partition(":")
    if kind == "folder":
        folders = conn.execute("SELECT DISTINCT folder FROM tracks WHERE folder IS NOT NULL")
        return next((os.path.basename(f) for (f,) in folders if categories.folder_id(f) == cat_id), None)
    if kind == "label":
        return labels.name_of(conn, value)
    if kind == "genre":
        return value if conn.execute("SELECT 1 FROM tracks WHERE genre = ? LIMIT 1", (value,)).fetchone() else None
    return f"Lata {value}." if kind == "decade" and value.isascii() and value.isdigit() and len(value) == 4 else None


def check(conn: sqlite3.Connection, rule: dict, before: dict | None = None) -> dict:
    """Warunki gotowe do zapisu albo ValueError. Kategoria wybrana wcześniej zostaje, nawet gdy jej plików chwilowo nie ma."""
    rule = {**rule, "q": " ".join(rule["q"].split()), "category": rule["category"] or None}
    if rule["q"] and not search.parse(rule["q"]).groups:
        raise ValueError("Z tego tekstu nie da się ułożyć warunków. Wpisz słowa albo filtr, na przykład rok:2020")
    if rule["category"] and rule["category"] != (before or {}).get("category") and category_name(conn, rule["category"]) is None:
        raise ValueError("Tej kategorii nie ma już w katalogu. Wybierz inną")
    return rule


def _search(conn: sqlite3.Connection, rule: dict) -> search.Search | None:
    where, params = [], []
    if rule["category"]:
        try:
            condition, params, _, _ = categories.resolve(conn, rule["category"])
        except categories.UnknownCategory:
            return None
        where = [f"({condition})"]
    query = search.parse(rule["q"])
    return None if rule["q"] and not query.groups else search.Search(query, where, params)


def track_ids(conn: sqlite3.Connection, rule: dict, limit: int | None = None) -> list[int]:
    found = _search(conn, rule)
    return found.by_column(conn, SORTS[rule["sort"]], min(rule["limit"], limit or LIMIT_MAX), 0) if found else []


def total(conn: sqlite3.Connection, rule: dict) -> int:
    """Wszystkie pasujące, także te ponad limit listy."""
    found = _search(conn, rule)
    return found.total(conn) if found else 0


def added_after(conn: sqlite3.Connection, rule: dict, after: str) -> list[int]:
    """Pasujące dodane po podanej chwili, najnowsze pierwsze."""
    found = _search(conn, rule)
    first = conn.execute("SELECT MIN(id) FROM tracks WHERE added_at > ?", (after,)).fetchone()[0]
    if found is None or first is None:
        return []
    # Bez tego numeru indeks oddawałby po kolei wszystkie pasujące utwory z całej biblioteki, a nowych jest zwykle garść.
    found.where += ["t.added_at > ?", f"{'search_fts.rowid' if found.positive else 't.id'} >= ?"]
    found.params += [after, first]
    return found.by_column(conn, SORTS["new"], -1, 0)


def digest(conn: sqlite3.Connection, ids: list[int]) -> dict:
    """Pola ListSummary, które zależą od utworów."""
    rows = conn.execute("SELECT t.id, t.duration, t.has_cover FROM json_each(?) j JOIN tracks t ON t.id = j.value ORDER BY j.key", (json.dumps(ids),)).fetchall()
    return {"track_count": len(rows), "total_duration": round(sum(r["duration"] or 0 for r in rows), 1),
            "cover_track_ids": [r["id"] for r in rows if r["has_cover"]][:4]}


def _library(conn: sqlite3.Connection) -> tuple:
    """Zmienia się po dodaniu, usunięciu, ukryciu i pokazaniu utworu oraz po zmianie etykiet. Administrator i słuchacz mają osobne wpisy."""
    return (conn.execute("PRAGMA database_list").fetchone()["file"], *conn.execute("SELECT COUNT(*), MAX(id) FROM tracks").fetchone(), visibility.stamp(conn), *labels.stamp(conn))


def fill(conn: sqlite3.Connection, viewer: int | None, rows: list[sqlite3.Row], out: list[dict]) -> list[dict]:
    """Uzupełnia ListSummary list z warunkami. `rows`: wiersze `lists` w tej samej kolejności co `out`. Same warunki widzi tylko właściciel."""
    live = [(r, s) for r, s in zip(rows, out) if r["rule"]]
    library = _library(conn) if live else ()
    for row, summary in live:
        rule, key, now = json.loads(row["rule"]), (*library, row["rule"]), time.monotonic()
        kept = _cache.get(key)
        if kept is None or len(rows) == 1 or kept[0] < now:  # otwierana lista zawsze liczona od nowa, żeby zgadzała się z utworami
            if len(_cache) >= CACHE_MAX:
                _cache.clear()
            kept = _cache[key] = (now + CACHE_SECONDS, digest(conn, track_ids(conn, rule)))
        summary.update(kept[1], live=True)
        if row["owner_id"] == viewer:
            summary["rule"] = describe(conn, rule)
    return out


def describe(conn: sqlite3.Connection, rule: dict) -> dict:
    return {**rule, "category_name": category_name(conn, rule["category"]) if rule["category"] else None}


def items(conn: sqlite3.Connection, rule: dict) -> list[sqlite3.Row]:
    """W kształcie lists.items(); id pozycji to id utworu, bo pozycji w bazie nie ma."""
    return conn.execute(
        "SELECT t.id AS item_id, t.id AS track_id, t.added_at, NULL AS author_id, NULL AS author_name, t.title, t.artist, NULL AS note, NULL AS semitones "
        "FROM json_each(?) j JOIN tracks t ON t.id = j.value ORDER BY j.key", (json.dumps(track_ids(conn, rule)),)).fetchall()
