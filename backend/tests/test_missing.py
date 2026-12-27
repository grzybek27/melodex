"""Czego szukają klienci: co się zapisuje, czego nie wolno zapisać, zaśmiecanie, okresy, usuwanie i migracja."""
from __future__ import annotations

import sqlite3
from datetime import timedelta

import pytest

from melodex import auth, db, missing, missing_api, trends
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_lists import ola  # noqa: F401 — fixtures
from test_users import execute

URL, SENT = "/api/settings/missing", "/api/search/missing"


@pytest.fixture()
def guest(admin):
    return other(admin)


def say(c, *phrases):
    for q in phrases:
        r = c.post(SENT, json={"q": q})
        assert r.status_code == 204 and not r.content, q


def page(c, **params):
    r = c.get(URL, params=params)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    return r.json()


def seen(c, **params):
    return [(x["phrase"], x["count"]) for x in page(c, **params)["items"]]


def later(monkeypatch, days):
    at = trends.today() + timedelta(days=days)
    monkeypatch.setattr(trends, "today", lambda: at)


def test_only_for_admin(admin, ola, guest):
    for method, path in (("GET", URL), ("PUT", URL), ("DELETE", URL), ("POST", f"{URL}/delete")):
        assert ola.request(method, path, json={}).status_code == 403 and guest.request(method, path, json={}).status_code == 401


def test_counts_guests_and_accounts_but_not_admin(admin, ola, guest):
    say(guest, "  Bohemian   RHAPSODY ")
    say(ola, "bohemian rhapsody", "„Żółta łódź”")
    say(admin, "czego nie ma nigdzie")
    assert seen(admin) == [("bohemian rhapsody", 2), ("żółta łódź", 1)]
    item = page(admin)["items"][0]
    assert item == {"phrase": "bohemian rhapsody", "count": 2, "last": trends.today().isoformat(), "found": 0}


def test_nothing_about_the_person_is_stored(admin, ola):
    say(ola, "bohemian rhapsody")
    assert [r["name"] for r in query(admin, "PRAGMA table_info(missing_searches)")] == ["phrase", "day", "count"]
    assert [tuple(r) for r in query(admin, "SELECT * FROM missing_searches")] == [("bohemian rhapsody", trends.today().isoformat(), 1)]


@pytest.mark.parametrize("q", ["Boten Anna", "boten", "peja", "zycie nie rozpieszcza",       # to jest w bibliotece
                               "x", "", "   ", "?!", "123456", "a" * 81,
                               "ktos@example.com", "ktos @ example", "+48 600 100 200", "tel. 600-100-200", "https://example.com/x", "www.example.com",
                               "rok:1950", "wykonawca:nieznany", "-anna qwerty", "rok:"])
def test_what_is_not_saved(admin, guest, q):
    say(guest, q)
    assert seen(admin) == []


def test_operators_and_control_characters(admin, guest):
    say(guest, "AC\u202eDC\x00 zagubiony", "dziwny \" cudzysłów", "it's 100% (live) / %_")
    assert dict(seen(admin)) == {"acdc zagubiony": 1, "dziwny cudzysłów": 1, "it's 100% (live) / %_": 1}
    assert guest.post(SENT, json={"q": "x" * 501}).status_code == guest.post(SENT, json={"q": "a", "user": 1}).status_code == guest.post(SENT, json={}).status_code == 422


def test_switch_stops_saving_and_keeps_the_rest(admin, ola, guest):
    assert missing.FEATURE in me(ola)["features"] and missing.FEATURE in me(guest)["features"] and missing.FEATURE not in me(admin)["features"]
    say(guest, "brakujący utwór")
    assert admin.put(URL, json={"enabled": False}).json() == {"enabled": False}
    say(guest, "brakujący utwór", "drugi brakujący")
    assert page(admin)["enabled"] is False and seen(admin) == [("brakujący utwór", 1)]
    assert missing.FEATURE not in me(ola)["features"] and missing.FEATURE not in me(guest)["features"]
    admin.put(URL, json={"enabled": True})
    say(guest, "brakujący utwór")
    assert seen(admin) == [("brakujący utwór", 2)]


def test_one_address_cannot_flood(admin, guest):
    say(guest, *(f"śmieć {chr(97 + n % 26)}{n}" for n in range(missing_api.PER_HOUR + 5)))
    assert page(admin)["total"] == missing_api.PER_HOUR and len(page(admin, limit=10, offset=35)["items"]) == 5


def test_daily_and_total_limits(admin, guest, monkeypatch):
    monkeypatch.setattr(missing, "NEW_A_DAY", 3)
    monkeypatch.setattr(missing, "ROWS_MAX", 4)
    say(guest, "stary pewniak", "stary pewniak", "stary raz", "stary dwa", "stary nadmiar", "stary pewniak")
    assert dict(seen(admin)) == {"stary pewniak": 3, "stary raz": 1, "stary dwa": 1}  # znana fraza dolicza się dalej
    later(monkeypatch, 1)
    say(guest, "nowy raz", "nowy dwa", "nowy trzy")
    assert dict(seen(admin)) == {"stary pewniak": 3, "nowy raz": 1, "nowy dwa": 1, "nowy trzy": 1}


def test_periods_and_forgetting_after_a_year(admin, guest, monkeypatch):
    say(guest, "raz a dobrze", "wraca")
    later(monkeypatch, 40)
    say(guest, "wraca")
    assert seen(admin, period="30") == [("wraca", 1)] and seen(admin, period="90") == [("wraca", 2), ("raz a dobrze", 1)]
    assert page(admin, period="365")["items"][0]["last"] == trends.today().isoformat()
    assert admin.get(URL, params={"period": "all"}).status_code == 422
    later(monkeypatch, 330)
    assert seen(admin, period="365") == [("wraca", 1)]
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        trends.tick(conn)
    assert query(admin, "SELECT COUNT(*) FROM missing_searches")[0][0] == 1


def test_phrase_that_finds_something_now(admin, guest):
    execute(admin, "INSERT INTO missing_searches VALUES('boten anna', ?, 4)", trends.today().isoformat())
    say(guest, "bohemian rhapsody")
    assert [(x["phrase"], x["found"]) for x in page(admin)["items"]] == [("boten anna", 1), ("bohemian rhapsody", 0)]


def test_deleting(admin, guest):
    say(guest, "pierwsza", "druga", "trzecia")
    assert admin.post(f"{URL}/delete", json={"phrase": "druga"}).status_code == 204
    assert sorted(p for p, _ in seen(admin)) == ["pierwsza", "trzecia"]
    assert admin.post(f"{URL}/delete", json={"phrase": "nie ma takiej"}).status_code == 204
    assert admin.delete(URL).status_code == 204 and page(admin)["total"] == 0


def test_migration(client):
    path = client.app_settings.db_path
    for version in (30, db.SCHEMA_VERSION, db.SCHEMA_VERSION + 5):  # także baza, która ma już wyższy numer
        with db.closing(sqlite3.connect(path)) as conn:
            conn.executescript(f"DROP TABLE missing_searches; PRAGMA user_version = {version};")
        db.init(path)
        assert query(client, "SELECT COUNT(*) FROM missing_searches")[0][0] == 0
