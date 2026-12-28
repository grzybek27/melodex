"""Tempo utworów: liczenie z uderzeń, sieć na dźwięku, praca w tle, poprawki, wyszukiwarka, włącznik i migracja."""
from __future__ import annotations

import sqlite3
import subprocess
import time

import numpy as np
import pytest

from melodex import bpm, db, temponet
from test_accounts import OLA, admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import by_title, client, library, tracks  # noqa: F401 — fixtures
from test_stage import new_list, ola, switch  # noqa: F401 — fixtures

URL = "/api/settings/bpm"


def beats(value, seconds=30, start=0.3):
    return [start + i * 60 / value for i in range(int((seconds - start) * value / 60))]


# --- liczenie --------------------------------------------------------------------------------------

def test_tempo_from_beats():
    assert bpm.tempo([beats(120), beats(120), beats(120)]) == (120.0, 1.0)
    frames = [[round(t * 50) / 50 for t in beats(127.4)] for _ in range(3)]     # klatka co 20 ms nie psuje wyniku
    assert bpm.tempo(frames)[0] == pytest.approx(127.4, abs=0.2)
    gaps = [t for i, t in enumerate(beats(90)) if i % 9]                        # zgubione uderzenia obniżają pewność, nie tempo
    value, sure = bpm.tempo([gaps])
    assert value == pytest.approx(90, abs=0.2) and 0.8 < sure < 1
    value, sure = bpm.tempo([beats(70), beats(140), beats(140)])                # wstęp liczony co drugie uderzenie
    assert value == pytest.approx(140, abs=0.2) and sure < bpm.SURE
    for nothing in ([], [[]], [[1.0]], [beats(120, seconds=4)], [[], [2.0, 2.5]]):
        assert bpm.tempo(nothing) == (None, 0.0)


def drums(path, value, seconds=40):
    """Stopa na każde uderzenie, werbel na drugie i czwarte, hi-hat na ósemki."""
    rate, rng = 22050, np.random.default_rng(1)
    x = np.zeros(rate * seconds, np.float32)

    def hit(at, sound):
        a = int(at * rate)
        x[a:a + len(sound)] += sound[:max(0, len(x) - a)]
    t = np.arange(rate // 5) / rate
    kick, noise = np.sin(2 * np.pi * (50 + 60 * np.exp(-t * 30)) * t) * np.exp(-t * 18), rng.normal(size=len(t))
    for i, at in enumerate(beats(value, seconds)):
        hit(at, 0.8 * kick)
        hit(at, 0.1 * noise * np.exp(-t * 90)); hit(at + 30 / value, 0.1 * noise * np.exp(-t * 90))
        if i % 2:
            hit(at, 0.3 * noise * np.exp(-t * 25))
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "f32le", "-ar", str(rate), "-ac", "1", "-i", "pipe:0", str(path)],
                   input=x.astype("<f4").tobytes(), check=True)


@pytest.mark.parametrize("value", [96, 128])
def test_network_on_audio(client, tmp_path, value):
    drums(tmp_path / "x.flac", value)
    got, sure = bpm.tempo(client.app.state.bpm.beats(str(tmp_path / "x.flac"), 40))
    assert got == pytest.approx(value, abs=1) and sure >= bpm.SURE


def test_network_rejects_what_is_not_music(client, tmp_path):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono:d=3", str(tmp_path / "s.wav")], check=True)
    assert bpm.tempo(client.app.state.bpm.beats(str(tmp_path / "s.wav"), 3)) == (None, 0.0)
    (tmp_path / "zly.mp3").write_bytes(b"to nie jest dzwiek")
    with pytest.raises(RuntimeError):
        client.app.state.bpm.beats(str(tmp_path / "zly.mp3"), 3)


def test_windows():
    assert temponet.windows(0) == temponet.windows(30) == [0.0]
    assert temponet.windows(45) == [7.5] and temponet.windows(180) == [15.0, 75.0, 135.0] and len(temponet.windows(3600)) == temponet.PARTS


# --- praca w tle -------------------------------------------------------------------------------------

@pytest.fixture()
def shop(admin, monkeypatch):
    """Sieć zastąpiona gotowymi uderzeniami; `shop.tempo[id]` to tempo utworu, `shop.done` to kolejność liczenia."""
    admin.svc = admin.app.state.bpm
    admin.paths = {r["path"]: r["id"] for r in query(admin, "SELECT id, path FROM tracks")}
    admin.tempo, admin.done = {}, []

    def fake(path, duration):
        admin.done.append(admin.paths[path])
        value = admin.tempo.get(admin.paths[path], 120)
        if isinstance(value, Exception):
            raise value
        return value if isinstance(value, list) else [beats(value)] * 3
    monkeypatch.setattr(admin.svc, "beats", fake)
    return admin


def step(c):
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        return c.svc.step(conn)


def finish(c):
    while step(c) is not None:
        pass


def url(track_id):
    return f"/api/tracks/{track_id}/bpm"


def of(c, track_id):
    return c.get(f"/api/tracks/{track_id}").json()["bpm"]


def test_library_is_computed_once_and_continues_after_restart(shop):
    everyone = len(shop.paths)
    assert shop.get(URL).json() == {"tracks": everyone, "known": 0, "unsure": 0, "manual": 0, "waiting": everyone, "failed": 0}
    first = next(iter(shop.paths.values()))
    shop.tempo[first] = [beats(70), beats(140), beats(140)]
    assert step(shop) is not None and len(shop.done) == 1
    shop.svc._errors.clear(); shop.svc._asked.clear()      # jak po restarcie: stan jest w bazie
    finish(shop)
    assert sorted(shop.done) == sorted(shop.paths.values())
    assert of(shop, first) == {"value": 140.0, "sure": False, "source": "auto"}
    s = shop.get(URL).json()
    assert (s["known"], s["unsure"], s["waiting"]) == (everyone, 1, 0) and step(shop) is None


def test_someone_waiting_goes_first(shop):
    last = shop.paths[next(p for p in shop.paths if "Album FLAC" in p)]
    assert shop.get(url(last)).json() == {"status": "processing", "bpm": None}
    assert step(shop) == 0.0 and shop.done == [last]
    assert shop.get(url(last)).json() == {"status": "ready", "bpm": {"value": 120.0, "sure": True, "source": "auto"}}
    assert shop.get(url(10**9)).status_code == 404


def test_more_important_work_goes_first(shop, monkeypatch):
    monkeypatch.setattr(shop.svc, "_busy", lambda: True)
    assert step(shop) == bpm.WAIT and shop.done == []
    monkeypatch.setattr(shop.svc, "_busy", lambda: False)
    query(shop, "INSERT INTO settings(key, value) VALUES('processing_run', '{\"tasks\": [\"key\"]}')")
    assert step(shop) is None and shop.done == []          # przygotowywanie na zapas
    one = shop.paths[next(p for p in shop.paths if "Basshunter" in p)]
    shop.get(url(one))
    assert step(shop) == 0.0 and shop.done == [one]        # ale nie każe czekać komuś, kto patrzy na utwór


def test_busy_watches_other_services(shop):
    svc, state = shop.app.state.bpm, shop.app.state
    assert svc._busy() is False
    state.keys._waiting.add(1)
    assert svc._busy() is True
    state.keys._waiting.clear()
    state.scanner.state.running = True
    assert svc._busy() is True
    state.scanner.state.running = False
    with state.demo._cpu:
        assert svc._busy() is True


def test_no_rhythm_and_errors(shop):
    quiet, broken = list(shop.paths.values())[:2]
    shop.tempo |= {quiet: [[], [1.0]], broken: RuntimeError("brak dźwięku")}
    finish(shop)
    assert of(shop, quiet) is None and shop.get(url(quiet)).json() == {"status": "ready", "bpm": None}
    assert shop.get(url(broken)).json() == {"status": "error", "bpm": None}
    assert shop.done.count(broken) == 1 and shop.get(URL).json()["failed"] == 1


def test_changed_file_is_computed_again(shop):
    finish(shop)
    path, one = next((p, i) for p, i in shop.paths.items() if "Basshunter" in p)
    shop.tempo[one] = 90
    query(shop, "UPDATE tracks SET mtime = mtime + 1 WHERE id = ?", one)
    assert shop.get(url(one)).json() == {"status": "processing", "bpm": {"value": 120.0, "sure": True, "source": "auto"}}   # stary do czasu nowego
    finish(shop)
    assert of(shop, one)["value"] == 90.0


# --- poprawka ----------------------------------------------------------------------------------------

def test_manual_value_wins_and_comes_back_with_the_track(shop):
    finish(shop)
    one = shop.paths[next(p for p in shop.paths if "Basshunter" in p)]
    assert other(shop).put(url(one), json={"value": 60}).status_code == 401
    for bad in ({}, {"value": 19}, {"value": 401}, {"value": "szybko"}, {"value": [1]}):
        assert shop.put(url(one), json=bad).status_code == 422, bad
    assert shop.put(url(one), json={"value": 60.04}).json() == {"status": "ready", "bpm": {"value": 60.0, "sure": True, "source": "manual"}}
    query(shop, "UPDATE tracks SET mtime = mtime + 1 WHERE id = ?", one)
    before = len(shop.done)
    finish(shop)
    assert len(shop.done) == before and of(shop, one)["value"] == 60.0          # poprawionych nie liczymy
    row = query(shop, "SELECT * FROM tracks WHERE id = ?", one)[0]
    query(shop, "DELETE FROM tracks WHERE id = ?", one)
    keep = [k for k in row.keys() if k not in ("bpm", "bpm_state")]
    query(shop, f"INSERT INTO tracks({', '.join(keep)}) VALUES({', '.join('?' * len(keep))})", *(row[k] for k in keep))
    assert of(shop, one) == {"value": 60.0, "sure": True, "source": "manual"}
    assert shop.put(url(one), json={"value": None}).json() == {"status": "processing", "bpm": None}
    finish(shop)
    assert of(shop, one) == {"value": 120.0, "sure": True, "source": "auto"}


# --- wyszukiwarka, występ, włącznik --------------------------------------------------------------------

def test_search(shop):
    a, b, c, *_ = shop.paths.values()
    shop.tempo |= {i: [[]] for i in shop.paths.values()} | {a: 119.6, b: [beats(65), beats(130), beats(130)], c: 174}
    finish(shop)
    find = lambda q: {t["id"] for t in tracks(shop, q=q, limit=50)["items"]}  # noqa: E731
    assert find("bpm:120") == {a} and find("bpm:120-130") == find("tempo:130-120") == {a, b} and find("bpm:>=130") == {b, c} and find("bpm:<120") == set()
    assert find("bpm:120bpm") == {a} and find("bpm:174 LUB bpm:120") == {a, c}
    assert find("bpm:niepewne") == {b} and find("bpm:pewne") == {a, c} and find("bpm:brak") == set(shop.paths.values()) - {a, b, c}
    assert find("-bpm:120-130") == set(shop.paths.values()) - {a, b}
    assert "tempo podaj" in tracks(shop, q="bpm:szybko")["query"]["notes"][0]


def test_stage_and_switch(shop, ola):
    finish(shop)
    one = shop.paths[next(p for p in shop.paths if "Basshunter" in p)]
    lst = new_list(ola)
    assert ola.post(f"/api/lists/{lst['id']}/items", json={"track_ids": [one]}).status_code == 200
    item = lambda: ola.get(f"/api/lists/{lst['id']}/stage").json()["items"][0]  # noqa: E731
    assert item()["bpm"]["value"] == 120.0 and "bpm" in me(ola)["features"]
    switch(shop, bpm=False)
    query(shop, "UPDATE tracks SET mtime = mtime + 1")
    before = len(shop.done)
    for c in (ola, shop):                                   # wyłączone znaczy wyłączone, także u administratora
        assert "bpm" not in me(c)["features"] and "bpm" not in c.get(f"/api/tracks/{one}").json() and c.get(url(one)).status_code == 404
    assert "bpm" not in item() and shop.put(url(one), json={"value": 60}).status_code == 404
    assert "wyłączone" in tracks(shop, q="bpm:120")["query"]["notes"][0] and step(shop) is None and len(shop.done) == before
    switch(shop, bpm=True)
    assert of(shop, one)["value"] == 120.0


def test_thread_stops_quickly(shop):
    shop.svc.start()
    for _ in range(200):
        if len(shop.done) == len(shop.paths):
            break
        time.sleep(0.05)
    assert len(shop.done) == len(shop.paths)
    shop.svc.stop()


# --- migracja -------------------------------------------------------------------------------------------

def test_old_database_gets_columns_whatever_its_version(tmp_path):
    path = tmp_path / "stara.db"
    db.init(path)
    conn = sqlite3.connect(path)
    conn.executescript("DROP TRIGGER tr_bpm_back; DROP INDEX ix_tracks_bpm; DROP TABLE track_bpm; DROP TABLE bpm_manual; ALTER TABLE tracks DROP COLUMN bpm; "
                       "ALTER TABLE tracks DROP COLUMN bpm_state;")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION   # numer już najwyższy, a kolumn nie ma
    conn.close()
    for _ in range(2):
        db.init(path)
    with db.closing(db.connect(path)) as conn:
        assert {"bpm", "bpm_state"} <= {r["name"] for r in conn.execute("PRAGMA table_info(tracks)")}
        assert {"track_bpm", "bpm_manual"} <= {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
