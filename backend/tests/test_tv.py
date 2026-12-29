"""Karaoke na telewizorze: ekran bez konta gra tylko to, co wybrał połączony telefon, i tylko dopóki jego konto ma do tego prawo."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from melodex import db, pitch, tv
from test_access import PITCHED, STEM, shop  # noqa: F401 — fixtures
from test_accounts import OLA, admin, make_user, me, other  # noqa: F401 — fixtures
from test_api import by_title, client, library, tracks  # noqa: F401 — fixtures

LINES = [{"start": 1.0, "end": 2.0, "text": "la la", "unsure": [0]}]


def switch(c, **f):
    assert c.put("/api/settings/processing", json={"features": f}).status_code == 200


@pytest.fixture()
def stage(shop, monkeypatch):
    """Sklep z włączonym karaoke, Ola z pełnym dostępem i telewizor bez konta."""
    tid, W = shop.track["id"], shop.app.state.stems
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        conn.execute("INSERT OR REPLACE INTO lyrics(track_id, text, lines, source, updated_at) VALUES(?, 'la la', ?, 'manual', '2026')", (tid, json.dumps(LINES)))
        key = W.key(conn.execute("SELECT * FROM tracks WHERE id = ?", (tid,)).fetchone())
    monkeypatch.setattr(W, "call", lambda method, url, *a, **kw: {"items": [{"key": key}, {"key": "999999_1"}, {"key": "demo_x"}]})
    switch(shop, karaoke=True)
    shop.tv, shop.ola, shop.tid = other(shop), make_user(shop, can_download=True), tid
    return shop


def sync(c, **report):
    r = c.post("/api/tv/sync", json=report)
    assert r.status_code == 200, r.text
    return r.json()


def pair(screen, phone):
    code = screen.post("/api/tv").json()["code"]
    r = phone.post("/api/me/tv", json={"code": f"{code[:3]} {code[3:]}"})
    assert r.status_code == 200, r.text
    return r.json()


def do(phone, code=200, **body):
    r = phone.put("/api/me/tv", json=body)
    assert r.status_code == code, r.text
    return r.json()


def test_whole_evening(stage):
    screen, ola, tid = stage.tv, stage.ola, stage.tid
    assert screen.post("/api/tv/sync", json={}).status_code == 401 and ola.get("/api/me/tv").json() == {"paired": False}
    first = screen.post("/api/tv").json()
    assert len(first["code"]) == 6 and not first["paired"] and screen.post("/api/tv").json() == first and sync(screen) == first   # odświeżenie strony nie zmienia kodu
    assert do(ola, 409, playing=True)["detail"].startswith("Telewizor nie jest połączony")
    s = pair(screen, ola)
    assert s["paired"] and s["online"] and s["track"] is None and do(ola, 409, playing=True)["detail"] == "Najpierw wybierz utwór"
    assert [x["id"] for x in ola.get("/api/me/tv/tracks").json()["items"]] == [tid] and ola.get("/api/me/tv/tracks", params={"q": "nie ma takiego"}).json()["total"] == 0
    assert ola.get("/api/me/tv/tracks", params={"q": "boten"}).json()["total"] == 1

    do(ola, track_id=tid)
    got = sync(screen)
    assert got["who"] == "Ola" and got["track"]["title"] == "Boten Anna" and got["playing"] and got["vocals"] == 0 and got["url"] == f"/api/tv/audio/{tid}/0"
    assert screen.get(got["url"]).content == STEM and screen.head(got["url"]).status_code == 200
    assert screen.get("/api/tv/lines", params={"track_id": tid}).json() == {"lines": [{"start": 1.0, "end": 2.0, "text": "la la"}]}
    sync(screen, rev=got["rev"], state="playing", position=12.5, duration=200)
    s = ola.get("/api/me/tv").json()
    assert (s["state"], s["position"], s["duration"]) == ("playing", 12.5, 200) and sync(screen, rev=got["rev"], state="playing", position=13)["position"] == 13
    sync(screen, rev=got["rev"], state="playing", position=12.5, duration=200)
    do(ola, playing=False, vocals=40)
    sync(screen, rev=got["rev"], state="playing", position=99, duration=200)      # raport sprzed pauzy niczego nie zmienia
    s = ola.get("/api/me/tv").json()
    assert s["position"] == 12.5 and not s["playing"] and s["vocals"] == 40
    do(ola, seek=30, playing=True)
    after = sync(screen)
    assert after["seek"]["to"] == 30 and after["seek"]["n"] > got["seek"]["n"] and after["playing"]
    sync(screen, rev=after["rev"], state="ended", position=200, duration=200)
    s = ola.get("/api/me/tv").json()
    assert not s["playing"] and s["state"] == "ended"
    assert sync(screen)["rev"] == after["rev"]                                   # koniec utworu to nie polecenie
    do(ola, playing=True)
    assert sync(screen)["seek"] == {"n": after["seek"]["n"] + 1, "to": 0}         # od początku
    assert ola.delete("/api/me/tv").status_code == 204
    free = sync(screen)
    assert not free["paired"] and free["code"] != first["code"] and screen.get(got["url"]).status_code == 409


def test_key_waits_for_its_file(stage, monkeypatch):
    screen, ola, tid = stage.tv, stage.ola, stage.tid
    pair(screen, ola)
    do(ola, track_id=tid, semitones=2)                                           # ten plik jest gotowy
    got = sync(screen)
    assert got["semitones"] == 2 and got["want"] is None and got["url"].endswith("/2") and screen.get(got["url"]).content == PITCHED
    job = pitch.Job("x", tid, 3, Path("x"), status="processing", progress=0.4)
    monkeypatch.setattr("melodex.mixes.request", lambda *a, **kw: job)
    monkeypatch.setattr("melodex.mixes.status", lambda *a, **kw: job)
    s = do(ola, semitones=3)
    assert (s["semitones"], s["want"], s["progress"]) == (2, 3, 0.4)
    assert sync(screen)["url"].endswith("/2")                                    # dotychczasowa gra dalej
    s = do(ola, track_id=tid, semitones=3)
    got = sync(screen)
    assert got["url"] is None and got["want"] == 3 and got["track"]["id"] == tid  # nowy utwór czeka na swoją tonację
    job.status = "error"
    job.error = "Zepsuło się"
    s = ola.get("/api/me/tv").json()
    assert s["error"] == "Zepsuło się" and s["want"] is None and sync(screen)["url"].endswith("/0")
    switch(stage, pitch=False)
    assert "tonacji" in do(ola, 409, semitones=-1)["detail"]


def test_rights_follow_the_account_all_the_time(stage):
    screen, ola, tid, account = stage.tv, stage.ola, stage.tid, f"/api/users/{stage.ola.user['id']}"

    def playing():
        assert ola.post("/api/auth/login", json={"email": OLA["email"], "password": OLA["password"]}).status_code == 200
        pair(screen, ola)
        do(ola, track_id=tid)
        assert screen.get(sync(screen)["url"]).content == STEM

    def silent(status=(401,)):
        for url in (f"/api/tv/audio/{tid}/0", f"/api/tv/audio/{tid}/2", f"/api/tv/lines?track_id={tid}"):
            r = screen.get(url)
            assert r.status_code in status and STEM[:40] not in r.content and PITCHED[:40] not in r.content and "la la" not in r.text, url
        assert not sync(screen)["paired"]

    for change, back in (({"can_download": False}, {"can_download": True}), ({"blocked": True}, {"blocked": False})):
        playing()
        assert stage.patch(account, json=change).status_code == 200
        silent()
        stage.patch(account, json=back)
    playing()
    switch(stage, tv=False)
    silent()
    assert "tv" not in me(ola)["features"] and ola.get("/api/me/tv").status_code == 403 and "tv" in me(stage)["features"]
    switch(stage, tv=True, karaoke=False)
    assert "tv" not in me(ola)["features"] and ola.post("/api/me/tv", json={"code": "123456"}).status_code == 403
    switch(stage, karaoke=True)
    playing()
    ola.post("/api/auth/logout")
    silent()


def test_only_the_chosen_track(stage):
    screen, ola, tid = stage.tv, stage.ola, stage.tid
    rest = next(t["id"] for t in tracks(stage, limit=50)["items"] if t["id"] != tid)
    pair(screen, ola)
    assert "tekstu z czasami" in do(ola, 409, track_id=rest)["detail"] and do(ola, 404, track_id=999999)["detail"]
    do(ola, track_id=tid)
    assert screen.get(f"/api/tv/audio/{rest}/0").status_code == 409 and screen.get("/api/tv/lines", params={"track_id": rest}).status_code == 409
    assert screen.get(f"/api/tv/audio/{tid}/99").status_code == 404 and other(stage).get(f"/api/tv/audio/{tid}/0").status_code == 401
    r = stage.post("/api/visibility", json={"ids": [tid], "state": "hidden"})
    assert r.status_code == 200, r.text
    assert screen.get(f"/api/tv/audio/{tid}/0").status_code == 404 and sync(screen)["track"] is None
    assert ola.get("/api/me/tv/tracks").json()["total"] == 0 and do(ola, 404, track_id=tid)


def test_who_may_hold_the_remote(stage):
    demo = make_user(stage, {**OLA, "email": "druga@example.com"})
    code = stage.tv.post("/api/tv").json()["code"]
    assert demo.post("/api/me/tv", json={"code": code}).status_code == 403 and demo.get("/api/me/tv/tracks").status_code == 403
    assert "tv" not in me(demo)["features"] and "tv" in me(stage.ola)["features"]
    assert stage.post("/api/me/tv", json={"code": code}).status_code == 200                     # administrator zawsze
    assert stage.ola.post("/api/me/tv", json={"code": code}).status_code == 404                 # kod działa raz
    second = other(stage)
    pair(second, stage)
    assert not sync(stage.tv)["paired"] and sync(second)["paired"]                              # jedno konto, jeden ekran


def test_codes_cannot_be_guessed_and_expire(stage, monkeypatch):
    code = stage.tv.post("/api/tv").json()["code"]
    wrong = f"{(int(code) + 1) % 10 ** 6:06d}"
    assert [stage.ola.post("/api/me/tv", json={"code": c}).status_code for c in ["", "12", "abcdef", *[wrong] * 8]] == [422] + [404] * 10
    assert stage.ola.post("/api/me/tv", json={"code": code}).status_code == 429
    now = time.monotonic()
    monkeypatch.setattr(tv.time, "monotonic", lambda: now + tv.CODE_TTL + 1)
    fresh = sync(stage.tv)["code"]
    assert fresh != code and stage.post("/api/me/tv", json={"code": code}).status_code == 404
    assert stage.post("/api/me/tv", json={"code": fresh}).status_code == 200


def test_screens_do_not_pile_up(monkeypatch):
    all_, now = tv.Screens(), [1000.0]
    monkeypatch.setattr(tv.time, "monotonic", lambda: now[0])
    mine = all_.open()
    assert all_.pair(mine.code, "sesja", 1) is mine
    for _ in range(tv.MOST + 20):
        now[0] += 0.01
        all_.open()
    assert len(all_._all) <= tv.MOST and all_.of(1) is mine
    now[0] += tv.ONLINE + 1
    assert not mine.online
    now[0] += tv.FORGET
    all_.open()
    assert len(all_._all) == 2                       # niepołączone znikają, połączony czeka na obudzenie telewizora
    now[0] += tv.KEEP
    all_.open()
    assert all_.of(1) is None


def test_stems_switched_off(stage):
    r = stage.tv.get("/tv", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/#/tv"
    pair(stage.tv, stage.ola)
    assert stage.put("/api/settings/stems", json={"enabled": False}).status_code == 200
    assert stage.ola.get("/api/me/tv/tracks").json()["state"] == "off" and do(stage.ola, 409, track_id=stage.tid)
    assert stage.tv.delete("/api/tv").status_code == 204 and stage.ola.get("/api/me/tv").json() == {"paired": False}
