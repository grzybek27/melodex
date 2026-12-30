"""Separacja wokal/podkład: endpointy Melodexa z atrapą usługi na prawdziwym gnieździe Unix."""
from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingMixIn, UnixStreamServer

import pytest
from fastapi.testclient import TestClient

from melodex import auth, db, stems
from melodex.config import Settings
from melodex.main import create_app
from test_api import PASSWORD, library, login, tracks  # noqa: F401 — fixture library

AUDIO = bytes(range(256)) * 40


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    state: dict = {}

    def address_string(self):
        return "unix"

    def log_message(self, *a):
        pass

    def reply(self, code, data=None, raw=None, headers=()):
        body = raw if raw is not None else (b"" if data is None else json.dumps(data).encode())
        self.send_response(code)
        for k, v in headers:
            self.send_header(k, v)
        if raw is None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def job(self, ready, kind="jobs"):
        files = {s: {"name": f"{s}.mp3", "ext": "mp3", "size": len(AUDIO)} for s in (stems.STEMS if kind == "jobs" else ("no_drums", "no_bass")) if s not in self.state.get("without", ())} if ready else None
        return {"status": "ready" if ready else "queued", "progress": 1.0 if ready else 0.0, "error": None,
                "queue_position": 0 if ready else 1, "files": files, **self.state.get("job", {})}

    def do_GET(self):
        st, path = self.state, self.path.split("?")[0]
        if path == "/status":
            return self.reply(200, {"version": "t", "config": st["config"], **({k: True for k in ("mix", "mix_level") if st.get(k)}), **st.get("status", {})})
        kind, key, name = re.fullmatch(r"/(jobs|instruments)/([^/]+)(?:/(\w+))?", path).groups()
        if key not in st.get(kind, {}):
            return self.reply(404, {"detail": "Brak zadania"})
        if not name:
            return self.reply(200, self.job(st["ready"], kind))
        st["served"] = name if kind == "jobs" else f"{kind}/{name}"
        st["if_range"] = self.headers.get("If-Range")
        rng = re.fullmatch(r"bytes=(\d+)-(\d+)", self.headers.get("Range", ""))
        if rng:
            a, b = int(rng[1]), int(rng[2])
            return self.reply(206, raw=AUDIO[a:b + 1], headers=[("Content-Type", "audio/mpeg"), ("Content-Range", f"bytes {a}-{b}/{len(AUDIO)}")])
        self.reply(200, raw=AUDIO, headers=[("Content-Type", "audio/mpeg"), ("Accept-Ranges", "bytes")])

    do_HEAD = do_GET

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.state.get("full"):
            return self.reply(429, {"detail": "Kolejka separacji jest pełna. Spróbuj za chwilę."})
        kind = self.path.split("/")[1]
        if kind == "models" or (kind == "instruments" and kind not in self.state):
            self.state.setdefault("models", []).append(self.path)
            return self.reply(202, {}) if kind == "models" else self.reply(404, {"detail": "Not Found"})
        self.state[kind][self.path.split("?")[0].split("/")[2]] = body
        self.state["query"] = self.path
        self.reply(202, self.job(False, kind))

    def do_PUT(self):
        changes = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if changes.get("threads", 0) > 4:
            return self.reply(422, {"detail": "Kontener separacji ma 4 rdzeni"})
        self.state["config"].update(changes)
        self.reply(200, self.state["config"])

    def do_DELETE(self):
        if self.path == "/cache":
            return self.reply(200, {"removed": 3})
        self.state["jobs"].pop(self.path.split("/")[2], None)
        self.reply(204)


class Server(ThreadingMixIn, UnixStreamServer):
    daemon_threads = True


@pytest.fixture()
def env(library, tmp_path):  # noqa: F811
    sock = tmp_path / "l" / "s.sock"
    s = Settings(default_music_dir=library / "music", allowed_roots=(library / "music",), data_dir=tmp_path / "data",
                 web_dir=tmp_path / "brak", default_scan_interval=0, stems_socket=sock)
    s.cover_cache.mkdir(parents=True)
    s.waveform_cache.mkdir(parents=True)
    app = create_app(s, background=False)
    with db.closing(db.connect(s.db_path)) as conn:
        db.set_setting(conn, "admin_password", auth.hash_password(PASSWORD))
    app.state.scanner.scan_blocking()
    with TestClient(app) as c:
        yield c, sock


@pytest.fixture()
def client(env):
    c, sock = env
    sock.parent.mkdir()
    Handler.state = {"jobs": {}, "ready": False, "config": {"threads": 0}}
    srv = Server(str(sock), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield c
    srv.shutdown()
    srv.server_close()


def first(c):
    return tracks(c)["items"][0]


def test_without_container(env):
    c, sock = env
    t = first(c)["id"]
    assert c.get("/api/stems").json() == {"available": False, "can_order": False, "max_minutes": 15, "model": None, "models": []}
    assert c.get(f"/api/tracks/{t}/stems").status_code == 503
    login(c)
    assert c.get("/api/settings/stems").json()["state"] == "not_installed"
    sock.parent.mkdir()
    assert c.get("/api/settings/stems").json()["state"] == "offline"
    assert c.put("/api/settings/stems", json={"access": "everyone"}).status_code == 200  # ustawienia Melodexa działają
    assert c.put("/api/settings/stems", json={"worker": {"threads": 2}}).status_code == 503


def test_unreadable_file_is_not_an_offline_container(client):
    class Broken:
        def read(self, size=-1):
            raise OSError(5, "Input/output error")

    with pytest.raises(stems.Unreadable):
        client.app.state.stems.call("POST", "/jobs/1_1", body=Broken(), headers={"Content-Length": "5"})


def test_order_requires_admin_by_default(client):
    t = first(client)["id"]
    assert client.get("/api/stems").json() == {"available": True, "can_order": False, "max_minutes": 15, "model": None, "models": []}
    assert client.post(f"/api/tracks/{t}/stems").status_code == 401
    assert Handler.state["jobs"] == {}
    login(client)
    assert client.get("/api/stems").json()["can_order"] is True
    assert client.put("/api/settings/stems", json={"access": "everyone"}).status_code == 200
    client.post("/api/admin/logout")
    assert client.post(f"/api/tracks/{t}/stems").status_code == 202


def test_order_uploads_file_and_serves_result(client):
    login(client)
    t = first(client)
    url = f"/api/tracks/{t['id']}/stems"
    assert client.get(url).json()["status"] == "none"
    r = client.post(url)
    assert r.status_code == 202 and r.json()["stems"] == [] and r.json()["queue_position"] == 1
    (body,) = Handler.state["jobs"].values()
    assert body == client.get(t["stream_url"]).content
    Handler.state["ready"] = True
    client.post("/api/admin/logout")  # gotowe ścieżki są dla wszystkich
    d = client.get(url).json()
    assert [s["id"] for s in d["stems"]] == ["vocals", "instrumental", "instrumental_level"]
    assert [s["label"] for s in d["stems"]] == ["Wokal", "Podkład", "Podkład wyrównany"]
    part = client.get(d["stems"][0]["stream_url"], headers={"Range": "bytes=5-9"})
    assert part.status_code == 206 and part.content == AUDIO[5:10] and part.headers["content-range"].endswith(str(len(AUDIO)))
    client.get(d["stems"][0]["stream_url"], headers={"Range": "bytes=5-9", "If-Range": '"abc"'})
    assert Handler.state["if_range"] == '"abc"' and "duration=" in Handler.state["query"]
    assert client.head(d["stems"][0]["stream_url"]).headers["content-length"] == str(len(AUDIO))
    before = client.get(f"/api/tracks/{t['id']}").json()["downloads"]
    dl = client.get(d["stems"][1]["download_url"])
    assert dl.content == AUDIO and "podk%C5%82ad" in dl.headers["content-disposition"]
    assert client.get(f"/api/tracks/{t['id']}").json()["downloads"] == before + 1
    assert client.get(f"{url}/drums/stream").status_code == 404


def test_errors_limits_and_disable(client):
    login(client)
    t = first(client)["id"]
    Handler.state["full"] = True
    r = client.post(f"/api/tracks/{t}/stems")
    assert r.status_code == 429 and "Kolejka" in r.json()["detail"]
    assert client.post("/api/tracks/999999/stems").status_code == 404
    db_path = client.app.state.settings.db_path
    with db.closing(db.connect(db_path)) as conn:
        conn.execute("UPDATE tracks SET duration = 3600 WHERE id=?", (t,))
    assert client.post(f"/api/tracks/{t}/stems").status_code == 422
    client.put("/api/settings/stems", json={"enabled": False})
    assert client.get("/api/stems").json()["available"] is False
    assert client.get(f"/api/tracks/{t}/stems").status_code == 404


def test_settings(client):
    for method, url in (("get", "/api/settings/stems"), ("put", "/api/settings/stems"), ("delete", "/api/settings/stems/cache"),
                        ("delete", "/api/tracks/1/stems")):
        assert getattr(client, method)(url).status_code == 401, url
    login(client)
    d = client.put("/api/settings/stems", json={"max_minutes": 20, "worker": {"threads": 2}}).json()
    assert d["state"] == "online" and d["max_minutes"] == 20 and d["worker"]["config"]["threads"] == 2 and d["access"] == "admin"
    bad = client.put("/api/settings/stems", json={"max_minutes": 30, "worker": {"threads": 99}})
    assert bad.status_code == 422 and "4 rdzeni" in bad.json()["detail"]
    assert client.get("/api/settings/stems").json()["max_minutes"] == 20  # błąd kontenera = nic nie zapisano
    for body in ({"access": "x"}, {"max_minutes": 0}, {"max_minutes": 61}):
        assert client.put("/api/settings/stems", json=body).status_code == 422
    assert client.delete("/api/settings/stems/cache").json() == {"removed": 3}
    t = first(client)["id"]
    client.post(f"/api/tracks/{t}/stems")
    assert client.delete(f"/api/tracks/{t}/stems").status_code == 204
    assert client.get(f"/api/tracks/{t}/stems").json()["status"] == "none"


def test_key_identifies_file():
    a = {"id": 1, "path": "/music/a.mp3", "mtime": 1.0, "size": 5}
    keys = {stems.StemsClient.key(t) for t in (a, {**a, "path": "/music/b.mp3"}, {**a, "size": 6}, {**a, "mtime": 1.5})}
    assert len(keys) == 4 and all(re.fullmatch(r"1_\d+", k) for k in keys)


def test_mix(client):
    login(client)
    t = first(client)["id"]
    base = f"/api/tracks/{t}/stems"
    assert client.get(base).json()["mix_url"] is None
    client.post(base)
    Handler.state["ready"] = True
    assert client.get(base).json()["mix_url"] is None                 # kontener separacji sprzed miksera
    Handler.state["mix"] = True
    assert client.get(base).json()["mix_level_url"] is None           # kontener nie zna jeszcze miksera z wyrównanym podkładem
    Handler.state["mix_level"] = True
    levelled = client.get(base).json()["mix_level_url"]
    assert levelled == f"{base}/mix_level/stream" and client.get(levelled).content == AUDIO and Handler.state["served"] == "mix_level"
    url = client.get(base).json()["mix_url"]
    assert url == f"{base}/mix/stream" and client.get(url).content == AUDIO
    part = client.get(url, headers={"Range": "bytes=5-9"})
    assert part.status_code == 206 and part.content == AUDIO[5:10]
    assert client.get(f"{base}/mix/download").status_code == 404      # to nie jest plik do pobrania
    assert client.get(f"{base}/drums/stream").status_code == 404


def test_switches_reach_the_container_as_booleans(client):
    login(client)
    client.put("/api/settings/stems", json={"worker": {"level": False, "threads": 1}})
    assert Handler.state["config"]["level"] is False and Handler.state["config"]["threads"] == 1
