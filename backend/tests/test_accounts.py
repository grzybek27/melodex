"""Konta: pierwsza konfiguracja, przejęcie dawnego hasła, logowanie, sesje, reset hasła, zarządzanie użytkownikami."""
from __future__ import annotations

import io
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from melodex import access, accounts, auth, cli, db
from melodex.main import create_app
from test_api import PASSWORD, by_title, client, library, login as old_login  # noqa: F401 — fixtures

ADMIN = {"email": "szef@example.com", "name": "Szef", "password": PASSWORD}
OLA = {"email": "ola@example.com", "name": "Ola", "password": "haslo-oli"}
USER_KEYS = {"id", "name", "email", "role", "can_download", "access_until", "download_limit", "avatar_url", "created_at", "helper", "clean", "clean_kinds"}


def query(c, sql, *params):
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        return conn.execute(sql, params).fetchall()


def other(c) -> TestClient:
    """Druga przeglądarka na tej samej aplikacji."""
    x = TestClient(c.app)
    x.app_settings = c.app_settings
    return x


def sign_in(c, who):
    return c.post("/api/auth/login", json={"email": who["email"], "password": who["password"]})


def make_admin(c):
    """Przejęcie dawnego hasła; `c` zostaje zalogowany jako administrator."""
    r = c.post("/api/auth/setup", json=ADMIN)
    assert r.status_code == 201, r.text
    return r.json()


def make_user(c, who=OLA, **changes):
    """Konto w osobnej przeglądarce; `c` to administrator, który nadaje `changes`."""
    x = other(c)
    r = x.post("/api/auth/register", json=who)
    assert r.status_code == 201, r.text
    x.user = r.json()
    if changes:
        assert c.patch(f"/api/users/{x.user['id']}", json=changes).status_code == 200
    return x


def me(c):
    return c.get("/api/auth/me").json()


@pytest.fixture()
def fresh(client):
    with db.closing(db.connect(client.app_settings.db_path)) as conn:
        conn.execute("DELETE FROM settings WHERE key='admin_password'")
    return client


@pytest.fixture()
def admin(client):
    client.user = make_admin(client)
    return client


# --- pierwsza konfiguracja i przejęcie -----------------------------------------------

def test_new_installation(fresh):
    assert me(fresh) == {"user": None, "setup": "new", "registration": False, "mail": False, "access": "full",
                         "features": ["list-order", "list-share", "list-import", "navidrome", "history", "profile", "follow", "recommend",
                                      "track-key", "ratings", "mail", "prefs", "inbox", "live-lists", "list_trash", "watches", "comments", "requests", "request-links", "link_preview", "demo", "pitch", "bpm", "content", "mixer", "tempo", "metronome", "mixdown", "clean", "cleanmix", "matching", "voice", "gapless", "arrange", "retempo", "labels", "missing-searches"]}
    for bad in ({"email": "bez-malpy"}, {"email": "a b@c.pl"}, {"name": "  "}, {"name": "x" * 41}, {"name": "a\u202eb"},
                {"password": "12345"}, {"password": "x" * 513}):
        r = fresh.post("/api/auth/setup", json={**ADMIN, **bad})
        assert r.status_code == 422 and isinstance(r.json()["detail"], str), bad
    r = fresh.post("/api/auth/setup", json={"email": " SZEF@Example.com ", "name": " Szef  Główny ", "password": PASSWORD})
    assert r.status_code == 201 and set(r.json()) == USER_KEYS
    assert (r.json()["email"], r.json()["name"], r.json()["role"], r.json()["can_download"]) == \
        ("szef@example.com", "Szef Główny", "admin", True)
    cookie = next(c for c in r.headers.get_list("set-cookie") if c.startswith(accounts.COOKIE))
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Secure" not in cookie
    assert me(fresh)["user"] == r.json() and me(fresh)["setup"] is None and me(fresh)["registration"] is True
    assert fresh.get("/api/settings").status_code == 200
    assert fresh.post("/api/auth/setup", json=ADMIN).status_code == 409
    assert fresh.post("/api/admin/setup", json={"password": PASSWORD}).status_code == 409


def test_claim_needs_current_password(client):
    assert me(client)["setup"] == "claim" and client.get("/api/admin/me").json() == {"authenticated": False, "setup_required": False}
    guest = other(client)
    assert old_login(guest).status_code == 204  # do przejęcia działa po staremu
    assert guest.get("/api/settings").status_code == 200 and guest.get("/api/admin/me").json()["authenticated"] is True
    assert client.post("/api/auth/register", json=OLA).status_code == 403  # jeszcze nie ma komu zarządzać kontami
    r = client.post("/api/auth/setup", json={**ADMIN, "password": "zle-haslo"})
    assert r.status_code == 403 and me(client)["setup"] == "claim"
    make_admin(client)
    assert me(client)["setup"] is None and client.get("/api/admin/me").json() == {"authenticated": True, "setup_required": False}
    # Dawna sesja i samo hasło już nic nie otwierają.
    assert guest.get("/api/settings").status_code == 401 and guest.get("/api/admin/me").json()["authenticated"] is False
    assert old_login(guest).status_code == 409 and "e-mail" in old_login(guest).json()["detail"]
    assert client.put("/api/admin/password", json={"current_password": PASSWORD, "new_password": "nowe-123"}).status_code == 409
    assert not query(client, "SELECT 1 FROM settings WHERE key = 'admin_password'")
    assert sign_in(guest, ADMIN).status_code == 200 and guest.get("/api/settings").status_code == 200
    assert client.post("/api/admin/logout").status_code == 204 and client.get("/api/settings").status_code == 401


def test_claim_shares_login_limit(client):
    for _ in range(5):
        assert client.post("/api/auth/setup", json={**ADMIN, "password": "zle-haslo"}).status_code == 403
    assert client.post("/api/auth/setup", json=ADMIN).status_code == 429 and old_login(client).status_code == 429


@pytest.mark.parametrize("state", ["new", "claim"])
def test_parallel_setup_has_one_winner(client, monkeypatch, state):
    if state == "new":
        with db.closing(db.connect(client.app_settings.db_path)) as conn:
            conn.execute("DELETE FROM settings WHERE key='admin_password'")
    n, barrier = 5, threading.Barrier(5)
    real = accounts.create_admin
    monkeypatch.setattr(accounts, "create_admin", lambda *a, **k: (barrier.wait(30), real(*a, **k))[1])
    browsers = [other(client) for _ in range(n)]
    with ThreadPoolExecutor(n) as pool:
        codes = list(pool.map(lambda i: browsers[i].post("/api/auth/setup", json={**ADMIN, "email": f"a{i}@example.com"}).status_code, range(n)))
    assert sorted(codes) == [201] + [409] * (n - 1)
    assert [r["email"] for r in query(client, "SELECT email FROM users")] == [f"a{codes.index(201)}@example.com"]
    assert [bool(me(b)["user"]) for b in browsers] == [c == 201 for c in codes]


def test_cli_password_during_setup_does_not_survive(fresh, monkeypatch):
    """Hasło ustawione z konsoli w trakcie zakładania konta: konto go nie omija, a potem nie zostaje drugie hasło."""
    real = auth.hash_password

    def slow(password):
        monkeypatch.setattr(auth, "hash_password", real)
        with db.closing(db.connect(fresh.app_settings.db_path)) as conn:
            auth.set_password(conn, "z-konsoli")
        return real(password)

    monkeypatch.setattr(auth, "hash_password", slow)
    assert fresh.post("/api/auth/setup", json=ADMIN).status_code == 409 and me(fresh)["setup"] == "claim"
    make_admin_with = fresh.post("/api/auth/setup", json={**ADMIN, "password": "z-konsoli"})
    assert make_admin_with.status_code == 201
    with db.closing(db.connect(fresh.app_settings.db_path)) as conn:
        assert auth.set_password(conn, "drugie-haslo") is None and db.get_setting(conn, "admin_password") is None


# --- rejestracja i logowanie -----------------------------------------------------------

def test_register_login_logout(admin):
    ola = other(admin)
    r = ola.post("/api/auth/register", json={**OLA, "role": "admin", "can_download": True, "id": 1, "blocked": False})
    assert r.status_code == 201 and r.json()["role"] == "user" and r.json()["can_download"] is False
    assert me(ola)["user"] == r.json() and me(ola)["access"] == "demo"
    taken = other(admin).post("/api/auth/register", json={**OLA, "email": "OLA@EXAMPLE.COM"})
    assert taken.status_code == 409 and "set-cookie" not in taken.headers
    token = ola.cookies[accounts.COOKIE]
    assert not query(admin, "SELECT 1 FROM sessions WHERE token_hash = ?", token)  # w bazie jest tylko skrót
    assert ola.post("/api/auth/logout").status_code == 204 and me(ola)["user"] is None
    ola.cookies.set(accounts.COOKIE, token)
    assert me(ola)["user"] is None  # wylogowanie kończy sesję na serwerze, nie tylko w przeglądarce
    assert sign_in(ola, {**OLA, "email": " Ola@Example.com "}).status_code == 200
    assert ola.post("/api/auth/logout").status_code == 204


def test_secure_cookie_behind_https(admin):
    x = TestClient(admin.app, base_url="https://muzyka.example.com")
    cookies = sign_in(x, ADMIN).headers.get_list("set-cookie")
    assert "Secure" in next(c for c in cookies if c.startswith(accounts.COOKIE))


def test_login_does_not_reveal_accounts(admin, monkeypatch):
    make_user(admin)
    rounds = []
    real = auth.verify_password
    monkeypatch.setattr(auth, "verify_password", lambda p, stored: (rounds.append(stored.split("$")[1]), real(p, stored))[1])
    answers = [other(admin).post("/api/auth/login", json={"email": e, "password": "zle-haslo"}) for e in (OLA["email"], "nikt@example.com")]
    assert [a.status_code for a in answers] == [401, 401] and answers[0].json() == answers[1].json()
    assert len(rounds) == 2 and rounds[0] == rounds[1]  # tyle samo pracy dla nieznanego adresu


def test_login_limit_cannot_be_reset_with_own_account(admin):
    ola = make_user(admin)
    wrong = {**ADMIN, "password": "zgaduje"}
    for _ in range(4):
        assert sign_in(ola, wrong).status_code == 401
    assert sign_in(ola, OLA).status_code == 200
    assert sign_in(ola, wrong).status_code == 401 and sign_in(ola, wrong).status_code == 429
    assert sign_in(ola, OLA).status_code == 429


def test_parallel_guessing_stays_within_limit(admin):
    browsers = [other(admin) for _ in range(12)]
    with ThreadPoolExecutor(12) as pool:
        codes = [r.status_code for r in pool.map(lambda b: sign_in(b, {**ADMIN, "password": "zgaduje"}), browsers)]
    assert codes.count(401) == 5 and codes.count(429) == 7


def test_register_limit_is_separate(admin):
    guest = other(admin)
    codes = [guest.post("/api/auth/register", json={**OLA, "email": ADMIN["email"]}).status_code for _ in range(11)]
    assert codes == [409] * 10 + [429]
    assert sign_in(guest, ADMIN).status_code == 200


def test_registration_can_be_disabled(admin):
    assert admin.get("/api/settings/accounts").json() == {"registration": True, "comments": True, "requests": True, "request_links": True, "data_export": True, "new_access": access.NEW_ACCOUNT}
    assert admin.put("/api/settings/accounts", json={"registration": "nie"}).status_code == 422
    assert admin.put("/api/settings/accounts", json={"registration": False}).json() == {"registration": False, "comments": True, "requests": True, "request_links": True, "data_export": True, "new_access": access.NEW_ACCOUNT}
    guest = other(admin)
    assert me(guest)["registration"] is False and guest.post("/api/auth/register", json=OLA).status_code == 403
    assert guest.put("/api/settings/accounts", json={"registration": True}).status_code == 401


def test_expired_and_forged_sessions(admin):
    guest = other(admin)
    for token in ("", "x", "ą", "9999999999.deadbeef", "' OR 1=1 --"):
        guest.cookies.set(accounts.COOKIE, token.encode("latin-1", "replace").decode("latin-1"))
        assert guest.get("/api/users").status_code == 401
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        conn.execute("UPDATE sessions SET expires_at = ?", (int(time.time()) - 1,))
    assert me(admin)["user"] is None and admin.get("/api/settings").status_code == 401


# --- hasło ------------------------------------------------------------------------------

def test_change_password_logs_out_other_devices(admin):
    ola, phone = make_user(admin), other(admin)
    assert sign_in(phone, OLA).status_code == 200
    link = admin.post(f"/api/users/{ola.user['id']}/reset-link").json()
    change = lambda c, cur, new: c.put("/api/auth/password", json={"current_password": cur, "new_password": new})  # noqa: E731
    assert change(other(admin), OLA["password"], "nowe-haslo").status_code == 401
    assert change(ola, "zle", "nowe-haslo").status_code == 403 and change(ola, OLA["password"], "12345").status_code == 422
    old = ola.cookies[accounts.COOKIE]
    assert change(ola, OLA["password"], "nowe-haslo").status_code == 204
    assert me(ola)["user"] and ola.cookies[accounts.COOKIE] != old and me(phone)["user"] is None
    assert sign_in(phone, OLA).status_code == 401 and sign_in(phone, {**OLA, "password": "nowe-haslo"}).status_code == 200
    reset = other(admin).post("/api/auth/reset", json={"token": link["token"], "new_password": "cudze-haslo"})
    assert reset.status_code == 404  # stary link nie cofnie zmiany hasła


def test_reset_link(admin):
    ola = make_user(admin)
    make = lambda: admin.post(f"/api/users/{ola.user['id']}/reset-link").json()  # noqa: E731
    use = lambda token, new="z-linku-1": other(admin).post("/api/auth/reset", json={"token": token, "new_password": new})  # noqa: E731
    first, link = make(), make()
    assert link["path"] == f"#/reset/{link['token']}" and link["expires_at"].endswith("Z")
    assert not query(admin, "SELECT 1 FROM password_resets WHERE token_hash = ?", link["token"])
    assert use(first["token"]).status_code == 404 and use("").status_code == 404
    assert use(link["token"], "12345").status_code == 422
    assert use(link["token"]).status_code == 204
    assert use(link["token"]).status_code == 404  # jednorazowy
    assert me(ola)["user"] is None and sign_in(ola, {**OLA, "password": "z-linku-1"}).status_code == 200
    late = make()
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        assert abs(conn.execute("SELECT expires_at FROM password_resets").fetchone()[0] - time.time() - 86400) < 60
        conn.execute("UPDATE password_resets SET expires_at = ?", (int(time.time()) - 1,))
    assert use(late["token"]).status_code == 404
    assert admin.post("/api/users/999/reset-link").status_code == 404


def test_parallel_reset_works_once(admin):
    ola = make_user(admin)
    token = admin.post(f"/api/users/{ola.user['id']}/reset-link").json()["token"]
    with ThreadPoolExecutor(4) as pool:
        codes = list(pool.map(lambda i: other(admin).post("/api/auth/reset", json={"token": token, "new_password": f"haslo-{i}00"}).status_code, range(4)))
    assert sorted(codes) == [204, 404, 404, 404]


def test_login_loses_race_with_block_and_password_change(admin, monkeypatch):
    ola = make_user(admin)
    real = accounts.verify
    for action in (lambda conn: conn.execute("UPDATE users SET blocked = 1 WHERE id = ?", (ola.user["id"],)),
                   lambda conn: conn.execute("UPDATE users SET blocked = 0, password_hash = 'x' WHERE id = ?", (ola.user["id"],)),
                   lambda conn: conn.execute("DELETE FROM users WHERE id = ?", (ola.user["id"],))):
        with db.closing(db.connect(admin.app_settings.db_path)) as conn:
            conn.execute("UPDATE users SET blocked = 0, password_hash = ? WHERE id = ?", (auth.hash_password(OLA["password"]), ola.user["id"]))

        def verify(password, user):
            ok = real(password, user)
            with db.closing(db.connect(admin.app_settings.db_path)) as conn:
                action(conn)  # w trakcie sprawdzania hasła
            return ok

        monkeypatch.setattr(accounts, "verify", verify)
        late = other(admin)
        assert sign_in(late, OLA).status_code == 401 and accounts.COOKIE not in late.cookies
        monkeypatch.setattr(accounts, "verify", real)


# --- zarządzanie kontami ------------------------------------------------------------------

def test_users_only_for_admin(admin):
    ola = make_user(admin)
    uid = admin.user["id"]
    calls = [("GET", "/api/users", None), ("PATCH", f"/api/users/{ola.user['id']}", {"role": "admin"}), ("DELETE", f"/api/users/{uid}", None),
             ("POST", f"/api/users/{uid}/reset-link", None), ("GET", "/api/settings/accounts", None),
             ("PUT", "/api/settings/accounts", {"registration": False}), ("GET", "/api/settings", None), ("POST", "/api/scan", None)]
    for method, url, body in calls:
        assert ola.request(method, url, json=body).status_code == 403, url
        assert other(admin).request(method, url, json=body).status_code == 401, url
    assert me(ola)["user"]["role"] == "user" and ola.get("/api/admin/me").json()["authenticated"] is False


def test_users_list_and_update(admin):
    ola = make_user(admin, {**OLA, "name": "Ola Żółć"})
    r = admin.get("/api/users").json()
    assert r["total"] == 2 and [set(u) for u in r["items"]] == [USER_KEYS | {"blocked", "last_active", "group"}] * 2
    assert [u["name"] for u in admin.get("/api/users", params={"q": "zolc"}).json()["items"]] == ["Ola Żółć"]
    assert admin.get("/api/users", params={"q": "@example", "limit": 1, "offset": 1}).json()["items"][0]["name"] == "Ola Żółć"
    url = f"/api/users/{ola.user['id']}"
    for bad in ({"role": "root"}, {"blocked": 1}, {"password_hash": "x"}, {"email": "x@y.pl"}, {"id": 5}, {"role": None}):
        assert admin.patch(url, json=bad).status_code == 422, bad
    assert admin.patch(url, json={"can_download": True}).json()["can_download"] is True and me(ola)["access"] == "full"
    assert admin.patch(url, json={"can_download": False}).json()["can_download"] is False and me(ola)["access"] == "demo"
    assert admin.patch(url, json={"role": "admin"}).json()["can_download"] is True and ola.get("/api/users").status_code == 200
    r = admin.patch(url, json={"role": "user"}).json()
    assert r["can_download"] is False and ola.get("/api/users").status_code == 403  # działa od razu, bez nowej sesji
    assert admin.patch("/api/users/999", json={"blocked": True}).status_code == 404


def test_block_and_delete_end_sessions(admin):
    ola = make_user(admin)
    url, token = f"/api/users/{ola.user['id']}", ola.cookies[accounts.COOKIE]
    assert admin.patch(url, json={"blocked": True}).json()["blocked"] is True
    assert me(ola)["user"] is None and sign_in(ola, OLA).status_code == 403
    assert sign_in(ola, {**OLA, "password": "zle"}).status_code == 401  # blokadę widzi tylko ten, kto zna hasło
    assert admin.patch(url, json={"blocked": False}).status_code == 200
    ola.cookies.set(accounts.COOKIE, token)
    assert me(ola)["user"] is None  # odblokowanie nie ożywia starych sesji
    ola.cookies.clear()
    assert sign_in(ola, OLA).status_code == 200
    assert admin.delete(url).status_code == 204 and admin.delete(url).status_code == 404
    assert me(ola)["user"] is None and not query(admin, "SELECT 1 FROM sessions WHERE user_id = ?", ola.user["id"])
    again = make_user(admin)
    assert again.user["id"] > ola.user["id"]  # id konta nie wraca do obiegu


def test_last_active_admin_stays(admin):
    url = f"/api/users/{admin.user['id']}"
    ola = make_user(admin, role="admin", blocked=True)
    for call in (lambda: admin.patch(url, json={"role": "user"}), lambda: admin.patch(url, json={"blocked": True}), lambda: admin.delete(url)):
        r = call()
        assert r.status_code == 409 and "administrator" in r.json()["detail"]
    r = admin.request("DELETE", "/api/me", json={"password": PASSWORD})
    assert r.status_code == 409 and "administrator" in r.json()["detail"]  # drugi jest zablokowany, więc się nie liczy
    assert me(admin)["user"]["role"] == "admin"  # razem z odmową cofa się cała zmiana, także koniec sesji
    assert admin.patch(f"/api/users/{ola.user['id']}", json={"blocked": False}).status_code == 200
    assert admin.delete(url).status_code == 409  # własnego konta nie usuwa się przez panel użytkowników
    assert sign_in(ola, OLA).status_code == 200 and ola.delete(url).status_code == 204


def test_admins_cannot_remove_each_other_at_once(admin):
    for how in ("DELETE", "PATCH"):
        ola = make_user(admin, {**OLA, "email": f"{how}@example.com"}, role="admin")
        ids = [r["id"] for r in query(admin, "SELECT id FROM users WHERE role = 'admin' ORDER BY id")]
        barrier = threading.Barrier(2)

        def hit(pair):
            c, target = pair
            barrier.wait(10)
            return c.request(how, f"/api/users/{target}", json={"role": "user"} if how == "PATCH" else None).status_code

        with ThreadPoolExecutor(2) as pool:
            codes = list(pool.map(hit, [(admin, ola.user["id"]), (ola, ids[0])]))
        left = query(admin, "SELECT COUNT(*) FROM users WHERE role = 'admin' AND blocked = 0")[0][0]
        assert left == 1 and sum(c in (200, 204) for c in codes) == 1, codes
        if me(admin)["user"] is None or me(admin)["user"]["role"] != "admin":
            admin.cookies = ola.cookies


def test_statistics_reset_asks_for_own_password(admin):
    ola = make_user(admin, role="admin")
    admin.post(f"/api/tracks/{by_title(admin, 'Boten Anna')['id']}/play")
    reset = lambda c, password: c.post("/api/settings/stats/reset", json={"password": password, "plays": True})  # noqa: E731
    assert reset(ola, PASSWORD).status_code == 403  # hasło innego administratora
    assert reset(ola, OLA["password"]).status_code == 200 and reset(admin, PASSWORD).status_code == 200


# --- konsola i migracja ---------------------------------------------------------------------

def run_cli(c, monkeypatch, *args, stdin=""):
    monkeypatch.setattr(cli, "load_settings", lambda: c.app_settings)
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    return cli.main(list(args))


def test_cli_rescues_admin_account(admin, monkeypatch, capsys):
    assert run_cli(admin, monkeypatch, "set-password", stdin="12345\n") == 2
    assert run_cli(admin, monkeypatch, "set-password", stdin="z-konsoli\n") == 0  # jeden administrator: bez e-maila
    assert me(admin)["user"] is None and sign_in(admin, {**ADMIN, "password": "z-konsoli"}).status_code == 200
    make_user(admin, role="admin")
    make_user(admin, {**OLA, "email": "zwykly@example.com"})
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        conn.execute("UPDATE users SET blocked = 1 WHERE email = ?", (OLA["email"],))
    capsys.readouterr()
    assert run_cli(admin, monkeypatch, "admins") == 0 and capsys.readouterr().out.split() == [ADMIN["email"], OLA["email"]]
    assert run_cli(admin, monkeypatch, "set-password", stdin="inne-haslo\n") == 2 and OLA["email"] in capsys.readouterr().err
    assert run_cli(admin, monkeypatch, "set-password", "zwykly@example.com", stdin="inne-haslo\n") == 2
    assert run_cli(admin, monkeypatch, "set-password", "OLA@example.com", stdin="inne-haslo\n") == 0
    assert sign_in(other(admin), {**OLA, "password": "inne-haslo"}).status_code == 200  # zdejmuje też blokadę
    capsys.readouterr()
    assert run_cli(admin, monkeypatch, "info") == 0 and json.loads(capsys.readouterr().out)["admin_password_set"] is True


def test_migration_from_v6(client):
    """Baza v6 z danymi: nic nie ginie, a ponowne uruchomienie (także równoległe) jest bezpieczne."""
    s = client.app_settings
    t = by_title(client, "Boten Anna")
    client.post(f"/api/tracks/{t['id']}/play")
    with db.closing(sqlite3.connect(s.db_path)) as conn:
        conn.executescript("DROP TRIGGER tr_tracks_gone; ALTER TABLE tracks DROP COLUMN fingerprint; ALTER TABLE tracks DROP COLUMN file_genre; "
                           "ALTER TABLE tracks DROP COLUMN nav_genre; DROP TABLE list_members; DROP TABLE list_items; DROP TABLE lists; "
                           "DROP TABLE favorites; DROP TABLE password_resets; DROP TABLE sessions; DROP TABLE users; DROP TABLE gone_tracks; "
                           "PRAGMA user_version = 6;")
        before = conn.execute("SELECT id, path, plays, added_at FROM tracks ORDER BY id").fetchall()
        settings = conn.execute("SELECT * FROM settings ORDER BY key").fetchall()
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: db.init(s.db_path), range(4)))
    with TestClient(create_app(s, background=False)) as c:
        assert me(c)["setup"] == "claim" and by_title(c, "Boten Anna")["plays"] == 1
        with db.closing(sqlite3.connect(s.db_path)) as conn:
            assert conn.execute("SELECT id, path, plays, added_at FROM tracks ORDER BY id").fetchall() == before
            assert conn.execute("SELECT * FROM settings ORDER BY key").fetchall() == settings
            assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert c.post("/api/auth/setup", json=ADMIN).status_code == 201
    db.init(s.db_path)
    assert len(query(client, "SELECT 1 FROM users")) == 1
