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


class Player:
    """Tyle z panelu, ile używa Melodex. `asked`: puszczone linki i polecenia po kolei."""

    def __init__(self):
        self.asked, self.token, self.logins, self.down, self.mute = [], None, 0, False, False
        self.now = {"state": "stopped", "title": "", "artist": "", "url": "", "position": 0, "length": 0, "sound": True, "queue": {"state": "idle", "hold": False}}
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
                self.reply(500 if me.down else 200, me.now)

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert self.headers["Content-Type"] == "application/json"
                if self.path == "/api/login":
                    me.logins += 1
                    if (data["user"], data["password"]) != (LOGIN["username"], LOGIN["password"]):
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
                          "error": None, "note": None, "take": 3, "again": True}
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


def test_playlist_gives_way_after_the_chosen_number_of_songs(shop, player):
    a, p = ask(shop, A, P)
    shop.put("/api/requests/speaker", json={"take": 3})
    on(shop)
    played(shop, player, P)
    player.song(B)
    time.sleep(0.1)
    player.set(queue="break", state="paused", url=C, position=0)     # przerwa po drugim utworze
    time.sleep(0.3)
    assert view(shop)["state"] == "playing" and player.links == [P]
    shop.post("/api/requests/speaker/pause")
    assert player.asked[-1] == "queue True"
    player.song(C)
    time.sleep(0.1)
    assert player.links == [P]
    player.set(queue="break", state="paused")                        # po trzecim nie czekamy na czwarty
    played(shop, player, P, A)


def test_playlist_without_breaks_and_shorter_than_asked(shop, player):
    ask(shop, A, P)
    shop.put("/api/requests/speaker", json={"take": 1})
    on(shop)
    played(shop, player, P)
    player.song(player.now["url"], position=199.5)
    played(shop, player, P, A)
    player.set(state="finished")
    until(lambda: len(player.links) == 3 and view(shop)["state"] == "playing")
    shop.put("/api/requests/speaker", json={"take": 20})
    player.song(P, position=198)
    time.sleep(0.1)
    player.set(state="paused", position=0)                           # koniec playlisty: cisza
    until(lambda: len(player.links) == 4)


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
