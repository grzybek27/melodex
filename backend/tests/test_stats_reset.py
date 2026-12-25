"""Czyszczenie statystyk odsłuchów i pobrań: /api/settings/stats."""
from __future__ import annotations

import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from melodex import auth, db
from melodex.main import create_app
from test_api import PASSWORD, by_title, client, library, login, tracks  # noqa: F401 — fixtures

URL = "/api/settings/stats"


@pytest.fixture()
def admin(client):
    assert login(client).status_code == 204
    return client


def bump(c, title="Boten Anna", plays=0, downloads=0):
    t = by_title(c, title)
    for _ in range(plays):
        assert c.post(f"/api/tracks/{t['id']}/play").status_code == 204
    for _ in range(downloads):
        assert c.get(t["download_url"]).status_code == 200


def counters(c, title="Boten Anna"):
    t = by_title(c, title)
    return t["plays"], t["downloads"]


def reset(c, plays=True, downloads=True, password=PASSWORD):
    return c.post(f"{URL}/reset", json={"password": password, "plays": plays, "downloads": downloads})


def undo(c):
    return c.post(f"{URL}/undo")


def test_requires_admin(client):
    bump(client, plays=1)
    assert client.get(URL).status_code == 401
    assert reset(client).status_code == 401 and undo(client).status_code == 401
    assert counters(client) == (1, 0)


def test_reset_and_undo_add_new_counts(admin):
    bump(admin, plays=3, downloads=2)
    bump(admin, "Życie Nie Rozpieszcza", downloads=1)
    assert admin.get(URL).json() == {"plays": 3, "downloads": 3, "undo": None}
    r = reset(admin)
    assert r.status_code == 200, r.text
    s = r.json()
    assert (s["plays"], s["downloads"]) == (0, 0) and (s["undo"]["plays"], s["undo"]["downloads"]) == (3, 3)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", s["undo"]["at"])
    assert admin.get(URL).json() == s
    bump(admin, plays=1, downloads=1)
    r = undo(admin)
    assert r.status_code == 200 and r.json() == {"plays": 4, "downloads": 4, "undo": None}
    assert counters(admin) == (4, 3) and counters(admin, "Życie Nie Rozpieszcza") == (0, 1)
    r = undo(admin)
    assert r.status_code == 409 and isinstance(r.json()["detail"], str)
    assert counters(admin) == (4, 3)


def test_wrong_password_changes_nothing(admin):
    bump(admin, plays=1, downloads=1)
    for bad in ("", "zle-haslo"):
        r = reset(admin, password=bad)
        assert r.status_code == 403 and isinstance(r.json()["detail"], str)
    assert admin.get(URL).json() == {"plays": 1, "downloads": 1, "undo": None}


def test_invalid_body(admin):
    bump(admin, plays=1)
    bodies = [{"password": PASSWORD, "plays": False, "downloads": False}, {"password": PASSWORD}, {}, None, [], "x",
              {"password": PASSWORD, "plays": "może"}, {"password": 5, "plays": True}, {"password": "x" * 513, "plays": True}]
    for body in bodies:
        r = admin.post(f"{URL}/reset", json=body)
        assert r.status_code == 422 and isinstance(r.json()["detail"], str), body
    assert reset(admin).status_code == 200  # 422 nie zużywa prób hasła


def test_limit_shared_with_login(admin):
    bump(admin, plays=1)
    for _ in range(3):
        assert reset(admin, password="zle-haslo").status_code == 403
    for _ in range(2):
        assert login(admin, "zle-haslo").status_code == 401
    r = reset(admin)
    assert r.status_code == 429 and isinstance(r.json()["detail"], str)
    assert login(admin).status_code == 429 and counters(admin) == (1, 0)
    admin.app.state.limiter.reset("testclient")
    assert reset(admin).status_code == 200


def test_partial_reset(admin):
    bump(admin, plays=2, downloads=3)
    s = reset(admin, plays=False).json()
    assert (s["plays"], s["downloads"]) == (2, 0) and (s["undo"]["plays"], s["undo"]["downloads"]) == (0, 3)
    assert undo(admin).json() == {"plays": 2, "downloads": 3, "undo": None}
    s = reset(admin, downloads=False).json()
    assert (s["plays"], s["downloads"]) == (0, 3) and (s["undo"]["plays"], s["undo"]["downloads"]) == (2, 0)


def test_empty_reset_keeps_backup(admin):
    bump(admin, plays=2, downloads=1)
    before = reset(admin, downloads=False).json()
    assert reset(admin, downloads=False).json() == before  # odsłuchy są już zerowe, choć pobrania nie
    assert undo(admin).json() == {"plays": 2, "downloads": 1, "undo": None}


def test_next_reset_replaces_backup(admin):
    bump(admin, plays=2)
    reset(admin)
    bump(admin, "Życie Nie Rozpieszcza", plays=5)
    assert reset(admin).json()["undo"]["plays"] == 5
    assert undo(admin).json()["plays"] == 5 and counters(admin) == (0, 0)


def test_removed_track_is_skipped_even_if_id_is_reused(admin):
    bump(admin, plays=2)
    bump(admin, "Życie Nie Rozpieszcza", plays=3)
    reset(admin)
    gone = by_title(admin, "Boten Anna")["id"]
    path = next(admin.app_settings.default_music_dir.glob("Basshunter*"))
    data = path.read_bytes()
    path.unlink()
    admin.app.state.scanner.scan_blocking()
    assert admin.get(URL).json()["undo"]["plays"] == 3
    path.write_bytes(data)
    admin.app.state.scanner.scan_blocking()
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:  # SQLite bywa, że nada to samo id innemu plikowi
        conn.execute("UPDATE tracks SET id = ? WHERE title = 'Boten Anna'", (gone,))
    assert undo(admin).json()["plays"] == 3 and counters(admin) == (0, 0)


def test_undo_survives_restart(admin):
    bump(admin, plays=2, downloads=1)
    s = reset(admin).json()
    with TestClient(create_app(admin.app_settings, background=False)) as c:
        assert login(c).status_code == 204
        assert c.get(URL).json() == s
        assert undo(c).json() == {"plays": 2, "downloads": 1, "undo": None}


def test_rankings_empty_after_reset(admin):
    bump(admin, plays=1, downloads=1)
    assert tracks(admin, category="popular")["total"] == 1
    reset(admin)
    assert tracks(admin, category="popular")["total"] == 0
    st = admin.get("/api/stats").json()
    assert st["most_played"] == [] and st["most_downloaded"] == []


def test_concurrent_plays_are_not_lost(admin):
    t = by_title(admin, "Boten Anna")
    with ThreadPoolExecutor(8) as pool:
        jobs = [pool.submit(admin.post, f"/api/tracks/{t['id']}/play") for _ in range(20)]
        done = pool.submit(reset, admin)
        jobs += [pool.submit(admin.post, f"/api/tracks/{t['id']}/play") for _ in range(20)]
    assert done.result().status_code == 200 and all(j.result().status_code == 204 for j in jobs)
    s = admin.get(URL).json()
    assert s["plays"] + (s["undo"] or {"plays": 0})["plays"] == 40
    if s["undo"]:
        s = undo(admin).json()
    assert s["plays"] == 40


def test_password_changed_meanwhile(admin, monkeypatch):
    bump(admin, plays=1)
    real = auth.verify_password

    def verify_then_change(password, hashed):
        ok = real(password, hashed)
        with db.closing(db.connect(admin.app_settings.db_path)) as conn:
            auth.set_password(conn, "reset-z-konsoli")
        return ok

    monkeypatch.setattr(auth, "verify_password", verify_then_change)
    assert reset(admin).status_code == 403 and counters(admin) == (1, 0)


def test_old_database_without_backup_table(admin):
    bump(admin, plays=2)
    path = admin.app_settings.db_path
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE stats_backup")
    conn.execute("PRAGMA user_version=4")
    conn.commit(); conn.close()
    with TestClient(create_app(admin.app_settings, background=False)) as c:
        login(c)
        assert c.get(URL).json() == {"plays": 2, "downloads": 0, "undo": None}
        assert reset(c).status_code == 200 and undo(c).json()["plays"] == 2
