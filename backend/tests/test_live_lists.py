"""Listy, które same się uzupełniają: warunki, zmiany w bibliotece, udostępnianie, włącznik i limit administratora, duża biblioteka."""
from __future__ import annotations

import sqlite3
import time

import pytest

from melodex import db, live_rules
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import TRACK_KEYS, client, library, tracks  # noqa: F401 — fixtures
from test_home import layout, shop
from test_lists import ITEM, SUMMARY, add, ids, new_list, ola  # noqa: F401 — fixtures
from test_share import ewa, share  # noqa: F401 — fixtures

URL, SETTINGS = "/api/live-lists", "/api/settings/live-lists"
ALL = {"q": "", "category": None, "sort": "title", "limit": 100}


def live(c, name="Sama rośnie", code=201, **rule):
    r = c.post(URL, json={"name": name, "rule": {**ALL, **rule}})
    assert r.status_code == code, r.text
    return r.json()


def opened(c, lst):
    r = c.get(f"/api/lists/{lst['id']}")
    assert r.status_code == 200, r.text
    return r.json()


def titles(full):
    return [i["track"]["title"] for i in full["items"]]


def run(c, sql, *args):
    with db.closing(db.connect(c.app_settings.db_path)) as conn, db.transaction(conn):
        conn.execute(sql, args)


def switch(admin, **changes):
    r = admin.put(SETTINGS, json=changes)
    assert r.status_code == 200, r.text
    return r.json()


def test_shape_and_same_results_as_search(ola, ids):
    lst = live(ola, q="  peja   gatunek:Hip-Hop ")
    assert set(lst) == SUMMARY | {"live", "rule"} and lst["live"] is True and lst["role"] == "owner"
    assert lst["rule"] == {"q": "peja gatunek:Hip-Hop", "category": None, "category_name": None, "sort": "title", "limit": 100}
    full = opened(ola, lst)
    assert [i["track"]["id"] for i in full["items"]] == [t["id"] for t in tracks(ola, q="peja gatunek:Hip-Hop")["items"]] and len(full["items"]) == 1
    assert set(full["items"][0]) == ITEM | {"note", "semitones"} and full["items"][0]["note"] is None and set(full["items"][0]["track"]) == TRACK_KEYS and full["items"][0]["added_by"] is None
    assert full["track_count"] == 1 and full["cover_track_ids"] == [full["items"][0]["track"]["id"]] and full["total_duration"] > 0
    assert query(ola, "SELECT COUNT(*) FROM list_items")[0][0] == 0  # nic się nie kopiuje
    listed = ola.get("/api/me/library").json()["lists"]
    assert [(x["id"], x["track_count"]) for x in listed] == [(lst["id"], 1)]
    assert "live" not in new_list(ola)


def test_grows_with_the_library(ola, ids):
    lst = live(ola)
    assert titles(opened(ola, lst)) == [t["title"] for t in tracks(ola, limit=500)["items"]]
    before = ola.get("/api/lists").json()["items"][0]["track_count"]
    run(ola, "DELETE FROM tracks WHERE id = ?", ids[0])
    assert ola.get("/api/lists").json()["items"][0]["track_count"] == before - 1 == len(opened(ola, lst)["items"])


@pytest.mark.parametrize("sort, order", [("title", "sort_title, id"), ("artist", "sort_artist, sort_title, id"), ("new", "added_at DESC, id DESC"),
                                         ("popular", "downloads DESC, plays DESC, id DESC")])
def test_order_and_limit(ola, ids, sort, order):
    run(ola, "UPDATE tracks SET downloads = id % 2, plays = id, added_at = '2026-01-0' || id")
    want = [r[0] for r in query(ola, f"SELECT id FROM tracks ORDER BY {order}")]
    got = lambda n: [i["track"]["id"] for i in opened(ola, live(ola, sort=sort, limit=n))["items"]]  # noqa: E731
    assert got(500) == want and got(2) == want[:2]


def test_category(ola):
    folder = next(f for (f,) in query(ola, "SELECT DISTINCT folder FROM tracks") if f.endswith("Album FLAC"))
    from melodex.categories import folder_id
    lst = live(ola, category=folder_id(folder))
    assert lst["rule"]["category_name"] == "Album FLAC" and lst["track_count"] == 1
    assert live(ola, category="genre:Hip-Hop", q="-peja")["track_count"] == 0
    assert live(ola, category="decade:2010")["rule"]["category_name"] == "Lata 2010."
    for bad in ("genre:Nie ma", "folder:0000", f"folder:{folder}", "cos", "decade:x", "decade:²"):
        live(ola, code=422, category=bad)
    # Kategoria, która zniknęła, zostaje w warunkach: lista jest pusta, ale da się ją dalej poprawiać.
    run(ola, "DELETE FROM tracks WHERE folder = ?", folder)
    r = ola.put(f"{URL}/{lst['id']}", json={"name": "Nowa", "rule": {**ALL, "category": folder_id(folder), "limit": 5}})
    assert r.status_code == 200 and r.json()["track_count"] == 0 and r.json()["rule"]["category_name"] is None
    seen = ola.post(f"{URL}/preview", json={"list_id": lst["id"], "rule": {**ALL, "category": folder_id(folder)}})
    assert seen.status_code == 200 and seen.json()["total"] == 0


def test_validation(ola):
    for bad in ({"q": "!!!"}, {"q": "gatunek:"}, {"q": "x" * 501}, {"sort": "random"}, {"limit": 0}, {"limit": 501}, {"limit": "5"}, {"limit": True}, {"obce": 1}):
        live(ola, code=422, **bad)
    live(ola, name=" ", code=422)
    assert ola.post(URL, json={"name": "x"}).status_code == 422 and ola.get("/api/lists").json()["items"] == []
    hostile = live(ola, q='"; DROP TABLE lists; -- %_\' OR 1=1')
    assert opened(ola, hostile)["items"] == []


def test_preview(ola, ids):
    p = ola.post(f"{URL}/preview", json={"rule": {**ALL, "limit": 2}}).json()
    assert set(p) == {"total", "track_count", "total_duration", "items", "notes", "rule"}
    assert p["total"] == len(ids) > 2 == p["track_count"] == len(p["items"]) and set(p["items"][0]) == TRACK_KEYS
    assert ola.post(f"{URL}/preview", json={"rule": {**ALL, "q": "???"}}).status_code == 422
    assert query(ola, "SELECT COUNT(*) FROM lists")[0][0] == 0


def test_edit_only_by_owner(admin, ola, ewa):
    lst, url = live(ola), None
    url = f"{URL}/{lst['id']}"
    body = {"name": "Peja", "description": "opis", "rule": {**ALL, "q": "peja", "sort": "new"}}
    r = ola.put(url, json=body).json()
    assert (r["name"], r["description"], r["rule"]["q"], r["track_count"]) == ("Peja", "opis", "peja", 1)
    for c in (ewa, admin):
        assert c.put(url, json=body).status_code == c.post(f"{url}/freeze").status_code == 404
    assert other(ola).put(url, json=body).status_code == 401
    plain = new_list(ola)
    assert ola.put(f"{URL}/{plain['id']}", json=body).status_code == ola.post(f"{URL}/{plain['id']}/freeze").status_code == 409
    assert ola.patch(f"/api/lists/{lst['id']}", json={"name": "Sama nazwa"}).json()["rule"]["q"] == "peja"


def test_no_manual_changes(ola, ids):
    lst = live(ola)
    url, item = f"/api/lists/{lst['id']}", opened(ola, lst)["items"][0]["item_id"]
    for r in (add(ola, lst, [ids[0]]), ola.request("DELETE", f"{url}/items", json={"item_ids": [item]}), ola.put(f"{url}/order", json={"item_ids": [item]}),
              ola.post(f"{url}/share/invite")):
        assert r.status_code == 409 and "sama się uzupełnia" in r.json()["detail"], r.text
    assert ola.delete(f"{url}/share/invite").status_code == 200 and len(opened(ola, lst)["items"]) == len(ids)


def test_shared_view_hides_conditions(ola, ewa):
    lst = live(ola, q="peja")
    token = share(ola, lst, "public")["share_token"]
    for c in (other(ola), ewa):
        seen = c.get(f"/api/shared/{token}").json()
        assert seen["live"] is True and "rule" not in seen and seen["track_count"] == len(seen["items"]) == 1 and seen["role"] == "viewer"
        found = c.get("/api/shared").json()["items"]
        assert found[0]["live"] is True and "rule" not in found[0] and found[0]["track_count"] == 1 and found[0]["cover_track_ids"]
    share(ola, lst, "private")
    assert other(ola).get(f"/api/shared/{token}").status_code == 404


def test_freeze(ola, ids):
    lst = live(ola, limit=3, sort="new")
    want = [i["track"]["id"] for i in opened(ola, lst)["items"]]
    r = ola.post(f"{URL}/{lst['id']}/freeze")
    assert r.status_code == 200 and set(r.json()) == SUMMARY and r.json()["track_count"] == 3
    full = opened(ola, lst)
    assert [i["track"]["id"] for i in full["items"]] == want and full["items"][0]["added_by"]["name"] == "Ola"
    assert ola.put(f"/api/lists/{lst['id']}/order", json={"item_ids": [i["item_id"] for i in reversed(full["items"])]}).status_code == 204
    assert ola.post(f"/api/lists/{lst['id']}/share/invite").status_code == 200


def test_admin_switch_and_limit(admin, ola):
    assert admin.get(SETTINGS).json() == {"on": True, "limit": 20} and "live-lists" in me(ola)["features"]
    assert switch(admin, limit=2) == {"on": True, "limit": 2}
    first = live(ola)
    live(ola, name="Druga")
    assert "Limit" in live(ola, code=422)["detail"]
    assert new_list(ola)["id"] and live(admin)["id"]  # zwykłe listy i inne konta liczą się osobno
    assert ola.post(f"{URL}/{first['id']}/freeze").status_code == 200 and live(ola, name="Trzecia")["id"]
    lst = live(admin, q="peja")
    switch(admin, on=False)
    assert "live-lists" not in me(ola)["features"]
    body = {"name": "x", "rule": ALL}
    for r in (admin.post(URL, json=body), admin.put(f"{URL}/{lst['id']}", json=body), admin.post(f"{URL}/preview", json={"rule": ALL})):
        assert r.status_code == 409 and "Administrator" in r.json()["detail"]
    assert len(opened(admin, lst)["items"]) == 1 and opened(admin, lst)["live"] and admin.patch(f"/api/lists/{lst['id']}", json={"name": "Inna"}).status_code == 200
    assert admin.post(f"{URL}/{lst['id']}/freeze").json()["track_count"] == 1
    for bad in ({"limit": 0}, {"limit": 201}, {"on": 1}, {"x": 1}):
        assert admin.put(SETTINGS, json=bad).status_code == 422
    assert ola.get(SETTINGS).status_code == 403 and switch(admin, on=True) == {"on": True, "limit": 2}


def test_home_shelf(admin, ids):
    lst = live(admin, sort="title", limit=2)
    assert admin.put("/api/settings/home", json=layout("picked", list_id=lst["id"])).status_code == 200
    assert next(x for x in admin.get("/api/settings/home").json()["lists"] if x["id"] == lst["id"])["count"] == 2
    seen = shop(other(admin))["picked"]
    assert [t["id"] for t in seen["items"]] == [i["track"]["id"] for i in opened(admin, lst)["items"]] and seen["href"] is None
    share(admin, lst, "public")
    assert shop(other(admin))["picked"]["href"].startswith("#/shared/")


def test_migration_adds_only_a_column(tmp_path):
    path = tmp_path / "stara.db"
    db.init(path)
    with db.closing(sqlite3.connect(path)) as conn:
        conn.execute("INSERT INTO users(id, email, name, password_hash, role, created_at) VALUES(1, 'a@example.com', 'A', 'x', 'user', '')")
        conn.execute("INSERT INTO lists(id, owner_id, name, created_at, updated_at) VALUES(1, 1, 'Stara', '', '')")
        conn.execute("ALTER TABLE lists DROP COLUMN rule")
        conn.execute("PRAGMA user_version=22")
        conn.commit()
    db.init(path)
    db.init(path)
    with db.closing(db.connect(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION >= 25
        assert tuple(conn.execute("SELECT name, rule FROM lists").fetchone()) == ("Stara", None)


def test_large_library_is_fast(ola):
    """15 tysięcy utworów i 20 list: otwarcie jednej, menu ze wszystkimi za pierwszym razem i następne z pamięci."""
    path = ola.app_settings.db_path
    with db.closing(db.connect(path)) as conn, db.transaction(conn):
        conn.executemany(
            "INSERT INTO tracks(path, mtime, size, title, artist, main_artist, genre, year, duration, bitrate, sample_rate, format, has_cover, sort_title, "
            "sort_artist, added_at, folder) VALUES(?, 1, 1, ?, ?, ?, ?, ?, 200, 320, 44100, 'mp3', 1, ?, ?, ?, ?)",
            ((f"/m/{n % 200}/{n}.mp3", f"Noc {n} remix" if n % 3 else f"Lato {n}", f"Zespół {n % 900}", f"Zespół {n % 900}", ("Pop", "Rock", "Dance")[n % 3], 1970 + n % 55,
              f"noc {n}", f"zespol {n % 900}", f"2026-02-{n % 28 + 1:02}T00:00:00Z", f"/m/{n % 200}") for n in range(15_000)))
        conn.execute("INSERT INTO tracks_fts(rowid, title, artist, album, filename, genre) SELECT id, sort_title, sort_artist, '', '', genre FROM tracks WHERE path LIKE '/m/%'")
        conn.execute("INSERT INTO search_fts(rowid, title, artist, album, filename, genre, lyrics) SELECT id, sort_title, sort_artist, '', '', genre, '' FROM tracks WHERE path LIKE '/m/%'")
    rules = [{"q": "noc rok:2000-2020"}, {"category": "remix"}, {"q": "gatunek:rock -lato"}, {"sort": "popular"}, {"category": "genre:Pop", "q": "zespol"}]
    made = [live(ola, name=f"L{n}", **{"limit": 500, **rules[n % 5], "q": f"{rules[n % 5].get('q', '')} -slowo{n}".strip()}) for n in range(20)]

    def took(call) -> float:
        at = time.perf_counter()
        call()
        return (time.perf_counter() - at) * 1000

    live_rules._cache.clear()
    cold, warm = (took(lambda: ola.get("/api/me/library")) for _ in range(2))
    each = max(took(lambda: opened(ola, lst)) for lst in made[:5])
    seen = took(lambda: ola.post(f"{URL}/preview", json={"rule": {**ALL, "category": "remix", "q": "noc"}}))
    print(f"\nmenu {cold:.0f} ms, z pamięci {warm:.0f} ms, otwarcie {each:.0f} ms, podgląd {seen:.0f} ms")
    assert opened(ola, made[0])["track_count"] == 500
    # Z dużym zapasem na zajęty kontener.
    assert cold < 5000 and warm < 300 and each < 2000 and seen < 1500
