"""Oceny i komentarze. Średnie ocen w tabeli tracks liczą wyzwalacze (db.py). Kontrakt: docs/KONTA.md."""
from __future__ import annotations

import re
import sqlite3
import unicodedata

from . import accounts, db

TEXT_MAX, MAX_COMMENTS = 1000, 5000


def comments_on(conn: sqlite3.Connection) -> bool:
    return bool(db.get_setting(conn, "accounts", {}).get("comments", True))


# --- oceny ----------------------------------------------------------------------

def rate(conn: sqlite3.Connection, user_id: int, track_id: int, value: int | None) -> dict | None:
    """`value`: 1-5 albo None, czyli usunięcie. Zwraca nowy stan utworu; None, gdy go nie ma."""
    with db.transaction(conn):
        if value is None:
            conn.execute("DELETE FROM ratings WHERE user_id = ? AND track_id = ?", (user_id, track_id))
        else:
            conn.execute("INSERT INTO ratings(user_id, track_id, value) SELECT ?, id, ? FROM tracks WHERE id = ? "
                         "ON CONFLICT(user_id, track_id) DO UPDATE SET value = excluded.value", (user_id, value, track_id))
        r = conn.execute("SELECT rating_avg, rating_count FROM tracks WHERE id = ?", (track_id,)).fetchone()
        return r and {"average": round(r["rating_avg"], 2) if r["rating_count"] else None, "count": r["rating_count"]}


# --- komentarze -----------------------------------------------------------------

def clean_text(text: str) -> str | None:
    """Tekst z zachowanymi wierszami; None, gdy jest pusty, za długi albo ma znaki sterujące lub odwracające kierunek pisma."""
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    lines = [accounts.clean(line) for line in text.split("\n")]
    if None in lines:
        return None
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return text if 1 <= len(text) <= TEXT_MAX else None


# Komentarze zablokowanych kont są ukryte wszędzie.
_SELECT = ("SELECT c.*, u.name AS author_name, u.avatar, l.owner_id AS list_owner, l.name AS list_name, l.visibility, l.share_token, "
           "EXISTS (SELECT 1 FROM comment_reports r WHERE r.comment_id = c.id AND r.user_id = :viewer) AS reported "
           "FROM comments c JOIN users u ON u.id = c.user_id AND u.blocked = 0 LEFT JOIN lists l ON l.id = c.list_id ")


def page(conn: sqlite3.Connection, column: str, target: int, viewer: int | None, limit: int, offset: int) -> tuple[int, list[sqlite3.Row]]:
    """`column`: track_id | list_id. Najnowsze pierwsze."""
    params = {"target": target, "viewer": viewer, "limit": limit, "offset": offset}
    total = conn.execute(f"SELECT COUNT(*) FROM comments c JOIN users u ON u.id = c.user_id AND u.blocked = 0 WHERE c.{column} = ?",
                         (target,)).fetchone()[0]
    return total, conn.execute(f"{_SELECT} WHERE c.{column} = :target ORDER BY c.id DESC LIMIT :limit OFFSET :offset", params).fetchall()


def get(conn: sqlite3.Connection, comment_id: int, viewer: int | None) -> sqlite3.Row | None:
    return conn.execute(f"{_SELECT} WHERE c.id = :id", {"id": comment_id, "viewer": viewer}).fetchone()


def add(conn: sqlite3.Connection, column: str, target: int, user_id: int, text: str) -> int | None:
    """Id komentarza; None, gdy konto ma już MAX_COMMENTS."""
    with db.transaction(conn):
        if conn.execute("SELECT COUNT(*) FROM comments WHERE user_id = ?", (user_id,)).fetchone()[0] >= MAX_COMMENTS:
            return None
        return conn.execute(f"INSERT INTO comments(user_id, {column}, text, created_at) VALUES(?, ?, ?, ?)",
                            (user_id, target, text, accounts.utcnow())).lastrowid


def excerpt(text: str, limit: int = 80) -> str:
    """Początek komentarza w jednym wierszu, do dziennika zmian."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def delete(conn: sqlite3.Connection, comment_id: int) -> None:
    conn.execute("DELETE FROM comments WHERE id = ?", (comment_id,))


def report(conn: sqlite3.Connection, comment_id: int, user_id: int) -> None:
    conn.execute("INSERT OR IGNORE INTO comment_reports(comment_id, user_id) SELECT id, ? FROM comments WHERE id = ?", (user_id, comment_id))


def dismiss(conn: sqlite3.Connection, comment_id: int) -> None:
    conn.execute("DELETE FROM comment_reports WHERE comment_id = ?", (comment_id,))


def reported(conn: sqlite3.Connection, viewer: int | None, limit: int, offset: int) -> tuple[int, list[sqlite3.Row]]:
    """Najwięcej zgłoszeń pierwsze; wiersze mają też `reports` i `track_title` (NULL, gdy pytający nie widzi ukrytego utworu)."""
    total = conn.execute("SELECT COUNT(DISTINCT c.id) FROM comment_reports r JOIN comments c ON c.id = r.comment_id "
                         "JOIN users u ON u.id = c.user_id AND u.blocked = 0").fetchone()[0]
    return total, conn.execute(
        "SELECT x.*, n.reports, COALESCE(t.title, g.title) AS track_title FROM (SELECT comment_id, COUNT(*) AS reports FROM comment_reports "
        f"GROUP BY comment_id) n JOIN ({_SELECT}) x ON x.id = n.comment_id LEFT JOIN tracks t ON t.id = x.track_id "
        "LEFT JOIN gone_tracks g ON g.id = x.track_id AND g.id NOT IN (SELECT track_id FROM unseen) ORDER BY n.reports DESC, x.id DESC LIMIT :limit OFFSET :offset",
        {"viewer": viewer, "limit": limit, "offset": offset}).fetchall()
