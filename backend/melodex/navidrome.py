"""Gatunki i identyfikatory utworów z Navidrome: klient API Subsonic i pobieranie w tle. Kontrakt: docs/KONTA.md.

W tabeli tracks `nav_genre` trzyma gatunek z Navidrome, `file_genre` z pliku, a `genre` ten obowiązujący (pierwszy, który jest).
Ponad nimi stoi gatunek poprawiony przez administratora (edits.py). Dopasowanie idzie po tytułach z plików, bo Navidrome zna tylko je.
Zapis następuje dopiero po pobraniu i dopasowaniu całości, więc nieudane pobranie niczego nie zmienia.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import logging
import re
import secrets
import socket
import sqlite3
import ssl
import threading
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

from . import accounts, categories, db, edits, matching, search
from .text import clean_tag

log = logging.getLogger(__name__)

SETTING, RESULT = "navidrome", "navidrome_result"
CONNECT_SECONDS, REQUEST_SECONDS = 10, 60   # jedna operacja na gnieździe i całe zapytanie
MAX_RESPONSE = 16 * 1024 * 1024
PAGE, MAX_SONGS = 500, 500_000
BATCH, PAUSE = 50, 0.01                     # przerwa wpuszcza do bazy pozostałe zapisy
RESTORE_WAIT = 5
SIZE_SECONDS = 2                            # tyle może się różnić długość tego samego pliku w obu programach


class NavidromeError(Exception):
    """Opis dla administratora. Nigdy nie zawiera treści odpowiedzi serwera ani danych logowania."""


class Refused(NavidromeError):
    """Navidrome działa, ale odmówił na to jedno zapytanie."""


class Changed(Exception):
    """Połączenie zmieniono albo usunięto w trakcie pobierania."""


# --- klient ---------------------------------------------------------------------

@dataclass(frozen=True)
class Server:
    url: str
    username: str
    salt: str
    token: str   # md5(hasło + sól), jedyna postać hasła, jaką zna Melodex

    @classmethod
    def with_password(cls, url: str, username: str, password: str) -> "Server":
        salt = secrets.token_hex(16)
        return cls(url, username, salt, hashlib.md5((password + salt).encode("utf-8", "replace")).hexdigest())

    def __repr__(self) -> str:  # bez soli i tokenu w logach
        return f"Server({self.url!r})"


def normalize_url(url: str) -> str | None:
    """Adres bez końcowego „/”; None, gdy to nie jest zwykły adres http(s)."""
    url = url.strip()
    try:
        u = urlsplit(url)
        port = u.port
        host = (u.hostname or "").encode("idna").decode() if ":" not in (u.hostname or "") else u.hostname
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or not host or port == 0 or "@" in u.netloc or u.query or u.fragment \
            or re.search(r"[\x00-\x20\x7f\\]", url):
        return None
    netloc = (f"[{host}]" if ":" in host else host) + (f":{port}" if port else "")
    return urlunsplit((u.scheme, netloc, quote(u.path, safe="/%:@!$&'()*+,;=~").rstrip("/"), "", ""))


def call(server: Server, endpoint: str, **params) -> dict:
    """Jedno zapytanie Subsonic. Dane logowania idą w treści POST, więc nie trafiają do logów serwerów pośredniczących."""
    u = urlsplit(server.url)
    body = urlencode({"u": server.username, "t": server.token, "s": server.salt, "v": "1.16.1", "c": "melodex", "f": "json", **params},
                     errors="replace")
    # http.client: bez przekierowań i bez pośrednika ze zmiennych środowiskowych, więc dane trafią tylko pod podany adres.
    kind = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    conn = kind(u.hostname, u.port, timeout=CONNECT_SECONDS)
    timer = None
    try:
        conn.connect()
        # Limit na całość: serwer, który co chwilę wysyła jeden bajt, nigdy nie przekroczy limitu pojedynczego odczytu.
        timer = threading.Timer(REQUEST_SECONDS, _cut, [conn.sock])
        timer.daemon = True
        timer.start()
        conn.request("POST", f"{u.path}/rest/{endpoint}", body,
                     {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json", "Connection": "close"})
        r = conn.getresponse()
        status, data = r.status, r.read(MAX_RESPONSE + 1)
    except ssl.SSLCertVerificationError:
        raise NavidromeError("Certyfikat tego serwera jest nieprawidłowy") from None
    except TimeoutError:
        raise NavidromeError("Serwer nie odpowiada") from None
    except (OSError, http.client.HTTPException, ValueError):
        raise NavidromeError("Nie można połączyć się z serwerem pod tym adresem") from None
    finally:
        if timer:
            timer.cancel()
        conn.close()
    if 300 <= status < 400:
        raise NavidromeError("Serwer przekierowuje pod inny adres. Podaj adres docelowy, razem z http:// lub https://.")
    if len(data) > MAX_RESPONSE:
        raise NavidromeError("Odpowiedź serwera jest za duża")
    try:
        out = json.loads(data)["subsonic-response"]
        failed, code = out["status"] != "ok", (out.get("error") or {}).get("code")
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise NavidromeError("Pod tym adresem nie odpowiada Navidrome") from None
    if failed:
        raise Refused({40: "Navidrome odrzucił nazwę użytkownika lub hasło", 50: "To konto Navidrome nie ma potrzebnych uprawnień"}
                             .get(code if isinstance(code, int) else None, "Navidrome zwrócił błąd"))
    return out


def _cut(sock) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _str(value) -> str:
    return value[:1000] if isinstance(value, str) else ""


def _number(value) -> float:
    return value if isinstance(value, (int, float)) and 0 <= value < 1e15 else 0  # także NaN i liczby bez końca


@dataclass(frozen=True, slots=True)
class Song:
    path: str
    artist: str
    title: str
    size: float
    duration: float
    genre: str | None
    id: str = ""

    @classmethod
    def read(cls, raw: dict) -> "Song":
        names = [_str(raw.get("genre")), *(_str(_dict(g).get("name")) for g in _list(raw.get("genres")))]
        return cls(_str(raw.get("path")), _str(raw.get("artist")), _str(raw.get("title")), _number(raw.get("size")),
                   _number(raw.get("duration")), next(filter(None, map(genre_name, names)), None), _str(raw.get("id")))


def genre_name(raw: str) -> str | None:
    """Czyszczony tak samo jak gatunek z pliku. None także dla nazw bez treści: „Other” nie może zastąpić gatunku z pliku."""
    name = clean_tag(accounts.clean(raw[:100]))
    return name if name and categories.has_name(name) else None


def match_genres(library: matching.Library, songs: list[Song]) -> dict[int, str]:
    return {track_id: song.genre for track_id, song in match_songs(library, songs).items() if song.genre}


def match_songs(library: matching.Library, songs: list[Song]) -> dict[int, Song]:
    """{id utworu: utwór z Navidrome}. Najpewniejszy jest ten sam plik, potem ten sam rozmiar i czas, na końcu wykonawca i tytuł.

    Sama ścieżka nie wystarcza: Navidrome domyślnie podaje ścieżkę ułożoną z tagów, a nie prawdziwą.
    """
    sizes: dict[int, list[int]] = {}
    for r in library.rows:
        sizes.setdefault(r["size"], []).append(r["id"])
    best: dict[int, tuple[tuple, Song]] = {}

    def offer(track_id: int, strength: int, song: Song) -> None:
        score = (strength, -abs((library.by_id[track_id]["duration"] or 0) - song.duration))
        if track_id not in best or score > best[track_id][0]:
            best[track_id] = score, song

    for song in songs:
        files, common = library.by_file(song.path)
        for track_id in files:
            same_size = library.by_id[track_id]["size"] == song.size
            if same_size or (common > 1 and matching.telling(matching.path_parts(song.path)[0])):
                offer(track_id, 4 if same_size else 3, song)
        same = [i for i in sizes.get(song.size, ()) if abs((library.by_id[i]["duration"] or 0) - song.duration) <= SIZE_SECONDS]
        if len(same) == 1:
            offer(same[0], 2, song)
        for track_id in library.by_tags(song.artist, song.title):
            offer(track_id, 1, song)
    return {track_id: song for track_id, (_, song) in best.items()}


# --- usługa ---------------------------------------------------------------------

class NavidromeService:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._running = self._again = False
        self._processed = self._total = 0

    # --- połączenie -----------------------------------------------------------------

    def save(self, conn: sqlite3.Connection, server: Server, *, unless_changed_from: dict | None = None) -> bool:
        """False, gdy zapisane hasło, którego mieliśmy użyć, w międzyczasie usunięto lub zmieniono."""
        with db.transaction(conn):
            old = db.get_setting(conn, SETTING)
            if unless_changed_from is not None and old != unless_changed_from:
                return False
            db.set_setting(conn, SETTING, {"url": server.url, "username": server.username, "salt": server.salt, "token": server.token,
                                           "id": secrets.token_hex(8)})
            if not old or (old["url"], old["username"]) != (server.url, server.username):
                conn.execute("DELETE FROM settings WHERE key = ?", (RESULT,))
                conn.execute("DELETE FROM sonic_similar")
        self.start()
        return True

    def disconnect(self, conn: sqlite3.Connection) -> None:
        with db.transaction(conn):
            conn.execute("DELETE FROM settings WHERE key IN (?, ?)", (SETTING, RESULT))
            conn.execute("DELETE FROM sonic_similar")
        # Osobny wątek, bo pobieranie może właśnie czekać na serwer. Zwykle to chwila; ogromna biblioteka (minuta na 50 tys. utworów) kończy się w tle.
        restore = threading.Thread(target=self._restore, name="melodex-navidrome-off", daemon=True)
        restore.start()
        restore.join(RESTORE_WAIT)

    def _restore(self) -> None:
        try:
            with db.closing(db.connect(self.db_path)) as conn:
                self._apply(conn, None, {})
        except Changed:  # ktoś już łączy się na nowo: dalej prowadzi nowe pobieranie
            pass
        except sqlite3.Error as exc:  # dokończy after_scan()
            log.warning("Powrót do gatunków z plików: %s", exc)

    def state(self, conn: sqlite3.Connection) -> dict:
        with self._lock:
            syncing, processed, total = self._running, self._processed, self._total
        result = db.get_setting(conn, RESULT, {})
        counts = conn.execute("SELECT COUNT(*) AS tracks, COUNT(nav_genre) AS matched, COUNT(DISTINCT nav_genre) AS genres, COUNT(nav_id) AS linked FROM tracks").fetchone()
        connected = db.get_setting(conn, SETTING) is not None
        counts = dict(counts)
        linked = counts.pop("linked")
        return {"syncing": syncing and connected, "processed": processed if connected else 0, "total": max(total, processed) if connected else 0,
                **counts, "similar": {"linked": linked} if connected and result.get("sonic") else None, "last_sync": result.get("last_sync"), "error": None if syncing else result.get("error")}

    # --- pobieranie -----------------------------------------------------------------

    def after_scan(self) -> None:
        """Bez połączenia tylko kończy powrót do gatunków z plików, gdyby przerwał go restart."""
        with db.closing(db.connect(self.db_path)) as conn:
            if db.get_setting(conn, SETTING) or conn.execute("SELECT 1 FROM tracks WHERE nav_genre IS NOT NULL OR nav_id IS NOT NULL LIMIT 1").fetchone():
                self.start()

    def start(self, *, again: bool = True) -> None:
        """`again`: trwające pobieranie mogło nie objąć ostatnich zmian, więc po nim ruszy następne."""
        with self._lock:
            if self._running:
                self._again = self._again or again
                return
            self._running, self._processed, self._total = True, 0, 0
        threading.Thread(target=self._work, name="melodex-navidrome", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _work(self) -> None:
        while True:
            self.sync()
            with self._lock:
                if not self._again or self._stop.is_set():
                    self._running = self._again = False
                    return
                self._again, self._processed, self._total = False, 0, 0

    def sync(self) -> str | None:
        """Jedno pełne pobranie w tym wątku. Zwraca opis błędu."""
        error: str | None = None
        try:
            with db.closing(db.connect(self.db_path)) as conn:
                cfg = db.get_setting(conn, SETTING)
                try:
                    if cfg is None:
                        self._apply(conn, None, {})
                        return None
                    server = Server(cfg["url"], cfg["username"], cfg["salt"], cfg["token"])
                    songs = self._fetch(server)
                    sonic = self._has_sonic(server)
                    self._apply(conn, cfg["id"], match_songs(matching.Library(conn, corrected=False), songs))
                except NavidromeError as exc:
                    error = str(exc)
                    log.warning("Gatunki z Navidrome: %s", error)
                except Changed:
                    raise
                except Exception:
                    error = "Nie udało się pobrać gatunków"
                    log.exception("Gatunki z Navidrome")
                with db.transaction(conn):
                    self._check(conn, cfg["id"])
                    old = db.get_setting(conn, RESULT, {})  # po błędzie zostaje poprzedni wynik
                    db.set_setting(conn, RESULT, {"last_sync": accounts.utcnow(), "error": None, "sonic": sonic} if error is None
                                   else {**old, "error": error})
        except Changed:
            return None
        except sqlite3.Error as exc:  # np. baza zajęta: następne pobranie ruszy po skanie
            log.warning("Gatunki z Navidrome: %s", exc)
        return error

    @staticmethod
    def _has_sonic(server: Server) -> bool:
        """Czy Navidrome ma wtyczkę, która porównuje brzmienie (AudioMuse-AI). Starsze wersje nie znają tego pytania."""
        try:
            found = _list(call(server, "getOpenSubsonicExtensions").get("openSubsonicExtensions"))
        except NavidromeError:
            return False
        return any(_dict(e).get("name") == "sonicSimilarity" for e in found)

    def _fetch(self, server: Server) -> list[Song]:
        try:  # tylko do paska postępu
            total = _number(_dict(call(server, "getScanStatus").get("scanStatus")).get("count"))
        except NavidromeError:
            total = 0
        songs: dict[str, Song] = {}
        received = 0
        while received <= MAX_SONGS:
            if self._stop.is_set():
                raise Changed()
            page = _list(_dict(call(server, "search3", query="", songCount=PAGE, songOffset=received, artistCount=0, albumCount=0)
                               .get("searchResult3")).get("song"))
            before, received = len(songs), received + len(page)
            for raw in map(_dict, page):
                songs.setdefault(_str(raw.get("id")), Song.read(raw))
            with self._lock:
                self._processed, self._total = len(songs), int(total)
            if len(songs) == before:  # koniec albo serwer, który nie zna stron i zwraca w kółko to samo
                break
        else:
            raise NavidromeError("Biblioteka Navidrome jest za duża")
        if not songs:  # np. Navidrome po odtworzeniu bazy: to nie powód, żeby skasować gatunki
            raise NavidromeError("Navidrome nie podał żadnych utworów. Sprawdź, czy to konto widzi bibliotekę.")
        return list(songs.values())

    # --- zapis ----------------------------------------------------------------------

    @staticmethod
    def _check(conn, connection_id: str | None) -> None:
        if (db.get_setting(conn, SETTING) or {}).get("id") != connection_id:
            raise Changed()

    def _apply(self, conn: sqlite3.Connection, connection_id: str | None, songs: dict[int, Song]) -> None:
        """Ustawia gatunki i identyfikatory z Navidrome; utwory spoza `songs` wracają do gatunku z pliku.

        Krótkie transakcje, tylko zmienione utwory. Każda sprawdza, czy połączenie jest nadal to samo.
        """
        wanted = {track_id: (song.genre, song.id or None) for track_id, song in songs.items()}
        changes = [(*wanted.get(r["id"], (None, None)), r["id"]) for r in conn.execute("SELECT id, nav_genre, nav_id FROM tracks").fetchall()
                   if (r["nav_genre"], r["nav_id"]) != wanted.get(r["id"], (None, None))]
        for at in range(0, len(changes), BATCH):
            if self._stop.wait(PAUSE):
                raise Changed()
            with db.transaction(conn):
                self._check(conn, connection_id)
                for genre, nav_id, track_id in changes[at:at + BATCH]:
                    old = conn.execute("SELECT genre FROM tracks WHERE id = ?", (track_id,)).fetchone()
                    conn.execute("UPDATE main.tracks SET nav_genre = :g, genre = COALESCE(:g, file_genre), nav_id = :n WHERE id = :id",
                                 {"g": genre, "n": nav_id, "id": track_id})
                    conn.execute("DELETE FROM sonic_similar WHERE track_id = ? AND ? IS NULL", (track_id, nav_id))
                    edits.overlay(conn, track_id)  # gatunek poprawiony przez administratora zostaje
                    now = conn.execute("SELECT genre FROM tracks WHERE id = ?", (track_id,)).fetchone()
                    if old and now and old["genre"] != now["genre"]:
                        search.index_track(conn, track_id)
