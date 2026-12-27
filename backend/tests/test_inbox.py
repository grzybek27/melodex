"""Powiadomienia pod dzwonkiem: skąd się biorą, zgodność z licznikami w „Mojej muzyce”, brak powtórek, wybory klienta i włączniki."""
from __future__ import annotations

from datetime import timedelta

import pytest

from melodex import access, accounts, db, inbox
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library  # noqa: F401 — fixtures
from test_lists import ola  # noqa: F401 — fixtures
from test_panel import EWA, add_tracks, run
from test_requests import ask

URL, CHOICES, SET = "/api/me/inbox", "/api/me/inbox/settings", "/api/settings/inbox"


def box(c) -> dict:
    r = c.get(URL)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
    assert r.json()["unread"] == sum(not i["read"] for i in r.json()["items"]) == me(c)["inbox"]["unread"]
    return r.json()


def kinds(c) -> list[tuple]:
    return [(i["kind"], i["read"]) for i in box(c)["items"]]


def read(c, entry_id=None):
    r = c.post(f"{URL}/read", json={} if entry_id is None else {"id": entry_id})
    assert r.status_code == 200, r.text
    return r.json()


def put(c, user_id, kind="access_reply", data=None, key=None) -> bool:
    with db.closing(db.connect(c.app_settings.db_path)) as conn, db.transaction(conn):
        return inbox.add(conn, user_id, kind, data or {"ok": True}, key)


@pytest.fixture()
def band(admin, ola):
    """Ola obserwuje Kapelę i Drugich, a potem przybywają trzy utwory."""
    run(admin, "DELETE FROM tracks")
    add_tracks(admin, [("stary", "Kapela", "Rock", 0), ("stary2", "Drudzy", "Rock", 0)])
    for artist in ("Kapela", "Drudzy"):
        assert ola.put("/api/me/following", json={"artist": artist}).status_code in (200, 204)
    run(admin, "UPDATE tracks SET added_at = '2020-01-01T00:00:00Z'")
    run(admin, "UPDATE follows SET since = ?1, seen = ?1", ago(3600))
    add_tracks(admin, [("n1", "Kapela", "Rock", 0), ("n2", "Kapela", "Rock", 0), ("n3", "Drudzy", "Rock", 0)])
    run(admin, "UPDATE tracks SET added_at = ? WHERE title IN ('n1', 'n2')", ago(600))
    run(admin, "UPDATE tracks SET added_at = ? WHERE title = 'n3'", ago(1200))


def ago(seconds) -> str:
    return accounts.iso(accounts.time.time() - seconds)


def test_empty_and_private(admin, ola):
    assert box(ola) == {"unread": 0, "kinds": ["followed", "request", "access", "access_reply"], "items": []}
    assert "inbox" in me(ola)["features"] and "inbox" not in me(other(admin))
    ewa = make_user(admin, EWA)
    assert put(admin, me(ola)["user"]["id"])
    entry = box(ola)["items"][0]
    assert box(ewa)["items"] == []
    read(ewa, entry["id"])
    assert ewa.delete(f"{URL}/{entry['id']}").status_code == 204 and box(ola)["items"] == [entry]  # cudzego nie rusza


def test_followed_agrees_with_my_music(admin, ola, band):
    items = box(ola)["items"]
    assert [i["data"] for i in items] == [{"artist": "Kapela", "count": 2}, {"artist": "Drudzy", "count": 1}] and me(ola)["news"]["followed"] == 3
    assert read(ola, items[0]["id"])["unread"] == 1 and me(ola)["news"]["followed"] == 1
    ola.post("/api/me/following/seen")  # obejrzane w „Dla Ciebie”
    assert box(ola)["unread"] == 0 and len(box(ola)["items"]) == 2
    before = query(admin, "PRAGMA data_version")[0][0], [tuple(r) for r in query(admin, "SELECT * FROM inbox ORDER BY id")]
    box(ola)
    assert [tuple(r) for r in query(admin, "SELECT * FROM inbox ORDER BY id")] == before[1]
    run(admin, "UPDATE follows SET seen = ?", ago(500))
    add_tracks(admin, [("n4", "Kapela", "Rock", 0)])
    run(admin, "UPDATE tracks SET added_at = ? WHERE title = 'n4'", ago(5))
    first = box(ola)["items"][0]
    assert (first["read"], first["data"], len(box(ola)["items"])) == (False, {"artist": "Kapela", "count": 1}, 2)  # ten sam wpis, znów nowy


def test_deleted_does_not_come_back(admin, ola, band):
    entry = box(ola)["items"][0]
    assert ola.delete(f"{URL}/{entry['id']}").status_code == 204
    assert [i["data"]["artist"] for i in box(ola)["items"]] == ["Drudzy"] and me(ola)["news"]["followed"] == 1
    assert put(admin, me(ola)["user"]["id"], key="p:1") and not put(admin, me(ola)["user"]["id"], key="p:1")
    assert ola.delete(URL).status_code == 204
    assert box(ola)["items"] == [] and me(ola)["news"]["followed"] == 0 and not put(admin, me(ola)["user"]["id"], key="p:1")
    assert "Kapela" not in str([tuple(r) for r in query(admin, "SELECT data FROM inbox")])


def test_read_all_and_unfollow(admin, ola, band):
    assert box(ola)["unread"] == 2
    ola.request("DELETE", "/api/me/following", json={"artist": "Drudzy"}, params={"artist": "Drudzy"})
    if me(ola)["news"]["followed"] == 2:
        assert box(ola)["unread"] == 1
    assert read(ola)["unread"] == 0 and me(ola)["news"] == {"followed": 0, "requests": 0}


def test_answer_to_a_request(admin, ola):
    rid = ask(ola)["id"]
    assert box(ola)["items"] == []
    admin.patch(f"/api/requests/{rid}", json={"status": "planned", "reply": "Szukamy"})
    entry = box(ola)["items"][0]
    assert entry["kind"] == "request" and entry["data"] == {"id": rid, "title": "Zażółć gęślą jaźń", "artist": "Kapela Żółw", "status": "planned", "reply": "Szukamy"}
    assert me(ola)["news"]["requests"] == 1 and read(ola, entry["id"])["unread"] == 0 and me(ola)["news"]["requests"] == 0
    admin.patch(f"/api/requests/{rid}", json={"status": "rejected"})
    assert kinds(ola) == [("request", False)]
    ola.post("/api/me/requests/seen")
    assert kinds(ola) == [("request", True)] and kinds(admin) == []
    admin.delete(f"/api/requests/{rid}")
    assert box(ola)["items"] == []


def test_ending_access(admin, ola, monkeypatch):
    uid, today = me(ola)["user"]["id"], access.now()
    until = lambda days: (today.date() + timedelta(days=days)).isoformat()  # noqa: E731
    admin.patch(f"/api/users/{uid}", json={"can_download": True, "access_until": until(8)})
    assert box(ola)["items"] == []
    monkeypatch.setattr(access, "now", lambda: today + timedelta(days=1))
    entry = box(ola)["items"][0]
    assert entry["data"] == {"until": until(8), "ended": False}
    ola.delete(f"{URL}/{entry['id']}")
    monkeypatch.setattr(access, "now", lambda: today + timedelta(days=5))
    assert box(ola)["items"] == []  # raz usunięte nie wraca następnego dnia
    monkeypatch.setattr(access, "now", lambda: today + timedelta(days=9))
    assert [i["data"] for i in box(ola)["items"]] == [{"until": until(8), "ended": True}]
    admin.patch(f"/api/users/{uid}", json={"access_until": until(90)})  # przedłużenie sprząta stare
    assert box(ola)["items"] == []
    run(admin, "UPDATE users SET access_until = ?", until(-30))  # dawno po czasie nie ma o czym przypominać
    assert box(ola)["items"] == []


def test_choices_and_switches(admin, ola, band):
    uid = me(ola)["user"]["id"]
    assert ola.get(CHOICES).json() == dict.fromkeys(inbox.KINDS, True)
    assert ola.put(CHOICES, json={"followed": False}).json()["followed"] is False
    got = me(ola)
    assert box(ola)["items"] == [] and got["inbox"] == {"unread": 0, "kinds": ["request", "access", "access_reply"]} and got["news"]["followed"] == 3
    assert ola.put(CHOICES, json={"access_reply": False}).json() == {"followed": False, "request": True, "access": True, "access_reply": False}
    assert not put(admin, uid)
    ola.put(CHOICES, json={"access_reply": True, "followed": True})
    assert put(admin, uid) and len(box(ola)["items"]) == 3
    assert admin.get(SET).json() == {"on": True, **dict.fromkeys(inbox.KINDS, True)} and ola.get(SET).status_code == 403
    admin.put(SET, json={"followed": False})
    assert kinds(ola) == [("access_reply", False)] and "followed" not in ola.get(CHOICES).json()
    assert ola.put(CHOICES, json={"followed": True}).status_code == 409
    admin.put(SET, json={"on": False})
    got = me(ola)
    assert "inbox" not in got and "inbox" not in got["features"] and not put(admin, uid)
    assert {ola.get(URL).status_code, ola.post(f"{URL}/read", json={}).status_code, ola.delete(URL).status_code, ola.delete(f"{URL}/1").status_code} == {409}
    admin.put(SET, json={"on": True, "followed": True})
    assert len(box(ola)["items"]) == 3  # wyłączenie niczego nie skasowało
    admin.put("/api/settings/accounts", json={"requests": False})
    assert "request" not in ola.get(CHOICES).json()
    for c, url, bad in ((ola, CHOICES, {"followed": 1}), (ola, CHOICES, {"on": True}), (admin, SET, {"x": True})):
        assert c.put(url, json=bad).status_code == 422


def test_old_and_too_many_disappear(admin, ola, band):
    uid = me(ola)["user"]["id"]
    box(ola)
    for n in range(inbox.MAX_ENTRIES + 5):
        put(admin, uid, data={"n": n}, key=f"p:{n}")
    items = box(ola)["items"]
    assert len(items) == inbox.MAX_ENTRIES + 2 and [i["kind"] for i in items[-2:]] == ["followed"] * 2  # nieprzeczytane nowości zostają
    assert not put(admin, uid, key="p:0")
    run(admin, "UPDATE inbox SET at = ? WHERE kind = 'access_reply'", ago((inbox.KEEP_DAYS + 1) * 86400))
    assert len(box(ola)["items"]) == 2
    put(admin, uid)
    assert query(admin, "SELECT COUNT(*) FROM inbox")[0][0] == 3
    admin.delete(f"/api/users/{uid}")
    assert query(admin, "SELECT COUNT(*) FROM inbox")[0][0] == 0


def test_add_is_part_of_the_callers_transaction(admin, ola):
    uid = me(ola)["user"]["id"]
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        with pytest.raises(ZeroDivisionError), db.transaction(conn):
            assert inbox.add(conn, uid, "access_reply", {"ok": True})
            1 / 0
        with pytest.raises(ValueError):
            inbox.add(conn, uid, "nieznany", {})
    assert box(ola)["items"] == []
