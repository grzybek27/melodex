"""Wiadomości administratora do klientów: do kogo trafiają, cofanie, dzwonek, link i włącznik."""
from __future__ import annotations

import pytest

from melodex import inbox
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library  # noqa: F401 — fixtures
from test_groups import add
from test_joining import ewa  # noqa: F401 — fixtures
from test_lists import ola  # noqa: F401 — fixtures
from test_users import execute, url

SET = "/api/settings/broadcasts"
SENT, WHO = f"{SET}/sent", f"{SET}/audience"


def send(c, title="Nowości na święta", text="Dodaliśmy sto utworów.", **kw):
    return c.post(SENT, json={"title": title, "text": text, **kw})


def bell(c):
    return [i["data"] for i in c.get("/api/me/inbox").json()["items"] if i["kind"] == "broadcast"]


def test_everyone_gets_it_and_admin_takes_it_back(admin, ola, ewa):
    assert admin.get(WHO).json() == {"count": 2}
    r = send(admin, "  Nowości   na święta ", " Dodaliśmy\u202e sto utworów. ", link="#/packs")
    data = {"title": "Nowości na święta", "text": "Dodaliśmy sto utworów.", "link": "#/packs"}
    assert r.status_code == 201 and {k: r.json()[k] for k in (*data, "count", "group", "state")} == {**data, "count": 2, "group": None, "state": "sent"}
    assert bell(ola) == bell(ewa) == [data] and bell(admin) == [] and me(ola)["inbox"]["unread"] == 1
    late = make_user(admin, {"email": "nowa@example.com", "name": "Nowa", "password": "haslo-nowe"})
    assert bell(late) == []  # konto założone później jej nie dostaje
    ola.post("/api/me/inbox/read", json={})
    assert set(admin.get(SENT).json()["items"][0]) == {*data, "id", "count", "group", "state", "sent_at"}  # nie widać, kto przeczytał
    assert admin.delete(f"{SENT}/{r.json()['id']}").status_code == 204 and bell(ola) == bell(ewa) == [] and me(ewa)["inbox"]["unread"] == 0
    item = admin.get(SENT).json()["items"][0]
    assert (item["state"], item["count"]) == ("withdrawn", 2) and admin.delete(f"{SENT}/{r.json()['id']}").status_code == 204
    assert admin.delete(f"{SENT}/999").status_code == 404


def test_group_only(admin, ola, ewa):
    group = add(admin, "DJ-e")
    assert admin.get(WHO, params={"group_id": group}).json() == {"count": 0} and send(admin, group_id=group).status_code == 409
    admin.patch(url(ola), json={"group_id": group})
    assert send(admin, group_id=group).json()["group"] == "DJ-e" and len(bell(ola)) == 1 and bell(ewa) == []
    admin.patch(url(ewa), json={"group_id": group})
    assert bell(ewa) == []
    assert admin.delete(f"/api/settings/groups/{group}").status_code == 204
    assert admin.get(SENT).json()["items"][0]["group"] == "DJ-e" and len(bell(ola)) == 1
    assert send(admin, group_id=group).status_code == admin.get(WHO, params={"group_id": group}).status_code == 409


def test_blocked_are_skipped(admin, ola, ewa):
    admin.patch(url(ewa), json={"blocked": True})
    assert admin.get(WHO).json() == {"count": 1} and send(admin).json()["count"] == 1
    assert query(admin, "SELECT COUNT(*) FROM inbox WHERE kind = 'broadcast'")[0][0] == 1
    admin.delete(url(ola))
    assert query(admin, "SELECT COUNT(*) FROM inbox WHERE kind = 'broadcast'")[0][0] == 0


@pytest.mark.parametrize("link", ["javascript:alert(1)", " JavaScript:alert(1)", "data:text/html,x", "//example.com", "/packs", "example.com", "https://", "#x", "https://example.com/a b"])
def test_bad_links(admin, ola, link):
    assert send(admin, link=link).status_code == 422 and bell(ola) == []


def test_good_links_and_limits(admin, ola):
    for link in ("https://example.com/x?a=1#b", "http://example.com", "#/c/new", ""):
        assert send(admin, link=link).json()["link"] == (link or None)
    for bad in ({"title": " "}, {"text": "\n"}, {"title": "x" * 101}, {"text": "x" * 1001}, {"group_id": 0}, {"x": 1}):
        assert send(admin, **bad).status_code == 422, bad


@pytest.mark.parametrize("change", [{"on": False}, {"broadcast": False}])
def test_bell_off_is_said_before_sending(admin, ola, change):
    send(admin)
    admin.put("/api/settings/inbox", json=change)
    assert admin.get(SET).json() == {"on": True, "bell": False}
    r = send(admin)
    assert r.status_code == 409 and "Dzwonek" in r.json()["detail"] and admin.get(SENT).json()["total"] == 1
    admin.put("/api/settings/inbox", json={"on": True, "broadcast": True})
    assert len(bell(ola)) == 1


def test_muted_by_the_account_waits(admin, ola):
    ola.put("/api/me/inbox/settings", json={"broadcast": False})
    assert send(admin).json()["count"] == 1 and bell(ola) == [] and me(ola)["inbox"]["unread"] == 0
    ola.put("/api/me/inbox/settings", json={"broadcast": True})
    assert len(bell(ola)) == 1


def test_switch(admin, ola):
    send(admin)
    assert admin.put(SET, json={"on": False}).json() == {"on": False, "bell": True}
    assert "broadcast" not in me(ola)["inbox"]["kinds"] and bell(ola) == [] and send(admin).status_code == 409
    admin.put(SET, json={"on": True})
    assert len(bell(ola)) == 1


def test_old_and_too_many(admin, ola):
    for n in range(inbox.MAX_ENTRIES + 3):
        assert send(admin, f"Nr {n}").status_code == 201
    assert len(bell(ola)) == inbox.MAX_ENTRIES and bell(ola)[0]["title"] == f"Nr {inbox.MAX_ENTRIES + 2}"
    page = admin.get(SENT, params={"limit": 2, "offset": 1}).json()
    assert page["total"] == inbox.MAX_ENTRIES + 3 and [i["title"] for i in page["items"]] == [f"Nr {inbox.MAX_ENTRIES + 1}", f"Nr {inbox.MAX_ENTRIES}"]
    execute(admin, "UPDATE broadcasts SET sent_at = '2020-01-01T00:00:00Z'")
    assert admin.get(SENT).json()["items"][0]["state"] == "expired"


def test_only_for_admin(admin, ola):
    for method, path in (("GET", SET), ("PUT", SET), ("GET", WHO), ("GET", SENT), ("POST", SENT), ("DELETE", f"{SENT}/1")):
        assert ola.request(method, path, json={"on": True}).status_code == 403
        assert other(admin).request(method, path, json={"on": True}).status_code == 401
