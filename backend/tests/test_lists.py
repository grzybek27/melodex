"""Ulubione i prywatne listy: kształt danych, izolacja kont, utwory, które zniknęły i wróciły."""
from __future__ import annotations

import pytest

from melodex import db, lists
from test_accounts import OLA, admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import TRACK_KEYS, client, library, tracks  # noqa: F401 — fixtures

SUMMARY = {"id", "name", "description", "visibility", "role", "owner", "track_count", "total_duration", "cover_track_ids", "updated_at"}
ITEM = {"item_id", "track", "title", "artist", "added_by", "added_at"}


@pytest.fixture()
def ola(admin):
    return make_user(admin)


@pytest.fixture()
def ids(client):
    return [t["id"] for t in tracks(client, limit=50)["items"]]


def new_list(c, name="Na imprezę", **more):
    r = c.post("/api/lists", json={"name": name, **more})
    assert r.status_code == 201, r.text
    return r.json()


def add(c, lst, track_ids):
    return c.post(f"/api/lists/{lst['id']}/items", json={"track_ids": track_ids})


def test_favorites(ola, ids):
    fav = lambda i: f"/api/me/favorites/{i}"  # noqa: E731
    for i in (ids[0], ids[1], ids[0]):
        assert ola.put(fav(i)).status_code == 204
    assert ola.get("/api/me/library").json() == {"favorites": [ids[1], ids[0]], "lists": [], "following": [], "keys": {}, "ratings": {}, "watches": [], "voice": None}
    items = ola.get("/api/me/favorites").json()["items"]
    assert [i["track"]["id"] for i in items] == [ids[1], ids[0]]  # najnowsze pierwsze
    assert set(items[0]) == ITEM and set(items[0]["track"]) == TRACK_KEYS
    assert items[0]["title"] == items[0]["track"]["title"] and items[0]["added_by"] == {"id": ola.user["id"], "name": "Ola"}
    assert ola.put(fav(9999)).status_code == 404 and ola.put(fav(10**30)).status_code == 422
    assert ola.delete(fav(ids[0])).status_code == 204 and ola.delete(fav(ids[0])).status_code == 204
    assert ola.get("/api/me/library").json()["favorites"] == [ids[1]]


def test_list_life(ola, ids):
    for bad in ({}, {"name": "  "}, {"name": "x" * 81}, {"name": "ok", "description": "x" * 301}, {"name": "ok", "description": None}):
        assert ola.post("/api/lists", json=bad).status_code == 422, bad
    lst = new_list(ola, " Na  imprezę ", description=" Szybkie\nkawałki ")
    assert set(lst) == SUMMARY and (lst["name"], lst["description"]) == ("Na imprezę", "Szybkie\nkawałki")
    assert (lst["visibility"], lst["role"], lst["owner"]) == ("private", "owner", {"id": ola.user["id"], "name": "Ola"})
    assert add(ola, lst, [ids[2], ids[0], ids[2], 9999]).json() == {"added": 2, "skipped": 2}
    assert add(ola, lst, [ids[0], ids[1]]).json() == {"added": 1, "skipped": 1}
    full = ola.get(f"/api/lists/{lst['id']}").json()
    assert set(full) == SUMMARY | {"items", "share_token", "unavailable"} and full["unavailable"] == 0 and [i["track"]["id"] for i in full["items"]] == [ids[2], ids[0], ids[1]]
    assert full["track_count"] == 3 and full["total_duration"] == pytest.approx(sum(i["track"]["duration"] for i in full["items"]), abs=0.2)
    assert full["cover_track_ids"] == [i["track"]["id"] for i in full["items"] if i["track"]["has_cover"]]
    assert ola.request("DELETE", f"/api/lists/{lst['id']}/items", json={"item_ids": [full["items"][0]["item_id"], 777]}).status_code == 204
    r = ola.patch(f"/api/lists/{lst['id']}", json={"name": "Nowa", "owner_id": 1, "visibility": "public"}).json()
    assert (r["name"], r["description"], r["track_count"], r["visibility"], r["owner"]["id"]) == ("Nowa", "Szybkie\nkawałki", 2, "private", ola.user["id"])
    assert ola.patch(f"/api/lists/{lst['id']}", json={"name": ""}).status_code == 422
    assert [x["id"] for x in ola.get("/api/lists").json()["items"]] == [lst["id"]]
    assert ola.delete(f"/api/lists/{lst['id']}").status_code == 200 and ola.get(f"/api/lists/{lst['id']}").status_code == 404


def test_items_validation(ola, ids):
    lst = new_list(ola)
    for bad in ([], [0], ["x"], [10**30], list(range(1, 502)), None):
        assert add(ola, lst, bad).status_code == 422
    assert ola.get(f"/api/lists/{lst['id']}").json()["track_count"] == 0


def test_foreign_list_is_404(admin, ola, ids):
    lst = new_list(ola)
    add(ola, lst, ids[:2])
    item = ola.get(f"/api/lists/{lst['id']}").json()["items"][0]["item_id"]
    url, mine = f"/api/lists/{lst['id']}", new_list(admin, "Moja")
    missing = admin.get("/api/lists/9999")
    for c, code in ((admin, 404), (other(admin), 401)):  # także administrator nie zagląda do cudzych list
        for method, path, body in (("GET", url, None), ("PATCH", url, {"name": "x"}), ("DELETE", url, None),
                                   ("POST", url + "/items", {"track_ids": ids}), ("DELETE", url + "/items", {"item_ids": [item]})):
            r = c.request(method, path, json=body)
            assert r.status_code == code
            if code == 404:
                assert r.json() == missing.json()  # odpowiedź jak dla listy, której nie ma
    # Pozycja z cudzej listy podana przez własną: nic nie znika.
    assert admin.request("DELETE", f"/api/lists/{mine['id']}/items", json={"item_ids": [item]}).status_code == 204
    assert ola.get(url).json()["track_count"] == 2
    assert [x["id"] for x in admin.get("/api/me/library").json()["lists"]] == [mine["id"]]


def test_email_does_not_leak(admin, ola, ids):
    """Adres widzi tylko właściciel i administrator."""
    lst = new_list(ola)
    add(ola, lst, ids[:1])
    ola.put(f"/api/me/favorites/{ids[0]}")
    for url in ("/api/me/library", "/api/me/favorites", "/api/lists", f"/api/lists/{lst['id']}", "/api/stats", "/api/tracks"):
        assert "@" not in ola.get(url).text, url
    assert OLA["email"] not in admin.get("/api/me/library").text


def test_guest_needs_account(admin):
    guest = other(admin)
    for method, url in (("GET", "/api/me/library"), ("GET", "/api/me/favorites"), ("PUT", "/api/me/favorites/1"), ("DELETE", "/api/me/favorites/1"),
                        ("GET", "/api/lists"), ("POST", "/api/lists")):
        assert guest.request(method, url, json={"name": "x"}).status_code == 401


def test_limits(ola, ids, monkeypatch):
    monkeypatch.setattr(lists, "MAX_LISTS", 1)
    monkeypatch.setattr(lists, "MAX_ITEMS", 2)
    lst = new_list(ola)
    r = ola.post("/api/lists", json={"name": "druga"})
    assert r.status_code == 422 and isinstance(r.json()["detail"], str)
    assert add(ola, lst, ids[:3]).status_code == 422 and ola.get(f"/api/lists/{lst['id']}").json()["track_count"] == 0
    assert add(ola, lst, ids[:2]).json()["added"] == 2


def test_deleted_account_takes_its_lists(admin, ola, ids):
    lst, mine = new_list(ola), new_list(admin, "Zostaje")
    add(ola, lst, ids[:2])
    add(admin, mine, ids[:1])
    ola.put(f"/api/me/favorites/{ids[0]}")
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:  # etap 2: współtwórca dopisał coś do cudzej listy
        conn.execute("UPDATE list_items SET added_by = ? WHERE list_id = ?", (ola.user["id"], mine["id"]))
    assert admin.delete(f"/api/users/{ola.user['id']}").status_code == 204
    assert not query(admin, "SELECT 1 FROM lists WHERE owner_id = ?", ola.user["id"]) and not query(admin, "SELECT 1 FROM favorites")
    assert not query(admin, "SELECT 1 FROM list_items WHERE list_id = ?", lst["id"])
    left = admin.get(f"/api/lists/{mine['id']}").json()["items"]
    assert len(left) == 1 and left[0]["added_by"] is None


def test_vanished_track_stays_and_comes_back(admin, ola):
    folder = admin.app_settings.default_music_dir
    peja, aside = folder / "peja.mp3", folder.parent / "schowany.mp3"
    t = next(x for x in tracks(admin, limit=50)["items"] if x["main_artist"].startswith("Peja"))
    lst = new_list(ola)
    add(ola, lst, [t["id"]])
    ola.put(f"/api/me/favorites/{t['id']}")
    peja.rename(aside)
    admin.app.state.scanner.scan_blocking()
    for items in (ola.get(f"/api/lists/{lst['id']}").json()["items"], ola.get("/api/me/favorites").json()["items"]):
        assert (items[0]["track"], items[0]["title"], items[0]["artist"]) == (None, t["title"], t["artist"])
    now = ola.get("/api/me/library").json()
    assert now["favorites"] == [] and now["lists"][0]["track_count"] == 1 and now["lists"][0]["cover_track_ids"] == []
    aside.rename(folder / "Peja - pod inną nazwą.mp3")
    admin.app.state.scanner.scan_blocking()
    back = ola.get(f"/api/lists/{lst['id']}").json()["items"][0]
    assert back["track"]["id"] == t["id"] and ola.get("/api/me/library").json()["favorites"] == [t["id"]]
    peja_gone = folder / "Peja - pod inną nazwą.mp3"
    peja_gone.unlink()
    admin.app.state.scanner.scan_blocking()
    assert ola.delete(f"/api/me/favorites/{t['id']}").status_code == 204  # także zniknięty da się usunąć
    assert ola.get("/api/me/favorites").json()["items"] == []
