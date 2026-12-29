"""Własne etykiety: układanie i nadawanie, kafelek, filtr, listy, włącznik oraz to, że po wyłączeniu słuchacz nie zobaczy ich nigdzie."""
from __future__ import annotations

from melodex import db, labels
from test_accounts import admin, make_user, other, query  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_live_lists import live, opened, titles
from test_lists import ola  # noqa: F401 — fixtures
from test_merges import merge, shop  # noqa: F401 — fixtures

URL = "/api/settings/labels"


def new(c, name, code=201):
    r = c.post(URL, json={"name": name})
    assert r.status_code == code, r.text
    return r.json().get("id")


def give(c, label, add=(), remove=(), code=200):
    r = c.post("/api/labels/tracks", json={"changes": [{"label_id": label, "add": list(add), "remove": list(remove)}]})
    assert r.status_code == code, r.text
    return r.json().get("changes")


def all_ids(c):
    return [t["id"] for t in tracks(c, limit=100)["items"]]


def tiles(c):
    return [(x["id"], x["name"], x["track_count"]) for x in c.get("/api/categories").json()["items"] if x["kind"] == "label"]


def test_names_and_order(admin):
    a = new(admin, "  Wesele\n „hity”  ")
    assert [x["name"] for x in admin.get(URL).json()["items"]] == ["Wesele hity"]
    b = new(admin, "Kolęda")
    for bad in ("", "  ", '"„”', "x" * 41, "KOLEDA", "kolęda "):
        new(admin, bad, 422)
    assert admin.patch(f"{URL}/{b}", json={"name": "Kolędy"}).status_code == 200
    assert admin.patch(f"{URL}/{b}", json={"name": "wesele HITY"}).status_code == 422 and admin.patch(f"{URL}/{b}", json={"name": "KOLĘDY"}).status_code == 200
    assert [x["id"] for x in admin.put(f"{URL}/order", json={"ids": [b, a]}).json()["items"]] == [b, a]
    for stale in ([a], [a, b, 99], [a, a]):
        assert admin.put(f"{URL}/order", json={"ids": stale}).status_code == 409
    assert admin.delete(f"{URL}/{a}").status_code == 204 and admin.delete(f"{URL}/{a}").status_code == 404
    assert admin.patch(f"{URL}/{a}", json={"name": "x"}).status_code == 404
    with db.closing(db.connect(admin.app_settings.db_path)) as conn, db.transaction(conn):
        conn.executemany("INSERT INTO labels(name, key, position) VALUES(?, ?, 1)", [(f"e{i}", f"e{i}") for i in range(labels.LABELS_MAX - 1)])
    new(admin, "Za dużo", 422)


def test_tile_filter_and_track_page(admin, ola):
    one, two, *_ = ids = all_ids(admin)
    x = new(admin, "Pierwszy taniec")
    assert tiles(ola) == []                                  # pusta etykieta nie robi kafelka
    assert give(admin, x, [one, two, one]) == [{"label_id": x, "add": [one, two], "remove": []}]
    assert give(admin, x, [one]) == [] and give(admin, x, [], [two, ids[2]]) == [{"label_id": x, "add": [], "remove": [two]}]
    give(admin, x, [two])
    assert tiles(ola) == [(f"label:{x}", "Pierwszy taniec", 2)]
    assert {t["id"] for t in ola.get(f"/api/tracks?category=label:{x}").json()["items"]} == {one, two}
    for q in ('etykieta:"pierwszy taniec"', 'label:"PIERWSZY  TANIEC"'):
        assert ola.get("/api/tracks", params={"q": q}).json()["total"] == 2, q
    assert ola.get("/api/tracks", params={"q": '-etykieta:"pierwszy taniec"'}).json()["total"] == len(ids) - 2
    assert ola.get("/api/tracks", params={"q": "etykieta:pierwszy"}).json()["total"] == 0
    title = ola.get(f"/api/tracks/{one}").json()["title"]
    assert one in [t["id"] for t in ola.get("/api/tracks", params={"q": f'etykieta:"pierwszy taniec" tytuł:"{title}"'}).json()["items"]]
    assert ola.get(f"/api/tracks/{one}").json()["labels"] == [{"id": x, "name": "Pierwszy taniec"}] and ola.get(f"/api/tracks/{ids[2]}").json()["labels"] == []
    assert admin.post("/api/labels/of", json={"ids": [one, ids[2], one]}).json() == {"total": 2, "items": [{"id": x, "name": "Pierwszy taniec", "used": 1}]}
    for bad in ("label:0", "label:x", "label:", "label:99", "label:²"):
        assert ola.get("/api/tracks", params={"category": bad}).status_code == 422, bad
    give(admin, 99, [one], code=409); give(admin, x, [one, 10**9], code=409)


def test_live_list_follows_labels(admin, ola):
    one, two, *_ = all_ids(admin)
    x = new(admin, "Kolęda")
    give(admin, x, [one])
    lst = live(ola, category=f"label:{x}")
    assert lst["rule"]["category_name"] == "Kolęda" and lst["track_count"] == 1
    give(admin, x, [two])
    assert next(s for s in ola.get("/api/me/library").json()["lists"] if s["id"] == lst["id"])["track_count"] == 2      # menu nie trzyma starej liczby
    admin.delete(f"{URL}/{x}")
    assert titles(opened(ola, lst)) == []


def test_switched_off_label_is_nowhere(admin, ola, other):
    one, *_ = all_ids(admin)
    x = new(admin, "Tajna")
    give(admin, x, [one])
    lst = live(ola, category=f"label:{x}")
    assert admin.put("/api/settings/processing", json={"features": {"labels": False}}).json()["features"]["labels"] is False
    for c in (ola, other):
        assert tiles(c) == [] and c.get(f"/api/tracks/{one}").json()["labels"] == []
        assert c.get("/api/tracks", params={"q": "etykieta:tajna"}).json()["total"] == 0 and c.get(f"/api/tracks?category=label:{x}").status_code == 422
    assert opened(ola, lst)["items"] == [] and "Tajna" not in ola.get(f"/api/lists/{lst['id']}").text.replace(lst["name"], "")
    assert tiles(admin) == [(f"label:{x}", "Tajna", 1)] and give(admin, x, [], [one])
    admin.put("/api/settings/processing", json={"features": {"labels": True}})
    give(admin, x, [one])
    assert tiles(ola) == [(f"label:{x}", "Tajna", 1)]


def test_hidden_track_is_not_counted(admin, ola):
    one, *_ = all_ids(admin)
    x = new(admin, "Premiera")
    give(admin, x, [one])
    assert admin.post("/api/visibility", json={"ids": [one], "state": "hidden"}).status_code == 200
    assert tiles(ola) == [] and tiles(admin) == [(f"label:{x}", "Premiera", 1)]


def test_merged_copy_gives_its_labels(shop):  # noqa: F811
    a, b, _ = shop.ids
    x = new(shop, "Wesele")
    give(shop, x, [b])
    merge(shop, a, b)
    assert shop.get(f"/api/tracks/{a}").json()["labels"] == [{"id": x, "name": "Wesele"}] and tiles(shop)[0][2] == 1
    shop.delete(f"/api/settings/merges/{b}")
    assert query(shop, "SELECT track_id FROM track_labels") == [{"track_id": b}] or [tuple(r) for r in query(shop, "SELECT track_id FROM track_labels")] == [(b,)]


def test_returned_file_keeps_labels(admin):
    row = query(admin, "SELECT id, path FROM tracks ORDER BY id LIMIT 1")[0]
    x = new(admin, "Wesele")
    give(admin, x, [row["id"]])
    from pathlib import Path
    path = Path(row["path"]); away = path.with_suffix(".bak")
    path.rename(away); admin.app.state.scanner.scan_blocking()
    assert tiles(admin) == []
    away.rename(path); admin.app.state.scanner.scan_blocking()
    assert tiles(admin) == [(f"label:{x}", "Wesele", 1)]
