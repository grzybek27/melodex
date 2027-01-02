"""Tryb oszczędny: praca na żądanie, przebieg całej biblioteki, harmonogram i przełączniki funkcji."""
from __future__ import annotations

import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from melodex import asr, db, processing
from melodex.config import Settings  # noqa: F401
from test_api import by_title, client, library, login  # noqa: F401 — fixtures
from test_asr import RESULT, FakeWorker, env  # noqa: F401 — fixtures

URL = "/api/settings/processing"
NOW = datetime(2026, 12, 26, 14, 0)     # sobota


def cfg(**kw):
    return {**processing.SCHEDULE, **kw}


# --- terminy ------------------------------------------------------------------------------

@pytest.mark.parametrize("c, expected", [
    (cfg(), None), (cfg(when="scan"), None),
    (cfg(when="daily", at="15:30"), datetime(2026, 12, 26, 15, 30)),
    (cfg(when="daily", at="14:00"), datetime(2026, 12, 27, 14, 0)),
    (cfg(when="weekly", at="01:00", day=0), datetime(2026, 12, 28, 1, 0)),
    (cfg(when="weekly", at="01:00", day=5), datetime(2027, 1, 2, 1, 0)),
    (cfg(when="weekly", at="23:00", day=5), datetime(2026, 12, 26, 23, 0)),
    (cfg(when="once", date="2027-02-01", at="02:15"), datetime(2027, 2, 1, 2, 15)),
    (cfg(when="once", date="2026-12-26", at="13:59"), None),
])
def test_next_start(c, expected):
    assert processing.next_start(c, NOW) == expected


def test_window_goes_over_midnight():
    assert processing.window_end(datetime(2026, 1, 1, 23, 0), "06:00") == datetime(2026, 1, 2, 6, 0)
    assert processing.window_end(datetime(2026, 1, 1, 1, 0), "06:00") == datetime(2026, 1, 1, 6, 0)
    assert processing.window_end(NOW, None) is None


# --- przebieg i harmonogram na atrapach -----------------------------------------------------

class Fake:
    def __init__(self):
        self.n, self.online, self.since, self.requested = 0, True, [], []
        self.free, self.retried = True, []

    def left(self, conn, since=""):
        self.since.append(since)
        return self.n

    def pending(self, conn, since=""):
        return {7} if self.n else set()

    def ready(self): return self.online
    def wake(self): pass
    def room(self): return self.free
    def again(self, conn, *, every): self.retried.append(every)
    def poke(self): pass
    def request(self, track_id, semitones): self.requested.append(track_id)


@pytest.fixture()
def svc(tmp_path):
    path = tmp_path / "m.db"
    db.init(path)
    scans = []
    scanner = SimpleNamespace(state=SimpleNamespace(running=False), start_async=lambda: scans.append(1))
    clock = [NOW]
    p = processing.ProcessingService(path, scanner, Fake(), Fake(), Fake(), Fake(), now=lambda: clock[0])
    p.clock, p.scans = clock, scans
    conn = db.connect(path)
    yield p, conn
    conn.close()


def run(conn): return db.get_setting(conn, "processing_run")
def last(conn): return db.get_setting(conn, "processing_last")


def test_nothing_runs_by_default(svc):
    p, conn = svc
    p.lyrics.n = p.keys.n = p.demos.n = 5
    p.after_scan(); p.tick(conn)
    assert run(conn) is None and all(p.scope(conn, t) is None for t in processing.TASKS)


def test_manual_run_ends_when_all_is_done(svc):
    p, conn = svc
    p.lyrics.n = p.demos.n = 1
    assert p.begin(conn, ["lyrics", "demo"], source="manual") and not p.begin(conn, ["key"], source="manual")
    assert p.scope(conn, "key") is None and p.scope(conn, "demo").skip == {7}      # demo czeka na tekst tego utworu
    p.tick(conn)
    assert run(conn)
    p.lyrics.n = 0
    assert p.scope(conn, "demo").skip == set()
    p.demos.n = 0
    p.scanner.state.running = True
    p.tick(conn)
    assert run(conn)                                                               # skan mógł jeszcze dodać utwory
    p.scanner.state.running = False
    p.tick(conn)
    assert run(conn) is None and last(conn)["reason"] == "done"


def test_one_task_can_be_taken_out_of_a_run(svc):
    p, conn = svc
    p.lyrics.n = p.keys.n = 1
    p.begin(conn, ["lyrics", "key"], source="manual")
    p.drop_task(conn, "lyrics")
    assert run(conn)["tasks"] == ["key"] and p.scope(conn, "lyrics") is None
    p.drop_task(conn, "lyrics")
    p.drop_task(conn, "key")
    assert run(conn) is None and last(conn)["reason"] == "stopped"


def test_daily_run_scans_first_stops_on_time_and_remembers_what_is_new(svc):
    p, conn = svc
    p.save(conn, cfg(when="daily", at="01:00", until="05:00"))
    since = db.get_setting(conn, "processing")["since"]
    assert since and db.get_setting(conn, "processing_next") == "2026-12-27T01:00"
    p.lyrics.n = 1
    p.tick(conn)
    assert run(conn) is None
    p.clock[0] = datetime(2026, 12, 27, 1, 0, 10)
    p.tick(conn)
    assert p.scans == [1] and run(conn)["since"] == since and run(conn)["until"] == "2026-12-27T05:00"
    assert db.get_setting(conn, "processing_next") == "2026-12-28T01:00"
    p.clock[0] = datetime(2026, 12, 27, 5, 0)
    p.tick(conn)
    assert run(conn) is None and last(conn)["reason"] == "time"
    assert db.get_setting(conn, "processing")["since"] == since                    # reszta zostaje na następną noc
    time.sleep(1.1)   # znaczniki czasu majÄ dokÅadnoÅÄ do sekundy
    p.clock[0] = datetime(2026, 12, 28, 1, 0)
    p.tick(conn)
    p.lyrics.n = 0
    started = run(conn)["started"]
    p.tick(conn)
    assert last(conn)["reason"] == "done" and db.get_setting(conn, "processing")["since"] == started != since
    p.save(conn, cfg(when="weekly"))                                               # zmiana godziny nie gubi nowych utworów
    assert db.get_setting(conn, "processing")["since"] == started


def test_missed_window_is_skipped_and_missed_start_without_window_is_not(svc):
    p, conn = svc
    p.lyrics.n = 1
    p.save(conn, cfg(when="daily", at="01:00", until="05:00"))
    p.clock[0] = datetime(2026, 12, 27, 9, 0)
    p.tick(conn)
    assert run(conn) is None and db.get_setting(conn, "processing_next") == "2026-12-28T01:00"
    p.save(conn, cfg(when="once", date="2026-12-27", at="10:00", scope="all"))
    p.clock[0] = datetime(2026, 12, 27, 12, 0)
    p.tick(conn)
    assert run(conn)["since"] == "" and processing.schedule(conn)["when"] == "off"
    assert db.get_setting(conn, "processing_next") is None


def test_after_scan_runs_only_when_something_is_missing(svc):
    p, conn = svc
    p.save(conn, cfg(when="scan", tasks=["demo"]))
    p.after_scan()
    assert run(conn) is None and last(conn) is None
    p.demos.n = 2
    p.after_scan()
    assert run(conn)["tasks"] == ["demo"] and p.scans == []


def test_offline_container_does_not_block_demos_or_run_forever(svc, monkeypatch):
    p, conn = svc
    p.lyrics.n, p.lyrics.online, p.demos.n = 3, False, 1
    p.begin(conn, ["lyrics", "demo"], source="manual")
    assert p.scope(conn, "demo").skip == set()
    p._offline -= processing.OFFLINE_LIMIT + 1
    p.tick(conn)
    assert run(conn)
    p.demos.n = 0
    p.tick(conn)
    assert last(conn)["reason"] == "offline"


def test_versions_without_swearing(svc):
    p, conn = svc
    p.clean.n = 3
    assert p.begin(conn, ["clean"], source="manual") and p.clean.retried == [True] and p.scope(conn, "clean")
    assert not processing.heavy(conn)                                               # skale melodii i tempo liczą się dalej
    p.clean.on_done({"duration": 200}, 300.0, True)
    s = p.current(conn, True)
    assert s["progress"]["clean"]["seconds"] == 900 and p.current(conn, False)["seconds"] is None
    p.tick(conn)
    assert run(conn)
    p.clean.free = False
    p.tick(conn)
    assert last(conn)["reason"] == "space"
    p.clean.free, p.clean.online, p.keys.n = True, False, 1
    p.begin(conn, ["key", "clean"], source="schedule")
    assert p.clean.retried == [True, False] and processing.heavy(conn)
    p.tick(conn)
    p._offline -= processing.OFFLINE_LIMIT + 1
    p.tick(conn)
    assert run(conn)                                                                # tonacje nie potrzebują kontenera
    p.keys.n = 0
    p.tick(conn)
    assert last(conn)["reason"] == "offline"
    for off in ({"stems": False}, {"lyrics": False}, {"clean": False, "cleanmix": False}):
        processing.set_features(conn, {"stems": True, "lyrics": True, "clean": True, "cleanmix": True, **off})
        assert not p.begin(conn, ["clean"], source="manual"), off


def test_switched_off_feature_leaves_the_run(svc):
    p, conn = svc
    p.demos.n = 1
    p.begin(conn, ["demo"], source="manual")
    processing.set_features(conn, {"demo": False})
    assert p.scope(conn, "demo") is None
    p.tick(conn)
    assert run(conn) is None and not p.begin(conn, ["demo"], source="manual")


def test_old_library_switch_becomes_a_schedule(tmp_path):
    path = tmp_path / "m.db"
    db.init(path)
    with db.closing(db.connect(path)) as conn:
        db.set_setting(conn, "asr", {"library": True, "max_minutes": 9})
        for _ in range(2):
            processing.ProcessingService(path, None, Fake(), Fake(), Fake(), Fake())
        assert db.get_setting(conn, "asr") == {"max_minutes": 9}
        s = processing.schedule(conn)
        assert (s["when"], s["scope"], s["tasks"]) == ("scan", "all", ["lyrics"])


# --- tekst zlecony odsłuchem -------------------------------------------------------------------

def test_listening_orders_text_once_and_tells_the_demo(env):  # noqa: F811
    conn, w, s = env
    ready = []
    s.on_text = ready.append
    assert s.demand(conn, 1) and not s.demand(conn, 1)
    assert not s.demand(conn, 4)                                   # za długi
    s.demand(conn, 2)
    s.order(conn, 3)                                               # administrator ma pierwszeństwo
    s.step(conn)
    assert [p[0].split("/")[2][0] for p in w.posts] == ["3", "1"] and {p[1] for p in w.posts} == {"false"}
    w.finish(); s.step(conn)
    assert ready == [1]
    s.step(conn); w.finish(); s.step(conn)
    assert ready == [1, 2] and not s.demand(conn, 1) and s.step(conn) is False


def test_demand_respects_switch_limit_file_text_and_missing_container(env):  # noqa: F811
    conn, w, s = env
    asr.lyrics.save(conn, 1, "tekst z pliku lrc", source="file")
    assert not s.demand(conn, 1)
    db.set_setting(conn, "asr", {"enabled": False})
    assert not s.demand(conn, 2)
    db.set_setting(conn, "asr", {})
    w.installed = False
    assert not s.demand(conn, 2)
    w.installed = True
    asr_limit, asr.DEMAND_LIMIT = asr.DEMAND_LIMIT, 1
    try:
        assert s.demand(conn, 2) and not s.demand(conn, 3)
    finally:
        asr.DEMAND_LIMIT = asr_limit


def test_listening_moves_a_library_track_forward_and_survives_its_end(env):  # noqa: F811
    conn, w, s = env
    s.run = lambda conn: processing.Scope("1")
    s.step(conn)                                                   # utwór 3 już się liczy jako biblioteka
    assert s.demand(conn, 3) and s.left(conn) == 3
    s.run = lambda conn: None
    s.step(conn)
    assert len(w.jobs) == 1
    w.finish(); s.step(conn)
    assert conn.execute("SELECT text FROM lyrics WHERE track_id=3").fetchone()[0] == RESULT["text"]


def test_pace_is_measured(env):  # noqa: F811
    conn, w, s = env
    s.order(conn, 1); s.step(conn)
    w.finish("processing"); s.step(conn)
    s._seen[1] -= 150
    w.finish(); s.step(conn)
    assert 1.4 < s.summary(conn)["pace"] < 1.7                     # nagranie ma 100 s


# --- postęp i czas ------------------------------------------------------------------------------

def test_progress_counts_and_finish_time(svc):
    p, conn = svc
    p.lyrics.left_seconds, p.lyrics.working = lambda conn, since="": 1000.0, lambda: 30.0
    p.lyrics.n, p.demos.n = 5, 3
    p.begin(conn, ["lyrics", "demo"], source="manual")
    look = lambda online=True: p.progress(conn, run(conn), p.left(conn, ["lyrics", "demo"]), online)  # noqa: E731
    first = look()
    assert first["seconds"] is None and first["finish"] is None and first["progress"]["lyrics"]["average"] is None
    p.lyrics.on_done({"duration": 100}, 150.0, True)
    p.lyrics.on_done({"duration": 300}, 450.0, True)
    p.lyrics.on_done({"duration": 200}, None, False)
    p.demos.on_done({"duration": 0}, 4.0, True)
    p.keys.on_done({"duration": 100}, 2.0, True)                    # tonacje nie należą do tego przebiegu
    s = look()
    assert s["progress"]["lyrics"] == {"done": 2, "failed": 1, "left": 5, "average": 300.0, "seconds": 1470}   # 1000 s nagrań × 1,5, bez 30 s bieżącego
    assert s["progress"]["demo"] == {"done": 1, "failed": 0, "left": 3, "average": 4.0, "seconds": 1470}       # dema czekają na teksty
    assert s["seconds"] == 1470 and s["finish"] == "2026-12-26T14:24"
    assert look(online=False)["seconds"] is None
    p.lyrics.n = 0
    assert look()["seconds"] == 12
    p.end(conn, "stopped")
    assert last(conn)["done"] == {"lyrics": 2, "demo": 1} and last(conn)["failed"] == {"lyrics": 1}
    p.demos.on_done({"duration": 0}, 6.0, True)                     # po końcu przebiegu liczy się tylko do średniej
    assert run(conn) is None and p.estimate(conn, {"demo": 2, "key": 0}) == {"demo": {"average": 5.0, "seconds": 10}, "key": {"average": 2.0, "seconds": 0}}


def test_average_uses_recent_tracks_and_old_pace(svc):
    p, conn = svc
    p.lyrics.left_seconds, p.lyrics.working = lambda conn, since="": 600.0, lambda: 0.0
    db.set_setting(conn, "asr_pace", 1.5)                           # zmierzone przez wcześniejszą wersję
    assert p.estimate(conn, {"lyrics": 3})["lyrics"] == {"average": 300.0, "seconds": 900}
    for s in [100.0] * 5 + [2.0] * processing.SAMPLES:
        p.keys.on_done({"duration": 200}, s, True)
    assert p.estimate(conn, {"key": 10})["key"] == {"average": 2.0, "seconds": 20}


def test_run_started_by_older_version(svc):
    p, conn = svc
    db.set_setting(conn, "processing_run", {"tasks": ["key"], "source": "manual", "since": "", "started": "2026-12-26T10:00:00Z", "until": None})
    p.keys.n = 4
    assert p.progress(conn, run(conn), {"key": 4}, True)["progress"]["key"]["done"] == 0
    p.keys.on_done({"duration": 1}, 3.0, True)
    s = p.progress(conn, run(conn), {"key": 4}, True)
    assert s["progress"]["key"]["done"] == 1 and s["seconds"] == 12


def test_library_lyrics_are_timed_from_order_to_result(env):  # noqa: F811
    conn, w, s = env
    done = []
    s.on_done = lambda track, seconds, ok: done.append((track["id"], seconds and round(seconds), ok))
    s.run = lambda conn: processing.Scope("1")
    assert s.left_seconds(conn) == 300
    s.step(conn)
    s._sent[3] -= 120
    assert 119 < s.working() < 122
    w.finish(); s.step(conn)
    assert done == [(3, 120, True)] and s.left_seconds(conn) == 200
    s.step(conn)
    w.can = False
    s.step(conn)                                                    # kontener niedostępny: tego utworu nie mierzymy
    w.can = True
    w.finish("error"); s.step(conn)
    assert done[1] == (2, None, False)
    s.order(conn, 1); s.step(conn); w.finish(); s.step(conn)        # zlecenie administratora nie należy do przebiegu
    assert len(done) == 2 and s._sent == {}


# --- API ------------------------------------------------------------------------------------------

@pytest.fixture()
def admin(client):  # noqa: F811
    assert login(client).status_code == 204
    return client


def test_api(admin):
    s = admin.get(URL).json()
    assert s["features"] == {"demo": True, "pitch": True, "stems": True, "instruments": False, "lyrics": True, "content": True, "bpm": True, "mixer": True, "karaoke": False, "tempo": True, "metronome": True, "mixdown": True, "stage": True, "stage_text": False, "clean": True, "cleanmix": True, "clean_smooth": False, "matching": True, "voice": True, "labels": True, "tv": True, "loops": True, "paste": True, "gapless": True, "arrange": True, "smart_order": True, "retempo": True, "duet": True}
    assert s["schedule"]["when"] == "off" and s["run"] is None and s["next"] is None and s["library"]["left"]["demo"] > 0
    assert s["library"]["estimate"]["demo"] == {"average": None, "seconds": None}
    for bad in ({"when": "daily", "at": "25:00"}, {"when": "daily", "at": "1:00"}, {"when": "once"}, {"when": "once", "date": "2026-02-31"},
                {"when": "once", "date": "2020-01-01"}, {"when": "weekly", "day": 7}, {"when": "daily", "tasks": []}, {"when": "co"}):
        assert admin.put(URL, json={"schedule": bad}).status_code == 422, bad
    s = admin.put(URL, json={"schedule": {"when": "weekly", "at": "03:00", "day": 2, "until": "06:00", "scope": "all", "tasks": ["demo", "lyrics"]}}).json()
    assert s["schedule"]["tasks"] == ["lyrics", "demo"] and s["next"].endswith("T03:00")
    assert admin.post(URL + "/run", json={"tasks": ["lyrics"]}).status_code == 503   # bez kontenera separacji
    r = admin.post(URL + "/run", json={"tasks": ["key", "demo"]})
    assert r.status_code == 202 and set(r.json()["run"]["left"]) == set(r.json()["run"]["progress"]) == {"key", "demo"}
    assert admin.post(URL + "/run", json={}).status_code == 409
    assert admin.delete(URL + "/run").status_code == 204
    assert admin.get(URL).json()["last"]["reason"] == "stopped"
    assert admin.app.state.demo._missing() == []


def test_run_ordered_while_looking_for_missing_demos_starts_at_once(admin, monkeypatch):
    demo, calls = admin.app.state.demo, []

    def missing():
        calls.append(1)
        if len(calls) == 1:
            demo.poke()         # przebieg uruchomiony w chwili, gdy wątek kończy szukać i nie czeka na sygnał
        return []

    monkeypatch.setattr(demo, "_missing", missing)
    demo.start()
    end = time.time() + 5
    while len(calls) < 2 and time.time() < end:
        time.sleep(0.02)
    time.sleep(0.2)
    demo.stop()
    assert len(calls) == 2


def test_run_prepares_the_library(admin):
    t = by_title(admin, "Boten Anna")
    admin.app.state.demo.start()
    admin.post(URL + "/run", json={"tasks": ["demo"]})
    for _ in range(300):
        if admin.get(f"/api/tracks/{t['id']}/demo/info").json()["status"] == "ready":
            break
        time.sleep(0.1)
    else:
        raise AssertionError("demo nie powstało")
    assert admin.get(URL).json()["library"]["estimate"]["demo"]["average"] > 0
    admin.app.state.demo.stop()


def test_switches(admin):
    t = by_title(admin, "Boten Anna")
    base = f"/api/tracks/{t['id']}"
    features = lambda: set(admin.get("/api/auth/me").json()["features"])  # noqa: E731
    assert {"demo", "pitch"} <= features()
    s = admin.put(URL, json={"features": {"demo": False, "pitch": False, "stems": False}}).json()
    assert s["features"] == {"demo": False, "pitch": False, "stems": False, "instruments": False, "lyrics": True, "content": True, "bpm": True, "mixer": True, "karaoke": False, "tempo": True, "metronome": True, "mixdown": True, "stage": True, "stage_text": False, "clean": True, "cleanmix": True, "clean_smooth": False, "matching": True, "voice": True, "labels": True, "tv": True, "loops": True, "paste": True, "gapless": True, "arrange": True, "smart_order": True, "retempo": True, "duet": True}
    assert not {"demo", "pitch"} & features()
    assert admin.get(f"{base}/demo").status_code == 403 and admin.get(f"{base}/demo/info").status_code == 403
    assert admin.post(f"{base}/pitch", json={"semitones": 2}).status_code == 404
    assert admin.get(f"{base}/pitch/2/stream").status_code == 404 and admin.get(f"{base}/stems").status_code == 404
    assert admin.get(f"{base}/stream").status_code == 200                           # pełny dostęp działa dalej
    admin.put(URL, json={"features": {"demo": True}})
    assert admin.get(f"{base}/demo").status_code == 202 and admin.get(f"{base}/demo?semitones=2").status_code == 404


def test_demo_play_orders_text_depending_on_setting(admin, monkeypatch):
    asked = []
    monkeypatch.setattr(admin.app.state.asr, "demand", lambda conn, track_id: asked.append(track_id))
    t = by_title(admin, "Boten Anna")
    demo, play, lyrics = f"/api/tracks/{t['id']}/demo", f"/api/tracks/{t['id']}/play", "/api/settings/lyrics"
    admin.get(demo); admin.post(play)
    assert asked == [t["id"]]                                                       # cały utwór: dopiero przy „listen”
    assert admin.put(lyrics, json={"auto": "listen"}).json()["auto"] == "listen"
    admin.post(play)
    assert len(asked) == 2
    admin.put(lyrics, json={"auto": "off"})
    admin.get(demo); admin.post(play)
    assert len(asked) == 2 and admin.put(lyrics, json={"auto": "x"}).status_code == 422
    admin.put(lyrics, json={"auto": "demo"})
    admin.put(demo, json={"start": 0})
    admin.get(demo)
    assert len(asked) == 2                                                          # ręczne demo nie potrzebuje tekstu
