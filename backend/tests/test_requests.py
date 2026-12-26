"""Zgłoszenia brakujących utworów: głosy zamiast duplikatów, limity, statusy, łączenie i popyt na wykonawców."""
from __future__ import annotations

import sqlite3

import pytest

from melodex import db, requests, search
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_lists import ids, ola  # noqa: F401 — fixtures
from test_panel import EWA

SONG = {"title": "Zażółć gęślą jaźń", "artist": "Kapela Żółw"}


@pytest.fixture()
def ewa(admin):
    return make_user(admin, EWA)


def ask(c, title=SONG["title"], artist=SONG["artist"], **more):
    r = c.post("/api/requests", json={"title": title, "artist": artist, **more})
    assert r.status_code in (200, 201), r.text
    return r.json()


def page(c, **params):
    r = c.get("/api/requests", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_same_song_gets_a_vote(admin, ola, ewa):
    r = ola.post("/api/requests", json={**SONG, "note": " wersja\r\nakustyczna "})
    assert r.status_code == 201 and r.headers["cache-control"] == "no-store"
    first = r.json()
    assert {k: first[k] for k in ("title", "artist", "status", "votes", "voted", "track", "reply", "created")} == {
        **SONG, "status": "new", "votes": 1, "voted": True, "track": None, "reply": None, "created": True}
    same = ewa.post("/api/requests", json={"title": "zazolc  GESLA jazn!", "artist": "kapela zolw feat. Ktoś"})
    assert same.status_code == 200 and same.json()["id"] == first["id"] and same.json()["votes"] == 2 and not same.json()["created"]
    assert ask(ola)["votes"] == 2  # jeden głos na konto
    assert ola.get("/api/me/requests").json()["items"][0]["note"] == "wersja\nakustyczna"  # puste zgłoszenie nie kasuje uwagi
    assert ask(ola, artist="")["id"] != first["id"]
    assert ask(ola, "???")["id"] != ask(ola, "!!!")["id"]


def test_votes(admin, ola, ewa):
    r = ask(ola)
    url = f"/api/requests/{r['id']}/vote"
    assert ewa.put(url).status_code == 204 == ewa.put(url).status_code
    assert page(admin)["items"][0]["votes"] == 2
    assert ola.delete(url).status_code == 204 == ola.delete(url).status_code
    assert ola.get("/api/me/requests").json() == {"items": []} and page(admin)["items"][0]["votes"] == 1
    ewa.delete(url)
    assert page(admin)["total"] == 0 and ola.get("/api/requests/matches", params=SONG).json() == {"items": []}  # nikt nie czeka
    assert ask(ola)["id"] == r["id"]
    assert ola.put("/api/requests/9999/vote").status_code == 404


def test_blocked_and_deleted_accounts_do_not_count(admin, ola, ewa):
    ask(ola), ask(ewa)
    url = f"/api/users/{ewa.user['id']}"
    admin.patch(url, json={"blocked": True})
    item = page(admin)["items"][0]
    assert item["votes"] == 1 and [v["name"] for v in item["voters"]] == ["Ola"]
    assert admin.get("/api/requests/artists").json()["items"][0]["people"] == 1
    assert admin.delete(url).status_code == 204
    assert query(admin, "SELECT COUNT(*) FROM request_votes")[0][0] == 1


def test_validation(admin, ola):
    for bad in ({}, {"title": "  "}, {"title": "x" * 201}, {"title": "a\u202eb"}, {"title": "a", "artist": "x" * 201},
                {"title": "a", "note": "x" * 501}, {"title": "a", "note": "a\u0000b"}):
        assert ola.post("/api/requests", json=bad).status_code == 422, bad
    assert query(admin, "SELECT COUNT(*) FROM requests")[0][0] == 0


def test_only_signed_in(admin, ola):
    r, guest = ask(ola), other(admin)
    url = f"/api/requests/{r['id']}"
    for method, path, body in (("post", "/api/requests", SONG), ("put", f"{url}/vote", None), ("delete", f"{url}/vote", None),
                               ("get", "/api/requests/matches", None), ("get", "/api/me/requests", None)):
        assert guest.request(method, path, json=body).status_code == 401, path
    for method, path, body in (("get", "/api/requests", None), ("get", "/api/requests/artists", None), ("patch", url, {"status": "talks"}),
                               ("post", f"{url}/merge", {"into": 1}), ("delete", url, None)):
        assert guest.request(method, path, json=body).status_code == 401 and ola.request(method, path, json=body).status_code == 403, path


def test_limits(admin, ola, monkeypatch):
    monkeypatch.setattr(requests, "MAX_VOTES", 2)
    a = ask(ola, "Pierwszy")
    ask(ola, "Drugi")
    r = ola.post("/api/requests", json={"title": "Trzeci"})
    assert r.status_code == 422 and "najwyżej 2" in r.json()["detail"]
    assert query(admin, "SELECT COUNT(*) FROM requests")[0][0] == 2  # odrzucone nic nie zostawia
    ask(ola, "Pierwszy")
    ola.delete(f"/api/requests/{a['id']}/vote")
    ask(ola, "Trzeci")
    codes = [ola.post("/api/requests", json={**SONG, "title": "Trzeci"}).status_code for _ in range(6)]
    assert codes == [200] * 5 + [429]


def test_matches(admin, ola, ewa):
    ask(ola, "Nocny pociąg", "Kapela"), ask(ola, "Nocny pociąg (Live)", "Inni"), ask(ola, "Zupełnie co innego", "Kapela")
    find = lambda **q: [(i["title"], i["voted"]) for i in ewa.get("/api/requests/matches", params=q).json()["items"]]  # noqa: E731
    assert find(title="nocny pociag", artist="kapela") == [("Nocny pociąg", False), ("Nocny pociąg (Live)", False)]
    assert find(title="nocny pociag", artist="inni")[0][0] == "Nocny pociąg (Live)"
    assert find(title="pociąg")[0][0].startswith("Nocny") and find(title="") == [] == find(title="brak")
    bad = page(admin, q="live")["items"][0]
    admin.patch(f"/api/requests/{bad['id']}", json={"status": "rejected"})
    assert find(title="nocny pociag") == [("Nocny pociąg", False)]


def test_admin_list(admin, ola, ewa):
    ask(ola, "A", "Kapela", note="proszę"), ask(ola, "B", "Kapela feat. X"), ask(ewa, "B", "Kapela"), ask(ewa, "C", "Żółw")
    got = page(admin)
    assert [i["title"] for i in got["items"]] == ["B", "C", "A"] and got["counts"] == {"new": 3, "talks": 0, "added": 0, "rejected": 0}
    assert got["items"][2]["voters"][0]["note"] == "proszę" and got["items"][2]["voters"][0]["name"] == "Ola"
    assert [i["title"] for i in page(admin, sort="newest", limit=1, offset=1)["items"]] == ["B"]
    assert [i["title"] for i in page(admin, q="zolw")["items"]] == ["C"]
    c = got["items"][1]["id"]
    assert admin.patch(f"/api/requests/{c}", json={"status": "talks", "reply": " Rozmawiamy "}).status_code == 204
    assert page(admin, status="talks")["total"] == 1 and page(admin, status="new")["total"] == 2
    mine = ewa.get("/api/me/requests").json()["items"]
    assert {i["title"]: (i["status"], i["reply"]) for i in mine} == {"B": ("new", None), "C": ("talks", "Rozmawiamy")}
    assert admin.get("/api/requests/artists").json()["items"] == [
        {"artist": "Kapela", "people": 2, "requests": 2}, {"artist": "Żółw", "people": 1, "requests": 1}]
    admin.patch(f"/api/requests/{c}", json={"status": "rejected"})
    assert len(admin.get("/api/requests/artists").json()["items"]) == 1
    assert admin.get("/api/requests", params={"status": "inny"}).status_code == 422
    assert admin.delete(f"/api/requests/{c}").status_code == 204 and page(admin)["total"] == 2


def test_added_track(admin, ola, ewa, ids):
    song = admin.get(f"/api/tracks/{ids[0]}").json()
    r = ask(ola, song["title"], song["artist"])
    url = f"/api/requests/{r['id']}"
    assert page(admin)["items"][0]["candidate"]["title"] == song["title"]
    assert admin.patch(url, json={"status": "added", "track_id": 99999}).status_code == 404
    assert admin.patch(url, json={"status": "added", "track_id": ids[0]}).status_code == 204
    assert ola.get("/api/me/requests").json()["items"][0]["track"] == {"id": ids[0], "title": song["title"], "artist": song["artist"]}
    assert ewa.post("/api/requests", json={"title": song["title"], "artist": song["artist"]}).status_code == 409 == ewa.put(f"{url}/vote").status_code
    assert admin.patch(url, json={"reply": "Jest!"}).status_code == 204 and page(admin)["items"][0]["track"]["id"] == ids[0]
    admin.patch(url, json={"status": "new"})
    assert page(admin)["items"][0]["track"] is None and ask(ewa, song["title"], song["artist"])["votes"] == 2


def test_rename_and_merge(admin, ola, ewa):
    a, b = ask(ola, "Pociag nocny", "Kapela", note="z płyty"), ask(ewa, "Nocny pociąg", "Kapela")
    ask(ola, "Nocny pociąg", "Kapela")
    url = f"/api/requests/{a['id']}"
    assert admin.patch(url, json={"title": "Nocny Pociąg"}).status_code == 409
    assert admin.patch(url, json={"title": ""}).status_code == 422 and admin.patch(url, json={"votes": 9}).status_code == 422
    assert admin.patch(url, json={"title": "Pociąg nocny"}).status_code == 204
    assert admin.post(f"{url}/merge", json={"into": a["id"]}).status_code == 404 == admin.post(f"{url}/merge", json={"into": 999}).status_code
    assert admin.post(f"{url}/merge", json={"into": b["id"]}).status_code == 204
    got = page(admin)
    assert got["total"] == 1 and got["items"][0]["id"] == b["id"] and got["items"][0]["votes"] == 2
    assert {v["name"]: v["note"] for v in got["items"][0]["voters"]} == {"Ewa": None, "Ola": "z płyty"}
    assert admin.patch(url, json={"status": "new"}).status_code == 404


def test_switch(admin, ola):
    r = ask(ola)
    assert "requests" in me(ola)["features"]
    assert admin.put("/api/settings/accounts", json={"requests": False}).json()["requests"] is False
    assert "requests" not in me(ola)["features"]
    assert ola.post("/api/requests", json=SONG).status_code == 403 == ola.get("/api/requests/matches", params=SONG).status_code
    assert ola.put(f"/api/requests/{r['id']}/vote").status_code == 403
    assert page(admin)["total"] == 1 and len(ola.get("/api/me/requests").json()["items"]) == 1  # zebrane zostają
    assert ola.delete(f"/api/requests/{r['id']}/vote").status_code == 204


def test_migration_from_v10(admin, ola):
    path = admin.app_settings.db_path
    with db.closing(sqlite3.connect(path)) as conn:
        users = conn.execute("SELECT * FROM users ORDER BY id").fetchall()
        conn.executescript("DROP TABLE request_votes; DROP TABLE requests; PRAGMA user_version = 10;")
        db.init(path)
        db.init(path)
        assert conn.execute("SELECT * FROM users ORDER BY id").fetchall() == users
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert ask(ola)["votes"] == 1


def test_news(admin, ola, ewa, ids):
    news = lambda c: me(c)["news"]["requests"]  # noqa: E731
    r = ask(ola, "Pierwszy")
    ask(admin, "Pierwszy"), ask(ewa, "Drugi")
    url = f"/api/requests/{r['id']}"
    admin.patch(url, json={"title": "Pierwszy!"}), admin.patch(url, json={"status": "new"})
    assert news(ola) == 0  # poprawka nazwy i zapis bez zmian to nie nowość
    admin.patch(url, json={"status": "added", "track_id": ids[0]})
    assert (news(ola), news(ewa), news(admin)) == (1, 0, 0)  # administrator wie, co sam wpisał
    assert ola.get("/api/me/requests").json()["items"][0]["news"] is True and news(ola) == 1
    assert ola.post("/api/me/requests/seen").status_code == 204 and news(ola) == 0
    assert ola.get("/api/me/requests").json()["items"][0]["news"] is False
    admin.patch(url, json={"reply": "Jest!"})
    other_ = next(i for i in page(admin)["items"] if i["title"] == "Drugi")["id"]
    admin.post(f"{url}/merge", json={"into": other_})
    assert news(ola) == 1  # połączenie nie gubi nowości
    assert "news" not in me(other(admin)) and other(admin).post("/api/me/requests/seen").status_code == 401


def test_news_from_followed(admin, ola, ids):
    artist = admin.get(f"/api/tracks/{ids[0]}").json()["main_artist"]
    assert me(ola)["news"] == {"followed": 0, "requests": 0}
    ola.put("/api/me/following", params={"artist": artist})
    assert me(ola)["news"]["followed"] == 0
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        conn.execute("UPDATE follows SET seen = '2000-01-01T00:00:00Z', since = '2000-01-01T00:00:00Z'")
    expected = sum(a["new_count"] for a in ola.get("/api/me/following").json()["items"])
    assert expected > 0 and me(ola)["news"]["followed"] == expected
    ola.post("/api/me/following/seen")
    assert me(ola)["news"]["followed"] == 0


def test_migration_from_v11(admin, ola):
    path = admin.app_settings.db_path
    ask(ola, note="z albumu")
    with db.closing(sqlite3.connect(path)) as conn:
        conn.executescript("ALTER TABLE request_votes DROP COLUMN news; PRAGMA user_version = 11;")
        before = conn.execute("SELECT request_id, user_id, note, created_at FROM request_votes").fetchall()
        db.init(path)
        db.init(path)
        assert conn.execute("SELECT request_id, user_id, note, created_at FROM request_votes").fetchall() == before
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert me(ola)["news"]["requests"] == 0


def test_suggest(admin):
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        for i, (artist, title) in enumerate((("Dawid Podsiadło", "Małomiasteczkowy"), ("Coldplay", "Yellow"), ("Coldplay", "Clocks"))):
            conn.execute("INSERT INTO tracks(id, path, mtime, size, title, artist, main_artist, format, sort_title, sort_artist, added_at) "
                         "VALUES(?, ?, 0, 0, ?, ?, ?, 'mp3', ?, ?, '2026-01-01T00:00:00Z')", (9000 + i, f"/x/{i}.mp3", title, artist, artist, title, artist))
        search.rebuild(conn)
    get = lambda q: admin.get("/api/suggest", params={"q": q}).json()["suggestion"]  # noqa: E731
    assert get("coldpaly") == {"q": "coldplay", "total": 2} and get("Cooldplay yelow") == {"q": "coldplay yellow", "total": 1}
    assert get("dawid podsiadlo malomiasteczkwy")["total"] == 1
    assert get("coldplay qqqqqq") == {"q": "coldplay", "total": 2}  # nieznane słowo odpada, znane zostaje
    for q in ("", "qqqqqq", "coldplay", "xyz", "wykonawca:coldpaly", '"coldpaly"', "-coldpaly", "???"):
        assert get(q) is None, q
