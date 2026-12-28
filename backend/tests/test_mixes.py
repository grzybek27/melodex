"""Mikser w innej tonacji i pobieranie własnego miksu: prawdziwy ffmpeg, atrapa kontenera separacji."""
from __future__ import annotations

import math
import struct
import subprocess
import time
from urllib.parse import unquote

import pytest

import test_stems
from melodex import mixes, pitch
from test_api import library, login  # noqa: F401 — fixture library
from test_stems import Handler, client, env, first  # noqa: F401 — fixtures

SR, LEN = 44100, 4


@pytest.fixture(scope="module")
def quad(tmp_path_factory):
    """Wokal 440 Hz (kanały 0-1), podkład 1000 Hz (2-3), oba z alikwotami (zmiana tonacji zachowuje barwę, więc czysty ton by zanikł); początek w 1. sekundzie."""
    out = tmp_path_factory.mktemp("q") / "q.flac"
    tone = lambda f: f"if(gte(t\\,1)\\,0.3*({"+".join(f"sin(2*PI*{f * k}*t)/{k}" for k in range(1, 7))})\\,0)"  # noqa: E731
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc={'|'.join([tone(440)] * 2 + [tone(1000)] * 2)}:s={SR}:d={LEN}", "-sample_fmt", "s16", str(out)], check=True)
    return out


@pytest.fixture()
def ready(client, quad, monkeypatch):  # noqa: F811
    monkeypatch.setattr(test_stems, "AUDIO", quad.read_bytes())
    login(client)
    t = first(client)
    client.post(f"/api/tracks/{t['id']}/stems")
    Handler.state.update(ready=True, mix=True)
    return client, t, f"/api/tracks/{t['id']}/mixes"


def wait(c, base, body):
    r = c.post(base, json=body)
    assert r.status_code in (200, 202), r.text
    name = r.json()["name"]
    for _ in range(200):
        j = c.get(f"{base}/{name}").json()
        if j["status"] in ("ready", "error"):
            assert j["status"] == "ready", j
            return j
        time.sleep(0.1)
    raise AssertionError("nie zdążył")


def pcm(data: bytes, tmp_path):
    f = tmp_path / "x"
    f.write_bytes(data)
    n = int(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=channels", "-of", "csv=p=0", str(f)],
                           capture_output=True, text=True, check=True).stdout.strip().strip(","))
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-map", "0:a", "-f", "s16le", "-ar", str(SR), "-"], capture_output=True, check=True).stdout
    x = struct.unpack(f"<{len(raw) // 2}h", raw)
    return [x[i::n] for i in range(n)]


def level(ch, freq):
    part = ch[2 * SR:2 * SR + 8820]
    return 2 * abs(sum(v * complex(math.cos(2 * math.pi * freq * i / SR), math.sin(2 * math.pi * freq * i / SR)) for i, v in enumerate(part))) / len(part) / 32768


def onset(ch):
    return next(i for i, v in enumerate(ch) if abs(v) > 1500) / SR


def test_names():
    for name in ("2", "-3", "0v30i100", "-12v0i5", "2w", "-12v100i100w"):
        assert mixes.parse(name).name == name
    for bad in ("", "+2", "02", "2v5", "x", "2v1000i1", "-0", "1\n", "w", "2wv0i5", "2ww"):
        assert mixes.parse(bad) is None
    assert mixes.Spec(2, (0, 100)).label == "bez wokalu, +2 półtony" and mixes.Spec(0, (100, 0)).label == "sam wokal"
    assert pitch.FILE_RE.fullmatch("5_-7_+0_v30i100-0a1b2c3d.mp3") and all(pitch.TEMP_RE.fullmatch(f"5_7_+2_mix-0a1b2c3d.flac.{x}") for x in ("part", "move", "mix"))
    assert not pitch.FILE_RE.fullmatch("5_7_+2_Moje nagranie.mp3")


def test_player_file_in_other_key(ready, tmp_path):
    c, t, base = ready
    assert c.get(f"{base}/12").json()["status"] == "none"
    j = wait(c, base, {"semitones": 12})
    r = c.get(j["url"], headers={"Range": "bytes=0-9"})
    assert r.status_code == 206 and r.headers["content-type"] == "audio/flac" and "content-disposition" not in r.headers
    ch = pcm(c.get(j["url"]).content, tmp_path)
    assert len(ch) == 4 and abs(len(ch[0]) / SR - LEN) < 0.1
    assert level(ch[0], 880) > 0.04 and level(ch[0], 2000) < 0.01      # tory się nie mieszają
    assert level(ch[2], 2000) > 0.04 and level(ch[2], 880) < 0.01
    assert abs(onset(ch[0]) - onset(ch[2])) < 0.02 and abs(onset(ch[0]) - 1) < 0.06   # tekst karaoke dalej pasuje
    assert c.post(base, json={"semitones": 12}).status_code == 200     # gotowy plik drugi raz się nie liczy
    folder = c.app.state.pitch.cache_dir
    assert [p for p in folder.iterdir() if not pitch.FILE_RE.fullmatch(p.name)] == []
    assert c.get(f"/api/tracks/{t['id']}/pitch").json() == {"items": []}   # to nie jest gotowa tonacja utworu


def test_own_mix_download(ready, tmp_path):
    c, t, base = ready
    j = wait(c, base, {"vocals": 50, "instrumental": 100})
    r = c.get(j["url"])
    assert "attachment" in r.headers["content-disposition"] and "50" in r.headers["content-disposition"]
    assert c.get(f"/api/tracks/{t['id']}").json()["downloads"] == t["downloads"] + 1
    ch = pcm(r.content, tmp_path)
    assert len(ch) == 2 and abs(level(ch[0], 440) - 0.15) < 0.03 and abs(level(ch[0], 1000) - 0.3) < 0.04
    tags = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags:stream_tags", "-of", "json", str(tmp_path / "x")], capture_output=True, encoding="utf-8").stdout
    assert f"{t['title']} (wokal 50%, podkład 100%)" in tags, tags
    ch = pcm(c.get(wait(c, base, {"semitones": -12, "vocals": 0, "instrumental": 100})["url"]).content, tmp_path)
    assert level(ch[0], 500) > 0.04 and level(ch[0], 220) < 0.01


def test_levelled_backing(ready, tmp_path):
    c, t, base = ready
    body = {"vocals": 0, "instrumental": 100, "levelled": True}
    assert c.post(base, json=body).status_code == 409                    # kontener separacji tego jeszcze nie umie
    Handler.state["mix_level"] = True
    j = wait(c, base, body)
    assert j["name"] == "0v0i100w" and j["label"] == "bez wokalu, podkład wyrównany" and Handler.state["served"] == "mix_level"
    assert "wyrównany" in unquote(c.get(j["url"]).headers["content-disposition"])
    plain = wait(c, base, {**body, "levelled": False})
    assert plain["name"] == "0v0i100" and Handler.state["served"] == "mix"
    assert len([p for p in c.app.state.pitch.cache_dir.iterdir() if "_v0i100" in p.name]) == 2     # dwa osobne pliki
    assert wait(c, base, {"semitones": 2, "levelled": True})["name"] == "2w" and Handler.state["served"] == "mix_level"
    assert wait(c, base, {"vocals": 100, "instrumental": 100, "levelled": True})["name"] == "0v100i100w"
    assert c.post(base, json={"levelled": True}).status_code == 422      # sam plik miksera jest już gotowy w kontenerze separacji
    Handler.state["without"] = ("instrumental_level",)
    r = c.post(base, json={"semitones": 3, "levelled": True})
    assert r.status_code == 409 and "wyrównanego" in r.json()["detail"] and c.get(f"{base}/2w").status_code == 409
    assert c.post(base, json={"semitones": 2}).status_code in (200, 202)


def test_corrected_title_in_own_mix(ready, tmp_path):
    c, t, base = ready
    title = lambda f: subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags:stream_tags", "-of", "json", str(f)], capture_output=True, encoding="utf-8").stdout  # noqa: E731
    assert c.patch(f"/api/tracks/{t['id']}/edits", json={"title": "Poprawiony"}).status_code == 200
    url = wait(c, base, {"vocals": 0, "instrumental": 100})["url"]
    r = c.get(url)
    (tmp_path / "y").write_bytes(r.content)
    assert "Poprawiony (bez wokalu)" in title(tmp_path / "y") and "Poprawiony" in r.headers["content-disposition"]
    disk = next(p for p in c.app.state.pitch.cache_dir.iterdir() if "_v0i100" in p.name)
    assert "Poprawiony" not in title(disk) and t["title"] in title(disk)      # na dysku zostaje opis z pliku, więc cofnięcie poprawki działa
    part = c.get(url, headers={"Range": "bytes=100-199", "If-Range": r.headers["etag"]})
    assert part.status_code == 206 and part.content == r.content[100:200]


def test_rejected(ready):
    c, t, base = ready
    code = lambda **b: c.post(base, json=b).status_code  # noqa: E731
    assert [code(), code(semitones=13), code(vocals=50), code(vocals=0, instrumental=0), code(vocals=100, instrumental=100),
            code(vocals=33, instrumental=100), code(vocals=105, instrumental=100), code(vocals=-5, instrumental=100), code(semitones=1.5)] == [422] * 9
    assert c.get(f"{base}/x").status_code == 404 and c.get(f"{base}/3/file").status_code == 409
    Handler.state["mix"] = False
    assert code(semitones=2) == 409
    Handler.state.update(mix=True, ready=False)
    assert code(semitones=2) == 409
    Handler.state["ready"] = True
    put = lambda **f: c.put("/api/settings/processing", json={"features": f})  # noqa: E731
    put(pitch=False)
    assert code(semitones=2) == 404
    wait(c, base, {"vocals": 0, "instrumental": 100})                  # sama głośność nie potrzebuje zmiany tonacji
    put(stems=False)
    assert code(vocals=0, instrumental=100) == 404


def test_new_separation_makes_new_file():
    spec, job = mixes.Spec(2), {"files": {s: {"size": 5} for s in ("vocals", "instrumental")}}
    assert mixes.suffix(spec, job) != mixes.suffix(spec, {"files": {"vocals": {"size": 6}, "instrumental": {"size": 5}}})
    assert len({mixes.suffix(spec, {**job, "created": at}) for at in (100.5, 200.5)}) == 2     # ścieżki MP3 z dwóch modeli mają ten sam rozmiar


def test_mix_is_not_late(quad, tmp_path):
    """Miks gra na zmianę z oryginałem, ścieżkami i tekstem, więc ma się z nimi zgadzać co do próbki. Limiter sam z siebie spóźnia dźwięk o 5 ms."""
    out = tmp_path / "out.flac"
    subprocess.run(mixes.command(mixes.Spec(0, (50, 100)), {"path": str(quad), "format": "flac", "title": "t"}, quad, out, False), capture_output=True, check=True)
    mixed, source = pcm(out.read_bytes(), tmp_path), pcm(quad.read_bytes(), tmp_path)
    assert len(mixed[0]) == len(source[0])
    assert all(abs(mixed[0][i] - source[0][i] / 2 - source[2][i]) <= 2 for i in range(SR - 200, SR + 4000))


def test_key_without_rubberband(quad, tmp_path):
    """Ścieżki mają zawsze 44,1 kHz, także gdy plik utworu ma 48 kHz."""
    out = tmp_path / "out.flac"
    subprocess.run(mixes.command(mixes.Spec(2, (100, 0)), {"path": str(quad), "format": "flac", "title": "t", "sample_rate": 48000}, quad, out, False), capture_output=True, check=True)
    ch = pcm(out.read_bytes(), tmp_path)
    assert abs(len(ch[0]) / SR - LEN) < 0.1 and level(ch[0], 440 * 2 ** (2 / 12)) > 0.1
