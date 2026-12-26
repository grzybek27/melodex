"""Hasła (PBKDF2), limit prób oraz sesja w podpisanym ciasteczku (HMAC-SHA256) z czasów jednego hasła administratora.

Konta i ich sesje są w accounts.py; ciasteczko z tego modułu działa tylko do założenia konta administratora.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque

from . import db

COOKIE = "melodex_admin"
SESSION_TTL = 7 * 24 * 3600
_ITER = 300_000
PASSWORD_MIN, PASSWORD_MAX = 6, 512


def password_error(password: str) -> str | None:
    if len(password) < PASSWORD_MIN:
        return f"Hasło musi mieć co najmniej {PASSWORD_MIN} znaków"
    if len(password) > PASSWORD_MAX:
        return f"Hasło może mieć najwyżej {PASSWORD_MAX} znaków"
    return None


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), _ITER)
    return f"pbkdf2_sha256${_ITER}${salt}${dk.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algo, iters, salt, digest = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iters))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk.hex(), digest)


def secret_key(conn) -> str:
    key = db.get_setting(conn, "secret_key")
    if not key:
        key = secrets.token_hex(32)
        db.set_setting(conn, "secret_key", key)
    return key


_ANY = object()


def set_password(conn, password: str, *, expected: object = _ANY) -> str | None:
    """Zapisuje hasło i nowy klucz sesji (stare sesje wygasają). Zwraca ten klucz.

    `expected`: zapis tylko, gdy w bazie nadal jest ten skrót (None = brak hasła); inaczej zwraca None.
    None także wtedy, gdy administrator ma już konto: samo hasło nic by nie otwierało.
    """
    hashed, key = hash_password(password), secrets.token_hex(32)  # wolne PBKDF2 przed blokadą bazy
    with db.transaction(conn):
        if conn.execute("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1").fetchone():
            return None
        if expected is not _ANY and db.get_setting(conn, "admin_password") != expected:
            return None
        db.set_setting(conn, "admin_password", hashed)
        db.set_setting(conn, "secret_key", key)
    return key


def make_token(key: str, now: float | None = None) -> str:
    exp = int((now or time.time()) + SESSION_TTL)
    sig = hmac.new(key.encode(), f"admin:{exp}".encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def check_token(key: str, token: str | None, now: float | None = None) -> bool:
    if not token or "." not in token:
        return False
    exp_s, sig = token.split(".", 1)
    if not exp_s.isdigit() or int(exp_s) < (now or time.time()):
        return False
    good = hmac.new(key.encode(), f"admin:{exp_s}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(good, sig)


class LoginLimiter:
    """Maks. `limit` nieudanych prób na IP w oknie `window` sekund.

    take() liczy próbę przed sprawdzeniem hasła, więc równoległe zgadywanie nie ominie limitu; dobrą cofa release().
    """

    def __init__(self, limit: int = 5, window: float = 60.0):
        self.limit, self.window = limit, window
        self._fails: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, ip: str, now: float) -> deque:
        q = self._fails[ip]
        while q and now - q[0] > self.window:
            q.popleft()
        return q

    def take(self, ip: str) -> bool:
        with self._lock:
            q = self._prune(ip, time.monotonic())
            if len(q) >= self.limit:
                return False
            q.append(time.monotonic())
            return True

    def release(self, ip: str) -> None:
        with self._lock:
            if q := self._fails.get(ip):
                q.pop()

    def reset(self, ip: str) -> None:
        with self._lock:
            self._fails.pop(ip, None)
