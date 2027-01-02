"""Odsłuch zgłoszeń przez nagłośnienie: serwer steruje panelem kontenera „spotify-player”, więc muzyka gra dalej po zamknięciu przeglądarki.

Melodex sam nie odtwarza dźwięku. Mówi panelowi, który link puścić, i co chwilę pyta, czy utwór się skończył. Kontrakt: docs/API.md.
"""
from __future__ import annotations

import http.client
import json
import logging
import sqlite3
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from . import db, requests, spotify
from .navidrome import _cut

log = logging.getLogger("melodex")

SETTING, OPTIONS = "speaker", "speaker_options"
CONNECT_SECONDS, REQUEST_SECONDS, MAX_ANSWER = 5, 12, 1 << 20
POLL = 1.0
START = 25.0        # tyle czekamy, aż link zagra; panel sam próbuje do kilkunastu sekund
SETTLE = 20.0       # w tym czasie Spotify potrafi jeszcze wrócić do poprzedniego utworu albo podać inny numer nagrania
SETTLE_LIST = 8.0   # to samo przy playliście, której utwory liczymy
STRANGE = 10.0      # tyle gra coś innego, zanim uznamy, że ktoś puścił własną muzykę
QUIET = 10.0        # tyle ciszy po końcu playlisty, zanim ruszymy dalej
OFFLINE = 300.0     # tyle czekamy na odtwarzacz, który przestał odpowiadać
CROSSFADE = 13      # Spotify przenika utwory do 12 s, więc zmiana tuż przed końcem to koniec, a nie czyjś wybór
MAX_FAILS = 3
CHECK_KEEP, REFUSED_KEEP = 5.0, 300.0     # tyle ważny jest wynik sprawdzenia; odrzuconego hasła nie wysyłamy w kółko
CHOSEN = "Odtwarzanie zgłoszeń wyłączone, bo ktoś puścił na odtwarzaczu coś innego."


class Unavailable(Exception):
    """Panel albo Spotify nie odpowiada. Tekst dla obsługi sklepu."""


class Refused(Exception):
    """Panel nie przyjął loginu i hasła."""


class NothingToPlay(Exception):
    """Zgłoszenia nie ma albo nie ma działającego linku."""


class Panel:
    """Panel odtwarzacza pod podanym adresem. Loguje się dopiero, gdy musi."""

    def __init__(self, url: str, username: str, password: str):
        self.url, self.username, self.password, self._cookie = url, username, password, ""

    def __repr__(self) -> str:  # bez hasła w logach
        return f"Panel({self.url!r})"

    def _ask(self, method: str, path: str, body: dict | None = None) -> tuple[int, object, str]:
        u = urlsplit(self.url)
        # http.client: bez przekierowań i pośrednika ze zmiennych środowiskowych, więc hasło trafi tylko pod podany adres.
        conn = (http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection)(u.hostname, u.port, timeout=CONNECT_SECONDS)
        timer = None
        try:
            conn.connect()
            conn.sock.settimeout(REQUEST_SECONDS)
            timer = threading.Timer(REQUEST_SECONDS, _cut, [conn.sock])     # limit na całość, a nie na pojedynczy odczyt
            timer.daemon = True
            timer.start()
            conn.request(method, u.path + path, None if body is None else json.dumps(body).encode(),
                         {"Accept": "application/json", "Connection": "close", **({} if body is None else {"Content-Type": "application/json"}),
                          **({"Cookie": f"panel={self._cookie}"} if self._cookie else {})})
            r = conn.getresponse()
            status, data, cookie = r.status, r.read(MAX_ANSWER + 1), r.getheader("Set-Cookie") or ""
        except (OSError, http.client.HTTPException, ValueError):
            raise Unavailable("Odtwarzacz nie odpowiada. Sprawdź, czy jego kontener jest włączony.") from None
        finally:
            if timer:
                timer.cancel()
            conn.close()
        try:
            return status, json.loads(data) if len(data) <= MAX_ANSWER else None, cookie
        except (ValueError, RecursionError):
            return status, None, cookie

    def login(self) -> None:
        status, _, cookie = self._ask("POST", "/api/login", {"user": self.username, "password": self.password})
        if status in (401, 403):
            raise Refused("Odtwarzacz odrzucił login lub hasło")
        name, _, value = cookie.split(";", 1)[0].partition("=")
        if status != 200 or name.strip() != "panel" or not value.strip():
            raise Unavailable("Odtwarzacz nie przyjął logowania")
        self._cookie = value.strip()

    def now(self) -> dict:
        """Co gra, w sprawdzonej postaci: odpowiedź przychodzi z sieci."""
        status, x, _ = self._ask("GET", "/api/now")
        if status != 200 or not isinstance(x, dict) or not isinstance(x.get("state"), str) or not isinstance(x.get("queue"), dict):
            raise Unavailable("Pod tym adresem nie odpowiada panel odtwarzacza Spotify")
        text = lambda k: x[k][:500] if isinstance(x.get(k), str) else ""  # noqa: E731
        number = lambda k: float(x[k]) if isinstance(x.get(k), (int, float)) and 0 <= x[k] < 1e6 else 0.0  # noqa: E731
        return {"state": x["state"], "title": text("title"), "artist": text("artist"), "url": text("url"), "position": number("position"), "length": number("length"),
                "sound": x.get("sound") is not False, "queue": x["queue"].get("state"), "hold": x["queue"].get("hold") is True}

    def tell(self, path: str, body: dict | None = None) -> None:
        self._signed("POST", path, body or {})

    def outlet(self) -> dict:
        """Nazwa odtwarzacza i gniazdo, z którego gra; `plugged`: None, gdy karta tego nie wykrywa albo panel jest starszy."""
        x = self._signed("GET", "/api/settings")
        x = x if isinstance(x, dict) else {}
        text = lambda v: v[:100] if isinstance(v, str) and v else None  # noqa: E731
        jacks = {o["id"]: o for o in x.get("outputs") or [] if isinstance(o, dict) and isinstance(o.get("id"), str)} if isinstance(x.get("outputs"), list) else {}
        used = jacks.get(x.get("output")) if isinstance(x.get("output"), str) else None
        found = [o.get("plugged") for o in (jacks.values() if x.get("output") == "both" else [used] if used else []) if isinstance(o.get("plugged"), bool)]
        return {"name": text(x.get("name")), "output": text(used.get("name")) if used else None, "plugged": any(found) if found else None}

    def _signed(self, method: str, path: str, body: dict | None = None) -> object:
        for attempt in range(2):
            if not self._cookie:
                self.login()
            status, data, _ = self._ask(method, path, body)
            if status == 200:
                return data
            if status != 401:
                break
            self._cookie = ""       # sesja wygasła albo panel uruchomiono ponownie
        raise Unavailable("Odtwarzacz nie wykonał polecenia")


def panel(conn: sqlite3.Connection) -> Panel | None:
    cfg = db.get_setting(conn, SETTING)
    return Panel(cfg["url"], cfg["username"], cfg["password"]) if cfg else None


def options(conn: sqlite3.Connection) -> dict:
    return {"again": (db.get_setting(conn, OPTIONS) or {}).get("again", True)}


class Link:
    """Czy nagłośnienie jest teraz gotowe do grania. Sprawdza tylko, gdy ktoś patrzy, i niczego na odtwarzaczu nie zmienia."""

    def __init__(self):
        self._lock = threading.Lock()   # wiele otwartych stron to jedno pytanie do odtwarzacza
        self._key, self._panel, self._result, self._until, self._seen = None, None, None, 0.0, None

    def check(self, conn: sqlite3.Connection, force: bool = False) -> dict | None:
        """None = nie połączono. `force`: bez czekania, aż wynik się zestarzeje."""
        asked = time.monotonic()
        with self._lock:
            cfg = db.get_setting(conn, SETTING)
            if cfg != self._key:
                self._key, self._panel, self._result, self._seen = cfg, panel(conn), None, None
            if self._panel is None:
                return None
            if self._result is None or time.monotonic() > self._until or force and self._result["at"] < asked:
                state = self._look()
                self._result = {**state, "at": time.monotonic()}
                self._until = time.monotonic() + (REFUSED_KEEP if state["state"] == "refused" else CHECK_KEEP)
            return {**{k: v for k, v in self._result.items() if k != "at"}, "seen": self._seen}

    def _look(self) -> dict:
        out = {"state": "offline", "name": None, "output": None, "song": None}
        try:
            now = self._panel.now()
            self._seen = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            outlet = self._panel.outlet()
        except Refused:
            return {**out, "state": "refused"}
        except Unavailable:
            return out
        playing = now["state"] == "playing"
        state = "no_spotify" if now["state"] == "offline" else "elsewhere" if playing and not now["sound"] else "unplugged" if outlet["plugged"] is False else "playing" if playing else "ready"
        return {"state": state, "name": outlet["name"], "output": outlet["output"], "song": {k: now[k] for k in ("title", "artist")} if playing else None}


def _playable(row) -> bool:
    return bool(row and row["spotify_id"] and row["spotify_state"] != "missing")


class Speaker:
    """Jedno odtwarzanie na sklep. Po ponownym uruchomieniu Melodexa trzeba je włączyć jeszcze raz: muzyka nie rusza sama."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._lock, self._wake = threading.RLock(), threading.Event()
        self._run, self._panel = 0, None
        self._told = 0                      # ile razy ktoś wstrzymał albo wznowił: odpowiedź odtwarzacza sprzed polecenia jest nieaktualna
        self.on, self.note = False, None
        self._clear()

    def _clear(self) -> None:
        self._todo: deque = deque()
        self._filter = {"status": None, "q": "", "sort": "votes"}
        self._order: list[int] = []         # zagrane w tej rundzie, na końcu bieżące
        self._total = 0
        self._request, self._now, self._error, self._lost = None, None, None, None
        self._fails, self._replay = 0, False
        self._fresh("")

    def _fresh(self, old: str) -> None:
        """Nowe zgłoszenie: jeszcze nic z niego nie słychać. `old`: adres tego, co grało przed nim."""
        self._began, self._old, self._heard, self._base = time.monotonic(), old, False, ""
        self._contents: spotify.Contents | None = None      # nieznane sprawdzamy ponownie przy każdym kolejnym utworze
        self._asked = 0
        self._songs, self._left, self._at, self._strange, self._quiet = 0, 1e9, 0.0, None, None

    # --- polecenia (wątki żądań) ---------------------------------------------------

    def turn_on(self, conn: sqlite3.Connection, request_id: int | None = None, **filters) -> None:
        """Od początku listy albo od podanego zgłoszenia. Filtr i kolejność zostają do wyłączenia."""
        if request_id is not None and not _playable(requests.get(conn, request_id, None)):
            raise NothingToPlay
        with self._lock:
            if not self.on:
                self._clear()
                self._panel, self.on, self.note = panel(conn), True, None
                self._run += 1
                threading.Thread(target=self._loop, args=(self._run,), name="melodex-speaker", daemon=True).start()
            self._filter = {**self._filter, **filters}
            self._todo.append(request_id if request_id is not None else "next")
        self._wake.set()

    def turn_off(self, note: str | None = None, quiet: bool = True) -> None:
        """`quiet`: zatrzymaj też muzykę; nie, gdy gra już coś cudzego."""
        with self._lock:
            if not self.on:
                return
            p, playing = self._panel, self._request is not None
            self._run += 1
            self.on, self.note, self._request, self._now = False, note, None, None
        self._wake.set()
        if quiet and playing:
            self._silence(p)

    @staticmethod
    def _silence(p: Panel) -> None:
        try:
            p.tell("/api/pause")
        except (Unavailable, Refused) as exc:
            log.warning("Odsłuch zgłoszeń: nie udało się zatrzymać muzyki: %s", exc)

    def step(self, what: str) -> None:
        """„next” albo „previous”."""
        with self._lock:
            if self.on:
                self._todo.append(what)
        self._wake.set()

    def pause(self, on: bool) -> None:
        with self._lock:
            p, now = self._panel if self.on else None, self._now
        if p is None:
            return
        if now and now["queue"] == "break":     # przerwa między utworami playlisty: zatrzymujemy odliczanie
            p.tell("/api/queue", {"action": "hold", "on": on})
        else:
            p.tell("/api/pause" if on else "/api/resume")
        with self._lock:        # odpowiedź od razu z nowym stanem, zanim wątek zapyta odtwarzacz
            self._told += 1
            if now and self._now and self._now["url"] == now["url"]:
                if now["queue"] == "break":
                    self._now = {**self._now, "hold": on}
                elif self._now["state"] in ("playing", "paused"):
                    self._now = {**self._now, "state": "paused" if on else "playing"}
        self._wake.set()

    def stop(self) -> None:
        """Zamykanie Melodexa: muzyka gra do końca utworu, a kolejnych nie puszczamy."""
        self.turn_off(quiet=False)

    def view(self) -> dict:
        with self._lock:
            now, r = self._now, self._request
            state = None
            if self.on:
                state = "offline" if self._error else "starting" if not self._heard or now is None else \
                    "paused" if now["state"] == "paused" and now["queue"] != "break" or now["hold"] else "playing"
            song = now and self._heard and {k: now[k] for k in ("title", "artist", "position", "length")}
            return {"on": self.on, "state": state, "request": r, "song": song or None, "elsewhere": bool(state == "playing" and now["state"] == "playing" and not now["sound"]),
                    "done": len(self._order), "total": max(self._total, len(self._order)), "error": self._error, "note": self.note,
                    "songs": {"at": self._songs, "total": self._contents and max(self._songs, self._contents.total)} if state and r and r["kind"] == "playlist" and self._heard else None}

    # --- wątek ---------------------------------------------------------------------

    def _mine(self, run: int) -> bool:
        return self.on and run == self._run

    def _loop(self, run: int) -> None:
        while self._mine(run):
            pause = POLL
            try:
                self._turn(run)
                with self._lock:
                    if self._mine(run):
                        self._error = self._lost = None
                        if self._heard and self._now and self._now["state"] == "playing" and self._now["length"]:
                            pause = min(POLL, max(POLL / 5, self._now["length"] - self._now["position"] - 1))
            except Refused as exc:
                self._end(run, f"{exc}. Popraw dane w ustawieniach zgłoszeń.")
            except Unavailable as exc:
                self._offline(run, str(exc))
                pause = POLL * 3
            except sqlite3.Error as exc:    # np. zajęta baza; następna próba za chwilę
                log.warning("Odsłuch zgłoszeń: %s", exc)
            except Exception:
                log.exception("Odsłuch zgłoszeń przerwany")
                self._end(run, "Odtwarzanie przerwał nieoczekiwany błąd. Włącz je ponownie.")
            if not self._todo and not self._replay:
                self._wake.wait(pause)
            elif self._error:
                time.sleep(pause)
            self._wake.clear()

    def _turn(self, run: int) -> None:
        with self._lock:
            todo = self._todo.popleft() if self._todo else None
        if todo is not None:
            self._choose(run, todo)
        if self._replay:
            old = self._panel.now()
            if old["state"] == "offline":
                raise Unavailable("Spotify na odtwarzaczu jest wyłączone")
            with self._lock:
                if not self._mine(run) or self._request is None:
                    return
                link = self._request["url"]
            self._panel.tell("/api/play", {"link": link})
            with self._lock:
                if not self._mine(run):
                    return
                self._replay = False
                self._fresh(old["url"])
        self._look(run)
        told = self._told
        now = self._panel.now()
        with self._lock:
            if self._mine(run) and not self._todo and self._request and told == self._told:     # inaczej zapyta od razu jeszcze raz
                self._watch(run, now)

    def _look(self, run: int) -> None:
        """Zawartość playlisty, bo Spotify po jej końcu samo dogrywa podobne utwory. Bez blokady, bo pyta sieć."""
        with self._lock:
            r, songs = self._request, max(1, self._songs)
            if not self._mine(run) or not r or r["kind"] != "playlist" or self._contents or self._asked >= songs:
                return
            self._asked = songs
        found = spotify.contents(spotify.reference(r["url"]))
        with self._lock:
            if self._mine(run) and self._request is r:
                self._contents = found

    def _choose(self, run: int, what) -> None:
        """Lista jest za każdym razem świeża, więc nowe zgłoszenia dołączają same."""
        with db.closing(db.connect(self.db_path)) as conn:
            f, again = self._filter, options(conn)["again"]
            _, rows, _ = requests.page(conn, None, f["status"], f["q"], f["sort"], 10_000, 0, True)
            picked = requests.get(conn, what, None) if isinstance(what, int) else None
        with self._lock:
            if not self._mine(run):
                return
            row = None
            if isinstance(what, int):
                row = picked if _playable(picked) else None
            elif what == "previous" and len(self._order) > 1:
                self._order.pop()
                row = next((r for r in rows if r["id"] == self._order[-1]), None)
            if row is None:
                row = next((r for r in rows if r["id"] not in self._order), None)
                if row is None and rows and self._order and again:
                    self._order, row = [], rows[0]
            if row is not None:
                self._order = [*(i for i in self._order if i != row["id"]), row["id"]]
                self._total, self._now, self._heard, self._replay = len(rows), None, False, True
                self._request = {"id": row["id"], "title": row["title"], "artist": row["artist"], "votes": row["votes"], "url": spotify.url(row["spotify_id"]),
                                 "kind": "playlist" if spotify.is_playlist(row["spotify_id"]) else "track"}
                return
        self._end(run, "To już wszystkie zgłoszenia ze Spotify." if rows else "Żadne z tych zgłoszeń nie ma działającego linku do Spotify.")

    def _end(self, run: int, note: str, quiet: bool = True) -> None:
        with self._lock:
            if self._mine(run):
                p, quiet = self._panel, quiet and self._request is not None
                self.turn_off(note, quiet=False)
                if quiet:       # osobno, bo blokada nie może czekać na sieć
                    threading.Thread(target=self._silence, args=(p,), name="melodex-speaker-off", daemon=True).start()

    def _offline(self, run: int, text: str) -> None:
        with self._lock:
            if not self._mine(run):
                return
            self._error, self._lost = text, self._lost or time.monotonic()
            late = time.monotonic() - self._lost > OFFLINE
        if late:
            self._end(run, f"Odtwarzanie wyłączone: {text[0].lower()}{text[1:]}", quiet=False)

    def _next(self) -> None:
        self._todo.append("next")

    def _watch(self, run: int, now: dict) -> None:
        """Co wynika z tego, co odtwarzacz robi teraz. Woła `_turn` z założoną blokadą."""
        t = time.monotonic()
        if now["state"] == "offline":
            self._replay = True     # po powrocie bieżące zgłoszenie zagra od początku
            raise Unavailable("Spotify na odtwarzaczu jest wyłączone")
        self._now = now
        left = now["length"] - now["position"] if now["length"] else 1e9
        playing, rest = now["state"] == "playing", now["queue"] == "break"
        if now["queue"] == "playing":
            return self._end(run, "Odtwarzanie zgłoszeń wyłączone, bo na odtwarzaczu ruszyła jego własna kolejka.", quiet=False)
        if not self._heard:
            if playing and (now["url"] != self._old or now["position"] <= t - self._began + 3):
                self._heard, self._base, self._songs, self._fails = True, now["url"], 1, 0
            elif t - self._began > START:
                self._fails += 1
                if self._fails >= MAX_FAILS:
                    return self._end(run, "Odtwarzacz nie zagrał trzech zgłoszeń z rzędu. Sprawdź w jego panelu, czy Spotify jest zalogowane.")
                self._next()
            return
        if now["state"] == "finished":
            return self._next()
        if self._request["kind"] == "track":
            if now["url"] != self._base:
                if t - self._began < SETTLE:
                    self._base = now["url"]
                elif self._strange is None:
                    self._strange = t
                elif t - self._strange > STRANGE:
                    if self._left > CROSSFADE:
                        return self._end(run, CHOSEN, quiet=False)
                    return self._next()
                return
            self._strange = None
        else:
            if playing and self._contents and self._contents.foreign(now["url"], now["title"]) and (self._strange or now["url"] != self._base and self._left > CROSSFADE and t - self._began >= SETTLE):
                self._strange = self._strange or t      # zmiana w środku utworu na coś spoza playlisty
                if t - self._strange > STRANGE:
                    return self._end(run, CHOSEN, quiet=False)
                return
            self._strange = None
            if self._list(now, t, left, playing, rest):
                return self._next()
        # Cisza po końcu: Spotify nie miało już czego zagrać.
        if now["state"] == "stopped" or now["state"] == "paused" and not rest and self._left <= 3:
            self._quiet = self._quiet or t
            if t - self._quiet > QUIET:
                self._next()
            return
        self._quiet = None
        if playing:
            self._left, self._at = left, now["position"]

    def _list(self, now: dict, t: float, left: float, playing: bool, rest: bool) -> bool:
        """Czy playlista zagrała cała. Bez znanej długości czekamy, aż zapadnie cisza."""
        over = now["url"] == self._base and self._left <= CROSSFADE and now["position"] < min(10, self._at)    # ten sam utwór od nowa
        if playing and not rest and (now["url"] != self._base or over):
            if t - self._began >= SETTLE_LIST:
                self._songs += 1
            self._base = now["url"]
        total = self._contents.total if self._contents else 1e9
        return self._songs > total or self._songs == total and (rest or playing and left <= 1)
