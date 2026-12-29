"""Utwór w innym tempie: długość, wysokość dźwięku, opisy w pliku, dostęp, limit pobrań i włącznik."""
from __future__ import annotations

import json
import subprocess
import time

import numpy as np
import pytest
from melodex import db, pitch, retempo
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import by_title, client, library, tracks  # noqa: F401 — fixtures
from test_lists import ids, ola  # noqa: F401 — fixtures
from test_panel import EWA

R = 44100


def retimed(c, track_id, **body):
    r = c.post(f"/api/tracks/{track_id}/retimed", json=body)
    assert r.status_code in (200, 202), r.text
    for _ in range(200):
        j = c.get(f"/api/tracks/{track_id}/retimed/{r.json()['name']}").json()
        if j["status"] in ("ready", "error"):
            assert j["status"] == "ready", j
            return j
        time.sleep(0.1)
    raise AssertionError("nie zdążył")


def tags(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:format_tags", "-of", "json", str(path)], capture_output=True, text=True).stdout
    f = json.loads(out)["format"]
    return float(f["duration"]), {k.lower(): v for k, v in f.get("tags", {}).items()}


@pytest.mark.parametrize("rubberband", [True, False])
@pytest.mark.parametrize("speed,semitones", [(800, 0), (1255, 0), (900, 3)])
def test_length_and_pitch(tmp_path, rubberband, speed, semitones):
    if rubberband and not pitch._has_rubberband():
        pytest.skip("ffmpeg bez rubberband")
    src, out = tmp_path / "a.flac", tmp_path / "b.flac"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=440:r=44100:d=8", "-ac", "2", str(src)], check=True)
    subprocess.run(retempo.command({"path": str(src), "format": "flac", "title": "A", "sample_rate": R}, speed, semitones, None, out, rubberband), check=True, capture_output=True)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-ac", "1", "-ar", str(R), "-f", "s16le", "-"], capture_output=True).stdout
    x = np.frombuffer(raw, "<i2").astype(float)
    assert abs(len(x) / R - 8000 / speed) < 0.1
    middle = x[2 * R:4 * R] * np.hanning(2 * R)
    assert abs(np.abs(np.fft.rfft(middle)).argmax() / 2 - 440 * 2 ** (semitones / 12)) < 3


def test_tags_that_would_lie(tmp_path):
    src, out = tmp_path / "a.mp3", tmp_path / "b.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=440:d=3", "-metadata", "TBPM=120", "-metadata", "artist=Ktoś", "-metadata", "lyrics-pol=[00:01.00]La la", str(src)], check=True)
    track = {"path": str(src), "format": "mp3", "title": "Taniec", "bitrate": 192, "sample_rate": R}
    make = lambda bpm: (subprocess.run(retempo.command(track, 1100, 0, bpm, out, pitch._has_rubberband()), check=True, capture_output=True), tags(out)[1])[1]  # noqa: E731
    known, unknown = make(120.0), make(None)
    assert known["title"] == "Taniec (tempo 110%)" and known["artist"] == "Ktoś" and known["tbpm"] == "132" and not known.get("lyrics-pol")
    assert not unknown.get("tbpm")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=440:d=3", "-metadata", "lyrics-pol=La la", str(src)], check=True)
    assert make(None).get("lyrics-pol") == "La la"               # zwykły tekst zostaje


def test_order_listen_and_download(admin, tmp_path):
    t = by_title(admin, "Życie Nie Rozpieszcza")
    c = make_user(admin, can_download=True, download_limit={"count": 1, "period": "day"})
    j = retimed(c, t["id"], speed=80)
    assert (j["label"], j["speed"], j["semitones"], j["name"]) == ("tempo 80%", 80.0, 0, "0-800") and c.get(j["stream_url"], headers={"Range": "bytes=0-99"}).status_code == 206
    r = c.get(j["download_url"])
    f = tmp_path / "x.bin"
    f.write_bytes(r.content)
    long, info = tags(f)
    assert abs(long - t["duration"] / 0.8) < 0.15 and info["title"].endswith("(tempo 80%)") and "tempo%2080" in r.headers["content-disposition"]
    assert c.get(j["download_url"]).status_code == 200           # ten sam plik drugi raz jest za darmo
    k = retimed(c, t["id"], speed=108.3, semitones=-2)
    assert k["label"] == "tempo 108,3%, −2 półtony" and k["name"] == "-2-1083" and c.get(k["download_url"]).status_code == 429 and c.get(k["stream_url"]).status_code == 200
    assert c.get(f"/api/tracks/{t['id']}/pitch").status_code != 500 and not [p for p in admin.app.state.pitch.cache_dir.iterdir() if p.suffix == ".part"]


def test_refusals(admin, ids):
    t, c = ids[0], make_user(admin, can_download=True)
    post = lambda who, **b: who.post(f"/api/tracks/{t}/retimed", json=b).status_code  # noqa: E731
    assert post(c, speed=100) == post(c, speed=100.04) == post(c, speed=49) == post(c, speed=151) == post(c, speed="x") == post(c) == post(c, speed=90, semitones=13) == post(c, speed=90, x=1) == 422
    assert post(make_user(admin, EWA), speed=90) == 403 and post(other(admin), speed=90) in (401, 403)
    for name in ("0-900", "x", "0-100", "99-900", "0-9000"):
        assert c.get(f"/api/tracks/{t}/retimed/{name}").status_code == 404, name
    on = lambda **f: admin.put("/api/settings/processing", json={"features": f}).status_code  # noqa: E731
    has = lambda who: "retempo" in me(who)["features"]  # noqa: E731
    on(pitch=False)
    assert post(c, speed=90, semitones=2) == 404 and has(c)
    on(tempo=False)
    assert post(c, speed=90) == 404 and not has(c) and has(admin)
    on(tempo=True, retempo=False)
    assert post(c, speed=90) == 404 and not has(c)
