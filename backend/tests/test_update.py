"""Aktualizacje z panelu: znaczniki dla systemd, prośba do Stems, skrypt `update --auto` i nagłówki plików strony."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from melodex import auth, db, update_api
from melodex.config import Settings
from melodex.main import create_app
from test_api import PASSWORD, library, login  # noqa: F401 — fixture library

SCRIPT = Path(__file__).resolve().parents[2] / "install" / "update.sh"


@pytest.fixture()
def client(library, tmp_path, monkeypatch):  # noqa: F811
    app_dir, web = tmp_path / "app", tmp_path / "web"
    (app_dir / "backend").mkdir(parents=True)
    web.mkdir()
    (web / "index.html").write_text("<p>x</p>")
    (web / "app.css").write_text("a{}")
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


def test_web_files_are_revalidated(client):
    for path in ("/", "/app.css"):
        r = client.get(path)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache" and r.headers["cdn-cache-control"] == "no-store"
    again = client.get("/app.css", headers={"If-None-Match": r.headers["etag"]})
    assert again.status_code == 304 and again.headers["cache-control"] == "no-cache"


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
