"""Konta i sesje w bazie: hasła, role, linki do nowego hasła. Kontrakt: docs/KONTA.md, decyzja D34."""
from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import time
import unicodedata
from datetime import datetime, timezone
from typing import NamedTuple, Sequence

from . import auth, db, sharing, trends

COOKIE = "melodex_session"
SESSION_TTL = 30 * 24 * 3600
RESET_TTL = 24 * 3600
SEEN_STEP = 5 * 60
NAME_MAX, EMAIL_MAX = 40, 254
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
# Dla nieznanego adresu liczymy hasło tak samo długo, żeby czas odpowiedzi nie zdradzał, kto ma konto.
_NOBODY = f"pbkdf2_sha256${auth._ITER}${'00' * 16}${'00' * 32}"


class Client(NamedTuple):
    """Skąd jest sesja; widzą to na liście urządzeń jej właściciel i administrator."""
    user_agent: str | None
    ip: str | None


NOWHERE = Client(None, None)
LAST_ADMIN = "Musi zostać co najmniej jeden aktywny administrator"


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


def insert(conn, email: str, name: str, password_hash: str, role: str) -> int:
    trends.new_account(conn)
    return conn.execute("INSERT INTO users(email, name, password_hash, role, created_at) VALUES(?, ?, ?, ?, ?)",
                        (email, name, password_hash, role, utcnow())).lastrowid


def set_columns(conn: sqlite3.Connection, user_id: int, columns: dict) -> None:
    """Nazwy kolumn pochodzą z kodu, nigdy z żądania."""
    for column, value in columns.items():
        conn.execute(f"UPDATE users SET {column} = ? WHERE id = ?", (value, user_id))


def create(conn: sqlite3.Connection, email: str, name: str, password: str, grant: dict, accepted: Sequence[tuple[int, int]] = ()) -> int | None:
    """Zwykłe konto z dostępem `grant` (access.new_account). None, gdy adres jest zajęty. consents.Missing, gdy brakuje zgody na regulamin."""
    from . import consents  # korzysta z tego modułu pośrednio

    hashed = auth.hash_password(password)  # wolne PBKDF2 przed blokadą bazy
    try:
        with db.transaction(conn):
            needed = consents.wanted(conn)
            consents.check(needed, accepted)
            user_id = insert(conn, email, name, hashed, "user")
            consents.store(conn, user_id, needed)
            set_columns(conn, user_id, grant)
            return user_id
    except sqlite3.IntegrityError:
        return None


def create_admin(conn: sqlite3.Connection, email: str, name: str, password_hash: str, *, claimed: bool) -> int | None:
    """Pierwszy administrator. `claimed`: przejmuje dawne hasło, więc w bazie musi być nadal dokładnie ten skrót.

    None, gdy ktoś był szybszy. Dawne hasło i jego sesje przestają działać w tej samej transakcji.
    """
    with db.transaction(conn):
        if has_admin(conn) or db.get_setting(conn, "admin_password") != (password_hash if claimed else None):
            return None
        user_id = insert(conn, email, name, password_hash, "admin")
        conn.execute("DELETE FROM settings WHERE key = 'admin_password'")
        db.set_setting(conn, "secret_key", secrets.token_hex(32))
        return user_id


def check_admins(conn: sqlite3.Connection) -> None:
    """Po zmianie, w tej samej transakcji. Administrator, który nigdy się nie zalogował, się nie liczy: może nie mieć jeszcze hasła."""
    if conn.execute("SELECT 1 FROM users WHERE role = 'admin' AND blocked = 0 AND last_active IS NOT NULL LIMIT 1").fetchone() is None:
        raise LastAdmin()


def rename(conn: sqlite3.Connection, user_id: int, name: str) -> sqlite3.Row | None:
    conn.execute("UPDATE users SET name = ? WHERE id = ?", (name, user_id))
    return get(conn, user_id)


def change_email(conn: sqlite3.Connection, user: sqlite3.Row, email: str) -> sqlite3.Row | None:
    """None, gdy konto zmieniło się od sprawdzenia hasła. IntegrityError, gdy adres jest zajęty."""
    with db.transaction(conn):
        if not _current(conn, user):
            return None
        conn.execute("UPDATE users SET email = ? WHERE id = ?", (email, user["id"]))
        conn.execute("DELETE FROM password_resets WHERE user_id = ?", (user["id"],))  # link mógł trafić na stary adres
        return get(conn, user["id"])


def set_avatar(conn: sqlite3.Connection, user_id: int, data: bytes | None) -> sqlite3.Row | None:
    with db.transaction(conn):
        conn.execute("DELETE FROM avatars WHERE user_id = ?", (user_id,))
        if data and get(conn, user_id):
            conn.execute("INSERT INTO avatars(user_id, data) VALUES(?, ?)", (user_id, data))
        conn.execute("UPDATE users SET avatar = ? WHERE id = ?", (secrets.token_hex(6) if data else None, user_id))
        return get(conn, user_id)


def avatar_url(user_id: int, version: str | None) -> str | None:
    return f"/api/users/{user_id}/avatar?v={version}" if version else None


def delete(conn: sqlite3.Connection, user_id: int, *, verified: sqlite3.Row | None = None) -> bool:
    """`verified`: konto, któremu sprawdzono hasło; False także wtedy, gdy zmieniło się od tej chwili."""
    with db.transaction(conn):
        if verified is not None and not _current(conn, verified):
            return False
        found = conn.execute("DELETE FROM users WHERE id = ?", (user_id,)).rowcount > 0
        check_admins(conn)
        return found


def _store_password(conn, user_id: int, hashed: str) -> None:
    """Nowe hasło kończy wszystkie sesje konta i unieważnia link do resetu."""
    conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hashed, user_id))
    conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM password_resets WHERE user_id = ?", (user_id,))


def change_password(conn: sqlite3.Connection, user: sqlite3.Row, password: str, client: Client = NOWHERE) -> str | None:
    """Zwraca token nowej sesji; None, gdy hasło zmieniono w międzyczasie albo konto zniknęło lub jest zablokowane."""
    hashed = auth.hash_password(password)
    with db.transaction(conn):
        if not _current(conn, user):
            return None
        _store_password(conn, user["id"], hashed)
        return _open_session(conn, user["id"], client)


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


def _open_session(conn, user_id: int, client: Client) -> str:
    now, token = int(time.time()), secrets.token_urlsafe(32)
    conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
    conn.execute("INSERT INTO sessions(token_hash, user_id, created_at, expires_at, last_seen, user_agent, ip) VALUES(?, ?, ?, ?, ?, ?, ?)",
                 (_digest(token), user_id, iso(now), now + SESSION_TTL, iso(now), *client))
    trends.active(conn, user_id)
    sharing.note(conn, user_id, now)
    conn.execute("UPDATE users SET last_active = ? WHERE id = ?", (iso(now), user_id))  # zostaje po wylogowaniu
    return token


def open_session(conn: sqlite3.Connection, user: sqlite3.Row, replaces: str | None = None, client: Client = NOWHERE) -> str | None:
    """Token nowej sesji. None, gdy od sprawdzenia hasła konto zablokowano, usunięto albo zmieniono mu hasło."""
    with db.transaction(conn):
        if not _current(conn, user):
            return None
        close_session(conn, replaces)
        return _open_session(conn, user["id"], client)


def close_session(conn: sqlite3.Connection, token: str | None) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_digest(token),))


def session_user(conn: sqlite3.Connection, token: str | None) -> sqlite3.Row | None:
    if not token:
        return None
    return conn.execute("SELECT u.*, s.preview FROM sessions s JOIN users u ON u.id = s.user_id "
                        "WHERE s.token_hash = ? AND s.expires_at > ? AND u.blocked = 0",
                        (_digest(token), int(time.time()))).fetchone()


def mark_session(conn: sqlite3.Connection, token: str | None, preview: str | None) -> None:
    """Podgląd jako klient (preview.py) trwa tylko w tej jednej sesji."""
    conn.execute("UPDATE sessions SET preview = ? WHERE token_hash = ?", (preview, _digest(token or "")))


def touch_session(conn: sqlite3.Connection, token: str, client: Client) -> None:
    """„Ostatnio aktywne” z dokładnością do SEEN_STEP. Zajęta baza (np. skan) nie może opóźnić ani popsuć żądania."""
    now, digest = time.time(), _digest(token)
    row = conn.execute("SELECT user_id FROM sessions WHERE token_hash = ? AND COALESCE(last_seen, '') < ?", (digest, iso(now - SEEN_STEP))).fetchone()
    if row is None:
        return
    conn.execute("PRAGMA busy_timeout=0")
    try:
        with db.transaction(conn):
            # Warunek jeszcze raz, już z blokadą: z kilku równoległych żądań aktywność liczy tylko pierwsze.
            if conn.execute("UPDATE sessions SET last_seen = ?, user_agent = ?, ip = ? WHERE token_hash = ? AND COALESCE(last_seen, '') < ?",
                            (iso(now), *client, digest, iso(now - SEEN_STEP))).rowcount:
                trends.active(conn, row["user_id"])
                sharing.note(conn, row["user_id"], now)
                conn.execute("UPDATE users SET last_active = ? WHERE id = ?", (iso(now), row["user_id"]))
    except sqlite3.OperationalError:
        pass  # zapisze następne żądanie
    finally:
        conn.execute("PRAGMA busy_timeout=10000")


def sessions(conn: sqlite3.Connection, user_id: int, token: str | None) -> list[dict]:
    rows = conn.execute("SELECT * FROM sessions WHERE user_id = ? AND expires_at > ?", (user_id, int(time.time()))).fetchall()
    current = _digest(token or "")
    out = [{"id": r["id"], "current": r["token_hash"] == current, "device": device(r["user_agent"]), "ip": r["ip"],
            "created_at": r["created_at"], "last_seen": r["last_seen"] or r["created_at"]} for r in rows]
    return sorted(out, key=lambda s: (s["current"], s["last_seen"], s["id"]), reverse=True)


def close_own_session(conn: sqlite3.Connection, user_id: int, session_id: int) -> None:
    conn.execute("DELETE FROM sessions WHERE user_id = ? AND id = ?", (user_id, session_id))


def close_other_sessions(conn: sqlite3.Connection, user_id: int, token: str | None) -> int:
    """Wszystkie sesje konta poza `token`; zwraca, ile ich było."""
    return conn.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash <> ?", (user_id, _digest(token or ""))).rowcount


# Kolejność ma znaczenie: Edge i Opera podają się też za Chrome, a Chrome za Safari.
_BROWSERS = (("Edg", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser", "Samsung Internet"), ("Firefox/", "Firefox"), ("FxiOS", "Firefox"),
             ("CriOS", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"))
_SYSTEMS = (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"), ("CrOS", "ChromeOS"),
            ("Mac OS X", "macOS"), ("Linux", "Linux"))


def device(user_agent: str | None) -> str:
    found = [next((name for mark, name in known if mark in (user_agent or "")), None) for known in (_BROWSERS, _SYSTEMS)]
    return ", ".join(filter(None, found)) or "Nieznane urządzenie"


# --- link do nowego hasła ---------------------------------------------------------

def make_reset(conn: sqlite3.Connection, user_id: int, ttl: int = RESET_TTL) -> tuple[str, int]:
    token, expires_at = secrets.token_urlsafe(32), int(time.time()) + ttl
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
