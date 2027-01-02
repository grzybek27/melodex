"""Odsłuch zgłoszeń przez nagłośnienie: atrapa panelu odtwarzacza, prawdziwy wątek z krótkimi czasami."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from melodex import speaker, spotify
from test_accounts import admin, make_user, other  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_lists import ids, ola  # noqa: F401 — fixtures

A, B, C = ("https://open.spotify.com/track/" + x * 22 for x in "ABC")
P = "https://open.spotify.com/playlist/" + "P" * 22
LOGIN = {"username": "biuro", "password": "tajne-haslo"}


def jacks(speakers, headphones):
    return [{"id": "speakers", "name": "Głośniki", "plugged": speakers}, {"id": "headphones", "name": "Słuchawki", "plugged": headphones}, {"id": "both", "name": "Oba", "plugged": None}]


class Player:
    """Tyle z panelu, ile używa Melodex. `asked`: puszczone linki i polecenia po kolei."""

    def __init__(self):
        self.asked, self.token, self.logins, self.down, self.mute = [], None, 0, False, False
        self.now = {"state": "stopped", "title": "", "artist": "", "url": "", "position": 0, "length": 0, "sound": True, "queue": {"state": "idle", "hold": False}}
        self.settings, self.password = {"name": "Biuro", "output": "speakers", "outputs": jacks(True, False)}, LOGIN["password"]
        me = self

        class H(BaseHTTPRequestHandler):
            def reply(self, code, data, cookie=None):
                body = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                if cookie:
                    self.send_header("Set-Cookie", f"panel={cookie}; Path=/; HttpOnly")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/api/settings" and not me.down:
                    ok = me.token is not None and self.headers.get("Cookie") == f"panel={me.token}"
                    return self.reply(200 if ok else 401, me.settings if ok else {})
                self.reply(500 if me.down else 200, me.now)

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert self.headers["Content-Type"] == "application/json"
                if self.path == "/api/login":
                    me.logins += 1
                    if (data["user"], data["password"]) != (LOGIN["username"], me.password):
                        return self.reply(403, {"error": "Zły login lub hasło"})
                    me.token = f"t{me.logins}"
                    return self.reply(200, {}, me.token)
                if me.token is None or self.headers.get("Cookie") != f"panel={me.token}":
                    return self.reply(401, {})
                if self.path == "/api/play":
                    me.asked.append(data["link"])
                    if not me.mute:
                        me.song(data["link"])
                else:
                    me.asked.append(self.path.removeprefix("/api/") + (f" {data['on']}" if "on" in data else ""))
                    if self.path in ("/api/pause", "/api/resume"):
                        me.set(state="paused" if self.path == "/api/pause" else "playing")
                self.reply(200, {})

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def set(self, queue=None, hold=False, **more):
        self.now = {**self.now, **more, "queue": {"state": queue or "idle", "hold": hold}}

    def song(self, url, **more):
        self.set(**{"state": "playing", "url": url, "title": url[-3:], "artist": "Ktoś", "position": 1, "length": 200, **more})

    @property
    def links(self):
        return [x for x in self.asked if x.startswith("https:")]


@pytest.fixture()
def player():
    p = Player()
    yield p
    p.server.shutdown()


@pytest.fixture()
def shop(admin, ola, player, monkeypatch):
    for name, value in {"POLL": 0.02, "START": 0.4, "SETTLE": 0.0, "SETTLE_LIST": 0.0, "STRANGE": 0.15, "QUIET": 0.15, "OFFLINE": 0.6}.items():
        monkeypatch.setattr(speaker, name, value)
    monkeypatch.setattr(spotify, "contents", lambda ref: None)
    monkeypatch.setattr(spotify, "title", lambda ref: "Lista" if spotify.is_playlist(ref) else "Utwór")
    r = admin.put("/api/settings/speaker", json={"url": player.url + "/", **LOGIN})
    assert r.status_code == 200, r.text
    assert r.json() == {"url": player.url, "username": "biuro", "has_password": True}
    admin.ola = ola
    yield admin
    admin.app.state.speaker.turn_off(quiet=False)


def ask(shop, *links):
    """Zgłoszenia od najstarszego; grają od najnowszego."""
    out = []
    for link in links:
        r = shop.ola.post("/api/requests", json={"title": f"Utwór {link[-1]}", "artist": "Ktoś", "spotify": link})
        assert r.status_code == 201, r.text
        out.append(r.json()["id"])
    return out


def view(c):
    r = c.get("/api/requests/speaker")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
    return r.json()


def until(check, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if x := check():
            return x
        time.sleep(0.01)
    raise AssertionError("nie doczekał się")


def on(c, **body):
    r = c.put("/api/requests/speaker", json={"on": True, **body})
    assert r.status_code == 200, r.text


def played(shop, player, *links):
    until(lambda: len(player.links) >= len(links) and view(shop)["state"] != "starting")
    assert player.links == list(links)


def test_connection_is_checked_and_password_never_returned(admin, player):
    put = lambda **x: admin.put("/api/settings/speaker", json={"url": player.url, **LOGIN, **x})  # noqa: E731
    assert put(password="zle").status_code == 422 and put(url="ftp://x").status_code == 422 and put(username="").status_code == 422
    assert "nie odpowiada" in put(url="http://127.0.0.1:9").json()["detail"]
    assert admin.get("/api/settings/speaker").json() == {"url": None, "username": None, "has_password": False}
    assert admin.put("/api/requests/speaker", json={"on": True}).status_code == 409
    assert put().status_code == 200
    assert put(password="").status_code == 200
    # Zapisanego hasła nie wysyłamy nigdzie indziej ani na inne konto.
    before = player.logins
    assert put(url=player.url.replace("127.0.0.1", "localhost"), password="").status_code == 422 and put(username="inny", password="").status_code == 422
    assert player.logins == before
    for path in ("/api/settings/speaker", "/api/requests/speaker"):
        assert LOGIN["password"] not in admin.get(path).text
    r = admin.put("/api/settings/speaker", json={"url": [], "username": {}, "password": "sekret-w-bledzie"})
    assert r.status_code == 422 and "sekret" not in r.text
    assert admin.delete("/api/settings/speaker").json()["has_password"] is False


def test_requests_play_one_after_another_without_a_browser(shop, player):
    a, b = ask(shop, A, B)
    assert view(shop) == {"configured": True, "on": False, "state": None, "request": None, "song": None, "elsewhere": False, "done": 0, "total": 0,
                          "error": None, "note": None, "songs": None, "again": True}
    on(shop)
    played(shop, player, B)
    v = view(shop)
    assert v["on"] and v["state"] == "playing" and v["request"]["id"] == b and v["request"]["kind"] == "track" and v["song"]["position"] == 1 and (v["done"], v["total"]) == (1, 2)
    player.set(state="finished")
    played(shop, player, B, A)
    c, = ask(shop, C)               # doszło w trakcie: zagra jeszcze w tej rundzie
    player.set(state="finished")
    played(shop, player, B, A, C)
    player.set(state="finished")    # od nowa
    until(lambda: len(player.links) == 4)
    assert player.links[-1] == C
    assert shop.put("/api/requests/speaker", json={"again": False}).json()["again"] is False
    for _ in range(2):
        n = len(player.links)
        until(lambda: view(shop)["state"] == "playing")
        player.set(state="finished")
        until(lambda: len(player.links) > n)
    until(lambda: view(shop)["state"] == "playing")
    player.set(state="finished")
    until(lambda: not view(shop)["on"])
    assert "wszystkie" in view(shop)["note"]


def test_pause_wins_with_an_older_answer(shop, player):
    """Odtwarzacz odpowiada „gra”, a zanim ta odpowiedź dotrze, ktoś naciska pauzę."""
    a, = ask(shop, A)
    shop.put("/api/requests/speaker", json={"id": a})
    played(shop, player, A)
    sp = shop.app.state.speaker
    real, asking, go, old = sp._panel.now, threading.Event(), threading.Event(), []

    def slow():
        x = real()
        if not go.is_set():
            old.append(x["state"])
            asking.set()
            go.wait(5)
        return x
    sp._panel.now = slow
    assert asking.wait(5)
    assert shop.post("/api/requests/speaker/pause").json()["state"] == "paused"
    seen = []
    watch, sp._watch = sp._watch, lambda run, now: (seen.append(now["state"]), watch(run, now))
    go.set()
    until(lambda: seen)
    assert old == ["playing"] and set(seen) == {"paused"} and view(shop)["state"] == "paused"


def test_buttons(shop, player):
    a, b = ask(shop, A, B)
    assert shop.put("/api/requests/speaker", json={"id": 999}).status_code == 404
    assert shop.put("/api/requests/speaker", json={"id": a}).status_code == 200
    played(shop, player, A)
    press = lambda x: shop.post(f"/api/requests/speaker/{x}")  # noqa: E731
    assert press("pause").json()["state"] == "paused"
    time.sleep(0.3)
    assert view(shop)["state"] == "paused" and player.links == [A]     # pauza to nie koniec
    assert press("resume").json()["state"] == "playing"
    press("next")
    played(shop, player, A, B)
    press("previous")
    played(shop, player, A, B, A)
    assert press("skok").status_code == 422
    r = shop.put("/api/requests/speaker", json={"on": False})
    assert r.json()["on"] is False and player.asked[-1] == "pause"
    n = len(player.asked)
    assert press("next").json()["on"] is False
    player.set(state="finished")
    time.sleep(0.1)
    assert len(player.asked) == n


def holds(monkeypatch, *links, total=None):
    """Zawartość playlisty według Spotify."""
    found = spotify.Contents(total or len(links), frozenset(x[-22:] for x in links), frozenset(x[-3:].lower() for x in links))
    monkeypatch.setattr(spotify, "contents", lambda ref: found)


def test_whole_playlist_plays_and_then_the_next_request(shop, player, monkeypatch):
    holds(monkeypatch, P, B, C)
    a, p = ask(shop, A, P)
    on(shop)
    played(shop, player, P)
    assert view(shop)["songs"] == {"at": 1, "total": 3}
    player.set(position=199)
    time.sleep(0.1)
    player.song(B)
    until(lambda: view(shop)["songs"]["at"] == 2)
    player.set(queue="break", state="paused", url=C, position=0)     # przerwa po drugim utworze
    time.sleep(0.3)
    assert view(shop)["state"] == "playing" and player.links == [P]
    shop.post("/api/requests/speaker/pause")
    assert player.asked[-1] == "queue True"
    player.song(C)
    until(lambda: view(shop)["songs"]["at"] == 3)
    assert player.links == [P]
    player.set(queue="break", state="paused")                        # po ostatnim nie czekamy na dogrywane przez Spotify
    played(shop, player, P, A)


def test_playlist_without_breaks_and_of_unknown_length(shop, player, monkeypatch):
    ask(shop, A, P)
    on(shop)
    played(shop, player, P)
    assert view(shop)["songs"] == {"at": 1, "total": None}
    holds(monkeypatch, total=2)                                      # Spotify odpowiedziało dopiero przy drugim utworze
    player.song(B)
    until(lambda: view(shop)["songs"] == {"at": 2, "total": 2})
    player.set(position=199.5)
    played(shop, player, P, A)
    monkeypatch.setattr(spotify, "contents", lambda ref: None)
    player.set(state="finished")
    until(lambda: len(player.links) == 3 and view(shop)["state"] == "playing")
    player.song(P, position=198)
    time.sleep(0.1)
    player.set(state="paused", position=0)                           # koniec playlisty: cisza
    until(lambda: len(player.links) == 4)


def test_music_from_outside_the_playlist(shop, player, monkeypatch):
    holds(monkeypatch, P, B)
    ask(shop, A, P)
    on(shop)
    played(shop, player, P)
    time.sleep(0.1)
    player.song(A.replace("A", "Z"), title=B[-3:])                   # inny numer tego samego nagrania
    time.sleep(0.3)
    assert view(shop)["on"]
    player.song(C)
    until(lambda: not view(shop)["on"])
    assert "ktoś puścił" in view(shop)["note"] and player.asked == [P]


def test_playlist_contents_from_the_public_page(monkeypatch):
    rows = [{"uri": f"spotify:track:{x * 22}", "title": t, "isPlayable": ok} for x, t, ok in (("A", "Zażółć gęślą (Remix)", True), ("B", "Go", True), ("C", "Niedostępny", False))]
    page = lambda rows: '<script id="__NEXT_DATA__" type="application/json">' + json.dumps({"props": {"pageProps": {"state": {"data": {"entity": {"trackList": rows}}}}}}) + "</script>"  # noqa: E731
    asked = []

    def serve(answers):
        def get(path):
            asked.append(path)
            if path not in answers:
                raise spotify.Unavailable
            return answers[path]
        monkeypatch.setattr(spotify, "_page", get)

    ref, embed, full = "playlist:" + "P" * 22, "/embed/playlist/" + "P" * 22, "/playlist/" + "P" * 22
    serve({embed: page(rows)})
    found = spotify.contents(ref)
    assert found.total == 2 and asked == [embed]
    assert not found.foreign(A, "x") and not found.foreign(C, "Zażółć gęślą") and not found.foreign(C, "GO") and found.foreign(C, "Coś innego")
    serve({embed: page(rows * 40), full: '<meta name="music:song_count" content="250"/>'})
    found = spotify.contents(ref)
    assert found.total == 250 and not found.foreign(C, "Coś innego")    # znamy tylko pierwsze sto, więc nic nie jest na pewno obce
    for broken in ({}, {embed: "<html>"}, {embed: page([None])}, {full: '<meta name="music:song_count" content="0"/>'}):
        serve(broken)
        assert spotify.contents(ref) is None


def test_someone_elses_music_wins(shop, player):
    ask(shop, A, B)
    on(shop)
    played(shop, player, B)
    time.sleep(0.1)
    player.song(C)
    until(lambda: not view(shop)["on"])
    assert "ktoś puścił" in view(shop)["note"] and player.asked == [B]    # ani pauzy, ani kolejnego zgłoszenia
    on(shop)
    until(lambda: len(player.links) == 2 and view(shop)["state"] == "playing")
    player.set(queue="playing")
    until(lambda: not view(shop)["on"])
    assert "kolejka" in view(shop)["note"]


def test_silent_player_stops_after_three_tries(shop, player):
    ask(shop, A, B)
    player.mute = True
    on(shop)
    until(lambda: not view(shop)["on"])
    assert player.links == [B, A, B] and "trzech" in view(shop)["note"]


def test_player_that_disappears(shop, player):
    ask(shop, A)
    on(shop)
    played(shop, player, A)
    player.down = True
    until(lambda: view(shop)["state"] == "offline")
    player.down = False
    until(lambda: view(shop)["state"] == "playing")
    assert player.links == [A]                  # sama przerwa w sieci niczego nie zaczyna od nowa
    player.set(state="offline")
    until(lambda: view(shop)["state"] == "offline")
    player.set(state="stopped", url="")
    played(shop, player, A, A)                  # Spotify uruchomiło się ponownie
    player.token = None                         # panel też: loguje się jeszcze raz
    player.set(state="finished")
    played(shop, player, A, A, A)
    player.down = True
    until(lambda: not view(shop)["on"])
    assert "nie odpowiada" in view(shop)["note"]


def test_no_links_and_filters(shop, player):
    on(shop)
    until(lambda: not view(shop)["on"])
    assert "działającego linku" in view(shop)["note"] and player.asked == []
    ask(shop, A, B)
    on(shop, q="utwór A")
    played(shop, player, A)
    player.set(state="finished")
    until(lambda: len(player.links) == 2)
    assert player.links == [A, A]


def test_only_the_request_desk_may_control(shop, player):
    c = make_user(shop, {"email": "biuro@example.com", "password": "haslo-biuro", "name": "Biuro"})
    assert c.get("/api/requests/speaker").status_code == 403 and other(shop).get("/api/requests/speaker").status_code == 401
    assert shop.patch(f"/api/users/{c.user['id']}", json={"helper": True}).status_code == 200
    assert view(c)["configured"] is True
    assert c.get("/api/settings/speaker").status_code == 403
    assert "127.0.0.1" not in c.get("/api/requests/speaker").text


def test_status(shop, player):
    def look(fresh=True):
        r = shop.get("/api/requests/speaker/status", params={"fresh": fresh})
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store" and "127.0.0.1" not in r.text and LOGIN["password"] not in r.text
        return r.json()["link"]

    state = lambda: look()["state"]  # noqa: E731
    x = look()
    assert (x["state"], x["name"], x["output"], x["song"]) == ("ready", "Biuro", "Głośniki", None) and x["seen"].endswith("Z")
    player.song(A)
    assert look(False)["state"] == "ready"      # świeży wynik wystarcza wszystkim otwartym stronom
    assert look()["song"] == {"title": "AAA", "artist": "Ktoś"} and state() == "playing"
    player.set(sound=False)
    assert state() == "elsewhere"
    player.set(state="paused")
    for output, plugs, expected in (("speakers", (False, True), "unplugged"), ("headphones", (False, True), "ready"), ("both", (False, False), "unplugged"),
                                    ("both", (True, False), "ready"), ("speakers", (None, None), "ready"), ("", (True, True), "ready")):
        player.settings = {"name": "Biuro", "output": output, "outputs": jacks(*plugs)}
        assert state() == expected, (output, plugs)
    for odd in ({}, {"name": 5, "output": ["x"], "outputs": "tak"}, {"output": "speakers", "outputs": [None, {"id": 3}, {"id": "speakers", "plugged": "nie"}]}):
        player.settings = odd                   # starszy albo dziwny panel
        assert state() == "ready", odd
    player.set(state="offline")
    assert state() == "no_spotify"
    player.set(state="stopped")
    logins, player.token = player.logins, None  # panel uruchomiony ponownie
    assert state() == "ready" and player.logins == logins + 1
    player.token, player.password = None, "nowe"
    assert state() == "refused"
    logins = player.logins
    assert [look(False)["state"] for _ in range(5)] == ["refused"] * 5 and player.logins == logins
    player.password = LOGIN["password"]
    assert state() == "ready"
    player.down, seen = True, look()["seen"]
    gone = look()
    assert gone["state"] == "offline" and gone["seen"] == seen
    assert player.asked == []                   # samo sprawdzanie niczego nie puszcza ani nie zatrzymuje
    shop.delete("/api/settings/speaker")
    assert look() is None and look(False) is None


def test_many_open_pages_ask_the_player_once(shop, player):
    from concurrent.futures import ThreadPoolExecutor
    before = player.logins
    with ThreadPoolExecutor(8) as pool:
        states = list(pool.map(lambda _: shop.get("/api/requests/speaker/status").json()["link"]["state"], range(8)))
    assert states == ["ready"] * 8 and player.logins - before <= 1
