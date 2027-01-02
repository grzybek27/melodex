"""Podobne nagrania i fałszywa jakość: odcisk, uskok w górze pasma, przebieg w tle, decyzje administratora i API."""
from __future__ import annotations

import csv
import io
import subprocess
import time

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
    return sound.SoundService(tmp_path / "x.db", tmp_path / "brzmienie.db")


def prints(service, path):
    data, hz, fall = service._listen(path)
    return np.frombuffer(data, "<u4"), hz, fall


def test_same_recording_by_sound(service, sounds):
    a, b = prints(service, sounds / "a.flac")[0], prints(service, sounds / "b.flac")[0]
    for name in ("a128.mp3", "przesuniety.flac"):
        other = prints(service, sounds / name)[0]
        assert sound.compare(a, other).straight > 0.9 and sound.compare(other, a) == sound.compare(a, other), name
        assert len(set(sound.sampled(a)) & set(sound.sampled(other))) >= sound.VOTES, name
    hole = sound.compare(a, prints(service, sounds / "dziura.flac")[0])
    assert hole.share > 0.8 > hole.straight
    assert sound.compare(a, b).share < 0.2
    empty = np.array([], "<u4")
    assert sound.compare(a, empty) == sound.compare(empty, empty) == (0, 0)


def test_edge(service, sounds):
    for name, hurt in (("a.flac", False), ("a320.mp3", False), ("zle.flac", True), ("zle320.mp3", True)):
        _, hz, fall = prints(service, sounds / name)
        assert (fall >= sound.DROP) is hurt, (name, hz, fall)
        assert not hurt or sound.source(hz) == "MP3 128 kb/s", (name, hz)


def test_dark_or_quiet_is_not_fake(service, sounds, tmp_path):
    """Ciche i stare nagranie nie ma góry, ale kończy się łagodnie."""
    for name, how in (("ciche", "volume=-35dB"), ("stare", "lowpass=f=4000:p=2,lowpass=f=5000:p=2"), ("cisza", "volume=0")):
        _, hz, fall = prints(service, again(sounds / "a.flac", tmp_path / f"{name}.flac", "-af", how))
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

def wait(c):
    for _ in range(600):
        s = c.get(f"{URL}/check").json()
        if not s["running"]:
            return s
        time.sleep(0.1)
    raise AssertionError("porównywanie nie skończyło się")


def run(c, full=False):
    assert c.post(f"{URL}/check", json={"full": full}).status_code == 202
    return wait(c)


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
    assert s["similar"] == s["fake"] == {"on": True, "total": 0, "skipped": 0} and s["check"]["checked"] == 0 and s["check"]["last"] is None
    done = run(shop)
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
    X = shop.app.state.sound
    other = sound.SoundService(shop.app_settings.db_path, X.store)
    assert other._results == X._results and other._last == X._last
    assert run(shop)["last"]["done"] == done["last"]["skipped"]
    assert titles(shop, "similar") == found
    # Podmieniony plik znika z list od razu, a po sprawdzeniu nie ma już starej pary.
    song(shop.music / "Zespul - Piosenka 1.flac", seed=9), song(shop.music / "Ktoś - Zła.flac", seed=8)
    shop.app.state.scanner.scan_blocking()
    assert ("same", ["Piosenka", "Piosenka 1"]) not in titles(shop, "similar") and titles(shop, "fake") == []
    run(shop)
    assert not any("Piosenka 1" in names for _, names in titles(shop, "similar")) and titles(shop, "fake") == []


def test_decisions(shop):
    run(shop)
    pair = next(i for i in shop.get(f"{URL}/similar").json()["items"] if i["match"] == "same")
    ids = [f["track"]["id"] for f in pair["files"]]
    total = shop.get(URL).json()["similar"]["total"]
    assert shop.post(f"{URL}/skips", json={"kind": "similar", "ids": ids[::-1]}).status_code == 204
    s = shop.get(URL).json()["similar"]
    assert s["total"] == total - 1 and s["skipped"] == 1
    run(shop, full=True)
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
    run(shop)
    same = [i for i in shop.get(f"{URL}/similar").json()["items"] if i["match"] == "same" and any(f["track"]["title"] == "Piosenka 1" for f in i["files"])]
    assert len(same) == 1 and sorted(f["track"]["format"] for f in same[0]["files"]) == ["flac", "flac"]
    assert not any({f["track"]["title"] for f in i["files"]} == {"Piosenka"} for i in shop.get(f"{URL}/similar").json()["items"])


def test_switches(shop):
    run(shop)
    s = shop.put(URL, json={"similar": False}).json()
    assert s["similar"]["on"] is False and s["similar"]["total"] == 0 and s["fake"]["total"] == 1
    assert shop.get(f"{URL}/similar").json() == {"total": 0, "items": []}
    assert shop.put(URL, json={"fake": False}).json()["similar"]["on"] is False and shop.post(f"{URL}/check", json={}).status_code == 409
    assert shop.put(URL, json={"similar": True, "fake": True}).json()["similar"]["total"] > 0
    assert shop.put(URL, json={"similar": "tak"}).status_code == 422 and shop.put(URL, json={"inne": True}).status_code == 422
    assert shop.get("/api/settings/journal").json()["items"][0]["detail"] == "włączono: Podobne nagrania; włączono: Fałszywa jakość"


def test_stop_resume_and_one_at_a_time(shop, monkeypatch):
    X, Q = shop.app.state.sound, shop.app.state.quality
    real = X._listen
    monkeypatch.setattr(X, "_listen", lambda path: X._stop.wait(20) and None)
    assert shop.post(f"{URL}/check", json={}).status_code == 202
    assert shop.post(f"{URL}/check", json={}).status_code == 409 and shop.post("/api/settings/quality/check", json={}).status_code == 409
    assert shop.delete(f"{URL}/check").status_code == 204
    s = shop.get(f"{URL}/check").json()
    assert not s["running"] and s["last"]["reason"] == "stopped" and s["checked"] == 0
    monkeypatch.setattr(X, "_listen", real)
    assert run(shop)["last"]["reason"] == "done"
    monkeypatch.setattr(Q, "check", lambda r, roots: Q._stop.wait(20) and None)
    assert shop.post("/api/settings/quality/check", json={}).status_code == 202 and shop.post(f"{URL}/check", json={}).status_code == 409
    Q.stop()


def test_stop_kills_decoder(service, sounds):
    service._stop.set()
    started = time.monotonic()
    assert service._listen(sounds / "a.flac") is None and time.monotonic() - started < 5


def test_unreadable_files_and_broken_store(shop, monkeypatch):
    (shop.music / "X - Zły.mp3").write_bytes(b"to nie jest dzwiek" * 500)
    shop.app.state.scanner.scan_blocking()
    s = run(shop)
    assert s["last"]["reason"] == "done" and s["checked"] == s["tracks"] - s["last"]["skipped"]
    store = shop.app.state.sound.store
    for end in ("-wal", "-shm"):
        store.with_name(store.name + end).unlink(missing_ok=True)
    store.write_bytes(b"to nie jest baza" * 500)
    fresh = sound.SoundService(shop.app_settings.db_path, store)
    assert fresh._results == {} and fresh._last is None
    monkeypatch.setattr(sound.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("ffmpeg")))
    assert run(shop, full=True)["last"]["reason"] == "error"


def test_csv(shop):
    run(shop)
    def table(kind):
        r = shop.get(f"{URL}/csv", params={"kind": kind})
        assert r.status_code == 200 and r.content.startswith(b"\xef\xbb\xbf") and "attachment" in r.headers["content-disposition"]
        return list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig")), delimiter=";"))
    similar, fake = table("similar"), table("fake")
    assert len(similar) == 2 * shop.get(URL).json()["similar"]["total"] and similar[0]["Ocena"] == "Prawdopodobnie to samo" and similar[0]["Para"] == similar[1]["Para"] == "1"
    assert [(r["Tytuł"], r["Jak w pliku"]) for r in fake] == [("Zła", "MP3 128 kb/s")]


def test_large_library_is_fast(tmp_path):
    """Dołożenie utworu do 5000 innych: szukanie po indeksie, a nie porównywanie z każdym."""
    service, rng = sound.SoundService(tmp_path / "x.db", tmp_path / "b.db"), np.random.default_rng(1)
    with service._open() as conn, conn:
        for i in range(1, 5001):
            p = rng.integers(0, 2**32, 1600, dtype=np.uint32)
            conn.execute("INSERT INTO files VALUES(?, 1, 1, ?, 0, 0)", (i, p.tobytes()))
            conn.executemany("INSERT INTO words VALUES(?, ?)", [(w, i) for w in sound.sampled(p)])
    started = time.perf_counter()
    service._store({"id": 9999, "mtime": 1, "size": 1}, p.tobytes(), 0.0, 0.0)
    took = time.perf_counter() - started
    with service._open() as conn:
        assert conn.execute("SELECT a, b, share FROM pairs").fetchall() == [(5000, 9999, 1.0)]
    print(f"{took * 1000:.0f} ms, {service.store.stat().st_size / 5000 / 1024:.1f} KB na utwór")
    assert took < 2
