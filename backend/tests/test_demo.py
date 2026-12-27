"""Demo z refrenem: wykrywanie (tekst i dźwięk), plik, praca w tle, API."""
from __future__ import annotations

import os
import subprocess
import threading
import time
import wave

import pytest

from melodex import db, demo, lyrics
from melodex import main as melodex_main
from melodex.main import create_app
from melodex.processing import Scope
from test_api import by_title, client, library, login, tracks  # noqa: F401 — fixtures

np = pytest.importorskip("numpy")
if not hasattr(melodex_main, "demo_api"):
    pytest.skip("demo nie jest jeszcze wpięte w main.py", allow_module_level=True)
RATE = 22050
SETTINGS = "/api/settings/demo"


def put_wave(path, x):
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1), f.setsampwidth(2), f.setframerate(RATE)
        f.writeframes((np.clip(x, -1, 1) * 32000).astype(np.int16).tobytes())


def chords(roots, level, shift=0):
    """8 taktów po 2 s: akord, melodia i stopa."""
    t = np.arange(2 * RATE) / RATE
    out = []
    for r in roots * 2:
        x = sum(np.sin(2 * np.pi * 220 * 2 ** ((r + shift + n) / 12) * t) for n in (0, 4, 7)) * 0.1
        for beat in range(4):
            at = int(beat * RATE / 2)
            x[at:at + 2000] += 0.4 * np.sin(2 * np.pi * 60 * t[:2000]) * np.exp(-t[:2000] * 40)
        out.append(x * level)
    return np.concatenate(out)


@pytest.fixture(scope="session")
def song():
    """Zwrotka 0–16 s, refren 16–32, zwrotka, refren 48–64 (o 2 półtony wyżej), zakończenie."""
    verse, chorus = [0, 5, 3, 7], [8, 1, 10, 6]
    return np.concatenate([chords(verse, 0.5), chords(chorus, 0.9), chords(verse, 0.5), chords(chorus, 0.9, 2),
                           chords([0, 0, 0, 0], 0.3)])


@pytest.fixture()
def music(client, song):
    """Biblioteka z dodatkowym utworem o znanej budowie i ze schodkami częstotliwości (400 + 10 Hz na sekundę)."""
    folder = client.app_settings.default_music_dir
    put_wave(folder / "Zespół - Piosenka.wav", song)
    t = np.arange(80 * RATE) / RATE
    put_wave(folder / "Test - Schodki.wav", 0.5 * np.sin(2 * np.pi * np.cumsum(400 + 10 * np.floor(t)) / RATE))
    client.app.state.scanner.scan_blocking()
    yield client
    client.app.state.demo.stop()


@pytest.fixture()
def admin(music):
    assert login(music).status_code == 204
    return music


def url(t, tail=""):
    return f"/api/tracks/{t['id']}/demo{tail}"


def ready(c, t, semitones=0):
    q = {"semitones": semitones}
    for _ in range(600):
        r = c.get(url(t), params=q)
        if r.status_code != 202:
            return r
        assert r.json() == {"status": "processing"}
        time.sleep(0.05)
    raise AssertionError("demo nie powstało na czas")


def samples(data, tmp_path):
    p = tmp_path / "demo.mp3"
    p.write_bytes(data)
    return demo.decode(str(p)).astype(np.float32) / 32768


def frequency(x, at):
    part = x[int(at * demo.RATE):int((at + 0.5) * demo.RATE)]
    return np.abs(np.fft.rfft(part * np.hanning(len(part)), 1 << 16)).argmax() * demo.RATE / (1 << 16)


# --- tekst --------------------------------------------------------------------------

CHORUS = ["Zabierz mnie dziś nad morze", "gdzie szumi ciepły wiatr", "niech tańczą z nami gwiazdy", "dopóki kręci się świat"]
VERSE1 = ["Siedzę przy oknie i liczę samochody", "zegar na ścianie stanął w pół do piątej", "kawa wystygła, gazeta z zeszłej środy",
          "sąsiad z parteru znowu coś remontuje"]
VERSE2 = ["Pociąg odjechał, zostały puste perony", "deszcz rysuje mapy na mojej walizce", "bilet do nikąd, trochę już pognieciony",
          "ktoś pod zegarem trzyma czerwone róże"]


def timed(*blocks, gap=0.0, start=10.0, step=3.0):
    out, t = [], start
    for block in blocks:
        for text in block:
            out.append({"start": t, "end": t + step - 0.3, "text": text})
            t += step
        t += gap
    return out


def found(lines, title=""):
    return demo.text_chorus([x["text"] for x in lines], [(x["start"], x["end"]) for x in lines], title)


def test_text_finds_repeated_block_despite_recognition_errors():
    heard = ["zabież mnie dzis na morze", "gdzie szumi cieply wjatr", "niech tańczom z nami gwiazdy dopóki kreci sie swiat"]
    c = found(timed(VERSE1, CHORUS, VERSE2, heard))
    assert (c.first, c.last) == (4, 8) and len(c.visits) == 2


def test_text_ignores_shouts_and_verse_refrain():
    shout, tag = ["hej hej", "hej hej", "hej hej"], "tak to już bywa w naszym mieście"
    a, b = [*VERSE1[:3], tag, *shout], [*VERSE2[:3], tag, *shout]
    lines = timed(a, CHORUS, b, CHORUS, shout, ["Ostatni raz spójrz na to miasto", tag], CHORUS)
    c = found(lines)
    assert "Zabierz" in " ".join(x["text"] for x in lines[c.first:c.last]) and len(c.visits) == 3


def test_text_without_repeats_gives_nothing():
    assert found(timed(VERSE1, VERSE2, CHORUS)) is None
    assert found(timed(["la"], ["la"])) is None


@pytest.mark.parametrize("marker", ["[Refren]", "Refren:", "REF.", "(Chorus x2)", "[Chorus: Zespół]"])
def test_untimed_markers(marker):
    text = "\n".join(["[Zwrotka 1]", *VERSE1, "", marker, *CHORUS, "", *VERSE2, "", *CHORUS])
    positions, marked = demo.text_positions(text)
    assert marked and len(positions) == 2 and 0.2 < positions[0] < 0.35 and 0.7 < positions[1] < 0.85


def test_untimed_repeats_and_ordinary_words():
    positions, marked = demo.text_positions("\n".join([*VERSE1, "", *CHORUS, "", *VERSE2, "", *CHORUS]))
    assert not marked and len(positions) == 2
    assert demo.text_positions("\n".join(["Ref mnie zatrzymał", *VERSE1])) is None


def test_span_keeps_lines_whole_and_never_gives_most_of_the_track():
    lines = [{"start": 38.0, "end": 42.0, "text": "a"}]
    assert demo.span(10, 200, 30, lines) == (10, 32.3)                    # dokończona linijka
    assert demo.span(10, 200, 30, [{"start": 38, "end": 50, "text": "a"}]) == (10, 27.95)  # za długa: kończymy przed nią
    assert demo.span(190, 200, 30) == (170, 30)
    assert demo.span(5, 40, 30) == (5, 20)
    assert demo.span(5, 50, 60) == (5, 25)


# --- dźwięk -------------------------------------------------------------------------

def test_audio_finds_chorus_and_untimed_text_only_lowers_confidence(song, tmp_path):
    path = tmp_path / "a.wav"
    put_wave(path, song)
    a = demo.analyze(str(path), 80.0)
    assert a["source"] == "audio" and abs(a["chorus"] - 16) < 1.2 and 12.5 <= a["start"] < a["chorus"]
    text = "\n".join([*VERSE1, "", "[Refren]", *CHORUS, "", *VERSE2, "", "[Refren]", *CHORUS])
    b = demo.analyze(str(path), 80.0, text=text)
    assert b["source"] == "lyrics" and b["confidence"] <= 0.5 and min(abs(b["chorus"] - 16), abs(b["chorus"] - 48)) < 1.2
    c = demo.analyze(str(path), 80.0, lines=timed(VERSE1, CHORUS, VERSE2, CHORUS, start=1))
    assert c["source"] == "lyrics" and c["chorus"] == 13.0 and 10 <= c["start"] <= 12.75 and c["confidence"] > 0.7
    assert demo.analyze(str(path), 80.0, lines=timed(VERSE1, VERSE2), text="x")["source"] == "audio"


@pytest.mark.parametrize("seconds, level", [(1.5, 0.5), (12, 0.5), (60, 0.0)])
def test_audio_survives_short_and_silent(tmp_path, seconds, level):
    path = tmp_path / "x.wav"
    put_wave(path, level * np.sin(np.arange(int(seconds * RATE)) * 0.1))
    r = demo.analyze(str(path), seconds)
    assert 0 <= r["start"] < seconds and r["confidence"] <= 0.8


# --- plik i API ----------------------------------------------------------------------

def test_demo_file_contains_only_the_fragment(music, tmp_path):
    t = by_title(music, "Schodki")
    assert music.get(url(t, "/info")).json() == {"status": "none", "start": None, "duration": None, "source": None, "confidence": None}
    r = ready(music, t)
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg" and "content-disposition" not in r.headers
    i = music.get(url(t, "/info")).json()
    assert i["status"] == "ready" and i["duration"] == 30 and i["source"] == "audio"
    assert abs(len(r.content) - 30 * 24000) < 5000  # 192 kb/s
    x = samples(r.content, tmp_path)
    assert abs(len(x) / demo.RATE - 30) < 0.2
    for at in (1, 15, 28):
        assert abs(frequency(x, at) - (400 + 10 * int(i["start"] + at + 0.25))) <= 10.5
    assert abs(x[:200]).max() < 0.1 and abs(x[-800:]).max() < 0.1  # wejście i wyjście głośności


def test_demo_has_no_source_metadata(music, tmp_path):
    from mutagen.mp3 import MP3

    t = by_title(music, "Życie Nie Rozpieszcza")  # okładka, album, gatunek i rok w źródle
    r = ready(music, t)
    p = tmp_path / "d.mp3"
    p.write_bytes(r.content)
    tags = MP3(p).tags
    assert str(tags["TIT2"]) == "Życie Nie Rozpieszcza (demo)"
    assert {k.split(":")[0] for k in tags} <= {"TIT2", "TPE1", "TSSE"}
    assert MP3(p).info.length < t["duration"] * 0.55 + 0.1 and b"Testowy" not in r.content


def test_seek_is_exact_in_vbr(music, tmp_path):
    folder = music.app_settings.default_music_dir
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(folder / "Test - Schodki.wav"), "-q:a", "6", "-write_xing", "0",
                    str(folder / "Test - Zmienny.mp3")], check=True)
    music.app.state.scanner.scan_blocking()
    t = by_title(music, "Zmienny")
    assert login(music).status_code == 204
    ready(music, t)  # długość z tagów jest tu błędna, analiza ją poprawia
    assert music.put(url(t), json={"start": 40.5, "duration": 15}).status_code == 200
    x = samples(ready(music, t).content, tmp_path)
    assert abs(frequency(x, 5.6) - 860) < 6  # 46. sekunda


def test_range_and_head(music):
    t = by_title(music, "Piosenka")
    full = ready(music, t).content
    r = music.get(url(t), headers={"Range": "bytes=100-199"})
    assert r.status_code == 206 and r.content == full[100:200] and r.headers["content-range"] == f"bytes 100-199/{len(full)}"
    h = music.head(url(t))
    assert h.status_code == 200 and h.content == b"" and int(h.headers["content-length"]) == len(full)
    assert music.get(url(t), headers={"Range": f"bytes={len(full)}-"}).status_code == 416


def test_other_key_is_rendered_from_the_fragment(music, tmp_path):
    t = by_title(music, "Schodki")
    r = ready(music, t, 12)
    assert r.status_code == 200
    start = music.get(url(t, "/info")).json()["start"]
    x = samples(r.content, tmp_path)
    assert abs(len(x) / demo.RATE - 30) < 0.3
    assert abs(frequency(x, 10) / 2 - (400 + 10 * (start + 10.25))) < 16
    assert music.get(url(t, "/info?semitones=12")).json()["status"] == "ready"


def test_errors(music):
    t = by_title(music, "Piosenka")
    for n in (-13, 13):
        r = music.get(url(t), params={"semitones": n})
        assert r.status_code == 422 and isinstance(r.json()["detail"], str)
    assert music.get("/api/tracks/99999/demo").status_code == 404
    assert music.get("/api/tracks/99999/demo/info").status_code == 404
    for method, path in (("put", url(t)), ("delete", url(t)), ("get", SETTINGS), ("put", SETTINGS)):
        assert music.request(method, path).status_code == 401
    link = by_title(music, "zly-link")
    assert music.get(url(link)).status_code == 404


def test_broken_file(music):
    folder = music.app_settings.default_music_dir
    (folder / "Zły - Plik.mp3").write_bytes(b"to nie jest muzyka" * 100)
    music.app.state.scanner.scan_blocking()
    t = by_title(music, "Plik")
    r = ready(music, t)
    assert r.status_code == 422 and isinstance(r.json()["detail"], str)
    assert music.get(url(t, "/info")).json()["status"] == "error"


def test_unavailable_file_is_not_remembered_as_broken(music):
    path = music.app_settings.default_music_dir / "Zespół - Piosenka.wav"
    t = by_title(music, "Piosenka")
    path.rename(path.with_suffix(".x"))
    with pytest.raises(FileNotFoundError):
        music.app.state.demo.prepare(t["id"])
    path.with_suffix(".x").rename(path)
    assert music.get(url(t, "/info")).json()["status"] == "none"
    assert ready(music, t).status_code == 200


def test_manual_correction_wins_and_survives_rescan(admin, tmp_path):
    t = by_title(admin, "Schodki")
    auto = (ready(admin, t), admin.get(url(t, "/info")).json())[1]
    for bad in (None, {}, {"start": -1}, {"start": "5"}, {"start": True}, {"start": 5, "duration": 14}, {"start": 5, "duration": 61},
                {"start": 70, "duration": 30}):
        r = admin.put(url(t), json=bad)
        assert r.status_code == 422 and isinstance(r.json()["detail"], str), bad
    r = admin.put(url(t), json={"start": 42.4, "duration": 20})
    assert r.status_code == 200 and r.json()["source"] == "manual" and r.json()["start"] == 42.4 and r.json()["duration"] == 20
    assert abs(frequency(samples(ready(admin, t).content, tmp_path), 5.7) - 880) < 6
    path = admin.app_settings.default_music_dir / "Test - Schodki.wav"
    os.utime(path, (1_700_000_000, 1_700_000_000))
    admin.app.state.scanner.scan_blocking()
    assert admin.get(url(t, "/info")).json()["source"] == "manual"
    assert ready(admin, t).status_code == 200
    cache = admin.app.state.demo.cache_dir
    assert len([p for p in cache.iterdir() if p.name.startswith(f"{t['id']}_")]) == 1  # stare wersje usunięte
    assert admin.delete(url(t)).status_code == 200
    assert ready(admin, t).status_code == 200
    assert admin.get(url(t, "/info")).json() == auto


def test_lyrics_change_invalidates_automatic_result_only(admin):
    t = by_title(admin, "Piosenka")
    ready(admin, t)
    assert admin.get(url(t, "/info")).json()["source"] == "audio"
    lines = timed(VERSE1, CHORUS, VERSE2, CHORUS, start=1)
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        lyrics.save(conn, t["id"], "\n".join(x["text"] for x in lines), source="asr", lines=lines)
        assert admin.get(url(t, "/info")).json()["status"] == "none"
        ready(admin, t)
        i = admin.get(url(t, "/info")).json()
        assert i["source"] == "lyrics" and 10 <= i["start"] < 13
        time.sleep(1.1)  # ten sam tekst z nową datą niczego nie zmienia
        lyrics.save(conn, t["id"], "\n".join(x["text"] for x in lines), source="asr", lines=lines)
        assert admin.get(url(t, "/info")).json()["status"] == "ready"
        admin.put(url(t), json={"start": 20})
        ready(admin, t)
        lyrics.save(conn, t["id"], "", source="asr")  # rozpoznano: brak śpiewu
    assert admin.get(url(t, "/info")).json()["source"] == "manual"
    admin.delete(url(t))
    ready(admin, t)
    assert admin.get(url(t, "/info")).json()["source"] == "audio"


def test_algorithm_version_forces_new_analysis(music, monkeypatch):
    t = by_title(music, "Piosenka")
    ready(music, t)
    monkeypatch.setattr(demo, "ALGO_VERSION", 99)
    assert music.get(url(t, "/info")).json()["status"] == "none"


# --- praca w tle ------------------------------------------------------------------------

def test_queue_limit_and_one_job_at_a_time(music, monkeypatch):
    D, gate, active, peak = music.app.state.demo, threading.Event(), [0], [0]

    def slow(track_id, semitones=0, render=True):
        active[0] += 1
        peak[0] = max(peak[0], active[0])
        gate.wait(10)
        active[0] -= 1

    monkeypatch.setattr(D, "prepare", slow)
    t = by_title(music, "Piosenka")
    codes = []
    for n in range(-6, 7):
        codes.append(music.get(url(t), params={"semitones": n}).status_code)
        time.sleep(0.02)
    assert codes[:demo.MAX_PENDING] == [202] * demo.MAX_PENDING and codes[-1] == 429
    assert music.get(url(t), params={"semitones": -6}).status_code == 202  # to samo zlecenie nie zajmuje miejsca
    gate.set()
    time.sleep(0.3)
    assert peak[0] == 1


def test_fill_after_scan_and_priority_for_listeners(admin, monkeypatch):
    D, order = admin.app.state.demo, []
    real = D.prepare

    def record(track_id, semitones=0, render=True):
        order.append(track_id)
        if len(order) == 1:  # w trakcie dopełniania ktoś prosi o demo ostatniego utworu
            D.request(last["id"], 3)
        return real(track_id, semitones, render)

    scanning = [True]
    D.run = lambda conn: Scope("1")
    D.start(lambda: scanning[0])
    everything = tracks(admin, limit=500)["items"]
    playable = [t for t in everything if t["title"] != "zly-link"]
    last = max(playable, key=lambda t: t["id"])
    monkeypatch.setattr(D, "prepare", record)
    time.sleep(0.3)
    assert order == []  # skan trwa
    scanning[0] = False
    D.poke()
    for _ in range(600):
        D._library = None
        s = admin.get(SETTINGS).json()
        if s["state"]["ready"] + s["state"]["failed"] == len(everything) and not s["state"]["running"]:
            break
        time.sleep(0.05)
    assert s["state"]["ready"] >= len(playable) and s["state"]["to_analyze"] == 0 and s["used_bytes"] > 0
    assert order[1] == last["id"]
    assert all(admin.get(url(t)).status_code == 200 for t in playable)


def test_settings(admin):
    s = admin.get(SETTINGS).json()
    assert s["duration"] == 30 and (s["min_duration"], s["max_duration"]) == (15, 60)
    for bad in ({"duration": 14}, {"duration": 61}, {"duration": "30"}):
        r = admin.put(SETTINGS, json=bad)
        assert r.status_code == 422 and isinstance(r.json()["detail"], str)
    t = by_title(admin, "Piosenka")
    ready(admin, t)
    assert admin.put(SETTINGS, json={"duration": 20}).json()["duration"] == 20
    i = admin.get(url(t, "/info")).json()
    assert i["status"] == "none" and i["duration"] == 20  # nowa długość bez nowej analizy
    assert ready(admin, t).status_code == 200


def test_cleanup_drops_least_recently_used(music):
    D = music.app.state.demo
    a, b = by_title(music, "Piosenka"), by_title(music, "Schodki")
    ready(music, a), ready(music, b)
    first = next(p for p in D.cache_dir.iterdir() if p.name.startswith(f"{a['id']}_"))
    other = next(p for p in D.cache_dir.iterdir() if p.name.startswith(f"{b['id']}_"))
    os.utime(first, (1000, 1000)), os.utime(other, (2000, 2000))
    foreign = D.cache_dir / "notatka.txt"
    foreign.write_text("x")
    music.get(url(a))  # odsłuch odnawia plik
    D.cache_limit = first.stat().st_size + other.stat().st_size + 1000
    ready(music, a, 1)
    assert first.exists() and not other.exists() and foreign.exists()


def test_removed_track_takes_its_demo_along(admin):
    t = by_title(admin, "Piosenka")
    ready(admin, t)
    (admin.app_settings.default_music_dir / "Zespół - Piosenka.wav").unlink()
    admin.app.state.scanner.scan_blocking()
    D = admin.app.state.demo
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM track_demos WHERE track_id = ?", (t["id"],)).fetchone()[0] == 0
    D.poke()
    D._missing()
    assert not [p for p in D.cache_dir.iterdir() if p.name.startswith(f"{t['id']}_")]


def test_leftovers_and_second_start(music):
    D = music.app.state.demo
    t = by_title(music, "Piosenka")
    ready(music, t)
    (D.cache_dir / "1_1_1_1_+0.mp3.part").write_bytes(b"x")
    again = create_app(music.app_settings, background=False)
    assert not list(D.cache_dir.glob("*.part"))
    with db.closing(db.connect(music.app_settings.db_path)) as conn:
        track = again.state.demo.load(conn, t["id"])
        assert again.state.demo.ready(track, again.state.demo.plan(track, 30), 0)


def test_full_space_new_demos_replace_the_least_recently_used(admin):
    """Limit z ustawień: nowe demo zawsze się zapisuje, znika najdawniej słuchane, a usunięte powstaje znowu."""
    D = admin.app.state.demo
    a, b, c = (by_title(admin, x) for x in ("Piosenka", "Schodki", "Boten Anna"))
    has = lambda t: any(p.name.startswith(f"{t['id']}_") for p in D.cache_dir.iterdir())  # noqa: E731
    age = lambda t, at: [os.utime(p, (at, at)) for p in D.cache_dir.glob(f"{t['id']}_*")]  # noqa: E731
    ready(admin, a), ready(admin, b)
    age(a, 1000), age(b, 2000)
    admin.get(url(a))                                               # ktoś słucha starszego: teraz najdawniej używane jest b
    D.cache_limit = D.usage()["used_bytes"] + 1000
    ready(admin, c)
    assert has(a) and has(c) and not has(b)
    assert ready(admin, b).status_code == 200 and has(b)


def test_limit_setting(admin):
    D, t = admin.app.state.demo, by_title(admin, "Piosenka")
    ready(admin, t)
    s = admin.get(SETTINGS).json()
    assert s["limit_mb"] == 1024 and s["free_bytes"] > 0
    for bad in (99, 0, "500", 200.5, True, 2 ** 31):
        assert admin.put(SETTINGS, json={"limit_mb": bad}).status_code == 422, bad
    s = admin.put(SETTINGS, json={"limit_mb": 300}).json()
    assert s["limit_mb"] == 300 and s["duration"] == 30 and s["files"] == 1
    assert admin.put(SETTINGS, json={"duration": 25}).json()["limit_mb"] == 300
    again = create_app(admin.app_settings, background=False)         # po restarcie zostaje
    assert again.state.demo.cache_limit == 300 * 1024 * 1024
    D.set_limit(0)
    assert D.usage()["files"] == 0                                   # mniejszy limit od razu zwalnia miejsce


def test_scheduled_new_tracks_get_demos_even_when_full(admin):
    D, t = admin.app.state.demo, by_title(admin, "Piosenka")
    ready(admin, t)
    D.cache_limit = D.usage()["used_bytes"] + 1000                   # miejsce na jedno demo
    conn = db.connect(admin.app_settings.db_path)
    new = [r[0] for r in conn.execute("SELECT id FROM tracks WHERE id != ? AND title != 'zly-link'", (t["id"],))]
    conn.execute("UPDATE tracks SET added_at = '2020' WHERE id = ?", (t["id"],))
    D.run = lambda conn: Scope("cala")
    D._library = None
    for x in D._missing():
        D._fill_one(x)
    D._library = None
    assert D.usage()["files"] == 1 and D.left(conn) == 0              # cała biblioteka: sama analiza, bez wypychania
    D.run = lambda conn: Scope("nowe", "2021")
    todo, done = D._missing(), []
    assert set(new) <= set(todo) and t["id"] not in todo
    for x in todo:
        D._fill_one(x)
        done.append(D.usage()["files"])
    D._library = D._seen = None
    assert max(done) >= 1 and D.left(conn, "2021") == 0 and D._missing() == []   # każde raz, mimo że się nie mieszczą
    assert not any(p.name.startswith(f"{t['id']}_") for p in D.cache_dir.iterdir())
    conn.close()


def test_left_drops_right_after_each_demo(admin):
    """Stan biblioteki czytamy najwyżej raz na 5 s, a „zostało” ma spadać z każdym gotowym demem."""
    D, conn = admin.app.state.demo, db.connect(admin.app_settings.db_path)
    D.run = lambda conn: Scope("cala")
    D._library = None
    todo = D._missing()
    assert D.left(conn) == len(todo) > 1
    for n, x in enumerate(todo, 1):
        D._fill_one(x)
        assert D.left(conn) == len(todo) - n
    D._library = None
    assert D.left(conn) == 0
    conn.close()
