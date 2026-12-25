"""Limit miejsca i folder plików zmienionych tonacji: /api/settings/pitch."""
from __future__ import annotations

import os
import time

import pytest

from melodex import pitch
from melodex.main import create_app
from test_api import _wait_ready, by_title, client, library, login, tracks  # noqa: F401 — fixtures

URL = "/api/settings/pitch"
MB = 1024 * 1024


@pytest.fixture()
def admin(client):
    assert login(client).status_code == 204
    return client


def fake(folder, n, mtime, size=MB):
    p = folder / f"{n}_1700000000_+1.mp3"
    p.write_bytes(b"x" * size)
    os.utime(p, (mtime, mtime))
    return p


def put(c, **body):
    return c.put(URL, json=body)


def settled(c):
    for _ in range(100):
        s = c.get(URL).json()
        if not s["moving"]:
            return s
        time.sleep(0.05)
    raise AssertionError("przenoszenie nie skończyło się na czas")


def test_requires_admin(client):
    assert client.get(URL).status_code == 401
    assert put(client, limit_mb=500).status_code == 401


def test_defaults_and_validation(admin):
    s = admin.get(URL).json()
    assert s["limit_mb"] == 2048 and s["location"] is None and s["path"] == s["default_path"]
    assert s["files"] == 0 and s["used_bytes"] == 0 and s["free_bytes"] > 0 and s["warning"] is None
    for bad in (0, 99, 10**9, "dużo"):
        assert put(admin, limit_mb=bad).status_code == 422
    for bad in ("inne", "/etc", "/nie/ma", str(admin.app_settings.allowed_roots[1] / "nie-ma"),
                str(admin.app_settings.allowed_roots[1] / ".." / "data")):
        r = put(admin, location=bad)
        assert r.status_code == 422 and isinstance(r.json()["detail"], str), bad
    after = admin.get(URL).json()
    assert {**after, "free_bytes": 0} == {**s, "free_bytes": 0}  # wolne miejsce zmieniają też inne procesy


def test_lower_limit_replaces_oldest_and_spares_foreign_files(admin):
    d = admin.app.state.pitch.cache_dir
    old, mid, new = (fake(d, i, 1000 * i, 60 * MB) for i in (1, 2, 3))
    foreign = d / "moje nagranie.mp3"
    foreign.write_bytes(b"x")
    os.utime(foreign, (1, 1))
    r = put(admin, limit_mb=130)
    assert r.status_code == 200 and r.json()["files"] == 2 and r.json()["used_bytes"] == 120 * MB
    assert not old.exists() and mid.exists() and new.exists() and foreign.exists()
    put(admin, limit_mb=100)
    assert not mid.exists() and new.exists() and foreign.exists()


def test_fresh_render_survives_even_above_limit(admin):
    P = admin.app.state.pitch
    P.cache_limit = 1
    fake(P.cache_dir, 9, 1000)
    t = by_title(admin, "Boten Anna")
    admin.post(f"/api/tracks/{t['id']}/pitch", json={"semitones": 2})
    st = _wait_ready(admin, f"/api/tracks/{t['id']}/pitch/2")
    assert admin.get(st["download_url"]).status_code == 200
    for _ in range(40):
        if admin.get(URL).json()["files"] == 1:
            break
        time.sleep(0.05)
    assert admin.get(URL).json()["files"] == 1  # starszy zastąpiony, nowy został


def test_move_and_back_keeps_files_and_survives_restart(admin):
    t = by_title(admin, "Boten Anna")
    admin.post(f"/api/tracks/{t['id']}/pitch", json={"semitones": 3})
    _wait_ready(admin, f"/api/tracks/{t['id']}/pitch/3")
    other = admin.app_settings.allowed_roots[1]
    default = admin.app.state.pitch.cache_dir
    mtime = int(next(default.iterdir()).stat().st_mtime)
    r = put(admin, location=str(other), limit_mb=700)
    assert r.status_code == 200, r.text
    s = settled(admin)
    home = other / pitch.CACHE_DIRNAME
    assert s["location"] == str(other) and s["path"] == str(home) and s["files"] == 1
    assert list(default.iterdir()) == []
    assert int(next(home.iterdir()).stat().st_mtime) == mtime  # kolejność zastępowania zachowana
    item = admin.get(f"/api/tracks/{t['id']}/pitch").json()["items"][0]
    assert admin.get(item["download_url"]).status_code == 200

    again = create_app(admin.app_settings, background=False).state.pitch
    assert again.cache_dir == home and again.cache_limit == 700 * MB and again.usage()["files"] == 1

    assert put(admin, location=None).status_code == 200
    s = settled(admin)
    assert s["path"] == str(default) and s["location"] is None and s["files"] == 1 and s["limit_mb"] == 700
    assert not home.exists() and other.exists()


def test_choosing_our_own_folder_does_not_nest(admin):
    home = admin.app_settings.allowed_roots[1] / pitch.CACHE_DIRNAME
    home.mkdir()
    assert put(admin, location=str(home)).json()["path"] == str(home)


def test_location_blocked_while_rendering_but_limit_is_not(admin, monkeypatch):
    monkeypatch.setattr(admin.app.state.pitch, "_run", lambda job, track: None)
    t = by_title(admin, "Boten Anna")
    admin.post(f"/api/tracks/{t['id']}/pitch", json={"semitones": 1})
    other = str(admin.app_settings.allowed_roots[1])
    assert put(admin, location=other).status_code == 409
    assert put(admin, limit_mb=900).json()["limit_mb"] == 900
    assert admin.get(URL).json()["location"] is None


def test_read_only_folder_is_refused(admin, monkeypatch):
    def fail(folder):
        raise OSError(30, "Read-only file system")
    monkeypatch.setattr(pitch, "check_writable", fail)
    r = put(admin, location=str(admin.app_settings.allowed_roots[1]))
    assert r.status_code == 422 and "tylko do odczytu" in r.json()["detail"]
    s = admin.get(URL).json()
    assert s["location"] is None and s["path"] == s["default_path"]


def test_missing_folder_after_restart_falls_back_with_warning(admin):
    other = admin.app_settings.allowed_roots[1]
    put(admin, location=str(other))
    settled(admin)
    (other / pitch.CACHE_DIRNAME).rmdir()
    other.rmdir()
    app = create_app(admin.app_settings, background=False)
    assert app.state.pitch.cache_dir == admin.app_settings.data_dir / "cache" / "pitch"
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        login(c)
        s = c.get(URL).json()
        assert "niedostępny" in s["warning"] and s["location"] == str(other)
        other.mkdir()  # dysk wrócił: ponowny wybór przywraca folder
        s = c.put(URL, json={"location": str(other)}).json()
        assert s["warning"] is None and s["path"] == str(other / pitch.CACHE_DIRNAME)


def test_interrupted_move_is_finished_after_restart(admin):
    S = admin.app_settings
    a = S.allowed_roots[1] / "a"
    a.mkdir()
    put(admin, location=str(a)); settled(admin)
    put(admin, location=None); settled(admin)
    (a / pitch.CACHE_DIRNAME).mkdir()
    fake(a / pitch.CACHE_DIRNAME, 5, 1000)
    P = create_app(S, background=False).state.pitch
    for _ in range(100):
        if not P.usage()["moving"]:
            break
        time.sleep(0.05)
    assert P.usage()["files"] == 1 and not (a / pitch.CACHE_DIRNAME).exists()


def test_scanner_ignores_pitch_folder_inside_library(admin):
    before = tracks(admin)["total"]
    music = admin.app_settings.default_music_dir
    put(admin, location=str(music))
    t = by_title(admin, "Boten Anna")
    admin.post(f"/api/tracks/{t['id']}/pitch", json={"semitones": 5})
    assert _wait_ready(admin, f"/api/tracks/{t['id']}/pitch/5")["status"] == "ready"
    assert any((music / pitch.CACHE_DIRNAME).iterdir())
    admin.app.state.scanner.scan_blocking()
    assert tracks(admin)["total"] == before
