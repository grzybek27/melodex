"""Podobne nagrania i fałszywa jakość: odcisk, uskok w górze pasma, przebieg w tle, decyzje administratora i API."""
from __future__ import annotations

import csv
import io
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import suppress

import numpy as np
import pytest

from melodex import db, quality, sound
from test_api import client, library, login  # noqa: F401 — fixtures

URL = "/api/settings/sound"


def song(path, seed=1, seconds=40, extra=(), cut=None):
    """Zmyślony utwór: losowa melodia z akordami i perkusją z szumu aż po 22 kHz. `cut`: [(od, do)] w sekundach."""
    rate, rng = 44100, np.random.default_rng(seed)
    step = int(rate * 0.25)
    t = np.arange(step) / rate
    out = []
    for _ in range(int(seconds * 4)):
        notes = 110 * 2 ** (rng.choice([0, 2, 4, 5, 7, 9, 11, 12, 16, 19, 24], 4) / 12)
        tone = sum(np.sin(2 * np.pi * f * k * t) / k for f in notes for k in (1, 2, 3)) * np.exp(-3 * t)
        out.append(0.06 * tone + rng.normal(0, 0.05, step) * np.exp(-25 * t))
    x = np.concatenate(out).astype("<f4")
    if cut:
        x = np.concatenate([x[int(a * rate):int(b * rate)] for a, b in cut])
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "f32le", "-ar", str(rate), "-ac", "1", "-i", "pipe:0", "-ac", "2", *extra, str(path)], input=x.tobytes(), check=True)
    return path


def again(src, path, *extra):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), *extra, str(path)], check=True)
    return path


@pytest.fixture(scope="module")
def sounds(tmp_path_factory):
    d = tmp_path_factory.mktemp("brzmienia")
    song(d / "a.flac"), song(d / "b.flac", seed=2)
    again(d / "a.flac", d / "a128.mp3", "-b:a", "128k"), again(d / "a.flac", d / "a320.mp3", "-b:a", "320k")
    song(d / "c.mp3", seed=3, extra=("-b:a", "128k")), again(d / "c.mp3", d / "zle.flac"), again(d / "c.mp3", d / "zle320.mp3", "-b:a", "320k")
    song(d / "przesuniety.flac", cut=[(3.3, 40)]), song(d / "dziura.flac", cut=[(0, 15), (21, 40)]), song(d / "polowa.flac", cut=[(0, 30)])
    return d


@pytest.fixture()
def service(tmp_path):
    return sound.SimilarService(tmp_path / "x.db", tmp_path / "brzmienie.db")


@pytest.fixture()
def fakes(tmp_path):
    return sound.FakeService(tmp_path / "x.db", tmp_path / "falszywa.json")


def prints(service, path):
    return np.frombuffer(service._listen(path), "<u4")


def test_same_recording_by_sound(service, sounds):
    a, b = prints(service, sounds / "a.flac"), prints(service, sounds / "b.flac")
    for name in ("a128.mp3", "przesuniety.flac"):
        other = prints(service, sounds / name)
        assert sound.compare(a, other).straight > 0.9 and sound.compare(other, a) == sound.compare(a, other), name
        assert len(set(sound.sampled(a)) & set(sound.sampled(other))) >= sound.VOTES, name
    hole = sound.compare(a, prints(service, sounds / "dziura.flac"))
    assert hole.share > 0.8 > hole.straight
    assert sound.compare(a, b).share < 0.2
    empty = np.array([], "<u4")
    assert sound.compare(a, empty) == sound.compare(empty, empty) == (0, 0)


def test_edge(fakes, sounds):
    for name, hurt in (("a.flac", False), ("a320.mp3", False), ("zle.flac", True), ("zle320.mp3", True)):
        hz, fall = fakes._listen(sounds / name)
        assert (fall >= sound.DROP) is hurt, (name, hz, fall)
        assert not hurt or sound.source(hz) == "MP3 128 kb/s", (name, hz)


def test_dark_or_quiet_is_not_fake(fakes, sounds, tmp_path):
    """Ciche i stare nagranie nie ma góry, ale kończy się łagodnie."""
    for name, how in (("ciche", "volume=-35dB"), ("stare", "lowpass=f=4000:p=2,lowpass=f=5000:p=2"), ("cisza", "volume=0")):
        hz, fall = fakes._listen(again(sounds / "a.flac", tmp_path / f"{name}.flac", "-af", how))
        assert fall < sound.DROP, (name, hz, fall)


@pytest.mark.parametrize("fmt, bitrate, rate, expected", [
    ("flac", 700, 44100, True), ("wav", 1411, 48000, True), ("m4a", 800, 44100, True), ("mp3", 320, 44100, True), ("mp3", 319, 44100, True),
    ("mp3", 256, 44100, False), ("m4a", 256, 44100, False), ("flac", 400, 32000, False), ("mp3", None, None, False),
])
def test_only_files_that_promise(fmt, bitrate, rate, expected):
    assert sound.promises({"format": fmt, "bitrate": bitrate, "sample_rate": rate}) is expected


@pytest.mark.parametrize("a, b, straight, expected", [
    (("A", "Song", 200), ("Inaczej", "Sonng", 205), 0.95, "same"),
    (("A", "Song (Original Mix)", 200), ("A", "Song", 200), 0.95, "same"),
    (("A", "Song", 200), ("A", "Song (Remix)", 200), 0.99, "version"),
    (("A", "Song", 200), ("A", "Song - Live", 200), 0.99, "version"),
    (("A", "Song ft. B", 200), ("A", "Song", 200), 0.99, "version"),
    (("A", "Song", 200), ("A", "Song", 240), 0.99, "part"),
    (("A", "Song", 200), ("A", "Song", 200), 0.7, "part"),
])
def test_match(a, b, straight, expected):
    rows = [dict(zip(("artist", "title", "duration"), x), path="/m/x.mp3") for x in (a, b)]
    assert sound.match(*rows, straight) == expected == sound.match(*rows[::-1], straight)
    if expected == "same":
        assert sound.match(rows[0], {**rows[1], "path": "/m/x (Live Video).mp3"}, straight) == "version"


# --- API -----------------------------------------------------------------------------------

def wait(c, kind):
    for _ in range(600):
        s = c.get(f"{URL}/check", params={"kind": kind}).json()
        if not s["running"]:
            return s
        time.sleep(0.1)
    raise AssertionError("porównywanie nie skończyło się")


def run(c, kind, full=False):
    assert c.post(f"{URL}/check", json={"kind": kind, "full": full}).status_code == 202
    return wait(c, kind)


def both(c, full=False):
    return run(c, "similar", full), run(c, "fake", full)


@pytest.fixture()
def shop(client, sounds):
    music = client.app_settings.default_music_dir
    for name, to in (("a.flac", "Zespół - Piosenka.flac"), ("przesuniety.flac", "Zespul - Piosenka 1.flac"), ("polowa.flac", "Zespół - Piosenka (Radio Edit).flac"),
                     ("b.flac", "Inny - Utwór.flac"), ("zle.flac", "Ktoś - Zła.flac")):
        (music / to).write_bytes((sounds / name).read_bytes())
    client.app.state.scanner.scan_blocking()
    assert login(client).status_code == 204
    client.music = music
    return client


def titles(c, kind):
    return [(i["match"], sorted(f["track"]["title"] for f in i["files"])) if kind == "similar" else i["track"]["title"] for i in c.get(f"{URL}/{kind}").json()["items"]]


def test_whole_run(shop):
    before = {p: p.read_bytes() for p in shop.music.rglob("*") if p.is_file()}
    s = shop.get(URL).json()
    assert all({k: v for k, v in x.items() if k != "check"} == {"on": True, "total": 0, "skipped": 0} for x in s.values())
    assert all(s[k]["check"]["checked"] == 0 and s[k]["check"]["last"] is None and not s[k]["check"]["waiting"] for k in s)
    done = run(shop, "similar")
    assert titles(shop, "fake") == [] and shop.get(URL).json()["fake"]["check"]["checked"] == 0        # każde sprawdzanie liczy tylko swoje
    judged = run(shop, "fake")
    assert judged["last"]["reason"] == "done" and 0 < judged["tracks"] < done["tracks"]
    assert done["last"]["reason"] == "done" and done["checked"] == done["tracks"] - done["last"]["skipped"]
    found = titles(shop, "similar")
    assert ("same", ["Piosenka", "Piosenka 1"]) in found and ("version", ["Piosenka", "Piosenka (Radio Edit)"]) in found
    assert not any("Utwór" in names for _, names in found) and [m for m, _ in found] == sorted((m for m, _ in found), key=("same", "version", "part").index)
    fake = shop.get(f"{URL}/fake").json()
    assert fake["total"] == 1 and fake["items"][0]["track"]["title"] == "Zła" and fake["items"][0]["source"] == "MP3 128 kb/s" and fake["items"][0]["path"].startswith(str(shop.music))
    pages = [shop.get(f"{URL}/similar", params={"limit": 1, "offset": i}).json()["items"] for i in range(len(found) + 1)]
    assert [p[0] for p in pages[:-1]] == shop.get(f"{URL}/similar").json()["items"] and pages[-1] == []
    assert {p: p.read_bytes() for p in shop.music.rglob("*") if p.is_file()} == before

    # Wyniki przeżywają restart, a drugi przebieg bierze tylko pliki, których nie dało się ocenić.
    for service in shop.app.state.sound.values():
        other = type(service)(shop.app_settings.db_path, service.store)
        assert other._results == service._results != {} and other._last == service._last
    assert run(shop, "similar")["last"]["done"] == done["last"]["skipped"]
    assert titles(shop, "similar") == found
    # Podmieniony plik znika z list od razu, a po sprawdzeniu nie ma już starej pary.
    song(shop.music / "Zespul - Piosenka 1.flac", seed=9), song(shop.music / "Ktoś - Zła.flac", seed=8)
    shop.app.state.scanner.scan_blocking()
    assert ("same", ["Piosenka", "Piosenka 1"]) not in titles(shop, "similar") and titles(shop, "fake") == []
    both(shop)
    assert not any("Piosenka 1" in names for _, names in titles(shop, "similar")) and titles(shop, "fake") == []


def test_decisions(shop):
    both(shop)
    pair = next(i for i in shop.get(f"{URL}/similar").json()["items"] if i["match"] == "same")
    ids = [f["track"]["id"] for f in pair["files"]]
    total = shop.get(URL).json()["similar"]["total"]
    assert shop.post(f"{URL}/skips", json={"kind": "similar", "ids": ids[::-1]}).status_code == 204
    s = shop.get(URL).json()["similar"]
    assert s["total"] == total - 1 and s["skipped"] == 1
    both(shop, full=True)
    assert shop.get(URL).json()["similar"]["total"] == total - 1        # decyzja przeżywa ponowne liczenie
    assert shop.delete(f"{URL}/skips", params={"kind": "similar", "ids": ids}).status_code == 204 and shop.get(URL).json()["similar"]["total"] == total
    # Scalenie tą samą drogą co powtórki; rozdzielenie oddaje parę.
    assert shop.post("/api/settings/merges", json={"keep": ids[0], "copies": [ids[1]]}).status_code == 200
    assert all(ids[1] not in [f["track"]["id"] for f in i["files"]] for i in shop.get(f"{URL}/similar").json()["items"])
    assert shop.delete(f"/api/settings/merges/{ids[1]}").status_code == 204 and shop.get(URL).json()["similar"]["total"] == total

    fake = shop.get(f"{URL}/fake").json()["items"][0]["track"]["id"]
    assert shop.post(f"{URL}/skips", json={"kind": "fake", "ids": [fake]}).status_code == 204 and titles(shop, "fake") == []
    assert shop.delete(f"{URL}/skips", params={"kind": "fake"}).status_code == 204 and titles(shop, "fake") == ["Zła"]
    for bad in ({"kind": "similar", "ids": [1]}, {"kind": "similar", "ids": [1, 1]}, {"kind": "fake", "ids": [1, 2]}, {"kind": "fake", "ids": []}, {"kind": "x", "ids": [1]}):
        assert shop.post(f"{URL}/skips", json=bad).status_code == 422, bad


def test_known_duplicates_are_one_track(shop, sounds):
    """Para, którą widać w „Powtórzonych”, nie wraca tutaj, a trzeci plik pokazuje się przy niej raz."""
    again(sounds / "a.flac", shop.music / "Zespół - Piosenka.mp3", "-b:a", "320k")
    shop.app.state.scanner.scan_blocking()
    run(shop, "similar")
    same = [i for i in shop.get(f"{URL}/similar").json()["items"] if i["match"] == "same" and any(f["track"]["title"] == "Piosenka 1" for f in i["files"])]
    assert len(same) == 1 and sorted(f["track"]["format"] for f in same[0]["files"]) == ["flac", "flac"]
    assert not any({f["track"]["title"] for f in i["files"]} == {"Piosenka"} for i in shop.get(f"{URL}/similar").json()["items"])


def test_switches(shop):
    both(shop)
    s = shop.put(URL, json={"similar": False}).json()
    assert s["similar"]["on"] is False and s["similar"]["total"] == 0 and s["fake"]["total"] == 1
    assert shop.get(f"{URL}/similar").json() == {"total": 0, "items": []}
    assert shop.put(URL, json={"fake": False}).json()["similar"]["on"] is False and shop.post(f"{URL}/check", json={"kind": "fake"}).status_code == 409
    assert shop.put(URL, json={"similar": True, "fake": True}).json()["similar"]["total"] > 0
    assert shop.put(URL, json={"similar": "tak"}).status_code == 422 and shop.put(URL, json={"inne": True}).status_code == 422
    assert shop.get("/api/settings/journal").json()["items"][0]["detail"] == "włączono: Podobne nagrania; włączono: Fałszywa jakość"


def test_stop_resume_and_one_at_a_time(shop, monkeypatch):
    """Drugie i trzecie sprawdzanie czekają na swoją kolej; czekające da się odwołać, a poprzedni wynik zostaje."""
    X, Q = shop.app.state.sound, shop.app.state.quality
    quality_url = "/api/settings/quality/check"
    state = lambda kind: shop.get(f"{URL}/check", params={"kind": kind}).json()  # noqa: E731
    earlier = run(shop, "fake")["last"]
    real = X["similar"]._listen
    monkeypatch.setattr(X["similar"], "_listen", lambda path: X["similar"]._stop.wait(20) and None)
    assert shop.post(f"{URL}/check", json={"kind": "similar"}).status_code == 202
    assert shop.post(f"{URL}/check", json={"kind": "similar"}).status_code == 409
    until(lambda: not state("similar")["waiting"])
    assert shop.post(f"{URL}/check", json={"kind": "fake", "full": True}).status_code == 202 and shop.post(quality_url, json={}).status_code == 202
    time.sleep(0.5)
    assert all(s["running"] and s["waiting"] and s["done"] == 0 and s["total"] > 0 for s in (state("fake"), shop.get(quality_url).json()))
    assert shop.delete(quality_url).status_code == 204 and not shop.get(quality_url).json()["running"] and shop.get(quality_url).json()["last"] is None
    assert shop.delete(f"{URL}/check", params={"kind": "similar"}).status_code == 204
    s = state("similar")
    assert not s["running"] and s["last"]["reason"] == "stopped" and s["checked"] == 0
    after = wait(shop, "fake")["last"]                 # czekające ruszyło samo
    assert after["reason"] == "done" and after["done"] == earlier["done"]
    monkeypatch.setattr(X["similar"], "_listen", real)
    assert run(shop, "similar")["last"]["reason"] == "done"
    monkeypatch.setattr(Q, "check", lambda r, roots: Q._stop.wait(20) and None)
    assert shop.post(quality_url, json={}).status_code == 202
    until(lambda: not shop.get(quality_url).json()["waiting"])
    assert shop.post(f"{URL}/check", json={"kind": "fake", "full": True}).status_code == 202
    assert shop.put(URL, json={"fake": False}).json()["fake"]["check"]["running"] is False       # wyłączenie odwołuje też czekające
    Q.stop()
    assert not Q.turn.locked()
    for bad in ({}, {"kind": "x"}, {"kind": "fake", "full": 1}):
        assert shop.post(f"{URL}/check", json=bad).status_code == 422, bad


def until(ready):
    for _ in range(100):
        if ready():
            return
        time.sleep(0.05)
    raise AssertionError("nie doczekał się")


def test_stop_kills_decoder(service, fakes, sounds, monkeypatch):
    real, made = sound.subprocess.Popen, []
    monkeypatch.setattr(sound.subprocess, "Popen", lambda cmd, **kw: made.append(real([sys.executable, "-c", "import time; print('x' * 5_000_000, flush=True); time.sleep(60)"], **kw)) or made[-1])
    for s in (service, fakes):
        s._stop.set()
        started = time.monotonic()
        assert s._listen(sounds / "a.flac") is None and time.monotonic() - started < 5 and made[-1].poll() is not None


@pytest.mark.skipif(not hasattr(os, "sched_getaffinity"), reason="tylko Linux")
def test_one_core_for_everything(shop, monkeypatch):
    """Jeden rdzeń ma wątek Melodexa i ffmpeg razem, a reszta serwera zostaje przy swoich."""
    seen, before, real = [], os.sched_getaffinity(0), sound.subprocess.Popen

    def popen(cmd, **kw):
        proc = real(cmd, **kw)
        with suppress(OSError):
            seen.append((os.sched_getaffinity(proc.pid), os.sched_getaffinity(0)))
        return proc
    monkeypatch.setattr(sound.subprocess, "Popen", popen)
    both(shop)
    assert seen and all(a == b == {max(before)} for a, b in seen) and os.sched_getaffinity(0) == before


def test_old_results_are_kept(tmp_path):
    """Jedno wspólne sprawdzanie zostawiało oba wyniki w jednym pliku."""
    store = tmp_path / sound.PRINTS
    with sqlite3.connect(store) as conn:
        conn.executescript("CREATE TABLE files (track_id INTEGER PRIMARY KEY, mtime REAL NOT NULL, size INTEGER NOT NULL, print BLOB NOT NULL, hz REAL NOT NULL, fall REAL NOT NULL);"
                           "CREATE TABLE last (finished TEXT, reason TEXT, done INTEGER, skipped INTEGER); INSERT INTO files VALUES(7, 1.5, 20, x'01000000', 16000.0, 44.0);"
                           "INSERT INTO last VALUES('2027-01-02T10:00:00', 'done', 1, 0); PRAGMA user_version=1;")
    conn.close()
    for _ in range(2):          # drugi raz już bez przenoszenia
        similar = sound.SimilarService(tmp_path / "x.db", store)
        fake = sound.FakeService(tmp_path / "x.db", tmp_path / sound.FAKES)
        assert similar._results == {7: [1.5, 20]} and fake._results == {7: [1.5, 20, 16000.0, 44.0]}
        assert similar._last == fake._last == {"finished": "2027-01-02T10:00:00", "reason": "done", "done": 1, "skipped": 0}


def test_unreadable_files_and_broken_store(shop, monkeypatch):
    (shop.music / "X - Zły.mp3").write_bytes(b"to nie jest dzwiek" * 500)
    shop.app.state.scanner.scan_blocking()
    s, _ = both(shop)
    assert s["last"]["reason"] == "done" and s["checked"] == s["tracks"] - s["last"]["skipped"]
    store = shop.app.state.sound["similar"].store
    for end in ("-wal", "-shm"):
        store.with_name(store.name + end).unlink(missing_ok=True)
    store.write_bytes(b"to nie jest baza" * 500)
    fresh = sound.SimilarService(shop.app_settings.db_path, store)
    assert fresh._results == {} and fresh._last is None
    monkeypatch.setattr(sound.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("ffmpeg")))
    assert [s["last"]["reason"] for s in both(shop, full=True)] == ["error", "error"]


def test_csv(shop):
    both(shop)
    def table(kind):
        r = shop.get(f"{URL}/csv", params={"kind": kind})
        assert r.status_code == 200 and r.content.startswith(b"\xef\xbb\xbf") and "attachment" in r.headers["content-disposition"]
        return list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig")), delimiter=";"))
    similar, fake = table("similar"), table("fake")
    assert len(similar) == 2 * shop.get(URL).json()["similar"]["total"] and similar[0]["Ocena"] == "Prawdopodobnie to samo" and similar[0]["Para"] == similar[1]["Para"] == "1"
    assert [(r["Tytuł"], r["Jak w pliku"]) for r in fake] == [("Zła", "MP3 128 kb/s")]


def test_large_library_is_fast(tmp_path):
    """Dołożenie utworu do 5000 innych: szukanie po indeksie, a nie porównywanie z każdym."""
    service, rng = sound.SimilarService(tmp_path / "x.db", tmp_path / "b.db"), np.random.default_rng(1)
    with service._open() as conn, conn:
        for i in range(1, 5001):
            p = rng.integers(0, 2**32, 1600, dtype=np.uint32)
            conn.execute("INSERT INTO files VALUES(?, 1, 1, ?)", (i, p.tobytes()))
            conn.executemany("INSERT INTO words VALUES(?, ?)", [(w, i) for w in sound.sampled(p)])
    started = time.perf_counter()
    service._store({"id": 9999, "mtime": 1, "size": 1}, p.tobytes())
    took = time.perf_counter() - started
    with service._open() as conn:
        assert conn.execute("SELECT a, b, share FROM pairs").fetchall() == [(5000, 9999, 1.0)]
    print(f"{took * 1000:.0f} ms, {service.store.stat().st_size / 5000 / 1024:.1f} KB na utwór")
    assert took < 2
