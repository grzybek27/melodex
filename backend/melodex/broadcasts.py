"""Wiadomości administratora do klientów, pod dzwonkiem. Kontrakt: docs/API.md, „Wiadomości”.

Odbiorcy są ustalani w chwili wysłania: konto założone albo dopisane do grupy później wiadomości nie dostaje.
Na to, co ma widzieć każdy nowy klient, jest ogłoszenie (home.py).
"""
from __future__ import annotations

import sqlite3

from . import db, groups, inbox
from .accounts import utcnow
from .home import LINK, LINK_MAX, clean_text

SETTING = "broadcasts"
TITLE_MAX, TEXT_MAX = 100, 1000


class No(Exception):
    """Odmowa; `args[0]` to powód dla człowieka."""


def enabled(conn: sqlite3.Connection) -> bool:
    return bool(db.get_setting(conn, SETTING, {}).get("on", True))


def _key(broadcast_id: int) -> str:
    return f"broadcast:{broadcast_id}"


def audience(conn: sqlite3.Connection, group_id: int | None) -> list[int]:
    """Klienci (bez administratorów i zablokowanych): wszyscy albo z jednej grupy."""
    if group_id is not None and groups.get(conn, group_id) is None:
        raise No(groups.GONE)
    return [r["id"] for r in conn.execute("SELECT id FROM users WHERE role = 'user' AND NOT blocked AND (?1 IS NULL OR group_id = ?1)", (group_id,))]


def send(conn: sqlite3.Connection, title: str, text: str, link: str, group_id: int | None) -> sqlite3.Row:
    title, text, link = " ".join(clean_text(title, "Tytuł", TITLE_MAX).split()), clean_text(text, "Treść", TEXT_MAX), clean_text(link, "Link", LINK_MAX)
    if not title or not text:
        raise ValueError("Wpisz treść" if title else "Wpisz tytuł")
    if link and not LINK.fullmatch(link):
        raise ValueError("Link musi zaczynać się od https:// albo od #/ (miejsce w sklepie)")
    with db.transaction(conn):
        if not enabled(conn):
            raise No("Wiadomości do klientów są wyłączone")
        if not inbox.rings(conn, "broadcast"):
            raise No("Dzwonek nie pokazuje teraz tych wiadomości, więc nikt by jej nie zobaczył. Najpierw go włącz.")
        to = audience(conn, group_id)
        if not to:
            raise No("Nie ma do kogo wysłać tej wiadomości")
        name = groups.get(conn, group_id)["name"] if group_id is not None else None
        new_id = conn.execute("INSERT INTO broadcasts(title, text, link, audience, count, sent_at) VALUES(?, ?, ?, ?, ?, ?)", (title, text, link, name, len(to), utcnow())).lastrowid
        inbox.post(conn, to, "broadcast", {"title": title, "text": text, "link": link or None}, _key(new_id))
        return conn.execute("SELECT * FROM broadcasts WHERE id = ?", (new_id,)).fetchone()


def state(row: sqlite3.Row) -> str:
    if row["withdrawn_at"]:
        return "withdrawn"
    return "expired" if row["sent_at"] < inbox.oldest() else "sent"


def page(conn: sqlite3.Connection, limit: int, offset: int) -> tuple[int, list[sqlite3.Row]]:
    return (conn.execute("SELECT COUNT(*) FROM broadcasts").fetchone()[0],
            conn.execute("SELECT * FROM broadcasts ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall())


def withdraw(conn: sqlite3.Connection, broadcast_id: int) -> bool:
    """Znika wszystkim spod dzwonka; na liście wysłanych zostaje jako cofnięta."""
    with db.transaction(conn):
        if not conn.execute("UPDATE broadcasts SET withdrawn_at = COALESCE(withdrawn_at, ?) WHERE id = ?", (utcnow(), broadcast_id)).rowcount:
            return False
        inbox.withdraw(conn, _key(broadcast_id))
        return True
