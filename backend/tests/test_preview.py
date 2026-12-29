"""Podgląd jako klient: ten sam widok, jaki ma prawdziwe konto, bez zapisu czegokolwiek i bez drogi na skróty do praw administratora."""
from __future__ import annotations

import sqlite3

import pytest
from melodex import db, preview
from test_access import ROUTES, all_routes, leaks, request, shop  # noqa: F401 — fixtures
from test_accounts import ADMIN, OLA, admin, make_user, me, other, sign_in  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures

URL = "/api/preview"
WHO = {"guest": "guest", "demo": "user", "full": "full"}


def start(c, kind, code=204, **more):
    r = c.put(URL, json={"kind": kind, **more})
    assert r.status_code == code, r.text


def dump(c) -> dict[str, list]:
    """Cała baza poza sesjami i tonacjami policzonymi z plików, które nie mówią nic o osobie."""
    with db.closing(sqlite3.connect(c.app_settings.db_path)) as conn:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND sql NOT LIKE '%VIRTUAL%'")]
        return {n: conn.execute(f'SELECT * FROM "{n}"').fetchall() for n in names if n not in ("sessions", "track_keys")}


def same_as(kind, fake, real):
    a, b = me(fake), me(real)
    assert a.pop("preview") == {"kind": kind, "group": None}
    if kind == "guest":
        assert a == b
        return
    own = {"id", "name", "email", "created_at"}
    assert {k: v for k, v in a["user"].items() if k not in own} == {k: v for k, v in b["user"].items() if k not in own}
    assert a["user"]["id"] == preview.NOBODY
    assert {k: v for k, v in a.items() if k != "user"} == {k: v for k, v in b.items() if k != "user"}


@pytest.mark.parametrize("kind", list(WHO))
def test_every_get_answers_like_for_a_real_client(shop, kind):
    real = other(shop) if kind == "guest" else make_user(shop, can_download=kind == "full")
    start(shop, kind)
    same_as(kind, shop, real)
    tid, seen = shop.track["id"], 0
    for method, path in all_routes(shop.app):
        if method != "GET" or "openapi" in path or "docs" in path or path == URL:
            continue
        a, b = request(shop, method, path, tid), request(real, method, path, tid)
        assert a.status_code == b.status_code, (path, a.status_code, b.status_code, a.text[:200])
        assert a.status_code < 500 and (kind == "full" or not leaks(shop, a.content)), path
        seen += a.status_code == 200
    assert seen > 15


@pytest.mark.parametrize("kind", list(WHO))
def test_nothing_is_saved(shop, kind):
    tid = shop.track["id"]
    start(shop, kind)
    before = dump(shop)
    for method, path in all_routes(shop.app):
        if (method, path) in preview.WORKS and ("logout" in path or path == URL):
            continue
        if method == "GET" and "docs" in path:
            continue
        r = request(shop, method, path, tid)
        assert r.status_code < 500, (method, path, r.text[:200])
        if method == "GET" or (method, path) in preview.WORKS:
            continue
        if (method, path) in preview.QUIET:
            assert r.status_code == 204 and not r.content, (method, path)
        else:
            assert r.status_code == 403 and r.json()["detail"], (method, path, r.text)
    shop.delete(URL)
    after = dump(shop)
    changed = {n for n in before if before[n] != after[n]}
    assert not changed, {n: [x for x in after[n] if x not in before[n]][:3] for n in changed}
    assert me(shop)["user"]["role"] == "admin" and "preview" not in me(shop)


def test_downloads_work_and_are_not_counted(shop):
    tid = shop.track["id"]
    start(shop, "full")
    before = dump(shop)
    assert shop.get(f"/api/tracks/{tid}/download").content == shop.whole
    assert shop.post("/api/download/zip", json={"ids": [tid]}).content[:2] == b"PK"
    assert dump(shop) == before


def test_group_gives_its_rule_and_its_tracks(shop):
    group = shop.post("/api/settings/groups", json={"name": "Szkoły", "can_download": True, "download_limit": {"count": 2, "period": "day"}, "visible": True})
    assert group.status_code in (200, 201), group.text
    gid, tid = group.json()["items"][0]["id"], shop.track["id"]
    r = shop.post("/api/visibility", json={"ids": [tid], "state": "groups", "groups": [gid]})
    assert r.status_code == 200, r.text
    sees = lambda: tid in [t["id"] for t in tracks(shop, limit=100)["items"]]  # noqa: E731
    assert sees()
    for kind in WHO:
        start(shop, kind)
        assert not sees() and shop.get(f"/api/tracks/{tid}").status_code == 404
    start(shop, "group", group_id=gid)
    mine = me(shop)
    assert sees() and mine["access"] == "full" and mine["quota"]["left"] == 2 and mine["group"] == "Szkoły"
    assert mine["preview"] == {"kind": "group", "group": {"id": gid, "name": "Szkoły"}}
    assert shop.get(URL).json()["groups"][0]["name"] == "Szkoły" and shop.get("/api/settings/groups").status_code == 403
    for _ in range(3):   # limit widać, ale próbne pobrania go nie zużywają
        assert shop.get(f"/api/tracks/{tid}/download").status_code == 200
    assert me(shop)["quota"]["left"] == 2
    shop.delete(URL)
    assert sees()
    start(shop, "group", group_id=gid)
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        conn.execute("DELETE FROM account_groups WHERE id = ?", (gid,))
    assert me(shop)["preview"] == {"kind": "group", "group": None} and me(shop)["access"] == "demo"
    assert shop.delete(URL).status_code == 204


def test_only_admin_and_only_this_session(shop):
    user, guest, phone = make_user(shop), other(shop), other(shop)
    assert sign_in(phone, ADMIN).status_code == 200
    for c, code in ((user, 403), (guest, 401)):
        assert c.put(URL, json={"kind": "full"}).status_code == code and c.delete(URL).status_code == code
    for bad in ({}, {"kind": "admin"}, {"kind": "group"}, {"kind": "demo", "group_id": 1}, {"kind": "demo", "user_id": 1}):
        assert shop.put(URL, json=bad).status_code == 422, bad
    start(shop, "group", 404, group_id=999)
    start(shop, "guest")
    assert shop.get("/api/settings").status_code == 401 and me(phone)["user"]["role"] == "admin" and phone.get("/api/settings").status_code == 200
    assert "podgląd" in shop.put("/api/settings/helpers", json={"on": False}).json()["detail"]
    assert shop.post("/api/auth/login", json={"email": OLA["email"], "password": OLA["password"]}).status_code == 403
    start(shop, "demo")
    assert shop.get("/api/settings").status_code == 403
    assert shop.post("/api/auth/logout").status_code == 204 and me(shop)["user"] is None and "preview" not in me(shop)
    sign_in(shop, ADMIN)
    assert me(shop)["user"]["role"] == "admin"


def test_demoted_admin_keeps_no_preview(shop):
    second = make_user(shop, role="admin")
    start(second, "full")
    assert me(second)["access"] == "full"
    assert shop.patch(f"/api/users/{second.user['id']}", json={"role": "user"}).status_code == 200
    assert "preview" not in me(second) and me(second)["access"] == "demo"
    assert second.get("/api/settings").status_code == 403
