"""Zapisane fragmenty: własne, z limitem, włącznikiem i kolejnością z utworu; cudzych nikt nie ruszy."""
from __future__ import annotations

import sqlite3

import pytest
from melodex import db, loops
from test_accounts import admin, make_user, me, other  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_lists import ids, ola  # noqa: F401 — fixtures
from test_panel import EWA

REFREN = {"name": "Refren", "start": 1.0, "end": 2.5, "tempo": 80}


def url(track_id, loop_id=None):
    return f"/api/me/loops/{track_id}" + (f"/{loop_id}" if loop_id else "")


def switch(c, **features):
    assert c.put("/api/settings/processing", json={"features": features}).status_code == 200


def test_save_change_and_remove(admin, ola, ids):
    t, other_track = ids[:2]
    r = ola.post(url(t), json=REFREN)
    assert r.status_code == 201 and {k: v for k, v in r.json().items() if k != "id"} == REFREN
    first = r.json()["id"]
    early = ola.post(url(t), json={"name": "  Wstęp\n do  tańca ", "start": 0, "end": 1}).json()
    assert early["name"] == "Wstęp do tańca" and early["tempo"] == 100
    r = ola.get(url(t))
    assert [x["name"] for x in r.json()["items"]] == ["Wstęp do tańca", "Refren"] and r.headers["cache-control"] == "no-store"
    assert ola.get(url(other_track)).json() == {"items": []}
    assert ola.put(url(t, first), json={**REFREN, "name": "Refren 2", "tempo": 95}).json() == {"id": first, **REFREN, "name": "Refren 2", "tempo": 95}
    assert ola.put(url(other_track, first), json=REFREN).status_code == 404         # numer z innego utworu
    assert ola.delete(url(other_track, first)).status_code == 204 and len(ola.get(url(t)).json()["items"]) == 2
    assert [ola.delete(url(t, first)).status_code for _ in range(2)] == [204, 204] and [x["id"] for x in ola.get(url(t)).json()["items"]] == [early["id"]]
    assert ola.put(url(t, first), json=REFREN).status_code == 404


@pytest.mark.parametrize("wrong", [{"name": " \u200b "}, {"name": "x" * 61}, {"start": 2.2}, {"start": 3, "end": 2}, {"start": -1}, {"tempo": 49}, {"tempo": 151}, {"tempo": 90.5},
                                   {"start": 80000, "end": 80010}, {"end": "NaN"}, {"end": 86401}, {"user_id": 1}])
def test_wrong_values(ola, ids, wrong):
    assert ola.post(url(ids[0]), json={**REFREN, **wrong}).status_code == 422
    kept = ola.post(url(ids[0]), json=REFREN).json()
    assert ola.put(url(ids[0], kept["id"]), json={**REFREN, **wrong}).status_code == 422 and ola.get(url(ids[0])).json()["items"] == [kept]


def test_nobody_else_sees_or_touches_them(admin, ola, ids):
    t, mine = ids[0], ola.post(url(ids[0]), json=REFREN).json()
    for c in (admin, make_user(admin, EWA)):
        assert c.get(url(t)).json() == {"items": []} and c.put(url(t, mine["id"]), json={**REFREN, "name": "Cudzy"}).status_code == 404 and c.delete(url(t, mine["id"])).status_code == 204
    guest = other(admin)
    assert {guest.get(url(t)).status_code, guest.post(url(t), json=REFREN).status_code, guest.put(url(t, mine["id"]), json=REFREN).status_code, guest.delete(url(t, mine["id"])).status_code} == {401}
    assert ola.get(url(t)).json()["items"] == [mine] and ola.get(url(999999)).status_code == 404 == ola.post(url(999999), json=REFREN).status_code


def test_limits(admin, ola, ids, monkeypatch):
    monkeypatch.setattr(loops, "PER_TRACK", 2); monkeypatch.setattr(loops, "PER_USER", 3)
    add = lambda t: ola.post(url(t), json=REFREN)  # noqa: E731
    assert [add(ids[0]).status_code for _ in range(3)] == [201, 201, 409] and [add(ids[1]).status_code for _ in range(2)] == [201, 409]
    assert "najwyżej 2" in add(ids[0]).json()["detail"]
    assert ola.delete(url(ids[0], ola.get(url(ids[0])).json()["items"][0]["id"])).status_code == 204 and add(ids[1]).status_code == 201


def test_switch(admin, ids):
    full, demo = make_user(admin, can_download=True), make_user(admin, EWA)
    has = lambda c: "loops" in me(c)["features"]  # noqa: E731
    assert (has(admin), has(full), has(demo), has(other(admin))) == (True, True, False, False)
    kept = full.post(url(ids[0]), json=REFREN).json()
    for off in ({"loops": False}, {"tempo": False}):         # bez pętli i tempa nie ma czego zapisać
        switch(admin, **off)
        assert not has(full) and has(admin) and admin.post(url(ids[0]), json=REFREN).status_code == 201
        assert full.post(url(ids[0]), json=REFREN).status_code == full.put(url(ids[0], kept["id"]), json=REFREN).status_code == 404
        assert full.get(url(ids[0])).json()["items"] == [kept]     # nic nie przepada
        switch(admin, loops=True, tempo=True)
    switch(admin, loops=False)
    assert full.delete(url(ids[0], kept["id"])).status_code == 204 and full.get(url(ids[0])).json() == {"items": []}


def test_migration(admin, ola, ids):
    path = admin.app_settings.db_path
    for version in (44, db.SCHEMA_VERSION, db.SCHEMA_VERSION + 5):  # także baza, która ma już wyższy numer
        with db.closing(sqlite3.connect(path)) as conn:
            conn.executescript(f"DROP TABLE loops; PRAGMA user_version = {version};")
        db.init(path)
        assert ola.post(url(ids[0]), json=REFREN).status_code == 201 and len(ola.get(url(ids[0])).json()["items"]) == 1
