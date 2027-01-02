"""Pełny utwór z linku: gość z linkiem słyszy jeden cały utwór do końca terminu i limitu, a bez linku nadal nic."""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from melodex import access, db, track_links
from test_accounts import admin, me, other  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_lists import ids, ola  # noqa: F401 — fixtures

URL = "/api/settings/track-links"


@pytest.fixture()
def guest(admin):
    return other(admin)


def make(admin, track_id, **body):
    r = admin.post(URL, json={"track_id": track_id, **body})
    assert r.status_code == 201, r.text
    return {**r.json(), "api": "/api/full/" + r.json()["path"].rsplit("/", 1)[1]}


def test_guest_hears_the_whole_track(admin, guest, ids):
    link, t = make(admin, ids[0], plays=2, days=3, note=" dla  Ani "), admin.get(f"/api/tracks/{ids[0]}").json()
    assert link["note"] == "dla Ani" and link["until"] == (date.today() + timedelta(days=3)).isoformat() and (link["plays"], link["plays_max"], link["state"], link["author"]) == (0, 2, "ok", admin.user["name"])
    r = guest.get(link["api"])
    assert r.headers["cache-control"] == "no-store" and r.json()["track"]["title"] == t["title"] and r.json()["left"] == 2 and "path" not in r.text and "dla Ani" not in r.text
    for _ in range(5):
        guest.get(link["api"])                                  # samo otwieranie strony nic nie zużywa
    assert guest.get(link["api"] + "/stream").status_code == 403 == guest.get(link["api"] + "/stream", params={"pass": "9999999999.abc"}).status_code
    got = guest.post(link["api"] + "/listen").json()
    whole = admin.get(f"/api/tracks/{ids[0]}/download").content
    r = guest.get(got["stream_url"])
    assert r.content == whole and got["left"] == 1 and "attachment" not in r.headers.get("content-disposition", "") and r.headers["cache-control"] == "private, no-store"
    assert guest.get(got["stream_url"], headers={"Range": "bytes=10-19"}).content == whole[10:20] and guest.head(got["stream_url"]).status_code == 200
    guest.post(link["api"] + "/listen")
    r = guest.post(link["api"] + "/listen")
    assert r.status_code == 409 and "wykorzystane" in r.json()["detail"] and guest.get(link["api"]).json()["left"] == 0
    assert guest.get(got["stream_url"]).status_code == 200      # zaczęty odsłuch można dokończyć
    item = admin.get(URL).json()["items"][0]
    assert (item["plays"], item["state"]) == (2, "spent") and item["last_at"]
    assert guest.get(f"/api/tracks/{ids[0]}/download").status_code == 403 and me(guest)["access"] == "demo"       # link nie otwiera niczego innego


def test_pass_works_for_its_link_only(admin, guest, ids, monkeypatch):
    a, b = make(admin, ids[0]), make(admin, ids[1])
    ticket = guest.post(a["api"] + "/listen").json()["stream_url"].split("pass=")[1]
    assert guest.get(b["api"] + "/stream", params={"pass": ticket}).status_code == 403
    until, sig = ticket.split(".")
    assert guest.get(a["api"] + "/stream", params={"pass": f"{int(until) + 1}.{sig}"}).status_code == 403
    for bad in ("", ".", "x.y", "٣٣.a", f"{until}.ż", "1." + sig):
        assert guest.get(a["api"] + "/stream", params={"pass": bad}).status_code == 403
    now = track_links.time.time()
    monkeypatch.setattr(track_links.time, "time", lambda: now + 24 * 3600)
    assert guest.get(a["api"] + "/stream", params={"pass": ticket}).status_code == 403


def test_link_stops_at_once(admin, guest, ids, monkeypatch):
    link = make(admin, ids[0], days=1)
    url = guest.post(link["api"] + "/listen").json()["stream_url"]
    assert admin.put(URL, json={"on": False}).json()["on"] is False and admin.post(URL, json={"track_id": ids[0]}).status_code == 409
    for r in (guest.get(link["api"]), guest.get(url), guest.post(link["api"] + "/listen"), guest.get(link["api"] + "/cover")):
        assert r.status_code == 404
    admin.put(URL, json={"on": True})
    assert guest.get(url).status_code == 200
    with monkeypatch.context() as m:
        m.setattr(access, "today", lambda: (date.today() + timedelta(days=1)).isoformat())
        assert guest.get(url).status_code == 200                # ostatni dzień liczy się w całości
        m.setattr(access, "today", lambda: (date.today() + timedelta(days=2)).isoformat())
        r = guest.get(link["api"])
        assert r.status_code == 404 and "Termin" in r.json()["detail"] and guest.get(url).status_code == 404 and admin.get(URL).json()["items"][0]["state"] == "expired"
        keep = make(admin, ids[1], days=5)
        assert [x["id"] for x in admin.delete(URL).json()["items"]] == [keep["id"]]
    link = make(admin, ids[0])
    url = guest.post(link["api"] + "/listen").json()["stream_url"]
    assert admin.delete(f"{URL}/{link['id']}").status_code == 204 and guest.get(url).status_code == 404 and guest.get(link["api"]).status_code == 404


def test_hidden_and_merged_tracks(admin, guest, ids):
    a, b = ids[:2]
    link = make(admin, a)
    assert admin.post("/api/visibility", json={"ids": [a], "state": "hidden"}).status_code == 200
    assert guest.get(f"/api/tracks/{a}").status_code == 404 and guest.get(link["api"]).status_code == 200 and guest.get(guest.post(link["api"] + "/listen").json()["stream_url"]).status_code == 200
    admin.post("/api/visibility", json={"ids": [a], "state": "visible"})
    assert admin.post("/api/settings/merges", json={"keep": b, "copies": [a]}).status_code == 200
    assert guest.get(link["api"]).json()["track"]["title"] == admin.get(f"/api/tracks/{b}").json()["title"]
    assert [x["id"] for x in admin.get(URL, params={"track_id": b}).json()["items"]] == [link["id"]]


def test_wrong_values_and_strangers(admin, ola, guest, ids, monkeypatch):
    for bad in ({"days": 0}, {"days": 366}, {"plays": 0}, {"plays": 1001}, {"note": "x" * 81}, {"track_id": "a"}, {"inne": 1}):
        assert admin.post(URL, json={"track_id": ids[0], **bad}).status_code == 422, bad
    assert admin.post(URL, json={"track_id": 999999}).status_code == 404 and guest.get("/api/full/zmyslony").status_code == 404
    for c, code in ((ola, 403), (guest, 401)):
        assert c.get(URL).status_code == code == c.post(URL, json={"track_id": ids[0]}).status_code
    monkeypatch.setattr(track_links, "LINKS_MAX", 1)
    make(admin, ids[0])
    assert admin.post(URL, json={"track_id": ids[0]}).status_code == 409
