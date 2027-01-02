"""Ostrzeżenie o dzieleniu konta: liczy urządzenia aktywne w tym samym kwadransie, niczego nie blokuje i nie zdradza adresów."""
from __future__ import annotations

import time

import pytest
from melodex import accounts, db, sharing
from test_accounts import OLA, admin, me, other  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_lists import ola  # noqa: F401 — fixtures

URL = "/api/settings/sharing"


def use(c, user, devices, at=None, ip=lambda i: f"10.0.0.{i}"):
    """Logowania i aktywność z tylu różnych urządzeń w jednej chwili."""
    now = at or time.time()
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        for i in range(devices):
            with db.transaction(conn):
                conn.execute("INSERT INTO sessions(token_hash, user_id, created_at, expires_at, last_seen, user_agent, ip) VALUES(?, ?, ?, ?, ?, ?, ?)",
                             (f"{now}-{i}-{time.time_ns()}", user["id"], accounts.iso(now), int(now) + 9999999, accounts.iso(now), f"Telefon {i}", ip(i)))
                sharing.note(conn, user["id"], now)


def warnings(c):
    r = c.get(URL)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    return r.json()["items"]


def test_too_many_devices_at_once(admin, ola):
    assert admin.get(URL).json() == {"on": True, "limit": 3, "items": []}
    use(admin, ola.user, 2)                                     # z testową przeglądarką razem trzy
    assert warnings(admin) == []
    use(admin, ola.user, 4)
    w = warnings(admin)[0]
    assert w["user"]["name"] == ola.user["name"] and (w["devices"], w["addresses"], w["days"]) == (5, 5, 1) and "10.0.0" not in admin.get(URL).text
    assert {"kind": "sharing", "count": 1} in admin.get("/api/settings/dashboard").json()["todo"]
    assert me(ola)["user"] and ola.get("/api/me/favorites").status_code == 200        # nic nie blokuje
    assert ola.get(URL).status_code == 403


def test_one_after_another_is_fine(admin, ola):
    now = time.time()
    for i in range(6):
        use(admin, ola.user, 1, now - (6 - i) * 3600, ip=lambda _, i=i: f"10.0.1.{i}")
    use(admin, ola.user, 1, now - 3000); use(admin, ola.user, 1, now - 3000); use(admin, ola.user, 1, now - 3000)   # to samo urządzenie zalogowane trzy razy
    assert warnings(admin) == []


def test_more_days_then_fine(admin, ola, monkeypatch):
    now = time.time()
    use(admin, ola.user, 5, now - 3 * 86400); use(admin, ola.user, 4, now - 2 * 86400); use(admin, ola.user, 4, now)
    w = warnings(admin)[0]
    assert (w["days"], w["devices"]) == (3, 5)
    assert admin.post(f"{URL}/{ola.user['id']}/fine").status_code == 204 and warnings(admin) == []
    use(admin, ola.user, 8, now)
    assert warnings(admin) == [] and admin.post(f"{URL}/999/fine").status_code == 404
    monkeypatch.setattr(sharing.time, "time", lambda: now + 31 * 86400)
    use(admin, ola.user, 4, now + 31 * 86400)
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:      # sesja administratora też już wygasła
        assert sharing.found(conn)[0]["days"] == 1


def test_settings(admin, ola):
    use(admin, ola.user, 5)
    assert len(warnings(admin)) == 1 and admin.put(URL, json={"limit": 10}).json()["items"] == [] and len(admin.put(URL, json={"limit": 3}).json()["items"]) == 1
    for bad in ({"limit": 0}, {"limit": 21}, {"on": 1}, {"inne": 1}):
        assert admin.put(URL, json=bad).status_code == 422
    admin.put(URL, json={"on": False})
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM account_sharing").fetchone()[0] == 0
    use(admin, ola.user, 5)
    assert admin.put(URL, json={"on": True}).json()["items"] == []
    use(admin, admin.user, 9)
    assert warnings(admin) == []                                # administrator może mieć ich dowolnie wiele


def test_real_logins_are_counted(admin, ola):
    for i in range(3):
        r = other(admin).post("/api/auth/login", json={"email": OLA["email"], "password": OLA["password"]}, headers={"user-agent": f"Przegladarka {i}"})
        assert r.status_code == 200
    assert warnings(admin)[0]["devices"] == 4
