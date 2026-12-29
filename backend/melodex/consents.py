"""Zgody na regulamin i inne własne podstrony (pages.py). Kontrakt: docs/API.md, „Zgody”.

Każda zmiana treści strony, która wymaga zgody, dostaje numer wersji, a jej tekst zostaje w `page_versions`. Zgoda zapisuje numer i datę, więc zawsze
da się sprawdzić, na co dokładnie ktoś się zgodził. `pages.required` to najstarsza wersja, przy której zgoda nadal się liczy:
drobna poprawka może jej nie podnosić, a wtedy nikt nie jest pytany ponownie.
Administrator zgody nie potrzebuje, bo sam ustala treść.
"""
from __future__ import annotations

import sqlite3

from . import db, pages
from .accounts import utcnow

CHANGED = "Treść do akceptacji właśnie się zmieniła. Odśwież stronę i przeczytaj ją jeszcze raz."
_ACTIVE = "p.visible AND p.consent AND p.version > 0"


class Missing(Exception):
    """Brakuje zgody albo dotyczy nieaktualnej wersji."""


def track(conn: sqlite3.Connection, page_id: int, renew: bool) -> None:
    """Po zapisie strony, w tej samej transakcji: nowy tekst dostaje nową wersję."""
    p = conn.execute("SELECT * FROM pages WHERE id = ?", (page_id,)).fetchone()
    if not (p["visible"] and p["consent"]):
        return
    last = conn.execute("SELECT body FROM page_versions WHERE page_id = ? AND version = ?", (page_id, p["version"])).fetchone()
    if last and last["body"] == p["body"]:
        return
    version = p["version"] + 1
    conn.execute("INSERT INTO page_versions(page_id, version, title, body, created_at) VALUES(?, ?, ?, ?, ?)", (page_id, version, p["title"], p["body"], utcnow()))
    conn.execute("UPDATE pages SET version = ?, required = ? WHERE id = ?", (version, version if renew or not last else p["required"], page_id))


def wanted(conn: sqlite3.Connection) -> list[dict]:
    """Na co trzeba się zgodzić przy zakładaniu konta."""
    if not pages.enabled(conn):
        return []
    return [dict(r) for r in conn.execute(f"SELECT id, slug, title, version FROM pages p WHERE {_ACTIVE} ORDER BY position, id")]


def due(conn: sqlite3.Connection, user: sqlite3.Row) -> list[dict]:
    """Czego ta osoba jeszcze nie zaakceptowała. `again`: zgodziła się na starszą wersję."""
    if user["role"] == "admin" or user["id"] < 0 or not pages.enabled(conn):   # ujemny numer: podgląd jako klient
        return []
    rows = conn.execute(f"""SELECT p.id, p.slug, p.title, p.version, p.required, COALESCE((SELECT MAX(c.version) FROM consents c WHERE c.user_id = ? AND c.page_id = p.id), 0) AS had
                            FROM pages p WHERE {_ACTIVE} ORDER BY p.position, p.id""", (user["id"],))
    return [{**{k: r[k] for k in ("id", "slug", "title", "version")}, "again": r["had"] > 0} for r in rows if r["had"] < r["required"]]


def check(needed: list[dict], accepted: list[tuple[int, int]]) -> None:
    given = set(accepted)
    if any((p["id"], p["version"]) not in given for p in needed):
        raise Missing()


def store(conn: sqlite3.Connection, user_id: int, needed: list[dict]) -> None:
    at = utcnow()
    conn.executemany("INSERT OR IGNORE INTO consents(user_id, page_id, version, title, at) VALUES(?, ?, ?, ?, ?)", [(user_id, p["id"], p["version"], p["title"], at) for p in needed])


def accept(conn: sqlite3.Connection, user: sqlite3.Row, accepted: list[tuple[int, int]]) -> None:
    with db.transaction(conn):
        needed = due(conn, user)
        check(needed, accepted)
        store(conn, user["id"], needed)


def of_user(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """Od najnowszej. Zostają także po usunięciu strony."""
    return [dict(r) for r in conn.execute("SELECT page_id, title, version, at FROM consents WHERE user_id = ? ORDER BY at DESC, page_id, version DESC", (user_id,))]


def versions(conn: sqlite3.Connection, page_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute("""SELECT v.version, v.title, v.body, v.created_at,
                                                    (SELECT COUNT(*) FROM consents c WHERE c.page_id = v.page_id AND c.version = v.version) AS accepted
                                             FROM page_versions v WHERE v.page_id = ? ORDER BY v.version DESC""", (page_id,))]


def text_of(conn: sqlite3.Connection, user_id: int, page_id: int, version: int) -> dict | None:
    """Treść, na którą ta osoba się zgodziła."""
    row = conn.execute("""SELECT v.version, v.title, v.body, c.at FROM page_versions v JOIN consents c ON c.page_id = v.page_id AND c.version = v.version
                          WHERE c.user_id = ? AND v.page_id = ? AND v.version = ?""", (user_id, page_id, version)).fetchone()
    return row and dict(row)


def progress(conn: sqlite3.Connection) -> dict[int, dict]:
    """Strona → ile kont ma ważną zgodę i ile powinno ją mieć (bez administratorów i zablokowanych)."""
    who = "u.role != 'admin' AND NOT u.blocked"
    total = conn.execute(f"SELECT COUNT(*) FROM users u WHERE {who}").fetchone()[0]
    return {r["id"]: {"accepted": r["n"], "accounts": total} for r in conn.execute(
        f"""SELECT p.id, (SELECT COUNT(DISTINCT c.user_id) FROM consents c JOIN users u ON u.id = c.user_id WHERE c.page_id = p.id AND c.version >= p.required AND {who}) AS n
            FROM pages p WHERE p.version > 0""")}
