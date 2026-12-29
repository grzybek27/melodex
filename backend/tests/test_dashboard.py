"""Pulpit administratora: liczby z innych modułów, lista spraw i praca bez niedostępnych źródeł."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from melodex import accounts, dashboard_api, db, update_api
from test_accounts import admin, make_user, other  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_lists import ids, ola  # noqa: F401 — fixtures
from test_stems_queue import Worker

URL = "/api/settings/dashboard"


class Stems(Worker):
    """Kolejka z test_stems_queue i /status z wynikiem ostatniej aktualizacji."""
    last, delay = None, 0.0

    def call(self, method, url, body=None, headers=None, timeout=10):
        time.sleep(self.delay)
        if url == "/status" and not self.offline:
            return {"version": "t", "update": {"last": self.last}}
        return super().call(method, url, body, headers, timeout)


@pytest.fixture()
def worker(admin, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(update_api, "APP", tmp_path / "bez-aktualizacji")
    folder = tmp_path / "gniazdo"
    folder.mkdir()
    w, stems = Stems(), admin.app.state.stems
    stems.socket_path, stems.call = folder / "s.sock", w.call
    admin.app.state.status = None   # „Stan serwera” ma osobny test
    return w


def get(c):
    r = c.get(URL)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    return r.json()


def todo(data):
    return {x["kind"]: x["count"] for x in data["todo"]}


def setting(c, key, value):
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        db.set_setting(conn, key, value)


def test_only_for_admin(admin, ola):  # noqa: F811
    assert ola.get(URL).status_code == 403 and other(admin).get(URL).status_code == 401


def test_quiet_server(admin, worker):  # noqa: F811
    setting(admin, "mail", {"enabled": True})
    d = get(admin)
    assert d["todo"] == [] and d["unavailable"] == [] and "server" not in d
    assert d["accounts"]["total"] == d["accounts"]["new"] == 1 and set(d["accounts"]["latest"][0]) == {"name", "created_at"}
    assert d["library"]["tracks"] == tracks(admin)["total"] and d["library"]["scan"]["running"] is False and d["library"]["scan"]["last_scan"]
    assert set(d["library"]["scan"]) == {"running", "processed", "total", "last_scan"}   # bez ścieżek z błędów
    assert d["queue"] == {"state": "online", "paused": False, "waiting": 0, "failed": 0, "now": []}
    assert d["processing"] == {"run": None, "next": None, "last_failed": 0, "lyrics_failed": 0}


def test_accounts_from_last_week(admin, ola, worker):  # noqa: F811
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        conn.execute("UPDATE users SET created_at = ? WHERE id = ?", (accounts.iso(time.time() - 8 * 86400), admin.user["id"]))
    a = get(admin)["accounts"]
    assert (a["total"], a["new"], a["latest"][0]["name"]) == (2, 1, ola.user["name"])
    assert admin.get("/api/users/summary").json()["new"] == 2   # tam nadal 30 dni


def test_everything_to_do(admin, ola, ids, worker, monkeypatch):  # noqa: F811
    assert ola.post("/api/requests", json={"title": "Czego brakuje", "artist": "Kapela"}).status_code == 201
    c = ola.post(f"/api/tracks/{ids[0]}/comments", json={"text": "x"}).json()
    assert admin.post(f"/api/comments/{c['id']}/report").status_code == 204
    assert ola.post(f"/api/tracks/{ids[0]}/reports", json={"kind": "tags"}).status_code == 204
    worker.add("stems", "999999_1", "error")
    worker.add("stems", "999998_1", "processing")
    worker.add("lyrics", "999997_1")
    worker.last = {"state": "error", "at": "2026-12-27T04:00:00Z", "message": "x"}
    monkeypatch.setattr(update_api, "last", lambda: {"state": "error", "at": "2026-12-27T04:00:00Z", "message": "x"})
    setting(admin, "processing_last", {"started": "x", "finished": "x", "source": "manual", "reason": "done", "done": {}, "failed": {"key": 2, "demo": 1}})
    state = admin.app.state.scanner.state
    state.errors, state.last_error = 4, "plik.mp3: x"
    d = get(admin)
    assert todo(d) == {"scan_errors": 4, "update": 1, "update_stems": 1, "queue": 1, "processing": 3, "requests": 1, "reports": 1, "comments": 1, "mail": 1}
    assert d["queue"]["waiting"] == 1 and [x["title"] for x in d["queue"]["now"]] == ["z kontenera"]
    state.missing = 2
    assert todo(get(admin))["folders"] == 2 and "scan_errors" not in todo(get(admin))
    state.missing = state.errors = 0
    assert todo(get(admin))["scan"] == 1
    state.running = True
    assert "scan" not in todo(get(admin))


def test_missing_folder_comes_from_the_scan(admin, worker):  # noqa: F811
    folder = admin.app_settings.default_music_dir
    away = folder.with_name("odlaczony")
    folder.rename(away)
    admin.app.state.scanner.scan_blocking()
    assert todo(get(admin))["folders"] == 1
    away.rename(folder)
    admin.app.state.scanner.scan_blocking()
    assert "folders" not in todo(get(admin))


def test_run_in_progress(admin, worker):  # noqa: F811
    setting(admin, "processing_run", {"tasks": ["key"], "source": "manual", "since": "", "started": "2026-12-27T00:00:00Z", "until": None,
                                      "done": {"key": 1}, "failed": {"key": 1}})
    setting(admin, "processing_last", {"failed": {"key": 5}})
    p = get(admin)["processing"]
    assert p["run"]["done"] == 2 and p["run"]["left"] == tracks(admin)["total"] and p["run"]["seconds"] is None
    assert p["last_failed"] == 0    # nowy przebieg już to poprawia


def test_without_stems(admin, worker, monkeypatch):  # noqa: F811
    worker.offline = True
    d = get(admin)
    assert d["queue"] is None and d["unavailable"] == ["queue"] and d["accounts"] and d["processing"]
    worker.offline, worker.old = False, True    # kontener bez podglądu kolejki
    assert get(admin)["unavailable"] == ["queue"]
    worker.old, worker.delay = False, 1.5
    monkeypatch.setattr(dashboard_api, "WAIT", 0.4)
    started = time.monotonic()
    d = get(admin)
    assert time.monotonic() - started < 1.3 and set(d["unavailable"]) == {"queue", "update_stems"} and d["library"]
    admin.app.state.stems.socket_path = admin.app_settings.data_dir / "nie-ma" / "s.sock"
    d = get(admin)
    assert d["queue"] == {"state": "not_installed"} and "queue" not in d["unavailable"]


def test_one_broken_source(admin, worker, monkeypatch):  # noqa: F811
    def broken(*_a, **_k):
        raise RuntimeError("x")
    monkeypatch.setattr(dashboard_api.users, "summary", broken)
    monkeypatch.setattr(dashboard_api.requests, "page", broken)
    d = get(admin)
    assert d["accounts"] is None and set(d["unavailable"]) == {"accounts", "requests"} and d["library"]


def test_server_status_when_present(admin, worker):  # noqa: F811
    """Moduł „Stan serwera” jest osobny: pulpit pokazuje jego problemy, ale nie powtarza tych, które już ma."""
    problem = lambda id: {"id": id, "level": "error", "title": f"Problem {id}", "hint": "Co zrobić", "target": None}  # noqa: E731
    report = {"ok": False, "problems": [problem("folder"), problem("disk")], "cpu": None}
    admin.app.state.status = SimpleNamespace(snapshot=lambda conn: report)
    d = get(admin)
    assert d["server"] == {"ok": False, "problems": 2}
    assert [x["id"] for x in d["todo"] if x["kind"] == "server"] == ["folder", "disk"] and d["todo"][0]["title"] == "Problem folder"
    admin.app.state.scanner.state.missing = 1
    assert [x.get("id", x["kind"]) for x in get(admin)["todo"]] == ["folders", "disk", "mail"]
    admin.app.state.status = SimpleNamespace(snapshot=lambda conn: 1 / 0)
    d = get(admin)
    assert d["server"] is None and d["unavailable"] == ["server"]
