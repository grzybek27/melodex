"""Link do utworu w Spotify przy zgłoszeniu: rozpoznanie i sprawdzenie, czy utwór istnieje. Kontrakt: docs/API.md.

Pyta publiczną usługę oEmbed (bez klucza i konta) zawsze pod tym samym adresem, a wysyła tylko 22-znakowy numer utworu.
"""
from __future__ import annotations

import http.client
import json
import re
import threading
import time
from urllib.parse import urlsplit

from .text import _key, fold, song_key

HOST = "open.spotify.com"
TIMEOUT, MAX_ANSWER, KEEP, KEEP_MAX = 5.0, 65536, 600, 500
_ID = re.compile(r"[0-9A-Za-z]{22}")
_KINDS = {"album": "albumu", "artist": "wykonawcy", "playlist": "playlisty", "episode": "podcastu", "show": "podcastu", "user": "profilu"}
_SHORT = ("spotify.link", "spotify.app.link")


class Bad(ValueError):
    """Tekst dla osoby, która wkleiła link."""


class Unavailable(Exception):
    """Spotify nie odpowiedziało, więc nic nie wiemy."""


def track_id(text: str) -> str:
    """Numer utworu z linku albo z „spotify:track:…”."""
    text = text.strip()
    if text.lower().startswith("spotify:"):
        parts = text.split(":")[1:]
    else:
        try:
            u = urlsplit(text if "://" in text else f"https://{text}")
            host = (u.hostname or "").lower()
        except ValueError:
            raise Bad("To nie jest link do Spotify.") from None
        if host in _SHORT:
            raise Bad("To skrócony link. Otwórz go i skopiuj pełny adres, zaczynający się od open.spotify.com.")
        if host != HOST or u.scheme not in ("http", "https"):
            raise Bad("To nie jest link do Spotify. Powinien zaczynać się od https://open.spotify.com/track/.")
        parts = [p for p in u.path.split("/") if p]
        if parts and re.fullmatch(r"intl-[a-z-]{2,10}", parts[0]):
            parts = parts[1:]
        if parts and parts[0] == "embed":
            parts = parts[1:]
    kind = parts[0].lower() if parts else ""
    if kind in _KINDS:
        raise Bad(f"To link do {_KINDS[kind]}, a potrzebny jest link do jednego utworu.")
    if kind != "track" or len(parts) != 2 or not _ID.fullmatch(parts[1]):
        raise Bad("Ten link jest niepełny. W Spotify wybierz przy utworze Udostępnij, potem Kopiuj link do utworu.")
    return parts[1]


def url(track: str) -> str:
    return f"https://{HOST}/track/{track}"


def _get(track: str) -> tuple[int, bytes]:
    # http.client: bez przekierowań, więc zapytanie trafia tylko do Spotify.
    conn = http.client.HTTPSConnection(HOST, timeout=TIMEOUT)
    try:
        conn.request("GET", f"/oembed?url=https%3A%2F%2F{HOST}%2Ftrack%2F{track}", headers={"Accept": "application/json", "User-Agent": "Melodex", "Connection": "close"})
        r = conn.getresponse()
        return r.status, r.read(MAX_ANSWER + 1)
    finally:
        conn.close()


_known: dict[str, tuple[float, str | None]] = {}
_lock = threading.Lock()


def title(track: str) -> str | None:
    """Tytuł w Spotify albo None, gdy nie ma takiego utworu. Odpowiedź pamiętamy przez kilka minut: sprawdza ją formularz, a zaraz potem zapis."""
    with _lock:
        at, found = _known.get(track, (0.0, None))
    if at and time.monotonic() - at < KEEP:
        return found
    try:
        status, raw = _get(track)
        if status in (400, 404):
            found = None
        elif status == 200 and len(raw) <= MAX_ANSWER:
            found = json.loads(raw)["title"]
            if not isinstance(found, str) or not found.strip():
                raise ValueError("brak tytułu")
            found = " ".join("".join(c for c in found if c.isprintable()).split())[:300]
        else:
            raise ValueError(f"odpowiedź {status}")
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError) as exc:
        raise Unavailable from exc
    with _lock:
        if len(_known) >= KEEP_MAX:
            _known.clear()
        _known[track] = (time.monotonic(), found)
    return found


def same_song(ours: str, theirs: str | None) -> bool | None:
    """Czy tytuł ze zgłoszenia pasuje do tytułu w Spotify; None = nie wiadomo."""
    if not ours or not theirs:
        return None
    a, b = song_key(ours) or _key(ours), song_key(theirs) or _key(theirs)
    if a and b and (a == b or (min(len(a), len(b)) >= 5 and (a in b or b in a))):
        return True
    words, others = set(fold(ours).split()), set(fold(theirs).split())
    return bool(words and others) and len(words & others) / min(len(words), len(others)) >= 0.5
