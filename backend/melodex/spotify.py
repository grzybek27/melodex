"""Link do utworu albo playlisty w Spotify przy zgłoszeniu: rozpoznanie i sprawdzenie, czy istnieje. Kontrakt: docs/API.md.

Pyta publiczną usługę oEmbed (bez klucza i konta) zawsze pod tym samym adresem, a wysyła tylko rodzaj i 22-znakowy numer.
Przy odsłuchu czyta też publiczną stronę playlisty, żeby wiedzieć, ile ma utworów.
Numer utworu zapisujemy sam, a playlisty z przedrostkiem: „playlist:<numer>”.
"""
from __future__ import annotations

import http.client
import json
import re
import threading
import time
from typing import NamedTuple
from urllib.parse import urlsplit

from .text import _key, fold, song_key

HOST = "open.spotify.com"
TIMEOUT, MAX_ANSWER, KEEP, KEEP_MAX = 5.0, 65536, 600, 500
MAX_PAGE, LISTED = 5_000_000, 100       # strona playlisty wymienia najwyżej 100 utworów, a pełną liczbę podaje osobno
_ID = re.compile(r"[0-9A-Za-z]{22}")
_KINDS = {"album": "albumu", "artist": "wykonawcy", "episode": "podcastu", "show": "podcastu", "user": "profilu"}
LIST = "playlist:"
_SHORT = ("spotify.link", "spotify.app.link")


class Bad(ValueError):
    """Tekst dla osoby, która wkleiła link."""


class Unavailable(Exception):
    """Spotify nie odpowiedziało, więc nic nie wiemy."""


def reference(text: str) -> str:
    """Numer utworu albo „playlist:<numer>” z linku lub ze „spotify:track:…”."""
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
            raise Bad("To nie jest link do Spotify. Powinien zaczynać się od https://open.spotify.com/.")
        parts = [p for p in u.path.split("/") if p]
        if parts and re.fullmatch(r"intl-[a-z-]{2,10}", parts[0]):
            parts = parts[1:]
        if parts and parts[0] == "embed":
            parts = parts[1:]
    if len(parts) == 4 and parts[0].lower() == "user" and parts[2].lower() == "playlist":   # dawne adresy playlist
        parts = parts[2:]
    kind = parts[0].lower() if parts else ""
    if kind in _KINDS:
        raise Bad(f"To link do {_KINDS[kind]}, a potrzebny jest link do utworu albo playlisty.")
    if kind not in ("track", "playlist") or len(parts) != 2 or not _ID.fullmatch(parts[1]):
        raise Bad("Ten link jest niepełny. W Spotify wybierz Udostępnij, a potem skopiuj link.")
    return parts[1] if kind == "track" else f"{LIST}{parts[1]}"


def is_playlist(ref: str | None) -> bool:
    return bool(ref) and ref.startswith(LIST)


def _path(ref: str) -> str:
    return f"playlist/{ref[len(LIST):]}" if is_playlist(ref) else f"track/{ref}"


def url(ref: str) -> str:
    return f"https://{HOST}/{_path(ref)}"


def _get(ref: str) -> tuple[int, bytes]:
    # http.client: bez przekierowań, więc zapytanie trafia tylko do Spotify.
    conn = http.client.HTTPSConnection(HOST, timeout=TIMEOUT)
    try:
        conn.request("GET", f"/oembed?url=https%3A%2F%2F{HOST}%2F{_path(ref).replace('/', '%2F')}", headers={"Accept": "application/json", "User-Agent": "Melodex", "Connection": "close"})
        r = conn.getresponse()
        return r.status, r.read(MAX_ANSWER + 1)
    finally:
        conn.close()


def _page(path: str) -> str:
    conn = http.client.HTTPSConnection(HOST, timeout=TIMEOUT)
    try:
        conn.request("GET", path, headers={"Accept": "text/html", "User-Agent": "Melodex", "Connection": "close"})
        r = conn.getresponse()
        raw = r.read(MAX_PAGE + 1)
        if r.status != 200 or len(raw) > MAX_PAGE:
            raise ValueError(f"odpowiedź {r.status}")
        return raw.decode("utf-8", "replace")
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise Unavailable from exc
    finally:
        conn.close()


class Contents(NamedTuple):
    """Co jest w playliście. `total`: ile utworów zagra. `ids` i `titles` tylko wtedy, gdy znamy je wszystkie."""
    total: int
    ids: frozenset[str] = frozenset()
    titles: frozenset[str] = frozenset()

    def foreign(self, url: str, title: str) -> bool:
        """Na pewno spoza playlisty. Spotify podaje czasem inny numer tego samego nagrania, więc liczy się też tytuł."""
        return bool(self.ids) and url.rsplit("/", 1)[-1] not in self.ids and (song_key(title) or fold(title)) not in self.titles


def contents(ref: str) -> Contents | None:
    """Zawartość publicznej playlisty; None, gdy Spotify jej teraz nie podaje."""
    try:
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', _page(f"/embed/{_path(ref)}"), re.S)
        rows = json.loads(m[1])["props"]["pageProps"]["state"]["data"]["entity"]["trackList"]
        songs = [r for r in rows if r.get("isPlayable", True)]      # niedostępne Spotify przeskakuje
        if 0 < len(rows) < LISTED:
            return Contents(len(songs), frozenset(str(r["uri"]).rsplit(":", 1)[-1] for r in songs),
                            frozenset(song_key(str(r["title"])) or fold(str(r["title"])) for r in songs)) if songs else None
    except (Unavailable, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        pass
    try:
        m = re.search(r'<meta name="music:song_count" content="(\d{1,6})"', _page(f"/{_path(ref)}"))
    except Unavailable:
        return None
    return Contents(int(m[1])) if m and int(m[1]) else None


_known: dict[str, tuple[float, str | None]] = {}
_lock = threading.Lock()


def title(track: str) -> str | None:
    """Tytuł w Spotify albo None, gdy nie ma takiego utworu lub playlisty (prywatna też wygląda jak brak). Odpowiedź pamiętamy przez kilka minut: sprawdza ją formularz, a zaraz potem zapis."""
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
