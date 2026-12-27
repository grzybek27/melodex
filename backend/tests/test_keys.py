"""Rozpoznawanie tonacji: tagi, analiza dźwięku, zapis, poprawki i API."""
from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3, TKEY, TXXX

from melodex import db, keys
from melodex.processing import Scope
from test_api import by_title, client, library, login, sine  # noqa: F401 — fixtures

MAJOR, MINOR = "major", "minor"


@pytest.mark.parametrize("text, expected", [
    ("Am", (9, MINOR)), ("A minor", (9, MINOR)), ("a-moll", (9, MINOR)), ("8A", (9, MINOR)), ("08a", (9, MINOR)), ("1m", (9, MINOR)),
    ("8B", (0, MAJOR)), ("1d", (0, MAJOR)), ("C", (0, MAJOR)), ("5A", (0, MINOR)), ("12B", (4, MAJOR)), ("1A", (8, MINOR)),
    ("F#m", (6, MINOR)), ("F♯ Major", (6, MAJOR)), ("Bbm", (10, MINOR)), ("BM", (11, MAJOR)), ("Ebmaj", (3, MAJOR)), ("Cb", (11, MAJOR)),
    ("B", (11, MAJOR)), ("B-dur", (10, MAJOR)), ("b-moll", (10, MINOR)), ("H-dur", (11, MAJOR)), ("Hm", (11, MINOR)),
    ("fis-moll", (6, MINOR)), ("Es-dur", (3, MAJOR)), ("as-moll", (8, MINOR)), ("8A/Am", (9, MINOR)), ("8A - Am", (9, MINOR)),
    ("8A/C", None), ("a", None), ("", None), (None, None), ("o", None), ("13A", None), ("0A", None), ("nieznana", None), ("Am7", None),
])
def test_parse_key(text, expected):
    assert keys.parse_key(text) == expected


def chords(path: Path, tonic: int, mode: str, cents: float = 0) -> None:
    """Tonika, subdominanta, dominanta i tonika: akordy z harmonicznymi i basem."""
    third = 4 if mode == MAJOR else 3
    parts, labels = [], []
    for i, root in enumerate((0, 5, 7, 0, 0, 5, 7, 0)):
        notes = [36 + (tonic + root) % 12] + [48 + (tonic + root) % 12 + k for k in (0, third, 7)]
        hz = [440 * 2 ** ((n - 69 + cents / 100) / 12) for n in notes]
        expr = "+".join(f"0.08*sin(2*PI*{f:.3f}*t)+0.03*sin(4*PI*{f:.3f}*t)" for f in hz)
        parts.append(f"aevalsrc='{expr}':s=22050:d=1.5[a{i}]"); labels.append(f"[a{i}]")
    graph = ";".join(parts) + ";" + "".join(labels) + f"concat=n={len(labels)}:v=0:a=1[o]"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-filter_complex", graph, "-map", "[o]", str(path)], check=True)


@pytest.mark.parametrize("mode", [MAJOR, MINOR])
def test_all_24_keys_from_audio(tmp_path, mode):
    got = []
    for tonic in range(12):
        chords(tmp_path / "x.wav", tonic, mode, cents=(-30, 0, 30)[tonic % 3])
        key, alt, confidence = keys.analyze(tmp_path / "x.wav", 12)
        assert alt != key and 0 < confidence <= 1
        got.append(key)
    assert got == [(t, mode) for t in range(12)]


def test_analysis_is_repeatable_and_silence_fails(tmp_path):
    chords(tmp_path / "x.wav", 2, MINOR)
    assert keys.analyze(tmp_path / "x.wav", 12) == keys.analyze(tmp_path / "x.wav", 12)
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono:d=3", str(tmp_path / "s.wav")], check=True)
    with pytest.raises(RuntimeError):
        keys.analyze(tmp_path / "s.wav", 3)
    (tmp_path / "zly.mp3").write_bytes(b"to nie jest dzwiek")
    with pytest.raises(RuntimeError):
        keys.analyze(tmp_path / "zly.mp3", 3)


def test_network_leads_and_profile_only_helps():
    def chances(**kw):
        out = [0.0] * 24
        for i, v in kw.items():
            out[int(i[1:])] = v
        return out
    agreed = keys.combine(chances(k21=0.6, k0=0.4), chances(k21=0.8, k0=0.2))
    assert agreed[:2] == ((9, MINOR), (0, MAJOR)) and agreed[2] > 0.6    # zgodne metody podnoszą pewność
    against = keys.combine(chances(k21=0.6, k0=0.4), chances(k21=0.4, k0=0.6))
    assert against[0] == (9, MINOR) and against[2] < 0.6                  # niezgodne obniżają ją, ale prowadzi sieć


def test_tags(tmp_path):
    p = tmp_path / "a.mp3"
    sine(p)
    assert keys.tag_key(p) is None
    tags = ID3(); tags.add(TKEY(encoding=3, text="F#m")); tags.save(p)
    assert keys.tag_key(p) == (6, MINOR)
    tags = ID3(); tags.add(TXXX(encoding=3, desc="INITIALKEY", text="8A")); tags.save(p)
    assert keys.tag_key(p) == (9, MINOR)
    f = tmp_path / "a.flac"
    sine(f)
    flac = FLAC(f); flac["INITIALKEY"] = "Es-dur"; flac.save()
    assert keys.tag_key(f) == (3, MAJOR)
    assert keys.tag_key(tmp_path / "brak.mp3") is None


def test_names_match_ui():
    assert [len(set(keys.NAMES[m])) for m in keys.MODES] == [12, 12]
    js = (Path(__file__).parents[2] / "web/js/views/pitch.js").read_text(encoding="utf-8")
    block = js[js.index("KEY_NAMES = {"):js.index("};", js.index("KEY_NAMES = {"))]
    names = tuple(re.findall(r"'([^']+)'", block))
    assert names == keys.NAMES["minor"] + keys.NAMES["major"]


# --- API -------------------------------------------------------------------------

def url(t):
    return f"/api/tracks/{t['id']}/key"


def wait_key(client, t):
    for _ in range(200):
        r = client.get(url(t))
        assert r.status_code == 200, r.text
        if r.json()["status"] != "processing":
            return r.json()
        time.sleep(0.05)
    raise AssertionError("analiza nie skończyła się na czas")


def test_get_key_computes_once_and_survives_restart(client, monkeypatch):
    t = by_title(client, "Boten Anna")
    assert client.get(url(t)).json() == {"status": "processing", "key": None, "source": None, "confidence": None, "alternative": None}
    got = wait_key(client, t)
    assert got["status"] == "ready" and got["source"] == "auto" and got["key"]["tonic"] == 9  # sinus 440 Hz = A
    assert got["alternative"] and got["key"]["name"] == keys.NAMES[got["key"]["mode"]][9]
    monkeypatch.setattr(keys, "analyze", lambda *a: pytest.fail("wynik był już zapisany"))
    client.app.state.keys = keys.KeyService(client.app_settings.db_path)
    assert client.get(url(t)).json() == got


def test_tag_wins_over_analysis_and_changed_file_is_read_again(client):
    t = by_title(client, "Boten Anna")
    assert wait_key(client, t)["source"] == "auto"
    path = next(client.app_settings.default_music_dir.glob("Basshunter*"))
    tags = ID3(); tags.add(TKEY(encoding=3, text="Bbm")); tags.save(path)
    client.app.state.scanner.scan_blocking()
    got = wait_key(client, by_title(client, "Boten Anna"))
    assert got["source"] == "tag" and got["key"] == {"tonic": 10, "mode": "minor", "name": "b-moll (B♭m)"} and got["alternative"] is None


def test_manual_key_is_admin_only_and_survives_rescan(client):
    t = by_title(client, "Boten Anna")
    auto = wait_key(client, t)
    body = {"key": {"tonic": 6, "mode": "major"}}
    assert client.put(url(t), json=body).status_code == 401
    login(client)
    for bad in ({}, {"key": {"tonic": 12, "mode": "minor"}}, {"key": {"tonic": 1, "mode": "dur"}}, {"key": {"tonic": True, "mode": "major"}}):
        assert client.put(url(t), json=bad).status_code == 422
    got = client.put(url(t), json=body).json()
    assert got["source"] == "manual" and got["key"]["name"] == "Fis-dur (F♯)"
    path = next(client.app_settings.default_music_dir.glob("Basshunter*"))
    path.touch()
    client.app.state.scanner.scan_blocking()
    assert client.get(url(t)).json() == got
    client.put(url(t), json={"key": None})
    assert wait_key(client, t)["key"] == auto["key"]


def test_error_is_remembered_until_file_changes(client, monkeypatch):
    calls = []

    def broken(*a):
        calls.append(a)
        raise RuntimeError("brak dźwięku")
    monkeypatch.setattr(keys, "analyze", broken)
    t = by_title(client, "Boten Anna")
    assert wait_key(client, t)["status"] == "error" and wait_key(client, t)["key"] is None
    assert len(calls) == 1


def test_queue_is_limited_and_waits_for_render(client, monkeypatch):
    svc = client.app.state.keys
    done, busy = [], [True]
    monkeypatch.setattr(svc, "_busy", lambda: busy[0])
    monkeypatch.setattr(keys, "tag_key", lambda path: done.append(path) or (0, "major"))
    fake = [{"id": 1000 + i, "path": f"/brak/{i}", "mtime": 1.0} for i in range(keys.MAX_QUEUE + 10)]
    for t in fake + fake:
        assert svc.request(t) == "processing"
    time.sleep(0.2)
    assert not done and len(svc._queue) <= keys.MAX_QUEUE
    busy[0] = False
    for _ in range(100):
        if not svc._worker:
            break
        time.sleep(0.1)
    assert keys.MAX_QUEUE <= len(done) <= keys.MAX_QUEUE + 1 and len(set(done)) == len(done)
    with db.closing(db.connect(client.app_settings.db_path)) as conn:  # utworów nie ma w bazie: brak zapisu i brak błędu
        assert conn.execute("SELECT COUNT(*) FROM track_keys").fetchone()[0] == 0


def test_removed_track_drops_key(client):
    t = by_title(client, "Boten Anna")
    wait_key(client, t)
    next(client.app_settings.default_music_dir.glob("Basshunter*")).unlink()
    assert client.get(url(t)).status_code == 404
    client.app.state.scanner.scan_blocking()
    with db.closing(db.connect(client.app_settings.db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM track_keys").fetchone()[0] == 0
    assert client.get("/api/tracks/9999/key").status_code == 404


def test_backfill_covers_library(client):
    svc = client.app.state.keys
    with db.closing(db.connect(client.app_settings.db_path)) as conn:
        total = conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]
        assert svc.left(conn) == total and svc.step(conn) is False      # bez przebiegu nic nie liczy na zapas
        svc.run = lambda conn: Scope("1", "9999")
        assert svc.left(conn, "9999") == 0 and svc.step(conn) is False  # tylko nowe utwory
        svc.run = lambda conn: Scope("2")
        while svc.step(conn):
            pass
        assert svc.left(conn) == 0
        assert conn.execute("SELECT COUNT(*) FROM track_keys WHERE tonic IS NOT NULL").fetchone()[0] >= 3


def test_unsure_list(client):
    """Tylko świeże, automatyczne wyniki poniżej progu; zatwierdzony znika, cofnięty wraca."""
    path = "/api/settings/keys"
    assert client.get(path).status_code == 401
    login(client)
    assert client.get(path).json()["items"] == []
    with db.closing(db.connect(client.app_settings.db_path)) as conn:
        a, b, c = (dict(r) for r in conn.execute("SELECT * FROM tracks ORDER BY id LIMIT 3"))
        total = conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]
        conn.execute("UPDATE tracks SET plays=5 WHERE id=?", (b["id"],))
    save = client.app.state.keys._save
    save(a, (9, MINOR), (0, MAJOR), 0.41, "auto")
    save(b, (0, MAJOR), (9, MINOR), 0.59, "auto")
    save(c, (2, MAJOR), (11, MINOR), keys.SURE, "auto")
    d = client.get(path).json()
    assert (d["total"], d["known"], d["tracks"]) == (2, 3, total)
    assert [i["track"]["id"] for i in d["items"]] == [b["id"], a["id"]]         # najczęściej słuchany pierwszy
    assert d["items"][1]["key"]["name"] == "a-moll (Am)" and d["items"][1]["alternative"]["tonic"] == 0
    assert d["items"][0]["track"]["title"] == b["title"] and "path" not in d["items"][0]["track"]
    assert [i["track"]["id"] for i in client.get(path, params={"limit": 1, "offset": 1}).json()["items"]] == [a["id"]]
    client.put(url(b), json={"key": {"tonic": 0, "mode": "major"}})
    d = client.get(path).json()
    assert d["total"] == 1 and d["known"] == 3
    client.put(url(b), json={"key": None})
    assert client.get(path).json()["total"] == 2
    save({**a, "mtime": a["mtime"] - 1}, (9, MINOR), (0, MAJOR), 0.41, "auto")  # wynik dla starego pliku
    assert client.get(path).json()["total"] == 1
    assert client.get(path, params={"limit": 0}).status_code == 422


def test_threshold_matches_ui():
    js = (Path(__file__).parents[2] / "web/js/views/pitch.js").read_text(encoding="utf-8")
    assert float(re.search(r"const SURE = ([\d.]+);", js)[1]) == keys.SURE
