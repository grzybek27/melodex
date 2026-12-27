"""Grupy kont: zasady grupy na kontach członków, zmiany i usuwanie grupy, nowe konta, filtr, ogłoszenie i dziennik."""
from __future__ import annotations

from datetime import timedelta

import pytest

from melodex import db
from test_accounts import accounts, admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_limits import NOON, clock, limit  # noqa: F401 — fixtures
from test_lists import ola  # noqa: F401 — fixtures
from test_panel import EWA
from test_users import NEW, bulk, log, names, url

G = "/api/settings/groups"


def day(n):
    return (NOON + timedelta(days=n)).date().isoformat()


def add(c, name="DJ-e", **rules):
    r = c.post(G, json={"name": name, **rules})
    assert r.status_code == 201, r.text
    return r.json()["items"][-1]["id"]


def put(c, group_id, name="DJ-e", **rules):
    return c.put(f"{G}/{group_id}", json={"name": name, **rules})


def user(c, x):
    return c.get(url(x)).json()


def rules(c, x):
    u = user(c, x)
    return u["can_download"], u["access_until"], u["download_limit"], u["group"] and u["group"]["name"]


@pytest.fixture()
def ewa(admin):
    return make_user(admin, EWA)


def test_only_for_admin(admin, ola):
    group = add(admin)
    for method, path in (("GET", G), ("POST", G), ("PUT", f"{G}/{group}"), ("DELETE", f"{G}/{group}")):
        assert ola.request(method, path, json={"name": "x"}).status_code == 403
        assert other(admin).request(method, path, json={"name": "x"}).status_code == 401


def test_members_get_group_rules_and_follow_its_changes(admin, ola, ewa, clock):
    group = add(admin, can_download=True, access_until=day(5), download_limit=limit(10))
    assert bulk(admin, [ola.user["id"], ewa.user["id"]], group_id=group).json() == {"changed": 2, "unchanged": 0, "failed": []}
    assert rules(admin, ola) == (True, day(5), limit(10), "DJ-e")
    assert me(ola)["access"] == "full" and me(ola)["quota"]["count"] == 10
    assert admin.get(G).json()["items"][0]["members"] == 2
    assert put(admin, group, "Radio", can_download=True, download_limit=limit(3, "month")).status_code == 200
    assert rules(admin, ola) == rules(admin, ewa) == (True, None, limit(3, "month"), "Radio")
    assert put(admin, group, "Radio").status_code == 200
    assert rules(admin, ola) == (False, None, None, "Radio") and me(ola)["access"] == "demo"


def test_days_count_from_joining_and_can_be_renewed(admin, ola, ewa, clock):
    group = add(admin, can_download=True, days=30)
    admin.patch(url(ola), json={"group_id": group})
    clock(NOON + timedelta(days=10))
    admin.patch(url(ewa), json={"group_id": group})
    assert rules(admin, ola)[1] == day(30) and rules(admin, ewa)[1] == day(40)
    put(admin, group, can_download=True, days=7)  # liczy się od dnia przypisania każdego konta, nie od dziś
    assert rules(admin, ola)[:2] == (False, day(7)) and rules(admin, ewa)[:2] == (True, day(17))
    assert bulk(admin, [ola.user["id"], ewa.user["id"]], group_id=group).json() == {"changed": 1, "unchanged": 1, "failed": []}
    assert rules(admin, ola)[:2] == (True, day(17))


def test_own_rules_only_outside_group(admin, ola):
    group = add(admin, can_download=True, download_limit=limit(5))
    admin.patch(url(ola), json={"group_id": group})
    for change in ({"can_download": False}, {"can_download": True, "access_until": "2099-01-01"}, {"download_limit": None}):
        r = admin.patch(url(ola), json=change)
        assert r.status_code == 409 and "grupa" in r.json()["detail"]
    assert admin.patch(url(ola), json={"group_id": group, "can_download": True}).status_code == 422
    assert admin.patch(url(ola), json={"blocked": True}).status_code == 200
    assert admin.patch(url(ola), json={"group_id": None}).json()["group"] is None
    assert rules(admin, ola) == (True, None, limit(5), None)  # zostaje z tym, co miała
    admin.patch(url(ola), json={"group_id": group})
    assert admin.patch(url(ola), json={"group_id": None, "can_download": False}).status_code == 200
    assert rules(admin, ola) == (False, None, limit(5), None)


def test_admin_is_never_in_group(admin, ola):
    group = add(admin, can_download=True)
    assert admin.patch(url(admin), json={"group_id": group}).status_code == 409
    assert bulk(admin, [admin.user["id"], ola.user["id"]], group_id=group).json()["changed"] == 1
    assert admin.patch(url(ola), json={"role": "admin"}).json()["group"] is None
    assert admin.get(G).json()["items"][0]["members"] == 0
    assert admin.post("/api/users", json={**NEW, "role": "admin", "group_id": group}).status_code == 422


def test_delete_keeps_access(admin, ola):
    group = add(admin, can_download=True, download_limit=limit(5))
    admin.patch(url(ola), json={"group_id": group})
    admin.put("/api/settings/accounts", json={"new_access": {"group_id": group}})
    assert admin.delete(f"{G}/{group}").status_code == 204
    assert rules(admin, ola) == (True, None, limit(5), None)
    assert admin.get("/api/settings/accounts").json()["new_access"] == {"can_download": False, "days": None, "download_limit": None, "group_id": None}
    assert admin.delete(f"{G}/{group}").status_code == put(admin, group).status_code == 404
    assert admin.patch(url(ola), json={"group_id": group}).status_code == 409
    assert add(admin, "Nowa") != group  # stary numer nie wraca, więc nie wskaże innej grupy


def test_new_accounts_start_in_group(admin, clock):
    group = add(admin, can_download=True, days=14)
    assert admin.put("/api/settings/accounts", json={"new_access": {"group_id": 999}}).status_code == 422
    assert admin.put("/api/settings/accounts", json={"new_access": {"group_id": group}}).json()["new_access"]["group_id"] == group
    x = make_user(admin, EWA)
    assert rules(admin, x) == (True, day(14), None, "DJ-e")
    made = admin.post("/api/users", json=NEW).json()["user"]
    assert made["group"]["id"] == group and made["access_until"] == day(14)
    own = admin.post("/api/users", json={"email": "b@example.com", "name": "B", "can_download": False}).json()["user"]
    assert own["group"] is None and not own["can_download"]
    picked = admin.post("/api/users", json={"email": "c@example.com", "name": "C", "group_id": add(admin, "Inna")}).json()["user"]
    assert picked["group"]["name"] == "Inna" and not picked["can_download"]


def test_filter_and_visible_name(admin, ola, ewa):
    group = add(admin, visible=True)
    admin.patch(url(ola), json={"group_id": group})
    assert names(admin, group=group) == [ola.user["name"]] and ola.user["name"] not in names(admin, group=0)
    assert names(admin, group=group, access="full") == []
    assert me(ola)["group"] == "DJ-e" and me(ewa)["group"] is None
    put(admin, group, note="Sprawdzić płatności")
    seen = ola.get("/api/auth/me").text
    assert me(ola)["group"] is None and "DJ-e" not in seen and "płatności" not in seen


@pytest.mark.parametrize("body", [
    {"name": ""}, {"name": "x" * 41}, {"name": "a\u202eb"}, {"name": "a", "note": "x" * 201}, {"name": "a", "days": 5}, {"name": "a", "download_limit": {"count": 1, "period": "day"}},
    {"name": "a", "can_download": True, "days": 5, "access_until": "2099-01-01"}, {"name": "a", "can_download": True, "access_until": "2020-01-01"},
    {"name": "a", "can_download": True, "access_until": "2099-02-30"}, {"name": "a", "can_download": True, "days": 0}, {"name": "a", "role": "admin"}])
def test_bad_groups(admin, body):
    assert admin.post(G, json=body).status_code == 422
    assert admin.get(G).json() == {"items": []}


def test_name_is_unique_and_past_term_can_stay(admin, clock):
    group = add(admin, "Łódź", can_download=True, access_until=day(1))
    assert admin.post(G, json={"name": "łÓDŹ"}).status_code == 409
    clock(NOON + timedelta(days=3))
    assert put(admin, group, "Łódź 2", can_download=True, access_until=day(1)).status_code == 200
    assert put(admin, group, "Łódź 2", can_download=True, access_until=day(2)).status_code == 422


def test_log_has_one_entry_per_change(admin, ola):
    group = add(admin, can_download=True, download_limit=limit(5))
    for _ in range(2):  # druga zmiana już obowiązuje
        admin.patch(url(ola), json={"group_id": group})
        put(admin, group, can_download=True, download_limit=limit(6))
    admin.patch(url(ola), json={"group_id": None})
    admin.delete(f"{G}/{group}")
    assert [(a, t) for _, a, t in log(admin)][:5] == [("group_deleted", "DJ-e"), ("group_off", ola.user["name"]), ("group_changed", "DJ-e"),
                                                      ("group_on", ola.user["name"]), ("group_created", "DJ-e")]
    assert admin.get("/api/users/log").json()["items"][3]["detail"] == "„DJ-e”"


def test_notice_for_one_group(admin, ola, ewa):
    group = add(admin)
    admin.patch(url(ola), json={"group_id": group})
    assert admin.put("/api/settings/notice", json={"text": "Próba w piątek", "audience": "group"}).status_code == 422
    assert admin.put("/api/settings/notice", json={"text": "Próba w piątek", "audience": "group", "group_id": group}).status_code == 200
    assert ola.get("/api/home").json()["notice"]["text"] == "Próba w piątek"
    for c in (ewa, admin, other(admin)):
        assert c.get("/api/home").json()["notice"] is None
    assert "group" not in ola.get("/api/home").json()["notice"]
    assert admin.delete(f"{G}/{group}").status_code == 409
    admin.delete("/api/settings/notice")
    assert admin.delete(f"{G}/{group}").status_code == 204


def test_upgrade_of_old_database(tmp_path):
    path = tmp_path / "old.db"
    db.init(path)
    with db.closing(db.connect(path)) as conn:
        conn.execute("INSERT INTO users(email, name, password_hash, can_download, created_at) VALUES('a@example.com', 'A', 'x', 1, '2026-01-01T00:00:00Z')")
        conn.executescript("DROP INDEX ix_users_group; ALTER TABLE users DROP COLUMN group_id; ALTER TABLE users DROP COLUMN group_since; DROP TABLE account_groups; PRAGMA user_version=16")
    db.init(path)
    with db.closing(db.connect(path)) as conn:
        assert tuple(conn.execute("SELECT can_download, group_id FROM users").fetchone()) == (1, None)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
