"""Personalizacja: układ strony głównej, gatunki, kafle, strona startowa i włączniki administratora."""
from __future__ import annotations

import pytest

from melodex import db, home, prefs
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library  # noqa: F401 — fixtures
from test_lists import ola  # noqa: F401 — fixtures
from test_panel import EWA, add_tracks, run

URL, SET = "/api/me/prefs", "/api/settings/personal"
SHOP = ["featured", "new", "recent", "foryou", "label", "collection", "genre", "decade"]


def get(c) -> dict:
    r = c.get(URL)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
    return r.json()


def put(c, status=200, **body) -> dict:
    r = c.put(URL, json=body)
    assert r.status_code == status, r.text
    return r.json()


def switch(c, **on) -> dict:
    r = c.put(SET, json=on)
    assert r.status_code == 200, r.text
    return r.json()


def shop(c) -> dict:
    return c.get("/api/home").json()


def sections(*on, off=()) -> list[dict]:
    return [{"id": s, "on": True} for s in on] + [{"id": s, "on": False} for s in off]


@pytest.fixture()
def music(admin):
    run(admin, "DELETE FROM tracks")
    return {"disco": add_tracks(admin, [(f"d{n}", f"Zespół {n}", "Disco", 0) for n in range(3)]),
            "rock": add_tracks(admin, [("r1", "Queen", "Rock", 50)]), "other": add_tracks(admin, [("o1", "Ktoś", "Other", 9)])}


def test_nothing_chosen_looks_like_the_shop(admin, ola):
    p = get(ola)
    assert p["options"] == {k: True for k in ("layout", "genres", "followed", "tiles", "start")}
    assert [s["id"] for s in p["sections"] if s["on"]] == SHOP and [s["id"] for s in p["sections"] if not s["on"]] == ["mygenres", "followed"]
    assert not p["custom"] and p["genres"] == [] and me(ola)["prefs"] == {"tiles": "normal", "start": "home"} and "prefs" in me(ola)["features"]
    assert shop(ola)["sections"] == shop(other(admin))["sections"] == SHOP
    guest = other(admin)
    assert "prefs" not in me(guest) and guest.get(URL).status_code == 401 and not shop(guest)["hint"]


def test_own_layout_only_for_me(admin, ola):
    mine = sections("genre", "followed", "new", off=("featured", "decade"))
    p = put(ola, sections=mine)
    assert p["custom"] and p["sections"][:5] == mine
    assert shop(ola)["sections"] == ["genre", "followed", "new", "recent", "foryou", "label", "collection"]  # pominięte zostają na końcu
    assert shop(admin)["sections"] == shop(other(admin))["sections"] == SHOP
    assert put(ola, sections=None)["custom"] is False and shop(ola)["sections"] == SHOP


def test_shop_decides_what_is_offered(admin, ola):
    put(ola, sections=sections("decade", "new", off=("genre",)))
    layout = {"sections": [{"id": s, "on": s in ("new", "popular", "genre")} for s in home.SECTIONS]}
    assert admin.put("/api/settings/home", json=layout).status_code == 200
    assert shop(ola)["sections"] == ["new", "popular"]  # „decade” zniknęło ze sklepu, „popular” doszło na końcu, „genre” ta osoba ukryła
    put(ola, 422, sections=sections("decade"))
    put(ola, sections=sections("popular", "new", off=("genre",)))
    layout["sections"] = [{"id": s, "on": s != "picked"} for s in home.SECTIONS]
    admin.put("/api/settings/home", json=layout)
    assert shop(ola)["sections"][:3] == ["popular", "new", "decade"]  # wybór dla schowanej sekcji wrócił


@pytest.mark.parametrize("bad", [
    {"sections": sections("new", "new")}, {"sections": sections("obca")}, {"sections": [{"id": "new", "on": 1}]}, {"sections": [{"id": "new", "on": True, "x": 1}]},
    {"sections": "new"}, {"genres": ["Nie ma takiego"]}, {"genres": ["Other"]}, {"genres": ["Disco", "Disco"]}, {"genres": [1]}, {"genres": [""]}, {"genres": None},
    {"tiles": "huge"}, {"start": "#/settings"}, {"start": None}, {"colour": "red"}])
def test_bad_values_change_nothing(admin, ola, music, bad):
    put(ola, genres=["Rock"], tiles="small")
    put(ola, 422, **{"tiles": "large", **bad})
    p = get(ola)
    assert p["genres"] == ["Rock"] and p["tiles"] == "small" and not p["custom"]


def test_genres_shelf(admin, ola, music):
    assert ola.get("/api/me/genres/new").json() == {"items": []} and "mygenres" not in shop(ola)["sections"]
    put(ola, genres=["Disco", "Rock"])
    items = [t["id"] for t in ola.get("/api/me/genres/new", params={"limit": 2}).json()["items"]]
    assert music["rock"][0] in items and len(items) == 2  # na zmianę, a nie trzy razy Disco
    assert shop(ola)["sections"][3:5] == ["foryou", "mygenres"]  # półka pojawia się sama, dopóki układ jest sklepowy
    put(ola, sections=sections("new", off=("mygenres",)))
    assert "mygenres" not in shop(ola)["sections"]
    run(admin, "DELETE FROM tracks WHERE genre = 'Rock'")
    assert put(ola, genres=["Rock"])["genres"] == ["Rock"]  # chwilowy brak plików nie kasuje wyboru


def test_too_many_genres(admin, ola):
    add_tracks(admin, [(f"t{n}", "X", f"G{n}", 0) for n in range(prefs.GENRES_MAX + 1)])
    put(ola, 422, genres=[f"G{n}" for n in range(prefs.GENRES_MAX + 1)])
    assert len(put(ola, genres=[f"G{n}" for n in range(prefs.GENRES_MAX)])["genres"]) == prefs.GENRES_MAX


def test_genres_change_recommended_on_new_account(admin, ola, music):
    why = lambda: [(i["track"]["id"], i["reason"]) for i in ola.get("/api/me/recommended").json()["items"]]  # noqa: E731
    assert all(r["kind"] == "popular" for _, r in why()) and why()[0][0] == music["rock"][0]
    put(ola, genres=["Disco"])
    got = why()
    assert {i for i, _ in got[:3]} == set(music["disco"]) and all(r == {"kind": "chosen", "name": "Disco"} for _, r in got[:3]) and got[3][1]["kind"] == "popular"
    switch(admin, genres=False)
    assert all(r["kind"] == "popular" for _, r in why())


def test_switches_hide_but_keep(admin, ola, music):
    put(ola, sections=sections("decade", "followed", "mygenres"), genres=["Disco"], tiles="large", start="lists")
    assert me(ola)["prefs"] == {"tiles": "large", "start": "lists"} and shop(ola)["sections"][:3] == ["decade", "followed", "mygenres"]
    for name, body in (("layout", {"sections": None}), ("genres", {"genres": []}), ("tiles", {"tiles": "small"}), ("start", {"start": "home"})):
        switch(admin, **{name: False})
        assert get(ola)["options"][name] is False
        put(ola, 409, **body)
        switch(admin, **{name: True})
    switch(admin, followed=False)
    assert "followed" not in shop(ola)["sections"]
    assert switch(admin, on=False) == {"on": False, "layout": True, "genres": True, "followed": False, "tiles": True, "start": True, "hint": True}
    assert shop(ola)["sections"] == SHOP and me(ola)["prefs"] == {"tiles": "normal", "start": "home"} and "prefs" not in me(ola)["features"]
    assert ola.get("/api/me/genres/new").json() == {"items": []}
    put(ola, 409, tiles="small")
    switch(admin, on=True, followed=True)
    assert shop(ola)["sections"][:3] == ["decade", "followed", "mygenres"] and me(ola)["prefs"] == {"tiles": "large", "start": "lists"}


def test_shop_shelves_for_everyone(admin, ola, music):
    """Administrator może włączyć obie półki w układzie sklepu; włącznik gatunków chowa półkę, która bez nich nie ma sensu."""
    layout = {"sections": [{"id": s, "on": s in ("new", "mygenres", "followed")} for s in home.SECTIONS]}
    assert admin.put("/api/settings/home", json=layout).status_code == 200
    assert shop(ola)["sections"] == ["new", "mygenres", "followed"]
    switch(admin, on=False)
    assert shop(ola)["sections"] == ["new", "followed"]


def test_hint_and_reset(admin, ola):
    ewa = make_user(admin, EWA)
    assert shop(ola)["hint"] and shop(ewa)["hint"]
    assert ola.post(f"{URL}/hint").status_code == 204 and not shop(ola)["hint"] and shop(ewa)["hint"] and not get(ola)["custom"]
    switch(admin, hint=False)
    assert not shop(ewa)["hint"]
    switch(admin, hint=True, on=False)
    assert not shop(ewa)["hint"]
    switch(admin, on=True)
    put(ewa, sections=sections("decade"), tiles="small", start="new")
    r = ewa.delete(URL)
    assert r.status_code == 200 and not r.json()["custom"] and r.json()["tiles"] == "normal" and r.json()["start"] == "home"
    assert shop(ewa)["sections"] == SHOP and not shop(ewa)["hint"]


def test_rules_and_account_removal(admin, ola):
    assert ola.get(SET).status_code == 403 and ola.put(SET, json={"on": False}).status_code == 403 and other(admin).get(SET).status_code == 401
    for bad in ({"on": 1}, {"obce": True}, {"tiles": None}):
        assert admin.put(SET, json=bad).status_code == 422
    put(ola, tiles="small")
    assert query(admin, "SELECT COUNT(*) FROM user_prefs")[0][0] == 1
    uid = me(ola)["user"]["id"]
    assert "small" not in admin.get(f"/api/users/{uid}").text  # administrator nie widzi wyborów
    assert admin.delete(f"/api/users/{uid}").status_code == 204
    assert query(admin, "SELECT COUNT(*) FROM user_prefs")[0][0] == 0
