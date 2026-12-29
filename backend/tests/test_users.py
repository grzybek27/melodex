"""Panel użytkowników: lista z filtrami, szczegóły, zakładanie kont, zmiany zbiorcze, dziennik i ochrona administratora."""
from __future__ import annotations

import sqlite3
import time

import pytest

from melodex import accounts, db, users
from test_accounts import ADMIN, OLA, PASSWORD, USER_KEYS, admin, make_user, me, other, query, sign_in  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_lists import ids, new_list, ola  # noqa: F401 — fixtures
from test_panel import EWA

NEW = {"email": "nowy@example.com", "name": "Nowy Żółw"}
USER = USER_KEYS | {"blocked", "last_active", "group"}


def execute(c, sql, *params):
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        conn.execute(sql, params)


def days_ago(n):
    return accounts.iso(time.time() - n * 86400)


def names(c, **params):
    r = c.get("/api/users", params=params)
    assert r.status_code == 200, r.text
    return [u["name"] for u in r.json()["items"]]


def log(c, **params):
    return [(e["actor"], e["action"], e["target"]) for e in c.get("/api/users/log", params=params).json()["items"]]


def bulk(c, ids_, **change):
    return c.post("/api/users/bulk", json={"ids": ids_, **change})


def url(x):
    return f"/api/users/{x.user['id']}"


@pytest.fixture()
def ewa(admin):
    return make_user(admin, EWA)


# --- dostęp -------------------------------------------------------------------------

def test_only_for_admin(admin, ola):
    calls = [("GET", "/api/users", None), ("POST", "/api/users", NEW), ("GET", "/api/users/summary", None), ("GET", "/api/users/log", None),
             ("POST", "/api/users/bulk", {"ids": [admin.user["id"]], "blocked": True}), ("GET", url(admin), None), ("DELETE", f"{url(admin)}/sessions", None)]
    for method, path, body in calls:
        assert ola.request(method, path, json=body).status_code == 403, path
        assert other(admin).request(method, path, json=body).status_code == 401, path
    assert me(admin)["user"] and len(query(admin, "SELECT 1 FROM users")) == 2


def test_personal_data_is_not_cached(admin, ola):
    for path in ("/api/users", "/api/users/summary", "/api/users/log", url(ola)):
        assert admin.get(path).headers["cache-control"] == "no-store", path
    assert admin.post(f"{url(ola)}/reset-link").headers["cache-control"] == "no-store"
    assert admin.post("/api/users", json=NEW).headers["cache-control"] == "no-store"
    assert admin.patch(url(ola), json={"can_download": True}).headers["cache-control"] == "no-store"


# --- lista --------------------------------------------------------------------------

def test_filters_and_sorting(admin, ola, ewa):
    zenon = admin.post("/api/users", json={"email": "zenon@example.com", "name": "Łucja", "role": "admin"}).json()["user"]
    assert set(zenon) == USER and zenon["last_active"] is None and zenon["can_download"] is True
    execute(admin, "UPDATE users SET last_active = ?, can_download = 1 WHERE id = ?", days_ago(40), ola.user["id"])
    execute(admin, "UPDATE users SET blocked = 1, last_active = ? WHERE id = ?", days_ago(2), ewa.user["id"])
    assert names(admin) == ["Szef", "Ola", "Ewa", "Łucja"]
    assert names(admin, sort="newest") == ["Łucja", "Ewa", "Ola", "Szef"]
    assert names(admin, sort="name") == ["Ewa", "Łucja", "Ola", "Szef"]  # „ł” obok „l”, nie po „z”
    assert names(admin, sort="active") == ["Szef", "Ewa", "Ola", "Łucja"]
    for params, expected in (({"role": "admin"}, ["Szef", "Łucja"]), ({"role": "user"}, ["Ola", "Ewa"]), ({"access": "full"}, ["Szef", "Ola", "Łucja"]),
                             ({"access": "demo"}, ["Ewa"]), ({"blocked": "true"}, ["Ewa"]), ({"blocked": "false"}, ["Szef", "Ola", "Łucja"]),
                             ({"activity": "active"}, ["Szef", "Ewa"]), ({"activity": "inactive"}, ["Ola"]), ({"activity": "never"}, ["Łucja"]),
                             ({"q": "lucja zenon@"}, ["Łucja"]), ({"q": "%"}, []), ({"q": "' OR 1=1 --"}, []), ({"q": "example", "role": "user", "access": "demo"}, ["Ewa"])):
        assert names(admin, **params) == expected, params
    page = admin.get("/api/users", params={"sort": "name", "limit": 2, "offset": 2}).json()
    assert page["total"] == 4 and [u["name"] for u in page["items"]] == ["Ola", "Szef"]
    for bad in ({"role": "root"}, {"access": "x"}, {"blocked": "x"}, {"activity": "x"}, {"sort": "password_hash"}, {"limit": 0}, {"limit": 1001}, {"offset": -1}, {"q": "x" * 201}):
        assert admin.get("/api/users", params=bad).status_code == 422, bad


def test_summary(admin, ola, ewa):
    execute(admin, "UPDATE users SET created_at = ?, last_active = ?, can_download = 1 WHERE id = ?", days_ago(60), days_ago(31), ola.user["id"])
    execute(admin, "UPDATE users SET blocked = 1 WHERE id = ?", ewa.user["id"])
    admin.post("/api/users", json=NEW)
    assert admin.get("/api/users/summary").json() == {"total": 4, "new": 3, "active": 2, "full": 2, "blocked": 1}


def test_list_cost_does_not_grow_with_accounts(admin):
    with db.closing(db.connect(admin.app_settings.db_path)) as conn, db.transaction(conn):
        conn.executemany("INSERT INTO users(email, name, password_hash, created_at) VALUES(?, ?, 'x', '2026-01-01T00:00:00Z')",
                         ((f"o{i}@example.com", f"Osoba {i}") for i in range(10_000)))
        asked = []
        conn.set_trace_callback(asked.append)
        total, rows = users.page(conn, "osoba 99", {"role": "user", "activity": "never"}, "name", 100, 0)
        conn.set_trace_callback(None)
    assert total == 280 and len(rows) == 100 and len(asked) == 2
    start = time.monotonic()
    assert admin.get("/api/users", params={"q": "a " * 100, "sort": "name"}).json()["total"] == 10_001
    assert time.monotonic() - start < 5


# --- szczegóły i sesje --------------------------------------------------------------

def test_details_have_only_counts(admin, ola, ids):
    new_list(ola, "Tajna lista", description="tajny opis")
    ola.put(f"/api/me/favorites/{ids[0]}"), ola.put(f"/api/me/favorites/{ids[1]}")
    ola.post(f"/api/tracks/{ids[0]}/comments", json={"text": "tajny komentarz"})
    ola.post("/api/requests", json={"title": "Tajne zgłoszenie"})
    ola.post(f"/api/tracks/{ids[0]}/play")
    r = admin.get(url(ola))
    got = r.json()
    assert set(got) == USER | {"counts", "sessions", "quota", "consents"} and got["counts"] == {"favorites": 2, "lists": 1, "comments": 1, "requests": 1}
    assert got["sessions"] == [{**s, "current": False} for s in ola.get("/api/me/sessions").json()["items"]]
    assert "tajn" not in r.text.lower() and "history" not in r.text and "password" not in r.text and "token" not in r.text
    assert admin.get(url(admin)).json()["sessions"][0]["current"] is True
    assert admin.get("/api/users/999").status_code == 404 and admin.get("/api/users/0").status_code == 422
    assert '"ip"' not in admin.get("/api/users").text  # adresy tylko przy urządzeniach jednego konta


def test_end_sessions(admin, ola):
    phone, tablet = other(admin), other(admin)
    assert sign_in(phone, OLA).status_code == 200 and sign_in(tablet, ADMIN).status_code == 200
    assert admin.delete(f"{url(ola)}/sessions").status_code == 204
    assert me(ola)["user"] is None and me(phone)["user"] is None and sign_in(phone, OLA).status_code == 200  # hasło zostaje
    assert admin.delete(f"{url(admin)}/sessions").status_code == 204
    assert me(tablet)["user"] is None and me(admin)["user"]  # administrator nie wylogowuje sam siebie
    assert admin.delete(f"{url(admin)}/sessions").status_code == 204  # nic do zakończenia: bez wpisu
    assert admin.delete("/api/users/999/sessions").status_code == 404
    assert log(admin) == [("Szef", "sessions_ended", "Szef"), ("Szef", "sessions_ended", "Ola")]


def test_last_active_outlives_the_session(admin, ola):
    execute(admin, "UPDATE users SET last_active = ?", days_ago(50))
    execute(admin, "UPDATE sessions SET last_seen = ?", days_ago(50))
    me(ola)
    seen = query(admin, "SELECT last_active FROM users WHERE id = ?", ola.user["id"])[0][0]
    assert seen > days_ago(1)
    ola.post("/api/auth/logout")
    assert admin.get(url(ola)).json()["last_active"] == seen


# --- zakładanie konta ----------------------------------------------------------------

def test_admin_creates_account(admin):
    admin.put("/api/settings/accounts", json={"registration": False})
    r = admin.post("/api/users", json={**NEW, "email": " Nowy@Example.com ", "can_download": True})
    assert r.status_code == 201 and set(r.json()) == {"user", "link"}
    user, link = r.json()["user"], r.json()["link"]
    assert set(user) == USER and (user["email"], user["role"], user["can_download"], user["blocked"], user["last_active"]) == (NEW["email"], "user", True, False, None)
    assert link["path"] == f"#/reset/{link['token']}" and me(admin)["user"]["id"] == admin.user["id"]  # administrator zostaje sobą
    guest = other(admin)
    assert sign_in(guest, {**NEW, "password": ""}).status_code == 401
    assert guest.post("/api/auth/reset", json={"token": link["token"], "new_password": "moje-haslo"}).status_code == 204
    assert sign_in(guest, {**NEW, "password": "moje-haslo"}).status_code == 200 and me(guest)["access"] == "full"
    assert admin.get(f"/api/users/{user['id']}").json()["last_active"]
    assert guest.post("/api/auth/reset", json={"token": link["token"], "new_password": "drugie-haslo"}).status_code == 404
    assert log(admin) == [("Szef", "created", NEW["name"])]


def test_create_validation(admin, ola):
    for bad in ({}, {"email": "x"}, {"email": "a b@example.com"}, {"name": " "}, {"name": "x" * 41}, {"name": "a\u202eb"}, {"role": "root"},
                {"can_download": 1}, {"password": "sekret-1"}, {"blocked": True}):
        assert admin.post("/api/users", json={**NEW, **bad} if bad else {}).status_code == 422, bad
    taken = admin.post("/api/users", json={**NEW, "email": "OLA@example.com"})
    assert taken.status_code == 409 and "adres" in taken.json()["detail"]
    assert len(query(admin, "SELECT 1 FROM users")) == 2 and log(admin) == []


def test_no_accounts_before_admin(client):
    """Stara instalacja z samym hasłem: konto administratora z linkiem odcięłoby jej właściciela."""
    from test_api import login
    assert login(client).status_code == 204 and client.get("/api/users").json()["total"] == 0
    assert client.post("/api/users", json={**NEW, "role": "admin"}).status_code == 409
    assert me(client)["setup"] == "claim" and not query(client, "SELECT 1 FROM users")


# --- zmiany zbiorcze -----------------------------------------------------------------

def test_bulk(admin, ola, ewa):
    boss = make_user(admin, {**OLA, "email": "druga@example.com", "name": "Druga"}, role="admin")
    everyone = [x.user["id"] for x in (admin, ola, ewa, boss)]
    admin.patch(url(ewa), json={"can_download": True})
    r = bulk(admin, [*everyone, everyone[1], 999], can_download=True).json()
    assert r == {"changed": 1, "unchanged": 3, "failed": [{"id": 999, "name": None, "reason": users.NO_USER}]}
    r = bulk(admin, everyone, can_download=False).json()
    assert r["changed"] == 2 and [(f["name"], f["reason"]) for f in r["failed"]] == [("Szef", users.ALWAYS_FULL), ("Druga", users.ALWAYS_FULL)]
    assert me(ola)["access"] == "demo" and me(boss)["access"] == "full"
    r = bulk(admin, everyone, blocked=True).json()
    assert r["changed"] == 3 and r["failed"] == [{"id": admin.user["id"], "name": "Szef", "reason": users.OWN}]
    assert me(admin)["user"] and [me(x)["user"] for x in (ola, ewa, boss)] == [None] * 3
    assert bulk(admin, everyone, blocked=False).json() == {"changed": 3, "unchanged": 1, "failed": []}


def test_bulk_validation(admin, ola):
    uid = ola.user["id"]
    for bad in ({}, {"ids": []}, {"ids": [uid]}, {"ids": [uid], "blocked": True, "can_download": True}, {"ids": [uid], "role": "admin"}, {"ids": [uid], "blocked": 1},
                {"ids": [uid], "blocked": None}, {"ids": [0], "blocked": True}, {"ids": ["1"], "blocked": True}, {"ids": [True], "blocked": True},
                {"ids": list(range(1, users.BULK_MAX + 2)), "blocked": True}):
        assert admin.post("/api/users/bulk", json=bad).status_code == 422, bad
    assert me(ola)["user"] and log(admin) == []


def test_bulk_keeps_last_admin(admin, ola):
    """Administrator, któremu w tej chwili zabrano rolę, nie zablokuje już ostatniego."""
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        actor = accounts.get(conn, ola.user["id"])
        r = users.update_many(conn, [admin.user["id"], ola.user["id"]], {"blocked": True}, actor)
        assert [f["reason"] for f in r["failed"]] == [accounts.LAST_ADMIN, users.OWN] and r["changed"] == 0
        for change in ({"role": "user"}, {"blocked": True}):
            with pytest.raises(accounts.LastAdmin):
                users.update(conn, admin.user["id"], change, actor)
        with pytest.raises(accounts.LastAdmin):
            users.delete(conn, admin.user["id"], actor)
    assert me(admin)["user"]["role"] == "admin" and log(admin) == []  # cofa się też wpis w dzienniku


def test_admin_who_never_signed_in_does_not_count(admin):
    admin.post("/api/users", json={**NEW, "role": "admin"})
    assert admin.request("DELETE", "/api/me", json={"password": PASSWORD}).status_code == 409


# --- dziennik ------------------------------------------------------------------------

def test_log(admin, ola):
    for body in ({"role": "admin"}, {"role": "user"}, {"can_download": True}, {"can_download": True}, {"can_download": False}, {"blocked": True}, {"blocked": False}):
        assert admin.patch(url(ola), json=body).status_code == 200
    admin.post(f"{url(ola)}/reset-link"), admin.delete(url(ola))
    expected = ["deleted", "reset_link", "unblocked", "blocked", "access_off", "access_on", "role_user", "role_admin"]
    assert log(admin) == [("Szef", a, "Ola") for a in expected]
    assert log(admin, limit=2, offset=1) == [("Szef", a, "Ola") for a in expected[1:3]]
    r = admin.get("/api/users/log")
    assert r.json()["total"] == 8 and set(r.json()["items"][0]) == {"id", "at", "actor", "action", "target", "detail"}
    assert "@" not in r.text and "@" not in str([tuple(x) for x in query(admin, "SELECT * FROM account_log")])


def test_log_is_bounded(admin, ola, monkeypatch):
    monkeypatch.setattr(users, "LOG_MAX", 5)
    for i in range(8):
        admin.patch(url(ola), json={"blocked": i % 2 == 0})
    assert admin.get("/api/users/log").json()["total"] == 5 and log(admin)[0] == ("Szef", "unblocked", "Ola")


def test_refused_changes(admin, ola):
    for call in (lambda: admin.patch(url(admin), json={"role": "user"}), lambda: admin.patch(url(admin), json={"blocked": True}), lambda: admin.delete(url(admin))):
        r = call()
        assert r.status_code == 409 and r.json()["detail"] == users.OWN
    assert me(admin)["user"]["role"] == "admin" and log(admin) == []


# --- migracja ------------------------------------------------------------------------

def test_migration_from_v12(admin, ola, ewa):
    path = admin.app_settings.db_path
    ewa.post("/api/auth/logout")
    execute(admin, "UPDATE sessions SET last_seen = '2026-12-01T00:00:00Z' WHERE user_id = ?", ola.user["id"])
    with db.closing(sqlite3.connect(path)) as conn:
        conn.executescript("DROP TABLE account_log; ALTER TABLE users DROP COLUMN last_active; PRAGMA user_version = 12;")
        dump = lambda: [conn.execute(f"SELECT {c} FROM {t} ORDER BY 1").fetchall() for t, c in (  # noqa: E731
            ("users", "id, email, name, password_hash, role, can_download, blocked, created_at, avatar, history_on"), ("sessions", "*"), ("settings", "*"))]
        before = dump()
        db.init(path)
        conn.execute("UPDATE users SET last_active = NULL WHERE id = ?", (admin.user["id"],))
        conn.commit()
        db.init(path)
        assert dump() == before and conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        active = dict(conn.execute("SELECT id, last_active FROM users"))
        created = dict(conn.execute("SELECT id, created_at FROM users"))
    assert active == {admin.user["id"]: None, ola.user["id"]: "2026-12-01T00:00:00Z", ewa.user["id"]: created[ewa.user["id"]]}  # drugi start niczego nie nadpisuje
    assert me(ola)["user"]["name"] == "Ola" and admin.get("/api/users/log").json() == {"total": 0, "items": []}


# --- konta z pliku ------------------------------------------------------------------

def row(email, name="Klient", group=""):
    return {"email": email, "name": name, "group": group}


def test_import_checks_every_row_and_saves_nothing(admin, ola):
    admin.post("/api/settings/groups", json={"name": "Żółta sala", "can_download": True})
    rows = [row("a@example.com"), row("A@example.com "), row(OLA["email"]), row("zły"), row("b@example.com", " "), row("c@example.com", group="zolta SALA"), row("d@example.com", group="Nie ma")]
    got = admin.post("/api/users/import/check", json={"rows": rows}).json()["items"]
    assert [bool(x["error"]) for x in got] == [False, True, True, True, True, False, True]
    assert "wcześniej" in got[1]["error"] and "ma już konto" in got[2]["error"] and "Nie ma grupy" in got[6]["error"] and got[5]["group"] == "Żółta sala"
    assert admin.post("/api/users/import", json={"rows": rows}).status_code == 409 and len(query(admin, "SELECT 1 FROM users")) == 2
    for wrong in ([], [row("x@example.com")] * 501, [{**row("x@example.com"), "role": "admin"}]):
        assert admin.post("/api/users/import", json={"rows": wrong}).status_code == 422


def test_import_adds_all_with_own_links(admin):
    admin.post("/api/settings/groups", json={"name": "Firmy", "can_download": True})
    r = admin.post("/api/users/import", json={"rows": [row("a@example.com", "Ala"), row("b@example.com", "Bartek", "firmy"), row("c@example.com", "Celina")]})
    assert r.status_code == 201 and r.headers["cache-control"] == "no-store"
    made = r.json()["items"]
    found = {u["name"]: u for u in admin.get("/api/users").json()["items"]}
    assert found["Bartek"]["group"]["name"] == "Firmy" and found["Bartek"]["can_download"] and not found["Ala"]["can_download"] and found["Ala"]["group"] is None
    assert ("Szef", "created", "3 konta") in log(admin) and len({x["path"] for x in made}) == 3
    ala = other(admin)
    assert ala.post("/api/auth/login", json={"email": "a@example.com", "password": ""}).status_code == 401
    token = made[0]["path"].removeprefix("#/reset/")
    assert ala.post("/api/auth/reset", json={"token": token, "new_password": "haslo-ali"}).status_code == 204
    assert ala.post("/api/auth/login", json={"email": "a@example.com", "password": "haslo-ali"}).status_code == 200
    assert other(admin).post("/api/auth/login", json={"email": "c@example.com", "password": "haslo-ali"}).status_code == 401


def test_import_is_only_for_admin(admin, ola):
    for path in ("/api/users/import", "/api/users/import/check"):
        assert ola.post(path, json={"rows": [row("a@example.com")]}).status_code == 403 and other(admin).post(path, json={"rows": [row("a@example.com")]}).status_code == 401


def test_big_file_is_quick(admin):
    started = time.monotonic()
    assert admin.post("/api/users/import", json={"rows": [row(f"k{i}@example.com") for i in range(500)]}).status_code == 201
    assert time.monotonic() - started < 20 and admin.get("/api/users/summary").json()["total"] == 501
