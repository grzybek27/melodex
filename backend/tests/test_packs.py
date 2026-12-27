"""Paczki utworów: szkice, kolejność, znikające pliki, okładki, włącznik, półka na stronie głównej i kopia zapasowa."""
from __future__ import annotations

import io
import os
import time
import zipfile

from PIL import Image

from melodex import db, edits, home, packs
from test_accounts import ADMIN, admin, make_user, other, query, sign_in  # noqa: F401 — fixtures
from test_api import by_title, client, library, tracks  # noqa: F401 — fixtures
from test_backup import altered, boss, database, folder, forge, make, reboot, restore, upload  # noqa: F401 — fixtures
from test_home import layout

SET = "/api/settings/packs"


def picture(color="red", size=(60, 40)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


def ids(c) -> list[int]:
    return [t["id"] for t in tracks(c)["items"]]


def new(c, name="Wesele", track_ids=(), visible=True, **more) -> dict:
    r = c.post("/api/packs", json={"name": name, "track_ids": list(track_ids), **more})
    assert r.status_code == 201, r.text
    assert r.json()["visible"] is False   # zawsze zaczyna jako szkic
    return c.patch(f"/api/packs/{r.json()['id']}", json={"visible": True}).json() if visible else r.json()


def order(pack) -> list[int]:
    return [i["track"]["id"] for i in pack["items"] if i["track"]]


def test_draft_exists_only_for_the_administrator(admin):
    guest, ola = other(admin), make_user(admin)
    t = ids(admin)[:3]
    p = new(admin, "  Wesele ", t[::-1], visible=False, description=" Na salę\r\ni w plener ")
    url = f"/api/packs/{p['id']}"
    assert (p["name"], p["description"], order(p), p["track_count"], p["missing"], p["cover_url"]) == ("Wesele", "Na salę\ni w plener", t[::-1], 3, 0, None)
    assert p["total_duration"] > 0 and admin.get(url).status_code == 200
    for c in (guest, ola):
        assert c.get(url).status_code == c.get(f"{url}/cover").status_code == c.get("/api/packs/999").status_code == 404
        assert c.get(url).json() == c.get("/api/packs/999").json()   # szkicu nie da się odróżnić od braku paczki
        assert c.get("/api/packs").json() == {"items": []}
    assert admin.patch(url, json={"visible": True}).json()["visible"] is True
    for c in (guest, ola):
        assert order(c.get(url).json()) == t[::-1] and [x["name"] for x in c.get("/api/packs").json()["items"]] == ["Wesele"]
    assert "path" not in guest.get(url).json()["items"][0]["track"]


def test_only_the_administrator_changes_packs(admin):
    p, t = new(admin, track_ids=ids(admin)[:2]), ids(admin)[2]
    url, item = f"/api/packs/{p['id']}", p["items"][0]["item_id"]
    for c, code in ((other(admin), 401), (make_user(admin, can_download=True), 403)):
        for method, path, body in (("POST", "/api/packs", {"name": "Moja"}), ("PATCH", url, {"name": "Moja"}), ("DELETE", url, None), ("POST", f"{url}/items", {"track_ids": [t]}),
                                   ("DELETE", f"{url}/items", {"item_ids": [item]}), ("PUT", f"{url}/order", {"item_ids": [item]}), ("PUT", f"{SET}/order", {"ids": [p["id"]]}),
                                   ("PUT", SET, {"on": False}), ("GET", SET, None)):
            assert c.request(method, path, json=body).status_code == code, (method, path)
        assert c.put(f"{url}/cover", content=picture()).status_code == code and c.delete(f"{url}/cover").status_code == code
    assert admin.get(url).json() == p


def test_contents_and_order(admin):
    a, b, c, *_ = ids(admin)
    p = new(admin, track_ids=[a, b, a])
    url = f"/api/packs/{p['id']}"
    r = admin.post(f"{url}/items", json={"track_ids": [b, c, 99999]}).json()
    assert r["added"] == 1 and order(r["pack"]) == [a, b, c]
    rows = [i["item_id"] for i in r["pack"]["items"]]
    assert order(admin.put(f"{url}/order", json={"item_ids": rows[::-1]}).json()) == [c, b, a]
    assert order(other(admin).get(url).json()) == [c, b, a]
    assert admin.put(f"{url}/order", json={"item_ids": rows[:2]}).status_code == 409
    assert order(admin.request("DELETE", f"{url}/items", json={"item_ids": [rows[1], 99999]}).json()) == [c, a]
    for bad in ({"name": " "}, {"name": "x" * 81}, {"description": "x" * 501}, {"name": "a\x07"}, {"visible": "tak"}, {"obce": 1}):
        assert admin.patch(url, json=bad).status_code == 422, bad
    assert admin.delete(url).status_code == 204 and admin.get(url).status_code == 404
    assert query(admin, "SELECT COUNT(*) FROM pack_items")[0][0] == 0 and admin.patch(url, json={"name": "x"}).status_code == 404


def test_empty_pack_cannot_be_shown_and_size_is_limited(admin, monkeypatch):
    p, t = new(admin, visible=False), ids(admin)
    url = f"/api/packs/{p['id']}"
    r = admin.patch(url, json={"visible": True, "name": "Inna"})
    assert r.status_code == 422 and "choć jeden" in r.json()["detail"] and admin.get(url).json()["name"] == "Wesele"
    monkeypatch.setattr(packs, "MAX_ITEMS", 2)
    assert admin.post(f"{url}/items", json={"track_ids": t[:3]}).status_code == 422 and admin.get(url).json()["items"] == []
    assert admin.post("/api/packs", json={"name": "Za duża", "track_ids": t[:3]}).status_code == 422
    monkeypatch.setattr(packs, "MAX_PACKS", 1)
    assert admin.post("/api/packs", json={"name": "Druga"}).status_code == 422 and len(admin.get(SET).json()["items"]) == 1


def test_pack_fits_in_one_archive():
    from melodex import main
    assert packs.MAX_ITEMS == main.ZIP_MAX


def test_order_of_packs(admin):
    t = ids(admin)[:1]
    a, b, c = (new(admin, n, t)["id"] for n in "ABC")
    names = lambda c: [p["name"] for p in c.get("/api/packs").json()["items"]]  # noqa: E731
    assert names(other(admin)) == ["C", "B", "A"]   # nowa staje na początku
    assert [p["id"] for p in admin.put(f"{SET}/order", json={"ids": [b, a, c]}).json()["items"]] == [b, a, c]
    assert names(other(admin)) == ["B", "A", "C"]
    assert admin.put(f"{SET}/order", json={"ids": [b, a]}).status_code == 409 and admin.put(f"{SET}/order", json={"ids": [a, a, b]}).status_code == 409


def test_missing_file_comes_back_to_its_place(admin):
    t = by_title(admin, "Boten Anna")
    others = [i for i in ids(admin) if i != t["id"]][:2]
    p = new(admin, track_ids=[others[0], t["id"], others[1]])
    lonely = new(admin, "Jeden utwór", [t["id"]])
    url, path = f"/api/packs/{p['id']}", query(admin, "SELECT path FROM tracks WHERE id = ?", t["id"])[0][0]
    aside, guest = f"{path}.bak", other(admin)
    os.rename(path, aside)
    admin.app.state.scanner.scan_blocking()
    seen = guest.get(url).json()
    assert order(seen) == others and len(seen["items"]) == 2 and seen["track_count"] == 2
    mine = admin.get(url).json()
    assert [bool(i["track"]) for i in mine["items"]] == [True, False, True] and mine["items"][1]["title"] == "Boten Anna" and mine["missing"] == 1
    assert [x["id"] for x in guest.get("/api/packs").json()["items"]] == [p["id"]]   # paczka bez żadnego pliku nie stoi pusta na liście
    assert guest.get(f"/api/packs/{lonely['id']}").json()["items"] == []
    os.rename(aside, path)
    admin.app.state.scanner.scan_blocking()
    assert order(guest.get(url).json()) == [others[0], t["id"], others[1]] and len(guest.get("/api/packs").json()["items"]) == 2


def test_cover(admin):
    guest, p = other(admin), new(admin, track_ids=ids(admin)[:2])
    url, folder_ = f"/api/packs/{p['id']}", admin.app_settings.cover_edits
    for bad in (b"to nie obraz", b"<svg xmlns='http://www.w3.org/2000/svg'><script/></svg>", b""):
        assert admin.put(f"{url}/cover", content=bad).status_code == 422
    assert admin.put(f"{url}/cover", content=b"x" * (edits.COVER_BYTES + 1)).status_code == 413 and admin.put("/api/packs/999/cover", content=picture()).status_code == 404
    assert not folder_.exists() or not list(folder_.iterdir())
    first = admin.put(f"{url}/cover", content=picture()).json()["cover_url"]
    r = guest.get(first)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and "immutable" in r.headers["cache-control"] and r.headers["x-content-type-options"] == "nosniff"
    assert guest.get(f"{url}/cover").headers["cache-control"] == "no-cache"
    second = admin.put(f"{url}/cover", content=picture("blue")).json()["cover_url"]
    assert second != first and guest.get(second).content != r.content and len(list(folder_.iterdir())) == 1
    # Sprzątanie po skanie zna okładki paczek, a cudzych plików nie zostawia.
    kept, stray = next(folder_.iterdir()), folder_ / f"1-{'0' * 16}.jpg"
    stray.write_bytes(b"x")
    for f in (kept, stray):
        os.utime(f, (time.time() - 9999,) * 2)
    admin.app.state.sweep_covers()
    assert kept.exists() and not stray.exists()
    kept.rename(stray)   # zgubiony plik: wraca mozaika
    assert guest.get(url).json()["cover_url"] is None and guest.get(second).status_code == 404
    stray.rename(kept)
    assert admin.delete(f"{url}/cover").json()["cover_url"] is None and not kept.exists() and guest.get(second).status_code == 404
    admin.put(f"{url}/cover", content=picture())
    assert admin.delete(url).status_code == 204 and list(folder_.iterdir()) == []


def test_switch_hides_everything_and_loses_nothing(admin):
    guest, p = other(admin), new(admin, track_ids=ids(admin)[:2])
    url = f"/api/packs/{p['id']}"
    assert admin.get(SET).json()["on"] is True and admin.put(SET, json={"on": "nie"}).status_code == 422
    assert admin.put(SET, json={"on": False}).json()["on"] is False
    assert guest.get(url).status_code == 404 and guest.get("/api/packs").json() == {"items": []} == admin.get("/api/packs").json()
    assert "packs" not in guest.get("/api/home").json()["sections"]
    mine = admin.get(url).json()
    assert mine["on"] is False and mine["visible"] is True and len(mine["items"]) == 2
    admin.put(SET, json={"on": True})
    assert guest.get(url).json()["items"] == p["items"] and "packs" in guest.get("/api/home").json()["sections"]


def test_home_shelf(admin):
    guest, ola = other(admin), make_user(admin)
    before = guest.get("/api/home").json()
    assert "packs" not in before["sections"] and before["packs"] is None and "packs" not in [s["id"] for s in ola.get("/api/me/prefs").json()["sections"]]
    new(admin, "Szkic", ids(admin)[:1], visible=False)
    assert guest.get("/api/home").json() == before
    p = new(admin, track_ids=ids(admin)[:2])
    now = guest.get("/api/home").json()
    assert [s for s in now["sections"] if s != "packs"] == before["sections"] and now["sections"].index("packs") == 1
    assert [x["id"] for x in now["packs"]] == [p["id"]]
    # Klient może ją schować u siebie, a administrator w całym sklepie.
    mine = ola.get("/api/me/prefs").json()["sections"]
    assert ola.put("/api/me/prefs", json={"sections": [{**s, "on": s["on"] and s["id"] != "packs"} for s in mine]}).status_code == 200
    assert ola.get("/api/home").json()["packs"] is None and guest.get("/api/home").json()["packs"]
    admin.put("/api/settings/home", json=layout("new"))
    assert guest.get("/api/home").json()["packs"] is None and guest.get("/api/packs").json()["items"]
    assert "packs" in home.SECTIONS


def test_download_goes_through_the_usual_limit(admin):
    # Czwarty utwór w bibliotece testowej to dowiązanie poza folder, którego serwer nie wydaje nikomu.
    pack_ids = order(new(admin, track_ids=[by_title(admin, t)["id"] for t in ("Boten Anna", "Życie Nie Rozpieszcza", "01 Utwór bezimienny")]))
    guest, ola = other(admin), make_user(admin)
    marek = make_user(admin, {"email": "marek@example.com", "name": "Marek", "password": "haslo-marek"}, can_download=True, download_limit={"count": 2, "period": "day"})
    for c in (guest, ola):
        assert c.post("/api/download/zip", json={"ids": pack_ids}).status_code == 403
    assert marek.post("/api/download/zip", json={"ids": pack_ids}).status_code == 429
    assert len(zipfile.ZipFile(io.BytesIO(admin.post("/api/download/zip", json={"ids": pack_ids}).content)).namelist()) == 3


def test_backup_keeps_packs_with_covers(boss, tmp_path):
    p = new(boss, track_ids=ids(boss)[:2])
    url, covers = f"/api/packs/{p['id']}", boss.app_settings.cover_edits
    boss.put(f"{url}/cover", content=picture())
    kept = next(covers.iterdir())
    content, name = kept.read_bytes(), make(boss)
    with zipfile.ZipFile(folder(boss) / name) as z:
        assert set(z.namelist()) == {"manifest.json", "melodex.db", f"covers/{kept.name}"}
    raw = database((folder(boss) / name).read_bytes())
    assert boss.delete(url).status_code == 204 and not kept.exists()
    assert restore(boss, name).status_code == 202
    x = reboot(boss)
    assert kept.read_bytes() == content and sign_in(x, ADMIN).status_code == 200
    back = other(x).get(url).json()
    assert order(back) == order(p) and other(x).get(back["cover_url"]).status_code == 200
    # Nazwa okładki z kopii staje się ścieżką, więc obca jest odrzucana; kopia sprzed paczek wchodzi normalnie.
    evil = altered(tmp_path, raw, "UPDATE packs SET cover = '../../cache/x'")
    upload(x, forge(evil))
    assert restore(x, "upload").status_code == 422 or reboot(x).get(url).json()["cover_url"] == back["cover_url"]
    old = altered(tmp_path, raw, "DROP TABLE pack_items", "DROP TABLE packs", "DROP TABLE pages", "PRAGMA user_version = 22")
    assert upload(x, forge(old, manifest={"schema": 22})).status_code == 200 and restore(x, "upload").status_code == 202
    y = reboot(x)
    assert query(y, "PRAGMA user_version")[0][0] == db.SCHEMA_VERSION and other(y).get("/api/packs").json() == {"items": []}
