"""Aktualizacje z panelu: znaczniki dla systemd, prośba do Stems, skrypt `update --auto` i nagłówki plików strony."""
from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from melodex import auth, db, stems, update_api
from melodex.config import Settings
from melodex.main import WebFiles, create_app
from test_api import PASSWORD, library, login  # noqa: F401 — fixture library

SCRIPT = Path(__file__).resolve().parents[2] / "install" / "update.sh"


@pytest.fixture()
def client(library, tmp_path, monkeypatch):  # noqa: F811
    app_dir, web = tmp_path / "app", tmp_path / "web"
    (app_dir / "backend").mkdir(parents=True)
    web.mkdir()
    (web / "css").mkdir()
    (web / "index.html").write_text('<link href="css/app.css"><a href="#/">ż</a>', "utf-8")
    (web / "css" / "app.css").write_text("a{}")
    monkeypatch.setattr(update_api, "APP", app_dir)
    monkeypatch.setattr(update_api, "UNIT", app_dir / "unit")
    s = Settings(default_music_dir=library / "music", allowed_roots=(library / "music",), data_dir=tmp_path / "data",
                 web_dir=web, default_scan_interval=0, stems_socket=tmp_path / "l" / "s.sock")
    s.cover_cache.mkdir(parents=True)
    s.waveform_cache.mkdir(parents=True)
    app = create_app(s, background=False)
    with db.closing(db.connect(s.db_path)) as conn:
        db.set_setting(conn, "admin_password", auth.hash_password(PASSWORD))
    with TestClient(app) as c:
        c.app_dir, c.data = app_dir, s.data_dir
        yield c


def test_only_admin(client):
    assert client.get("/api/settings/update").status_code == 401
    assert client.get("/api/settings/update/log").status_code == 401
    assert client.put("/api/settings/update", json={"enabled": True}).status_code == 401
    assert client.post("/api/settings/update/run").status_code == 401
    assert not (client.data / "auto-update").exists() and not (client.data / "update-now").exists()


def test_switch_and_run(client):
    login(client)
    d = client.get("/api/settings/update").json()
    assert d["enabled"] is False and d["melodex"]["supported"] is False and d["melodex"]["last"] is None
    assert d["stems"]["state"] == "not_installed"
    assert client.post("/api/settings/update/run").status_code == 409  # nikt nie odebrałby znacznika
    assert client.put("/api/settings/update", json={"enabled": "tak"}).status_code == 422
    for on in (True, True, False, False):
        assert client.put("/api/settings/update", json={"enabled": on}).json()["enabled"] is on
        assert (client.data / "auto-update").exists() is on
    (client.app_dir / "unit").touch()
    assert client.post("/api/settings/update/run").json()["melodex"]["pending"] is True
    assert (client.data / "update-now").exists()


def test_time(client):
    login(client)
    put = lambda **body: client.put("/api/settings/update", json=body)  # noqa: E731
    d = client.get("/api/settings/update").json()
    assert d["time"] == "04:00" and re.fullmatch(r"\d\d:\d\d", d["server_time"])
    d = put(time="23:30").json()
    assert d["time"] == "23:30" and d["enabled"] is False and not (client.data / "auto-update").exists()
    assert (client.data / "auto-update-time").read_text() == "23:30\n"
    assert put(enabled=True).json()["time"] == "23:30"                       # przełącznik nie rusza godziny
    assert put(time="00:00").json()["enabled"] is True                       # godzina nie rusza przełącznika
    for bad in ("24:00", "4:00", "04:15", "04:00\n", "", "$(id)", 4):
        assert put(time=bad).status_code == 422, bad
    assert client.get("/api/settings/update").json()["time"] == "00:00"
    (client.data / "auto-update-time").write_bytes(b"\xff??")
    assert client.get("/api/settings/update").json()["time"] == "04:00"


@pytest.mark.parametrize("saved,clock,runs", [
    (None, "04 00", True), (None, "04 12", True), (None, "04 30", False), (None, "16 05", False), ("23:30\n", "23 41", True), ("23:30\n", "23 05", False),
    ("23:30\n", "04 05", False), ("08:00\n", "08 09", True), ("$(id)", "04 05", True), ("09:15", "09 15", False)])
def test_script_time(tmp_path, saved, clock, runs):
    if saved is not None:
        (tmp_path / "auto-update-time").write_text(saved)
    code = f". {SCRIPT}\ndate() {{ echo '{clock}'; }}\ndue {tmp_path} && echo tak || echo nie"
    r = subprocess.run(["bash", "-c", code], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
    assert r.stdout == ("tak\n" if runs else "nie\n") and r.stderr == ""


def test_last_result(client):
    login(client)
    (client.app_dir / "backend" / "COMMIT").write_text("0123456789abcdef\n")
    status = client.app_dir / "update-status.json"

    def last(state, hours=0):
        at = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        status.write_text(json.dumps({"state": state, "at": at, "message": "Żółw"}), "utf-8")
        d = client.get("/api/settings/update").json()["melodex"]
        assert d["commit"] == "0123456"
        return d["last"]

    assert last("ok", 100)["message"] == "Żółw" and last("running")["state"] == "running"
    assert last("running", 3)["state"] == "error"  # przerwana, np. wyłączeniem kontenera
    for bad in ("", "[]", "{}", '{"state":"ok","at":5,"message":""}'):
        status.write_text(bad)
        assert client.get("/api/settings/update").json()["melodex"]["last"] is None


def test_log(client):
    login(client)
    get = lambda: client.get("/api/settings/update/log").json()["text"]  # noqa: E731
    assert get() == ""
    log = client.app_dir / "update.log"
    log.write_bytes("=== 2026-12-27 04:03:00 ===\n \x1b[33m⏳\x1b[m Pobieranie\r\n\x00\tŻółw\n".encode() + b"\xff\n")
    assert get() == "=== 2026-12-27 04:03:00 ===\n ⏳ Pobieranie\n\tŻółw\n\ufffd\n"
    log.write_text("".join(f"ż linia {i}\n" for i in range(9000)), "utf-8")
    text = get()
    assert text.endswith("ż linia 8999\n") and text.startswith("ż linia ") and len(text.encode()) <= update_api.LOG_BYTES


def test_stems_log(client, monkeypatch):
    login(client)
    get = lambda: client.get("/api/settings/update/log", params={"part": "stems"})  # noqa: E731
    answer = {}

    def call(self, method, url, *a, **kw):
        assert (method, url) == ("GET", "/update/log")
        if isinstance(answer["is"], Exception):
            raise answer["is"]
        return answer["is"]
    monkeypatch.setattr(stems.StemsClient, "call", call)
    answer["is"] = {"text": "Żółw\n"}
    assert get().json() == {"text": "Żółw\n"} and client.get("/api/settings/update/log").json() == {"text": ""}
    for odd in ({"text": 5}, {}, None):
        answer["is"] = odd
        assert get().json() == {"text": ""}
    for error, status in ((stems.Offline(), 503), (stems.WorkerError(404, "Not Found"), 409), (stems.WorkerError(500, "x"), 502)):
        answer["is"] = error
        assert get().status_code == status and isinstance(get().json()["detail"], str)
    assert client.get("/api/settings/update/log", params={"part": "inne"}).status_code == 422


@pytest.mark.parametrize("rc", [0, 3])
def test_script_log(tmp_path, rc):
    """Ekran i plik dostają to samo, a kod wyjścia zostaje. Poprzednie przebiegi też."""
    code = f"""
. {SCRIPT}
APP={tmp_path}
job() {{ printf 'jeden\\n'; printf 'błąd\\n' >&2; return {rc}; }}
logged job
"""
    for n in (1, 2):
        r = subprocess.run(["bash", "-c", code], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
        assert r.returncode == rc and r.stdout == "jeden\nbłąd\n" and r.stderr == ""
        text = (tmp_path / "update.log").read_text("utf-8")
        assert len(re.findall(r"^=== \d{4}-\d\d-\d\d \d\d:\d\d:\d\d ===\njeden\nbłąd$", text, re.M)) == n
    assert (tmp_path / "update.log").stat().st_mode & 0o777 == 0o640
    (tmp_path / "update.log").unlink()
    (tmp_path / "update.log").mkdir()  # zapis niemożliwy: aktualizacja i tak działa
    r = subprocess.run(["bash", "-c", code], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == rc and r.stdout == "jeden\nbłąd\n"


def test_script_log_survives_interrupt(tmp_path):
    code = f"""
. {SCRIPT}
APP={tmp_path}
job() {{ trap '' INT; sleep 0.3; kill -INT 0; sleep 0.3; echo cofanie; }}  # najpierw chwila na start zapisu
logged job
"""
    subprocess.run(["bash", "-c", code], capture_output=True, text=True, start_new_session=True, env={"PATH": "/usr/bin:/bin"})
    assert (tmp_path / "update.log").read_text("utf-8").endswith("cofanie\n")


def test_web_files_have_versioned_addresses(client):
    page = client.get("/")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-cache" and '<a href="#/">ż</a>' in page.text
    assert client.get("/index.html").text == page.text and client.head("/").status_code == 200
    url = re.search(r'href="(_[0-9a-f]{12}/css/app\.css)"', page.text)[1]
    r = client.get(f"/{url}")
    assert r.text == "a{}" and "immutable" in r.headers["cache-control"] and r.headers["content-type"].startswith("text/css")
    assert client.get(f"/{url}", headers={"If-None-Match": r.headers["etag"]}).status_code == 304
    for old in ("/css/app.css", "/_000000000000/css/app.css"):  # karta sprzed aktualizacji dalej działa
        r = client.get(old)
        assert r.text == "a{}" and r.headers["cache-control"] == "no-cache" and r.headers["cdn-cache-control"] == "no-store"
    v = url.split("/")[0]
    for bad in (f"/{v}/brak.js", f"/{v}/..%2f..%2fdata%2fmelodex.db", f"/{v}/%2e%2e/%2e%2e/data/melodex.db"):
        r = client.get(bad)
        assert r.status_code == 404 and "immutable" not in r.headers.get("cache-control", "")


def test_web_version_follows_content(tmp_path):
    (tmp_path / "a.js").write_text("1")
    one = WebFiles(tmp_path).version
    assert WebFiles(tmp_path).version == one
    (tmp_path / "a.js").write_text("2")
    assert WebFiles(tmp_path).version != one


@pytest.mark.parametrize("flag,asked,skip", [(None, None, None), ("auto-update", "false", "1"), ("update-now", "true", "")])
@pytest.mark.parametrize("fails", [False, True])
def test_script_auto(tmp_path, flag, asked, skip, fails):
    """`auto` z prawdziwego skryptu; polecenie update i curl zastępują atrapy."""
    data = tmp_path / "data"
    data.mkdir()
    if flag:
        (data / flag).touch()
    code = f"""
. {SCRIPT}
APP={tmp_path}
curl() {{ echo "$*" > {tmp_path}/curl; return 7; }}
due() {{ return 0; }}
bash() {{ echo "[$UPDATE_SKIP_FAILED]" > {tmp_path}/ran; printf ' \\033[33m⏳\\033[m Pobieranie\\n \\033[1;92m✔️ \\033[m Łódź: 1 → 2\\n'; return {int(fails)}; }}
auto
"""
    r = subprocess.run(["bash", "-c", code], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    if not flag:
        assert sorted(p.name for p in tmp_path.iterdir()) == ["data"]
        return
    assert (tmp_path / "ran").read_text().strip() == f"[{skip}]"
    assert f"manual={asked}" in (tmp_path / "curl").read_text()
    s = json.loads((tmp_path / "update-status.json").read_text("utf-8"))
    assert s["state"] == ("error" if fails else "ok") and s["message"].endswith("1 → 2") and "\x1b" not in s["message"], s
    assert not (data / "update-now").exists() and (data / "auto-update").exists() is (flag == "auto-update")
