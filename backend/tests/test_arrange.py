"""Własny układ utworu: składanie części co do próbki, dosuwanie do rytmu, zlecenie, pobranie z limitem, zapisane układy i włącznik."""
from __future__ import annotations

import sqlite3
import subprocess
import time

import numpy as np
import pytest
from melodex import arrange, db
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import by_title, client, library, tracks  # noqa: F401 — fixtures
from test_lists import ids, ola  # noqa: F401 — fixtures
from test_panel import EWA

R = arrange.RATE


def ramp(seconds):
    """Próbka mówi, z której chwili pochodzi (co 1/1000 s inna wartość)."""
    n = round(seconds * R)
    return np.repeat((np.arange(n) * 1000 // R).astype("<i2")[:, None], 2, axis=1)


def joined(x, parts, **kw):
    return np.frombuffer(b"".join(arrange.render(x, parts, **kw)), "<i2").reshape(-1, 2)[:, 0]


def test_cut_and_repeat_keep_time_exactly():
    x = ramp(10)
    out = joined(x, arrange.seams(x, [(0, 2), (5, 6), (5, 6), (8, 10)], aligned=False))
    assert len(out) == 6 * R                                   # przejścia niczego nie skracają ani nie wydłużają
    for at, source in ((1.0, 1000), (1.9, 1900), (2.0, 5000), (2.5, 5500), (3.0, 5000), (3.9, 5900), (4.0, 8000), (5.9, 9900)):
        assert abs(int(out[round(at * R)]) - source) <= 1, at
    middle = out[round((2 - arrange.LEAD - arrange.FADE / 2) * R)]
    assert 1950 < middle < 5000 * 1.5                          # w przejściu słychać obie strony


def test_touching_parts_play_untouched():
    x = ramp(6)
    parts = arrange.seams(x, [(0, 2), (2, 4.5), (4.5, 6)])
    assert parts == [(0, 6 * R)] and (joined(x, parts) == x[:, 0]).all()


def test_beginning_and_ending_are_soft():
    x = np.full((6 * R, 2), 10000, "<i2")
    out = joined(x, arrange.seams(x, [(1, 5)]))
    assert out[0] == 0 and out[-1] == 0 and out[round(0.02 * R)] == 10000 == out[-round(0.02 * R)]
    out = joined(x, arrange.seams(x, [(0, 6)]), ending=True)
    assert out[0] == 10000 and out[2 * R] > 5000 and out[round(5.5 * R)] < 2500 and out[-1] == 0


def test_long_part_comes_in_pieces():
    x = ramp(30)
    assert (joined(x, [(0, 30 * R)]) == x[:, 0]).all()


@pytest.mark.parametrize("late", [-0.03, -0.012, 0, 0.02, 0.035])
def test_align_finds_the_beat(late):
    """Perkusja co 0,5 s; po cięciu podajemy chwilę spóźnioną o `late`, a szew ma trafić w uderzenie."""
    rng, x = np.random.default_rng(1), np.zeros((20 * R, 2), np.float32)
    hit = rng.normal(0, 9000, (round(0.08 * R), 1)) * np.exp(-np.arange(round(0.08 * R)) / (0.015 * R))[:, None]
    for i in range(39):
        x[round((0.25 + i * 0.5) * R):][:len(hit)] += hit
    x = (x + rng.normal(0, 50, x.shape)).astype("<i2")
    shift = arrange.align(x, round(4.25 * R), round((10.25 + late) * R))
    assert abs(shift / R + late) <= 0.0025
    assert arrange.align(np.zeros_like(x), 4 * R, 10 * R) == 0 == arrange.align(x, round(0.1 * R), 10 * R)


@pytest.mark.parametrize("parts", [[], [(0, 0.3)], [(3, 2)], [(190, 200)], [(0, 1)] * 61])
def test_wrong_parts(parts):
    with pytest.raises(ValueError):
        arrange.checked(parts, 180.0)


def test_limits_of_length():
    for args in (([(0, 100)] * 20, 180.0), ([(0, 10)], 21 * 60.0), ([(0, 10)], None)):
        with pytest.raises(ValueError):
            arrange.checked(*args)
    assert arrange.checked([(0, 500)], 180.0) == ((0.0, 180.0),)


def arranged(c, track_id, **body):
    r = c.post(f"/api/tracks/{track_id}/arranged", json=body)
    assert r.status_code in (200, 202), r.text
    for _ in range(200):
        j = c.get(f"/api/tracks/{track_id}/arranged/{r.json()['name']}").json()
        if j["status"] in ("ready", "error"):
            assert j["status"] == "ready", j
            return j
        time.sleep(0.1)
    raise AssertionError("nie zdążył")


def probe(data, tmp_path):
    f = tmp_path / "x.bin"
    f.write_bytes(data)
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:format_tags=title,artist", "-of", "default=nw=1", str(f)], capture_output=True, text=True).stdout
    return dict(line.split("=", 1) for line in out.split("\n") if "=" in line)


def test_order_listen_and_download(admin, tmp_path):
    t = by_title(admin, "Życie Nie Rozpieszcza")
    c = make_user(admin, can_download=True, download_limit={"count": 1, "period": "day"})
    j = arranged(c, t["id"], parts=[[0, 1.5], [0.5, 1.5], [3, 4]])
    assert j["label"] == "własny układ" and c.get(j["stream_url"]).status_code == 200 and c.get(j["stream_url"], headers={"Range": "bytes=0-99"}).status_code == 206
    r = c.get(j["download_url"])
    info = probe(r.content, tmp_path)
    assert r.status_code == 200 and abs(float(info["duration"]) - 3.5) < 0.12 and info["TAG:title"].endswith("(własny układ)") and info["TAG:artist"]
    assert c.get(j["download_url"]).status_code == 200         # ten sam plik drugi raz jest za darmo
    k = arranged(c, t["id"], parts=[[0, 1.5]], semitones=2, ending=True)
    assert k["label"] == "własny układ, +2 półtony" and c.get(k["download_url"]).status_code == 429 and c.get(k["stream_url"]).status_code == 200
    assert not [p for p in admin.app.state.pitch.cache_dir.iterdir() if p.suffix in (".mix", ".part")]


def test_refusals(admin, ids):
    t, c = ids[0], make_user(admin, can_download=True)
    post = lambda who, **b: who.post(f"/api/tracks/{t}/arranged", json=b).status_code  # noqa: E731
    long = c.get(f"/api/tracks/{t}").json()["duration"]
    assert post(c, parts=[[0, long]]) == post(c, parts=[[0, 1], [1, long]]) == post(c, parts=[]) == post(c, parts=[[0, "x"]]) == post(c, parts=[[0, 1]], semitones=13) == 422
    assert post(make_user(admin, EWA), parts=[[0, 1]]) == 403 and post(other(admin), parts=[[0, 1]]) in (401, 403)
    for name in ("0-" + "0" * 16, "x", "99-" + "0" * 16, "..%2f"):
        assert c.get(f"/api/tracks/{t}/arranged/{name}").status_code == 404
    admin.put("/api/settings/processing", json={"features": {"pitch": False}})
    assert post(c, parts=[[0, 1]], semitones=2) == 404


def test_saved(admin, ola, ids):
    u, d = f"/api/me/arrangements/{ids[0]}", {"name": " Na\nwesele ", "parts": [[0, 1], [2, 3]], "ending": True, "semitones": -2}
    x = ola.post(u, json=d)
    assert x.status_code == 403 or x.status_code == 201, x.text
    x = x.json()
    assert {k: v for k, v in x.items() if k != "id"} == {**d, "name": "Na wesele"} and ola.get(u).json() == {"items": [x]}
    assert ola.put(f"{u}/{x['id']}", json={**d, "name": "Inny", "parts": [[0, 2]]}).json() == {**x, "name": "Inny", "parts": [[0.0, 2.0]]}
    ewa = make_user(admin, EWA)
    assert ewa.get(u).json() == {"items": []} and ewa.put(f"{u}/{x['id']}", json=d).status_code == 404 and ewa.delete(f"{u}/{x['id']}").status_code == 204 and len(ola.get(u).json()["items"]) == 1
    assert {ola.post(u, json={**d, **bad}).status_code for bad in ({"name": " "}, {"parts": []}, {"parts": [[0, 0.1]]}, {"user_id": 1})} == {422}
    assert ola.delete(f"{u}/{x['id']}").status_code == 204 and ola.get(u).json() == {"items": []}


def test_limit_of_saved(ola, ids, monkeypatch):
    monkeypatch.setattr(arrange, "PER_TRACK", 1)
    d = {"name": "a", "parts": [[0, 1]]}
    assert [ola.post(f"/api/me/arrangements/{i}", json=d).status_code for i in (ids[0], ids[0], ids[1])] == [201, 409, 201]


def test_switch(admin, ids):
    c, u, d = make_user(admin, can_download=True), f"/api/me/arrangements/{ids[0]}", {"name": "a", "parts": [[0, 1]]}
    x = c.post(u, json=d).json()
    assert "arrange" in me(c)["features"] and "arrange" not in me(make_user(admin, EWA))["features"]
    admin.put("/api/settings/processing", json={"features": {"arrange": False}})
    assert "arrange" not in me(c)["features"] and "arrange" in me(admin)["features"]
    assert c.post(f"/api/tracks/{ids[0]}/arranged", json={"parts": [[0, 1]]}).status_code == 404 == c.post(u, json=d).status_code and c.get(u).json()["items"] == [x]
    assert c.delete(f"{u}/{x['id']}").status_code == 204 and c.get(u).json()["items"] == []


def test_migration(admin, ola, ids):
    path = admin.app_settings.db_path
    for version in (46, db.SCHEMA_VERSION, db.SCHEMA_VERSION + 5):
        with db.closing(sqlite3.connect(path)) as conn:
            conn.executescript(f"DROP TABLE arrangements; PRAGMA user_version = {version};")
        db.init(path)
        assert ola.post(f"/api/me/arrangements/{ids[0]}", json={"name": "a", "parts": [[0, 1]]}).status_code == 201
