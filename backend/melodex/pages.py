"""Własne podstrony sklepu, np. regulamin i kontakt. Kontrakt: docs/API.md, „Własne podstrony”.

Treść to zwykły tekst z prostym formatowaniem. Serwer go nie zamienia na HTML: robi to strona, budując elementy (web/js/markup.js).
"""
from __future__ import annotations

import re
import sqlite3

from . import db
from .accounts import utcnow
from .home import clean_text
from .lists import Changed, Full

SETTING = "pages"
TITLE_MAX, SLUG_MAX, BODY_MAX, MAX_PAGES = 100, 60, 50_000, 50
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.ASCII)
COLUMNS = ("title", "slug", "body", "visible", "footer", "signup", "consent")


class Taken(Exception):
    """Ten adres ma już inna strona."""


def enabled(conn: sqlite3.Connection) -> bool:
    return bool(db.get_setting(conn, SETTING, {}).get("on", True))


def set_enabled(conn: sqlite3.Connection, on: bool) -> None:
    db.set_setting(conn, SETTING, {"on": on})


def out(row: sqlite3.Row) -> dict:
    return {**{k: row[k] for k in ("id", "slug", "title", "body", "updated_at", "version")}, **{k: bool(row[k]) for k in ("visible", "footer", "signup", "consent")}}


def everything(conn: sqlite3.Connection) -> list[dict]:
    return [out(r) for r in conn.execute("SELECT * FROM pages ORDER BY position, id")]


def links(conn: sqlite3.Connection) -> list[dict]:
    """Widoczne strony bez treści, do stopki i zakładania konta."""
    if not enabled(conn):
        return []
    return [{"slug": r["slug"], "title": r["title"], "footer": bool(r["footer"]), "signup": bool(r["signup"]), "consent": bool(r["consent"])}
            for r in conn.execute("SELECT slug, title, footer, signup, consent FROM pages WHERE visible ORDER BY position, id")]


def by_slug(conn: sqlite3.Connection, slug: str) -> dict | None:
    row = conn.execute("SELECT * FROM pages WHERE slug = ?", (slug,)).fetchone()
    return row and out(row)


def get(conn: sqlite3.Connection, page_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM pages WHERE id = ?", (page_id,)).fetchone()
    return row and out(row)


def checked(d: dict) -> dict:
    """ValueError z komunikatem dla administratora."""
    title = clean_text(d["title"], "Tytuł", TITLE_MAX).replace("\n", " ")
    if not title:
        raise ValueError("Tytuł nie może być pusty")
    if len(d["slug"]) > SLUG_MAX or not SLUG.fullmatch(d["slug"]):
        raise ValueError(f"Adres może mieć małe litery bez polskich znaków, cyfry i myślniki, najwyżej {SLUG_MAX} znaków")
    body = clean_text(d["body"], "Treść", BODY_MAX)
    if d["visible"] and not body:
        raise ValueError("Treść jest pusta. Napisz ją, zanim pokażesz stronę")
    return {**d, "title": title, "body": body}


def save(conn: sqlite3.Connection, page_id: int | None, d: dict, renew: bool = True) -> int | None:
    """Nowa strona (page_id None) staje na końcu. None, gdy strony już nie ma. `d` z checked(). `renew`: nowa treść wymaga ponownej zgody."""
    from . import consents  # korzysta z tego modułu

    cells = [d[c] for c in COLUMNS]
    try:
        with db.transaction(conn):
            if page_id is not None:
                changed = conn.execute(f"UPDATE pages SET {', '.join(f'{c} = ?' for c in COLUMNS)}, updated_at = ? WHERE id = ?", (*cells, utcnow(), page_id)).rowcount
                if not changed:
                    return None
                consents.track(conn, page_id, renew)
                return page_id
            count, last = conn.execute("SELECT COUNT(*), COALESCE(MAX(position), 0) FROM pages").fetchone()
            if count >= MAX_PAGES:
                raise Full(f"Możesz mieć najwyżej {MAX_PAGES} stron")
            made = conn.execute(f"INSERT INTO pages({', '.join(COLUMNS)}, position, updated_at) VALUES({', '.join('?' * len(COLUMNS))}, ?, ?)",
                                (*cells, last + 1, utcnow())).lastrowid
            consents.track(conn, made, renew)
            return made
    except sqlite3.IntegrityError as exc:
        raise Taken() from exc


def delete(conn: sqlite3.Connection, page_id: int) -> bool:
    return conn.execute("DELETE FROM pages WHERE id = ?", (page_id,)).rowcount > 0


def order(conn: sqlite3.Connection, ids: list[int]) -> None:
    with db.transaction(conn):
        if sorted(ids) != [r[0] for r in conn.execute("SELECT id FROM pages ORDER BY id")]:
            raise Changed("Strony zmieniły się w międzyczasie. Odśwież je i spróbuj ponownie.")
        conn.executemany("UPDATE pages SET position = ? WHERE id = ?", [(n, i) for n, i in enumerate(ids, 1)])
