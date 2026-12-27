"""Dokładne przewijanie MP3 o zmiennym bitrate: te same próbki, zgodny Range, reszta plików bez zmian."""
from __future__ import annotations

import shutil
import subprocess
from array import array

import pytest
from fastapi.testclient import TestClient

from melodex import mp3seek
from melodex.config import Settings
from melodex.main import create_app

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="brak ffmpeg")
SOUND = "aevalsrc=0.4*sin(2*PI*(200+20*t)*t)*gt(mod(t\\,3)\\,1):s=%d:d=12"


def make(path, *args, rate=44100):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", SOUND % rate, *args, str(path)], check=True)
    return path


def pcm(path, *before) -> array:
    raw = subprocess.run(["ffmpeg", "-v", "error", *before, "-i", str(path), "-ac", "1", "-f", "s16le", "-"], capture_output=True, check=True)
    assert not raw.stderr, raw.stderr
    return array("h", raw.stdout[:len(raw.stdout) // 2 * 2])


def whole(path) -> bytes:
    idx = mp3seek.index(path)
    data = b"".join(mp3seek.read(path, idx, 0, idx.size - 1))
    assert len(data) == idx.size
    return data


@pytest.mark.parametrize("args,rate", [(("-q:a", "4"), 44100), (("-q:a", "2", "-ac", "2"), 48000), (("-q:a", "6"), 22050),
                                       (("-q:a", "4", "-write_xing", "0"), 44100), (("-q:a", "4", "-metadata", "title=" + "x" * 3000), 44100)])
def test_same_samples_as_original(tmp_path, args, rate):
    src, out = make(tmp_path / "a.mp3", *args, rate=rate), tmp_path / "a.mp4"
    out.write_bytes(whole(src))
    a, b = pcm(src), pcm(out)
    n = min(len(a), len(b))
    assert n > 11.9 * rate and abs(len(a) - len(b)) <= 2400            # koniec bez dopełnienia kodera może być dłuższy o ramkę
    assert max(abs(x - y) for x, y in zip(a[:n - 2400], b[:n - 2400])) <= 1


def test_junk_between_frames(tmp_path):
    src = make(tmp_path / "a.mp3", "-q:a", "4")
    raw, clean = src.read_bytes(), whole(src)
    idx = mp3seek.index(src)
    sizes, at = [], idx.start
    while (f := mp3seek._frame(raw, at)) and len(sizes) < 100:
        sizes.append(f[0])
        at += f[0]
    bad, out = tmp_path / "b.mp3", tmp_path / "b.mp4"
    bad.write_bytes(raw[:at] + b"\xff\xfb\x90smieci" * 40 + raw[at:-50])                 # ostatnia ramka ucięta
    out.write_bytes(whole(bad))
    good = tmp_path / "a.mp4"
    good.write_bytes(clean)
    a, b = pcm(good), pcm(out)
    assert max(abs(x - y) for x, y in zip(a[:-4800], b[:-4800])) <= 1


def test_constant_bitrate_and_broken_files_stay_as_they_are(tmp_path):
    assert mp3seek.index(make(tmp_path / "c.mp3", "-b:a", "128k")) is None
    for name, data in (("pusty.mp3", b""), ("smieci.mp3", b"\xff\xfb\x90\0" * 500), ("krotki.mp3", b"ID3"), ("zera.mp3", b"\0" * 5000)):
        (tmp_path / name).write_bytes(data)
        assert mp3seek.index(tmp_path / name) is None, name


def test_stream_endpoint(tmp_path):
    folder = tmp_path / "music"
    folder.mkdir()
    for name, args in (("Zmienny", ("-q:a", "4")), ("Staly", ("-b:a", "128k"))):
        make(folder / f"{name}.mp3", *args, "-metadata", f"title={name}", "-metadata", "artist=Test")
    s = Settings(default_music_dir=folder, allowed_roots=(folder,), data_dir=tmp_path / "data", web_dir=tmp_path / "brak-web", default_scan_interval=0)
    s.cover_cache.mkdir(parents=True)
    s.waveform_cache.mkdir(parents=True)
    app = create_app(s, background=False)
    with TestClient(app) as c:
        app.state.scanner.scan_blocking()
        tracks = {t["title"]: t["stream_url"] for t in c.get("/api/tracks").json()["items"]}
        vbr, cbr = tracks["Zmienny"], tracks["Staly"]
        assert c.post("/api/auth/setup", json={"email": "test@example.com", "name": "Test", "password": "haslo-test-1"}).status_code == 201
        guest = TestClient(app).get(vbr + "?seek=1", headers={"Range": "bytes=0-9"})
        assert guest.headers.get("content-type") != "audio/mp4"          # gość dalej dostaje najwyżej demo
        full = c.get(vbr + "?seek=1")
        assert full.status_code == 200 and full.headers["content-type"] == "audio/mp4" and full.content == whole(folder / "Zmienny.mp3")
        n = len(mp3seek.index(folder / "Zmienny.mp3").head)
        for a, b in ((0, 0), (5, n - 1), (n - 3, n + 7), (n, n), (n + 1000, len(full.content) - 1)):
            r = c.get(vbr + "?seek=1", headers={"Range": f"bytes={a}-{b}"})
            assert r.status_code == 206 and r.content == full.content[a:b + 1]
            assert r.headers["content-range"] == f"bytes {a}-{b}/{len(full.content)}"
        assert c.get(vbr + "?seek=1", headers={"Range": f"bytes={len(full.content)}-"}).status_code == 416
        assert c.get(vbr).content == (folder / "Zmienny.mp3").read_bytes()
        assert c.get(cbr + "?seek=1").content == (folder / "Staly.mp3").read_bytes()
        assert c.get(vbr.replace("/stream", "/download")).content == (folder / "Zmienny.mp3").read_bytes()
