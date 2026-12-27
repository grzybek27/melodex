"""Personalizacja: układ strony głównej, ulubione gatunki, wielkość kafli i strona startowa wybrane przez klienta. Kontrakt: docs/KONTA.md.

Administrator decyduje w ustawieniu `personal`, co wolno zmieniać. Wyłączenie niczego nie kasuje: wybory czekają, a strona wygląda jak w sklepie.
"""
from __future__ import annotations

import json
import sqlite3

from . import categories, db, home, packs
from .accounts import utcnow

SETTING = "personal"
SWITCHES = ("on", "layout", "genres", "followed", "tiles", "start", "hint")
TILES = ("small", "normal", "large")
STARTS = ("home", "foryou", "favorites", "lists", "new", "genres", "artists")
GENRES_MAX = 20
SHELF = 12
EMPTY = {"sections": None, "genres": [], "tiles": "normal", "start": "home"}


class Off(Exception):
    """Administrator wyłączył tę możliwość."""


# --- włączniki ------------------------------------------------------------------

def settings(conn: sqlite3.Connection) -> dict[str, bool]:
    saved = db.get_setting(conn, SETTING, {})
    return {k: bool(saved.get(k, True)) for k in SWITCHES}


def save_settings(conn: sqlite3.Connection, changes: dict[str, bool]) -> dict[str, bool]:
    with db.transaction(conn):
        db.set_setting(conn, SETTING, {**settings(conn), **changes})
        return settings(conn)


def options(conn: sqlite3.Connection) -> dict[str, bool]:
    """Co klient może teraz zmienić. Półkę obserwowanych włącza się w układzie strony, więc bez niego nie ma jak."""
    s = settings(conn)
    out = {k: s["on"] and s[k] for k in ("layout", "genres", "followed", "tiles", "start")}
    out["followed"] = out["followed"] and out["layout"]
    return out


# --- wybory jednej osoby ----------------------------------------------------------

def load(conn: sqlite3.Connection, user_id: int) -> dict:
    """Zapisane wybory, także te, których administrator teraz nie pozwala zmieniać."""
    row = conn.execute("SELECT sections, genres, tiles, start FROM user_prefs WHERE user_id = ?", (user_id,)).fetchone()
    if row is None:
        return dict(EMPTY)
    return {"sections": json.loads(row["sections"]) if row["sections"] else None, "genres": json.loads(row["genres"]), "tiles": row["tiles"], "start": row["start"]}


def genres(conn: sqlite3.Connection, user_id: int) -> list[str]:
    return load(conn, user_id)["genres"] if options(conn)["genres"] else []


def look(conn: sqlite3.Connection, user_id: int) -> dict[str, str]:
    """To, czego strona potrzebuje od razu po otwarciu."""
    may, mine = options(conn), load(conn, user_id)
    return {k: mine[k] if may[k] else EMPTY[k] for k in ("tiles", "start")}


def layout(conn: sqlite3.Connection, user_id: int, shop: list[dict]) -> list[dict]:
    """Sekcje, które ta osoba może mieć na stronie głównej, w jej kolejności. `shop`: układ sklepu (home.load).

    Sekcja wyłączona w sklepie jest niedostępna, poza dwiema osobistymi. Sekcja dodana w sklepie po zapisie układu staje na końcu.
    """
    may, mine = options(conn), load(conn, user_id)
    out = [dict(s) for s in shop if s["on"] and (s["id"] != "mygenres" or may["genres"]) and (s["id"] != "packs" or packs.available(conn))]
    for key, on in (("followed", False), ("mygenres", bool(mine["genres"]))):
        if may["genres" if key == "mygenres" else "followed"] and all(s["id"] != key for s in out):
            at = next((i + 1 for i, s in enumerate(out) if s["id"] == "foryou"), len(out))
            out.insert(at, {"id": key, "on": on})
    if may["layout"] and mine["sections"]:
        default = {s["id"]: s for s in out}
        saved = [s for s in mine["sections"] if s["id"] in default]
        known = {s["id"] for s in saved}
        out = saved + [s for s in out if s["id"] not in known]
    return out


def view(conn: sqlite3.Connection, user_id: int) -> dict:
    mine, shop = load(conn, user_id), home.load(conn)
    return {"options": options(conn), "sections": layout(conn, user_id, shop["sections"]), "custom": mine["sections"] is not None, "picked_title": shop["title"],
            "genres": mine["genres"], "tiles": mine["tiles"], "start": mine["start"]}


def save(conn: sqlite3.Connection, user_id: int, changes: dict) -> None:
    """`changes`: podzbiór sections, genres, tiles, start. Off, gdy administrator wyłączył choć jedną z tych rzeczy; wtedy nie zmienia się nic."""
    with db.transaction(conn):
        may, mine = options(conn), load(conn, user_id)
        if any(not may[k if k != "sections" else "layout"] for k in changes):
            raise Off()
        if changes.get("sections") is not None:
            changes["sections"] = _sections(conn, user_id, changes["sections"], mine["sections"] or [])
        if "genres" in changes:
            _check_genres(conn, changes["genres"], mine["genres"])
        _write(conn, user_id, {**mine, **changes})


def _sections(conn: sqlite3.Connection, user_id: int, sections: list[dict], before: list[dict]) -> list[dict]:
    ids = [s["id"] for s in sections]
    if len(set(ids)) != len(ids) or not set(ids) <= {s["id"] for s in layout(conn, user_id, home.load(conn)["sections"])}:
        raise ValueError("Sekcje w sklepie właśnie się zmieniły. Odśwież stronę i spróbuj ponownie")
    # Sekcja schowana teraz przez sklep zachowuje wybór tej osoby na później.
    return sections + [s for s in before if s["id"] not in ids and s["id"] in home.SECTIONS]


def _check_genres(conn: sqlite3.Connection, chosen: list[str], before: list[str]) -> None:
    if len(chosen) > GENRES_MAX:
        raise ValueError(f"Możesz wybrać najwyżej {GENRES_MAX} gatunków")
    if len(set(chosen)) != len(chosen):
        raise ValueError("Gatunek może być na liście tylko raz")
    for name in chosen:  # wybrany wcześniej zostaje, nawet gdy jego plików chwilowo nie ma
        if name not in before and not (categories.has_name(name) and conn.execute("SELECT 1 FROM tracks WHERE genre = ? LIMIT 1", (name,)).fetchone()):
            raise ValueError("W bibliotece nie ma takiego gatunku")


def _write(conn: sqlite3.Connection, user_id: int, p: dict) -> None:
    sections = [{"id": s["id"], "on": s["on"]} for s in p["sections"]] if p["sections"] is not None else None
    conn.execute("INSERT OR REPLACE INTO user_prefs(user_id, sections, genres, tiles, start, updated_at) VALUES(?, ?, ?, ?, ?, ?)",
                 (user_id, json.dumps(sections) if sections is not None else None, json.dumps(p["genres"], ensure_ascii=False), p["tiles"], p["start"], utcnow()))


def reset(conn: sqlite3.Connection, user_id: int) -> None:
    """Jak w sklepie. Wiersz zostaje, żeby zachęta nie wróciła."""
    _write(conn, user_id, EMPTY)


# --- zachęta i półka --------------------------------------------------------------

def hint(conn: sqlite3.Connection, user_id: int) -> bool:
    """Tylko dla osoby, która jeszcze nic nie wybrała ani nie zamknęła zachęty."""
    return settings(conn)["hint"] and any(options(conn).values()) and conn.execute("SELECT 1 FROM user_prefs WHERE user_id = ?", (user_id,)).fetchone() is None


def close_hint(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute("INSERT OR IGNORE INTO user_prefs(user_id, updated_at) VALUES(?, ?)", (user_id, utcnow()))


def newest(conn: sqlite3.Connection, user_id: int, limit: int) -> list[sqlite3.Row]:
    """Najnowsze z wybranych gatunków, na zmianę z każdego, żeby jeden duży nie zajął całej półki."""
    chosen = genres(conn, user_id)
    if not chosen:
        return []
    return conn.execute(
        "SELECT t.* FROM tracks t JOIN (SELECT id, ROW_NUMBER() OVER (PARTITION BY genre ORDER BY added_at DESC, id DESC) AS turn FROM tracks "
        "WHERE genre IN (SELECT value FROM json_each(?))) n ON n.id = t.id ORDER BY n.turn, t.added_at DESC, t.id DESC LIMIT ?",
        (json.dumps(chosen), limit)).fetchall()
