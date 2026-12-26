"""Konta i sesje w bazie: hasła, role, linki do nowego hasła. Kontrakt: docs/KONTA.md, decyzja D34."""
from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import time
import unicodedata
from datetime import datetime, timezone

from . import auth, db

COOKIE = "melodex_session"
SESSION_TTL = 30 * 24 * 3600
RESET_TTL = 24 * 3600
NAME_MAX, EMAIL_MAX = 40, 254
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
# Dla nieznanego adresu liczymy hasło tak samo długo, żeby czas odpowiedzi nie zdradzał, kto ma konto.
_NOBODY = f"pbkdf2_sha256${auth._ITER}${'00' * 16}${'00' * 32}"


class LastAdmin(Exception):
    """Zmiana zostawiłaby stronę bez aktywnego administratora."""


def utcnow() -> str:
    return iso(time.time())


def iso(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


def clean(text: str) -> str | None:
    """Tekst w jednej linii bez zbędnych odstępów; None, gdy ma znaki sterujące lub odwracające kierunek pisma."""
    text = " ".join(unicodedata.normalize("NFC", text).split())
    bad = any(unicodedata.category(c) in ("Cc", "Cf", "Cs") and c != "\u200d" for c in text)  # U+200D łączy emoji
    return None if bad else text


def normalize_email(email: str) -> str:
    return email.strip().lower()


def profile_error(email: str, name: str) -> str | None:
    """`email` i `name` po normalize_email() i clean()."""
    if len(email) > EMAIL_MAX or not _EMAIL.fullmatch(email) or clean(email) != email:
        return "Nieprawidłowy adres e-mail"
    if not name or len(name) > NAME_MAX:
        return f"Nazwa musi mieć od 1 do {NAME_MAX} znaków"
    return None


# --- stan strony ----------------------------------------------------------------

def has_admin(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1").fetchone() is not None


def setup_state(conn: sqlite3.Connection) -> str | None:
    """None = administrator ma konto; "claim" = jest tylko dawne hasło administratora; "new" = nie ma nic."""
    if has_admin(conn):
        return None
    return "new" if db.get_setting(conn, "admin_password") is None else "claim"


def registration(conn: sqlite3.Connection) -> bool:
    return bool(db.get_setting(conn, "accounts", {}).get("registration", True))


# --- konta ----------------------------------------------------------------------

def get(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def by_email(conn: sqlite3.Connection, email: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM users WHERE email = ?", (normalize_email(email),)).fetchone()


def verify(password: str, user: sqlite3.Row | None) -> bool:
    return auth.verify_password(password, user["password_hash"] if user else _NOBODY) and user is not None


def _insert(conn, email: str, name: str, password_hash: str, role: str) -> int:
    return conn.execute("INSERT INTO users(email, name, password_hash, role, created_at) VALUES(?, ?, ?, ?, ?)",
                        (email, name, password_hash, role, utcnow())).lastrowid


def create(conn: sqlite3.Connection, email: str, name: str, password: str) -> int | None:
    """Zwykłe konto. None, gdy adres jest zajęty."""
    hashed = auth.hash_password(password)  # wolne PBKDF2 przed blokadą bazy
    try:
        with db.transaction(conn):
            return _insert(conn, email, name, hashed, "user")
    except sqlite3.IntegrityError:
        return None


def create_admin(conn: sqlite3.Connection, email: str, name: str, password_hash: str, *, claimed: bool) -> int | None:
    """Pierwszy administrator. `claimed`: przejmuje dawne hasło, więc w bazie musi być nadal dokładnie ten skrót.

    None, gdy ktoś był szybszy. Dawne hasło i jego sesje przestają działać w tej samej transakcji.
    """
    with db.transaction(conn):
        if has_admin(conn) or db.get_setting(conn, "admin_password") != (password_hash if claimed else None):
            return None
        user_id = _insert(conn, email, name, password_hash, "admin")
        conn.execute("DELETE FROM settings WHERE key = 'admin_password'")
        db.set_setting(conn, "secret_key", secrets.token_hex(32))
        return user_id


def _check_admins(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT 1 FROM users WHERE role = 'admin' AND blocked = 0 LIMIT 1").fetchone() is None:
        raise LastAdmin()


def update(conn: sqlite3.Connection, user_id: int, changes: dict) -> sqlite3.Row | None:
    """`changes`: podzbiór role, blocked, can_download. LastAdmin cofa całą zmianę."""
    with db.transaction(conn):
        for column in ("role", "blocked", "can_download"):
            if column in changes:
                conn.execute(f"UPDATE users SET {column} = ? WHERE id = ?", (changes[column], user_id))
        if changes.get("blocked"):
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        _check_admins(conn)
        return get(conn, user_id)


def delete(conn: sqlite3.Connection, user_id: int) -> bool:
    with db.transaction(conn):
        found = conn.execute("DELETE FROM users WHERE id = ?", (user_id,)).rowcount > 0
        _check_admins(conn)
        return found


def _store_password(conn, user_id: int, hashed: str) -> None:
    """Nowe hasło kończy wszystkie sesje konta i unieważnia link do resetu."""
    conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hashed, user_id))
    conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM password_resets WHERE user_id = ?", (user_id,))


def change_password(conn: sqlite3.Connection, user: sqlite3.Row, password: str) -> str | None:
    """Zwraca token nowej sesji; None, gdy hasło zmieniono w międzyczasie albo konto zniknęło lub jest zablokowane."""
    hashed = auth.hash_password(password)
    with db.transaction(conn):
        if not _current(conn, user):
            return None
        _store_password(conn, user["id"], hashed)
        return _open_session(conn, user["id"])


def rescue_admin(conn: sqlite3.Connection, user_id: int, password: str) -> None:
    """melodex-cli: nowe hasło administratora i zdjęcie blokady."""
    hashed = auth.hash_password(password)
    with db.transaction(conn):
        _store_password(conn, user_id, hashed)
        conn.execute("UPDATE users SET blocked = 0 WHERE id = ?", (user_id,))


# --- sesje ----------------------------------------------------------------------

def _current(conn, user: sqlite3.Row) -> bool:
    now = get(conn, user["id"])
    return now is not None and not now["blocked"] and now["password_hash"] == user["password_hash"]


def _open_session(conn, user_id: int) -> str:
    now, token = int(time.time()), secrets.token_urlsafe(32)
    conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
    conn.execute("INSERT INTO sessions(token_hash, user_id, created_at, expires_at) VALUES(?, ?, ?, ?)",
                 (_digest(token), user_id, utcnow(), now + SESSION_TTL))
    return token


def open_session(conn: sqlite3.Connection, user: sqlite3.Row, replaces: str | None = None) -> str | None:
    """Token nowej sesji. None, gdy od sprawdzenia hasła konto zablokowano, usunięto albo zmieniono mu hasło."""
    with db.transaction(conn):
        if not _current(conn, user):
            return None
        close_session(conn, replaces)
        return _open_session(conn, user["id"])


def close_session(conn: sqlite3.Connection, token: str | None) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_digest(token),))


def session_user(conn: sqlite3.Connection, token: str | None) -> sqlite3.Row | None:
    if not token:
        return None
    return conn.execute("SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id "
                        "WHERE s.token_hash = ? AND s.expires_at > ? AND u.blocked = 0",
                        (_digest(token), int(time.time()))).fetchone()


# --- link do nowego hasła ---------------------------------------------------------

def make_reset(conn: sqlite3.Connection, user_id: int) -> tuple[str, int]:
    token, expires_at = secrets.token_urlsafe(32), int(time.time()) + RESET_TTL
    conn.execute("INSERT OR REPLACE INTO password_resets(user_id, token_hash, expires_at) VALUES(?, ?, ?)",
                 (user_id, _digest(token), expires_at))
    return token, expires_at


def reset_target(conn: sqlite3.Connection, token: str) -> int | None:
    row = conn.execute("SELECT user_id FROM password_resets WHERE token_hash = ? AND expires_at > ?",
                       (_digest(token), int(time.time()))).fetchone()
    return row and row["user_id"]


def use_reset(conn: sqlite3.Connection, token: str, password: str) -> bool:
    if reset_target(conn, token) is None:
        return False  # bez liczenia skrótu dla zmyślonych tokenów
    hashed = auth.hash_password(password)
    with db.transaction(conn):
        user_id = reset_target(conn, token)  # równoległe użycie tego samego linku: wygrywa pierwsze
        if user_id is None:
            return False
        _store_password(conn, user_id, hashed)
        return True
