"""Lista gotowych i przygotowywanych tonacji utworu: GET /api/tracks/{id}/pitch."""
from __future__ import annotations

import os

from test_api import _wait_ready, by_title, client, library  # noqa: F401 — fixtures


def items(client, t):
    r = client.get(f"/api/tracks/{t['id']}/pitch")
    assert r.status_code == 200
    return r.json()["items"]


def test_pitch_list_survives_restart_and_skips_other_tracks(client):
    t = by_title(client, "Boten Anna")
    other = by_title(client, "01 Utwór bezimienny")
    assert items(client, t) == []
    for n in (-2, 3):
        client.post(f"/api/tracks/{t['id']}/pitch", json={"semitones": n})
        assert _wait_ready(client, f"/api/tracks/{t['id']}/pitch/{n}")["status"] == "ready"
    got = items(client, t)
    assert [(x["semitones"], x["status"], x["label"]) for x in got] == [(3, "ready", "+3 półtony"), (-2, "ready", "−2 półtony")]
    assert client.get(got[0]["download_url"]).status_code == 200
    assert items(client, other) == []
    client.app.state.pitch._jobs.clear()  # jak po restarcie usługi: zostają tylko pliki
    assert [x["semitones"] for x in items(client, t)] == [3, -2]
    # Plik usunięty przez sprzątanie cache znika z listy.
    client.app.state.pitch.path_for({"id": t["id"], "mtime": _mtime(client, t), "format": "mp3"}, 3).unlink()
    assert [x["semitones"] for x in items(client, t)] == [-2]


def _mtime(client, t):
    name = next(client.app.state.pitch.cache_dir.glob(f"{t['id']}_*")).name
    return int(name.split("_")[1])


def test_pitch_list_shows_pending_but_not_failed(client, monkeypatch):
    svc = client.app.state.pitch
    monkeypatch.setattr(svc, "_run", lambda job, track: None)
    t = by_title(client, "Boten Anna")
    for n in (1, 4):
        client.post(f"/api/tracks/{t['id']}/pitch", json={"semitones": n})
    assert [(x["semitones"], x["status"], x["download_url"]) for x in items(client, t)] == [(4, "queued", None), (1, "queued", None)]
    next(j for j in svc._jobs.values() if j.semitones == 4).status = "error"
    assert [x["semitones"] for x in items(client, t)] == [1]


def test_pitch_download_and_stream_mark_file_as_used(client):
    t = by_title(client, "Boten Anna")
    client.post(f"/api/tracks/{t['id']}/pitch", json={"semitones": 2})
    st = _wait_ready(client, f"/api/tracks/{t['id']}/pitch/2")
    path = next(client.app.state.pitch.cache_dir.glob(f"{t['id']}_*"))
    for url in (st["download_url"], st["stream_url"]):
        os.utime(path, (1000, 1000))
        assert client.get(url).status_code == 200
        assert path.stat().st_mtime > 1000
    os.utime(path, (1000, 1000))
    items(client, t)  # samo wejście na stronę utworu nie przedłuża życia pliku
    assert path.stat().st_mtime == 1000


def test_pitch_list_unknown_track(client):
    assert client.get("/api/tracks/9999/pitch").status_code == 404
