"""Konto administratora: pierwsze hasło na stronie, zmiana hasła, wylogowanie innych sesji."""
from __future__ import annotations

import io
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from melodex import auth, cli, db
from test_api import PASSWORD, client, library, login  # noqa: F401 — fixtures

NEW = "nowe-haslo-456"


def stored(c, key="admin_password"):
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        return db.get_setting(conn, key)


@pytest.fixture()
def fresh(client):
    """Instalacja bez hasła."""
    with db.closing(db.connect(client.app_settings.db_path)) as conn:
        conn.execute("DELETE FROM settings WHERE key='admin_password'")
    return client


def me(c):
    r = c.get("/api/admin/me")
    assert r.status_code == 200
    return r.json()


def do_setup(c, password=NEW):
    return c.post("/api/admin/setup", json={"password": password})


def change(c, current=PASSWORD, new=NEW):
    return c.put("/api/admin/password", json={"current_password": current, "new_password": new})


def assert_422_text(r):
    assert r.status_code == 422 and isinstance(r.json()["detail"], str) and "znaków" in r.json()["detail"]


def test_setup_sets_password_and_logs_in(fresh):
    assert me(fresh) == {"authenticated": False, "setup_required": True}
    for bad in ("", "12345", "x" * 513):
        assert_422_text(do_setup(fresh, bad))
    assert me(fresh)["setup_required"] is True
    r = do_setup(fresh)
    assert r.status_code == 204
    assert "HttpOnly" in r.headers["set-cookie"] and "SameSite=strict" in r.headers["set-cookie"]
    assert me(fresh) == {"authenticated": True, "setup_required": False}
    assert fresh.get("/api/settings").status_code == 200
    fresh.cookies.clear()
    assert login(fresh, NEW).status_code == 204


def test_setup_refused_when_password_exists(client):
    before = stored(client)
    for password in (NEW, "123"):
        r = do_setup(client, password)
        assert r.status_code == 409 and isinstance(r.json()["detail"], str)
        assert "set-cookie" not in r.headers
    assert stored(client) == before and login(client).status_code == 204


def test_parallel_setup_has_one_winner(fresh, monkeypatch):
    # Bariera po policzeniu skrótu: każde żądanie minęło już wstępne sprawdzenie, rozstrzyga dopiero zapis.
    n, real = 8, auth.hash_password
    barrier = threading.Barrier(n)

    def slow_hash(password):
        hashed = real(password)
        barrier.wait(timeout=30)
        return hashed

    monkeypatch.setattr(auth, "hash_password", slow_hash)
    clients = [TestClient(fresh.app) for _ in range(n)]
    with ThreadPoolExecutor(n) as pool:
        codes = [r.status_code for r in pool.map(lambda i: do_setup(clients[i], f"haslo-nr-{i}"), range(n))]
    assert sorted(codes) == [204] + [409] * (n - 1)
    winner = codes.index(204)
    assert [i for i in range(n) if auth.verify_password(f"haslo-nr-{i}", stored(fresh))] == [winner]
    assert [i for i, c in enumerate(clients) if me(c)["authenticated"]] == [winner]


def test_login_without_password_is_readable_error(fresh):
    for _ in range(6):  # nie ma czego zgadywać, więc nie blokuje
        r = login(fresh)
        assert r.status_code == 401 and "nie jest jeszcze ustawione" in r.json()["detail"]
    assert change(fresh).status_code == 401
    assert do_setup(fresh).status_code == 204


def test_change_requires_session(client):
    assert change(client).status_code == 401
    assert login(client).status_code == 204


def test_change_logs_out_other_sessions(client):
    other = TestClient(client.app)
    assert login(client).status_code == 204 and login(other).status_code == 204
    old_key = stored(client, "secret_key")
    r = change(client)
    assert r.status_code == 204 and "HttpOnly" in r.headers["set-cookie"]
    assert stored(client, "secret_key") != old_key
    assert me(client)["authenticated"] is True
    assert me(other)["authenticated"] is False and other.get("/api/settings").status_code == 401
    assert login(other).status_code == 401 and login(other, NEW).status_code == 204


def test_change_validation(client):
    login(client)
    before = stored(client)
    for bad in ("", "12345", "x" * 513):
        assert_422_text(change(client, new=bad))
    for wrong in ("", "zle-haslo"):
        r = change(client, current=wrong)
        assert r.status_code == 403 and isinstance(r.json()["detail"], str)
    assert stored(client) == before and me(client)["authenticated"] is True


def test_change_shares_login_limit(client):
    login(client)
    for _ in range(3):
        assert change(client, current="zle-haslo").status_code == 403
    for _ in range(2):
        assert login(client, "zle-haslo").status_code == 401
    assert change(client).status_code == 429 and login(client).status_code == 429
    client.app.state.limiter.reset("testclient")
    assert change(client).status_code == 204


def test_stale_change_does_not_overwrite_newer_password(client, monkeypatch):
    login(client)
    real = auth.verify_password

    def verify_then_reset(password, hashed):  # reset z konsoli w trakcie zmiany na stronie
        ok = real(password, hashed)
        with db.closing(db.connect(client.app_settings.db_path)) as conn:
            auth.set_password(conn, "reset-z-konsoli")
        return ok

    monkeypatch.setattr(auth, "verify_password", verify_then_reset)
    assert change(client).status_code == 403
    monkeypatch.undo()
    assert auth.verify_password("reset-z-konsoli", stored(client))


def test_cli_reset_logs_out_sessions(client, monkeypatch):
    login(client)
    monkeypatch.setattr(cli, "load_settings", lambda: client.app_settings)
    monkeypatch.setattr("sys.stdin", io.StringIO("12345\n"))
    assert cli.main(["set-password"]) == 2 and me(client)["authenticated"] is True
    monkeypatch.setattr("sys.stdin", io.StringIO(NEW + "\n"))
    assert cli.main(["set-password"]) == 0
    assert me(client)["authenticated"] is False and login(client, NEW).status_code == 204
