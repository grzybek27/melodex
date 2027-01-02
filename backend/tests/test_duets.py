"""Podział na głosy: własny, z tekstem karaoke i na telewizorze, przeżywa poprawkę tekstu."""
from __future__ import annotations

import json

import pytest
from melodex import db, duets
from test_access import shop  # noqa: F401 — fixtures
from test_accounts import admin, make_user, me, other  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_panel import EWA
from test_tv import do, pair, stage, switch, sync  # noqa: F401 — fixtures


def words(c, tid, *texts):
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        conn.execute("UPDATE lyrics SET lines = ? WHERE track_id = ?", (json.dumps([{"start": i, "end": i + 1, "text": t} for i, t in enumerate(texts)]), tid))


@pytest.fixture()
def song(stage):
    words(stage, stage.tid, "raz", "dwa", "trzy", "raz")
    stage.url, stage.kar = f"/api/me/duets/{stage.tid}", f"/api/tracks/{stage.tid}/karaoke"
    return stage


def test_split_is_mine_and_with_the_text(song):
    ola, url = song.ola, song.url
    assert "duet" in me(ola)["features"] and "duet" not in ola.get(song.kar).json()
    r = ola.put(url, json={"names": [" Ania ", ""], "parts": [1, 2, 0, 3]})
    assert r.json() == {"duet": {"names": ["Ania", ""], "parts": [1, 2, 0, 3]}} and r.headers["cache-control"] == "no-store"
    got = ola.get(song.kar).json()
    assert got["duet"]["parts"] == [1, 2, 0, 3] and len(got["lines"]) == 4
    ewa = make_user(song, EWA, can_download=True)
    assert "duet" not in ewa.get(song.kar).json() and "duet" not in song.get(song.kar).json()
    assert ola.put(url, json={"parts": [0, 0, 0, 0]}).json() == {"duet": None} and "duet" not in ola.get(song.kar).json()
    ola.put(url, json={"parts": [1, 1, 1, 1]})
    assert ola.delete(url).status_code == 204 == ola.delete(url).status_code and "duet" not in ola.get(song.kar).json()


def test_corrected_text_keeps_the_rest(song):
    song.ola.put(song.url, json={"parts": [1, 2, 3, 1]})
    words(song, song.tid, "wstęp", "raz", "dwa!", "trzy", "raz")
    assert song.ola.get(song.kar).json()["duet"]["parts"] == [0, 1, 0, 3, 1]
    assert song.ola.put(song.url, json={"parts": [1, 2, 3, 1]}).status_code == 409
    words(song, song.tid, "zupełnie", "inny")
    assert "duet" not in song.ola.get(song.kar).json()


def test_on_the_tv(song):
    song.ola.put(song.url, json={"names": ["Ania", "Tomek"], "parts": [1, 2, 3, 0]})
    pair(song.tv, song.ola)
    do(song.ola, track_id=song.tid)
    assert song.tv.get("/api/tv/lines", params={"track_id": song.tid}).json()["duet"] == {"names": ["Ania", "Tomek"], "parts": [1, 2, 3, 0]}


def test_switches_and_wrong_values(song):
    ola, url, good = song.ola, song.url, {"parts": [1, 2, 3, 0]}
    for bad in ({"parts": [1, 2, 3, 4]}, {"parts": [1, 2, 3, True]}, {"parts": []}, {"names": ["a"]}, {"names": ["x" * 31, ""]}, {"inne": 1}):
        assert ola.put(url, json={**good, **bad}).status_code == 422, bad
    assert ola.put("/api/me/duets/999999", json=good).status_code == 404
    assert other(song).put(url, json=good).status_code == 401 == other(song).delete(url).status_code
    assert make_user(song, EWA).put(url, json=good).status_code == 403
    assert ola.put(url, json=good).status_code == 200
    for off in ({"duet": False}, {"karaoke": False}):
        switch(song, **off)
        assert "duet" not in me(ola)["features"] and ola.put(url, json=good).status_code == 404 and song.put(url, json=good).status_code == 200
        switch(song, duet=True, karaoke=True)
    switch(song, duet=False)
    assert "duet" not in ola.get(song.kar).json() and "duet" in song.get(song.kar).json() and ola.delete(url).status_code == 204


def test_long_texts_are_quick():
    texts = [f"wers {i % 7}" for i in range(duets.LINES_MAX)]
    assert duets._fit([[t, 1] for t in texts], ["nowy", *texts])[1:] == [1] * len(texts)
