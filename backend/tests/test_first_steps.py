"""Pierwsze kroki: kto dostaje listę, skąd wiadomo, co jest zrobione, pomijanie, koniec na dobre i przywracanie."""
from __future__ import annotations

import pytest

from melodex import db
from test_accounts import ADMIN, admin, fresh, other, query  # noqa: F401 — fixtures
from test_api import client, library  # noqa: F401 — fixtures
from test_brand import picture
from test_lists import ola  # noqa: F401 — fixtures
from test_users import execute

URL = "/api/settings/first-steps"
MAIL = {"enabled": True, "host": "poczta.example.com", "port": 587, "security": "starttls", "username": "", "from_address": "sklep@example.com", "site_url": "https://muzyka.example.com"}


@pytest.fixture()
def shop(fresh):
    """Nowy sklep zaraz po założeniu pierwszego konta, jeszcze bez muzyki."""
    assert fresh.post("/api/auth/setup", json=ADMIN).status_code == 201
    execute(fresh, "DELETE FROM tracks")
    return fresh


def look(c):
    r = c.get(URL)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
    return r.json()


def change(c, **changes):
    r = c.put(URL, json=changes)
    assert r.status_code == 200, r.text
    assert r.json() == look(c)
    return r.json()


def states(c):
    d = look(c)
    return d["on"], {x["id"]: x["state"] for x in d["steps"]}


def dashboard(c):
    d = c.get("/api/settings/dashboard").json()
    return d["first_steps"], {x["kind"] for x in d["todo"]}


def add_track(c):
    execute(c, "INSERT INTO tracks(path, title, artist, main_artist, sort_title, sort_artist, format, size, mtime, added_at) VALUES('x.mp3', 'x', 'x', 'x', 'x', 'x', 'mp3', 1, 1, '2026-12-28T00:00:00Z')")


def test_only_for_admin(admin, ola):
    for method in ("GET", "PUT"):
        assert ola.request(method, URL, json={"on": True}).status_code == 403 and other(admin).request(method, URL, json={"on": True}).status_code == 401
    assert look(admin)["on"] is False


def test_new_shop_starts_with_the_list(shop):
    assert look(shop) == {"on": True, "tracks": 0, "full": False, "steps": [{"id": s, "state": "todo"} for s in ("music", "brand", "mail", "access")]}
    steps, todo = dashboard(shop)
    assert steps == look(shop) and "mail" not in todo  # ta sama sprawa nie wisi w dwóch miejscach


def test_shop_from_before_has_no_list(admin):
    """Przejęcie dawnego hasła = sklep działał już wcześniej."""
    assert look(admin)["on"] is False and "mail" in dashboard(admin)[1]
    d = change(admin, on=True)
    assert d["on"] is True and d["tracks"] == 4 and d["steps"][0] == {"id": "music", "state": "done"}
    assert "mail" not in dashboard(admin)[1]
    assert change(admin, on=False)["on"] is False and "mail" in dashboard(admin)[1]


def test_steps_follow_the_shop(shop):
    state = shop.app.state.scanner.state
    state.running = True
    assert states(shop)[1]["music"] == "done"
    state.running = False
    assert states(shop)[1]["music"] == "todo"
    add_track(shop)
    assert states(shop)[1]["music"] == "done" and look(shop)["tracks"] == 1

    shop.put("/api/settings/brand", json={"color": "#336699"})
    assert states(shop)[1]["brand"] == "todo"  # sam kolor to nie nazwa ani logo
    shop.put("/api/settings/brand", json={"name": "Muzyka u Ani"})
    assert states(shop)[1]["brand"] == "done"
    shop.delete("/api/settings/brand")
    assert states(shop)[1]["brand"] == "todo"
    assert shop.put("/api/settings/brand/logo", content=picture()).status_code == 200
    assert states(shop)[1]["brand"] == "done"

    assert shop.put("/api/settings/mail", json=MAIL).status_code == 200
    assert states(shop) == (True, {"music": "done", "brand": "done", "mail": "done", "access": "todo"})


def test_access_is_saved_or_confirmed(shop):
    assert shop.put("/api/settings/accounts", json={"registration": False}).status_code == 200
    assert states(shop)[1]["access"] == "todo"  # inne ustawienie kont to nie jest ta decyzja
    assert shop.put("/api/settings/accounts", json={"new_access": {"can_download": False}}).status_code == 200
    assert states(shop)[1]["access"] == "done" and look(shop)["full"] is False
    assert {x["id"]: x["state"] for x in change(shop, access=False)["steps"]}["access"] == "todo"
    assert change(shop, access=True)["steps"][3]["state"] == "done"
    group = shop.post("/api/settings/groups", json={"name": "Klienci", "can_download": True}).json()["items"][0]
    assert shop.put("/api/settings/accounts", json={"new_access": {"group_id": group["id"]}}).status_code == 200
    assert look(shop)["full"] is True  # zasady grupy, do której trafiają nowe konta


def test_ends_for_good(shop):
    add_track(shop)
    shop.put("/api/settings/brand", json={"name": "Muzyka u Ani"})
    assert change(shop, skipped=["mail"])["on"] is True
    assert change(shop, access=True)["on"] is False
    shop.delete("/api/settings/brand")
    assert states(shop) == (False, {"music": "done", "brand": "todo", "mail": "skipped", "access": "done"})  # lista sama nie wraca
    assert "mail" in dashboard(shop)[1]
    assert states(shop)[0] is False and change(shop, on=True)["on"] is True
    assert states(shop)[1]["mail"] == "todo"  # przywrócona pokazuje też to, co pominięto
    shop.put("/api/settings/brand", json={"name": "Muzyka u Ani"})
    shop.put("/api/settings/mail", json=MAIL)
    assert look(shop)["on"] is False and change(shop, on=True)["on"] is False  # nie ma już czego pokazać


def test_skipping_can_be_undone(shop):
    assert change(shop, skipped=["mail", "access"])["on"] is True
    assert change(shop, skipped=["mail"])["steps"][3]["state"] == "todo"
    shop.put("/api/settings/mail", json=MAIL)
    assert states(shop)[1]["mail"] == "done"  # zrobione wygrywa z pominiętym
    everything = ["music", "brand", "mail", "access"]
    assert change(shop, skipped=everything)["on"] is False
    d = change(shop, on=True, skipped=["music", "brand"])  # „Cofnij” po pominięciu ostatniego
    assert d["on"] is True and [x["state"] for x in d["steps"]] == ["skipped", "skipped", "done", "todo"]
    assert change(shop, on=True)["steps"][0]["state"] == "skipped"  # włączona lista niczego nie zapomina


def test_scan_that_finds_nothing(shop):
    """Trwający skan liczy się jako zrobione, ale dopiero znaleziona muzyka kończy listę."""
    shop.app.state.scanner.state.running = True
    assert change(shop, skipped=["brand", "mail"], access=True)["on"] is False
    shop.app.state.scanner.state.running = False
    assert states(shop) == (True, {"music": "todo", "brand": "skipped", "mail": "skipped", "access": "done"})
    add_track(shop)
    assert look(shop)["on"] is False
    execute(shop, "DELETE FROM tracks")
    assert look(shop)["on"] is False


def test_bad_changes(shop):
    for body in ({"on": 1}, {"on": None}, {"skipped": ["nie-ma"]}, {"skipped": "mail"}, {"skipped": ["mail"] * 5}, {"access": "tak"}, {"steps": []}):
        assert shop.put(URL, json=body).status_code == 422, body
    assert look(shop)["on"] is True and query(shop, "SELECT value FROM settings WHERE key = 'first_steps'")[0]["value"]


def test_broken_source_does_not_stop_the_dashboard(shop, monkeypatch):
    from melodex import first_steps
    monkeypatch.setattr(first_steps, "look", lambda *_: 1 / 0)
    d = shop.get("/api/settings/dashboard").json()
    assert d["first_steps"] is None and "first_steps" in d["unavailable"] and "mail" in {x["kind"] for x in d["todo"]}


def test_entry_with_missing_fields(shop):
    """Np. z kopii zapasowej innej wersji."""
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        db.set_setting(conn, "first_steps", {"on": True})
    assert states(shop) == (True, dict.fromkeys(("music", "brand", "mail", "access"), "todo"))
