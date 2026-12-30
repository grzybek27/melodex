"""Dostęp na czas i limit pobrań: każda trasa z pełnym plikiem, granice okresów, Range, równoległe żądania i ustawianie przez administratora."""
from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest

from melodex import access, db, users
from test_access import DEMO, PITCHED, STEM, leaks, request, shop  # noqa: F401 — fixtures
from test_accounts import OLA, accounts, admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import by_title, client, library, tracks  # noqa: F401 — fixtures
from test_users import bulk, log, names, url

T = "/api/tracks/{track_id}"
# Każda trasa z access.FULL_ONLY musi być w jednym z tych zbiorów. Nowa trasa z plikiem do pobrania woła access.charge albo main.send_download.
DOWNLOADS = {("GET", f"{T}/download"), ("POST", "/api/download/zip"), ("GET", f"{T}/pitch/{{semitones}}/download"), ("GET", f"{T}/stems/{{stem}}/download"),
             ("GET", f"{T}/mixes/{{name}}/file"), ("GET", f"{T}/arranged/{{name}}/file"), ("GET", f"{T}/retimed/{{name}}/file"), ("GET", f"{T}/instruments/{{name}}/download")}
LISTENING = {("POST", f"{T}/pitch"), ("GET", f"{T}/pitch/{{semitones}}/stream"), ("POST", f"{T}/stems"), ("GET", f"{T}/stems/{{stem}}/stream"),
             ("GET", f"{T}/stems/mix/stream"), ("GET", f"{T}/stems/mix_level/stream"), ("GET", f"{T}/karaoke"), ("GET", f"{T}/beats"), ("POST", f"{T}/retimed"), ("GET", f"{T}/retimed/{{name}}"), ("GET", f"{T}/retimed/{{name}}/stream"), ("POST", f"{T}/arranged"), ("GET", f"{T}/arranged/{{name}}"), ("GET", f"{T}/arranged/{{name}}/stream"), ("POST", f"{T}/mixes"), ("GET", f"{T}/mixes/{{name}}"),
             ("GET", f"{T}/mixes/{{name}}/stream"), ("POST", f"{T}/clean"), ("GET", f"{T}/instruments"), ("POST", f"{T}/instruments"), ("GET", f"{T}/instruments/{{name}}/stream")}
RANGES = ({}, {"Range": "bytes=0-"}, {"Range": "bytes=1-"}, {"Range": "bytes=100-200"}, {"Range": "bytes=-300"}, {"Range": "bytes=0-10,20-30"})
NOON = datetime(2026, 12, 27, 12, 0)


@pytest.fixture()
def clock(monkeypatch):
    """Zegar serwera, który test przestawia: clock(datetime)."""
    set_to = lambda at: monkeypatch.setattr(access, "now", lambda: at)  # noqa: E731
    set_to(NOON)
    return set_to


def give(c, x, **changes):
    r = c.patch(url(x), json=changes)
    assert r.status_code == 200, r.text
    return r.json()


def limit(count, period="day"):
    return {"count": count, "period": period}


def charged(c):
    return sorted(r["item"] for r in query(c, "SELECT item FROM download_log"))


def allow_everything(c):
    """Separacja i karaoke dla każdego, żeby odmowa mogła wynikać tylko z dostępu albo limitu."""
    assert c.put("/api/settings/stems", json={"access": "everyone"}).status_code == 200
    assert c.put("/api/settings/processing", json={"features": {"karaoke": True, "mixer": True}}).status_code == 200


# --- każda trasa --------------------------------------------------------------------

def test_every_full_route_is_a_download_or_listening():
    assert DOWNLOADS | LISTENING == access.FULL_ONLY and not DOWNLOADS & LISTENING


def test_after_the_last_day_no_route_gives_a_full_file(shop, clock):
    allow_everything(shop)
    ola, tid = make_user(shop), shop.track["id"]
    give(shop, ola, can_download=True, access_until="2026-12-31", download_limit=limit(100))
    clock(datetime(2026, 12, 31, 23, 59, 59))  # ostatni dzień liczy się w całości
    assert me(ola)["access"] == "full" and ola.get(f"/api/tracks/{tid}/stream").content == shop.whole
    for method, path in access.FULL_ONLY:
        assert request(ola, method, path, tid).status_code in (200, 202), path
    counted, downloads = charged(shop), by_title(shop, "Boten Anna")["downloads"]

    clock(datetime(2027, 1, 1))
    assert me(ola)["access"] == "demo" and me(ola)["user"]["id"] == ola.user["id"]  # bez wylogowania
    for method, path in access.FULL_ONLY:
        for headers in RANGES:
            for m in (method, "HEAD") if method == "GET" and not path.endswith(("karaoke", "beats", "{name}", "/instruments")) else (method,):
                r = request(ola, m, path, tid, headers=headers)
                assert r.status_code == 403 and not leaks(shop, r.content), (m, path, headers)
    for headers in RANGES:
        r = ola.get(f"/api/tracks/{tid}/stream", headers=headers)
        assert r.status_code in (200, 206) and r.content in DEMO, headers
    assert ola.post("/api/download/zip", data={"ids": str(tid)}).status_code == 403
    assert charged(shop) == counted and by_title(shop, "Boten Anna")["downloads"] == downloads
    assert give(shop, ola, can_download=True, access_until="2027-01-01")["can_download"] is True
    assert ola.get(f"/api/tracks/{tid}/download").content == shop.whole  # przedłużenie działa od razu


def test_used_up_limit_closes_every_download_and_no_listening(shop, clock):
    allow_everything(shop)
    ola, tid = make_user(shop), shop.track["id"]
    give(shop, ola, can_download=True, download_limit=limit(1))
    assert ola.get(f"/api/tracks/{by_title(shop, 'Życie Nie Rozpieszcza')['id']}/download").status_code == 200
    counted, downloads = charged(shop), by_title(shop, "Boten Anna")["downloads"]
    assert len(counted) == 1
    for method, path in DOWNLOADS:
        for headers in RANGES:
            for m in (method, "HEAD") if method == "GET" else (method,):
                r = request(ola, m, path, tid, headers=headers)
                assert r.status_code == 429 and not leaks(shop, r.content), (m, path, headers)
                assert int(r.headers["retry-after"]) == 12 * 3600
                if m != "HEAD":
                    assert r.json()["detail"] == "Limit pobrań jest wyczerpany (1 na dzień). Następne od 28.12.2026."
    assert ola.post("/api/download/zip", data={"ids": str(tid)}).status_code == 429
    for method, path in LISTENING:
        r = request(ola, method, path, tid)
        assert r.status_code in (200, 202) and "content-disposition" not in r.headers, path
    assert ola.get(f"/api/tracks/{tid}/stream").content == shop.whole
    assert charged(shop) == counted and by_title(shop, "Boten Anna")["downloads"] == downloads
    assert me(ola)["quota"] == {"count": 1, "period": "day", "used": 1, "left": 0, "resets_at": access._utc(datetime(2026, 12, 28))}


# --- co i jak się liczy --------------------------------------------------------------

def test_every_way_of_downloading_counts(shop, clock):
    ola, tid, second = make_user(shop), shop.track["id"], by_title(shop, "Życie Nie Rozpieszcza")["id"]
    give(shop, ola, can_download=True, download_limit=limit(4, "month"))
    assert ola.get(f"/api/tracks/{tid}/pitch/2/download").content == PITCHED and ola.get(f"/api/tracks/{tid}/stems/vocals/download").content == STEM
    assert ola.post("/api/download/zip", json={"ids": [tid, second, tid]}).content[:2] == b"PK"
    assert charged(shop) == sorted([f"track:{tid}", f"track:{second}", f"pitch:{tid}:2", f"stem:{tid}:vocals"])
    assert ola.get(f"/api/tracks/{tid}/download").content == shop.whole  # był już w ZIP-ie
    assert me(ola)["quota"]["left"] == 0 and len(charged(shop)) == 4


@pytest.mark.parametrize("path", ["download", "pitch/2/download", "stems/vocals/download", "mixes/0v0i100/file"])
@pytest.mark.parametrize("header", ["bytes=0-", "bytes=1-", "bytes=-1", "bytes=5-9", "BYTES = 1-", "bytes=0-1,3-"])
def test_any_range_counts_once(shop, clock, path, header):
    ola, tid = make_user(shop), shop.track["id"]
    give(shop, ola, can_download=True, download_limit=limit(1))
    assert ola.head(f"/api/tracks/{tid}/{path}").status_code == 200 and charged(shop) == []  # HEAD nic nie oddaje
    for _ in range(3):
        assert ola.get(f"/api/tracks/{tid}/{path}", headers={"Range": header}).status_code in (200, 206)
    assert len(charged(shop)) == 1
    other_path = "stems/instrumental/download" if path != "download" else "pitch/2/download"
    assert ola.get(f"/api/tracks/{tid}/{other_path}", headers={"Range": header}).status_code == 429


def test_failed_requests_do_not_count(shop, clock):
    ola, tid = make_user(shop), shop.track["id"]
    give(shop, ola, can_download=True, download_limit=limit(5))
    for path, headers, code in (("99999/download", {}, 404), (f"{tid}/pitch/3/download", {}, 409), (f"{tid}/stems/bas/download", {}, 404),
                                (f"{tid}/download", {"Range": f"bytes={len(shop.whole)}-"}, 416)):
        assert ola.get(f"/api/tracks/{path}", headers=headers).status_code == code
    assert ola.post("/api/download/zip", json={"ids": [tid, 99999]}).status_code == 404
    assert charged(shop) == []


def test_zip_over_the_rest_is_refused_whole(shop, clock):
    ola, tid = make_user(shop), shop.track["id"]
    ids = [tid, by_title(shop, "Życie Nie Rozpieszcza")["id"], by_title(shop, "01 Utwór bezimienny")["id"]]
    give(shop, ola, can_download=True, download_limit=limit(2))
    r = ola.post("/api/download/zip", json={"ids": ids})
    assert r.status_code == 429 and r.json()["detail"] == \
        "Za dużo utworów naraz: 3, a w limicie zostało 2 (2 na dzień). Zaznacz mniej albo poczekaj do 28.12.2026."
    assert charged(shop) == [] and by_title(shop, "Boten Anna")["downloads"] == 0
    assert ola.get(f"/api/tracks/{tid}/download").status_code == 200
    assert ola.post("/api/download/zip", json={"ids": ids[:2]}).status_code == 200  # pierwszy już zaliczony, więc nowy jest tylko drugi
    assert ola.post("/api/download/zip", json={"ids": ids}).status_code == 429 and len(charged(shop)) == 2


def test_parallel_requests_cannot_exceed_or_double(shop, clock):
    ola, tid = make_user(shop), shop.track["id"]
    give(shop, ola, can_download=True, download_limit=limit(2))
    paths = [f"/api/tracks/{by_title(shop, t)['id']}/download" for t in ("Boten Anna", "Życie Nie Rozpieszcza", "01 Utwór bezimienny")]
    paths += [f"/api/tracks/{tid}/pitch/2/download", f"/api/tracks/{tid}/stems/vocals/download"]

    def get(job):
        c = other(shop)
        c.cookies = ola.cookies
        path, header = job
        return path, c.get(path, headers=header).status_code

    jobs = [(p, h) for h in ({}, {"Range": "bytes=1-"}, {"Range": "bytes=-5"}, {"Range": "bytes=0-"}) for p in paths]
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(get, jobs))
    assert {code for _, code in got} <= {200, 206, 429}
    assert len({p for p, code in got if code != 429}) == 2 and len(charged(shop)) == 2


def test_periods_follow_the_server_calendar(shop, clock):
    ola, tid = make_user(shop), shop.track["id"]
    first, second = f"/api/tracks/{tid}/download", f"/api/tracks/{tid}/pitch/2/download"
    give(shop, ola, can_download=True, download_limit=limit(1))
    clock(datetime(2026, 12, 27, 23, 30))
    assert ola.get(first).status_code == 200 and ola.get(second).status_code == 429
    clock(datetime(2026, 12, 28, 0, 10))
    assert ola.get(first, headers={"Range": "bytes=100-"}).status_code == 206 and me(ola)["quota"]["left"] == 1  # wznowienie po północy
    assert ola.get(second).status_code == 200 and me(ola)["quota"]["left"] == 0
    clock(datetime(2026, 12, 28, 23, 45))
    assert ola.get(first).status_code == 429  # po dobie to już nowe pobranie

    give(shop, ola, download_limit=limit(2, "month"))
    assert me(ola)["quota"]["used"] == 2 and me(ola)["quota"]["resets_at"] == access._utc(datetime(2027, 1, 1))
    clock(datetime(2026, 12, 31, 23, 59))
    assert ola.get(f"/api/tracks/{tid}/stems/vocals/download").status_code == 429
    clock(datetime(2027, 1, 1))
    assert me(ola)["quota"]["left"] == 2 and ola.get(f"/api/tracks/{tid}/stems/vocals/download").status_code == 200
    clock(datetime(2027, 3, 1))
    assert ola.get(first).status_code == 200 and charged(shop) == [f"track:{tid}"]  # stare wpisy znikają


def test_admin_and_accounts_without_limit(shop, clock):
    ola, tid = make_user(shop, can_download=True), shop.track["id"]
    for c in (shop, ola):
        for path in ("download", "pitch/2/download", "stems/vocals/download"):
            assert c.get(f"/api/tracks/{tid}/{path}").status_code == 200
        assert me(c)["quota"] is None
    assert charged(shop) == [] and "quota" not in me(other(shop))
    # Awans znosi termin i limit, a powrót do zwykłego konta je przywraca.
    give(shop, ola, can_download=True, access_until="2026-12-27", download_limit=limit(1))
    assert ola.get(f"/api/tracks/{tid}/download").status_code == 200
    clock(NOON + timedelta(days=1))
    assert give(shop, ola, role="admin")["access_until"] is None and me(ola)["access"] == "full"
    assert ola.get(f"/api/tracks/{tid}/pitch/2/download").status_code == 200
    assert give(shop, ola, role="user")["can_download"] is False and me(ola)["access"] == "demo"


# --- ustawianie ----------------------------------------------------------------------

def test_admin_sets_and_removes(shop, clock):
    ola = make_user(shop)
    assert (ola.user["access_until"], ola.user["download_limit"]) == (None, None)
    u = give(shop, ola, can_download=True, access_until="2027-01-31", download_limit=limit(10, "month"))
    assert (u["can_download"], u["access_until"], u["download_limit"]) == (True, "2027-01-31", limit(10, "month"))
    assert me(ola)["user"]["access_until"] == "2027-01-31" and shop.get(url(ola)).json()["quota"]["left"] == 10
    give(shop, ola, can_download=True, access_until="2027-01-31", download_limit=limit(10, "month"))  # bez zmian, bez wpisu
    assert give(shop, ola, download_limit=None)["access_until"] == "2027-01-31"  # limit nie rusza terminu
    assert give(shop, ola, can_download=True)["access_until"] is None  # bez daty = bez końca
    assert give(shop, ola, can_download=False, download_limit=limit(3))["download_limit"] == limit(3)
    entries = [(e["action"], e["detail"]) for e in shop.get("/api/users/log").json()["items"]]
    assert entries == [("limit_on", "3 na dzień"), ("access_off", None), ("access_on", None), ("limit_off", None),
                       ("limit_on", "10 na miesiąc"), ("access_on", "do 31.01.2027")]
    for bad in ({"access_until": "2027-01-31"}, {"can_download": False, "access_until": "2027-01-31"}, {"can_download": True, "access_until": "2026-12-26"},
                {"can_download": True, "access_until": "2027-02-30"}, {"can_download": True, "access_until": "jutro"}, {"can_download": True, "access_until": 5},
                {"download_limit": 5}, {"download_limit": limit(0)}, {"download_limit": limit(5, "week")}, {"download_limit": limit("5")},
                {"download_limit": {"count": 5}}, {"dl_limit": 5}, {"download_limit": {**limit(5), "x": 1}}):
        assert shop.patch(url(ola), json=bad).status_code == 422, bad
    for body, why in (({"can_download": True, "access_until": "2027-01-31"}, users.ALWAYS_FULL), ({"download_limit": limit(1)}, users.NO_LIMIT)):
        r = shop.patch(url(shop), json=body)
        assert r.status_code == 409 and r.json()["detail"] == why
    assert ola.patch(url(ola), json={"download_limit": None}).status_code == 403


def test_bulk_and_filters(shop, clock):
    ola, ewa = make_user(shop), make_user(shop, {**OLA, "email": "ewa@example.com", "name": "Ewa"})
    everyone = [shop.user["id"], ola.user["id"], ewa.user["id"]]
    r = bulk(shop, everyone, can_download=True, access_until="2026-12-28").json()
    assert (r["changed"], r["unchanged"], [f["reason"] for f in r["failed"]]) == (2, 0, [users.ALWAYS_FULL])
    r = bulk(shop, everyone, download_limit=limit(7)).json()
    assert (r["changed"], [f["reason"] for f in r["failed"]]) == (2, [users.NO_LIMIT])
    assert bulk(shop, [ola.user["id"]], download_limit=None).json()["changed"] == 1 and bulk(shop, [ola.user["id"]], download_limit=None).json()["unchanged"] == 1
    for bad in ({"access_until": "2026-12-28"}, {"can_download": True, "download_limit": None}, {"blocked": True, "download_limit": None}, {"can_download": False, "access_until": "2026-12-28"}):
        assert bulk(shop, everyone, **bad).status_code == 422, bad
    assert names(shop, access="full") == ["Szef", "Ola", "Ewa"] and shop.get("/api/users/summary").json()["full"] == 3
    clock(datetime(2026, 12, 29))
    assert names(shop, access="full") == ["Szef"] and names(shop, access="demo") == ["Ola", "Ewa"] and shop.get("/api/users/summary").json()["full"] == 1
    late = shop.get("/api/users", params={"q": "ewa"}).json()["items"][0]
    assert (late["can_download"], late["access_until"], late["download_limit"]) == (False, "2026-12-28", limit(7))


def test_defaults_for_new_accounts(shop, clock):
    settings = "/api/settings/accounts"
    assert shop.get(settings).json()["new_access"] == access.NEW_ACCOUNT
    rule = {"can_download": True, "days": 7, "download_limit": limit(5), "group_id": None}
    assert shop.put(settings, json={"new_access": rule}).json()["new_access"] == rule
    assert shop.put(settings, json={"comments": True}).json()["new_access"] == rule  # inne ustawienia go nie kasują
    ola = make_user(shop)
    assert (ola.user["can_download"], ola.user["access_until"], ola.user["download_limit"]) == (True, "2027-01-03", limit(5))
    added = lambda **x: shop.post("/api/users", json={"email": f"{len(x)}{x.get('role', '')}@example.com", "name": "X", **x})  # noqa: E731
    assert added().json()["user"]["access_until"] == "2027-01-03"
    plain = added(can_download=False, download_limit=None).json()["user"]
    assert (plain["can_download"], plain["access_until"], plain["download_limit"]) == (False, None, None)
    dated = added(can_download=True, access_until="2026-12-30", download_limit=limit(1)).json()["user"]
    assert (dated["access_until"], dated["download_limit"]) == ("2026-12-30", limit(1)) and shop.get("/api/users/log").json()["items"][0]["detail"] == "z pełnym dostępem do 30.12.2026"
    assert added(role="admin").json()["user"]["download_limit"] is None and added(role="admin", download_limit=limit(1)).status_code == 422
    for bad in ({"days": 0}, {"days": 4000}, {"days": 1.5}, {"can_download": 1}, {"download_limit": limit(-1)}, {"x": 1}):
        assert shop.put(settings, json={"new_access": bad}).status_code == 422, bad
    shop.put(settings, json={"new_access": {}})
    assert make_user(shop, {**OLA, "email": "z@example.com"}).user["can_download"] is False and me(ola)["access"] == "full"  # nowe zasady nie ruszają starych kont


def test_migration_from_v14(shop, clock):
    ola, path = make_user(shop, can_download=True), shop.app_settings.db_path
    with db.closing(sqlite3.connect(path)) as conn:
        conn.executescript("DROP TABLE download_log; ALTER TABLE account_log DROP COLUMN detail; ALTER TABLE users DROP COLUMN access_until; "
                           "ALTER TABLE users DROP COLUMN dl_limit; ALTER TABLE users DROP COLUMN dl_period; PRAGMA user_version = 14;")
        dump = lambda: conn.execute("SELECT id, email, role, can_download, blocked FROM users ORDER BY id").fetchall()  # noqa: E731
        before = dump()
        db.init(path)
        db.init(path)
        assert dump() == before and conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION >= 16
    assert me(ola)["access"] == "full" and me(ola)["quota"] is None and log(shop) == [("Szef", "access_on", "Ola")]
    assert ola.get(f"/api/tracks/{shop.track['id']}/download").status_code == 200


def test_deleted_account_leaves_no_download_log(shop, clock):
    ola = make_user(shop, can_download=True, download_limit=limit(2))
    ola.get(f"/api/tracks/{shop.track['id']}/download")
    assert len(charged(shop)) == 1 and shop.delete(url(ola)).status_code == 204 and charged(shop) == []


def test_own_mix_is_not_rendered_over_the_limit(shop, clock):
    ola, base = make_user(shop), f"/api/tracks/{shop.track['id']}/mixes"
    give(shop, ola, can_download=True, download_limit=limit(1))
    assert ola.get(f"{base}/2/file").status_code == 200 and charged(shop) == []   # plik miksera to odsłuch
    assert ola.get(f"{base}/0v0i100/file").status_code == 200 and charged(shop) == [f"mix:{shop.track['id']}:0v0i100"]
    assert ola.post(base, json={"vocals": 0, "instrumental": 100}).status_code == 200   # już zaliczony
    assert ola.post(base, json={"vocals": 50, "instrumental": 100}).status_code == 429
