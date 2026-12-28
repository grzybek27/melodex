"""Statystyki w czasie: co się liczy, okresy i porównania, brak danych, czyszczenie, ustawienia, CSV, prywatność."""
from __future__ import annotations

import csv
import io
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest

from melodex import db, trends
from test_accounts import ADMIN, OLA, admin, make_user, other, sign_in  # noqa: F401 — fixtures
from test_api import by_title, client, library  # noqa: F401 — fixtures
from test_panel import EWA

URL, STATS = "/api/settings/trends", "/api/settings/stats"
TODAY = date.today()  # aktywność kont czyta prawdziwy zegar


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """Dla `trends` dzień się nie zmienia w trakcie testu; `clock(d)` przestawia dzień."""
    monkeypatch.setitem(globals(), "TODAY", date.today())  # pełny zestaw bywa uruchomiony przed północą, a kończy się po niej
    now = [TODAY]
    monkeypatch.setattr(trends, "today", lambda: now[0])
    return lambda d: now.__setitem__(0, d)


def report(c, period="30"):
    r = c.get(URL, params={"period": period})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
    return r.json()


def run(c, sql, *params):
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        return conn.execute(sql, params).fetchall()


def ago(n, today=None):
    return ((today or TODAY) - timedelta(days=n)).isoformat()


def fill(c, days, plays=0, downloads=0, demos=0, track=1, new=0, active=0, today=None):
    """Dni sprzed `days` (numery wstecz od dzisiaj) z podanym ruchem."""
    with db.closing(db.connect(c.app_settings.db_path)) as conn, db.transaction(conn):
        for n in days:
            conn.execute("INSERT OR REPLACE INTO daily_totals VALUES(?, ?, ?)", (ago(n, today), new, active))
            conn.execute("INSERT OR REPLACE INTO daily_tracks VALUES(?, ?, ?, ?, ?)", (ago(n, today), track, plays, demos, downloads))


def values(r, kind):
    return r["totals"][kind]["value"]


def test_what_is_counted(admin):
    t, u = by_title(admin, "Boten Anna"), by_title(admin, "Życie Nie Rozpieszcza")
    guest, ola, full = other(admin), make_user(admin), make_user(admin, EWA, can_download=True)
    for c, params in ((guest, {}), (ola, {}), (full, {}), (full, {"demo": "true"}), (admin, {})):
        assert c.post(f"/api/tracks/{t['id']}/play", params=params).status_code == 204
    for headers in ({}, {"Range": "bytes=0-9"}, {"Range": "bytes=10-19"}):
        full.get(t["download_url"], headers=headers)
    assert full.post("/api/download/zip", json={"ids": [t["id"], u["id"]]}).status_code == 200
    r = report(admin)
    assert (values(r, "plays"), values(r, "demos"), values(r, "downloads")) == (5, 3, 4)
    assert r["series"][-1] == {"from": ago(0), "to": ago(0), "days_with_data": 1, "plays": 5, "demos": 3, "downloads": 4, "new_accounts": values(r, "new_accounts"),
                               "active_accounts": values(r, "active_accounts")}
    assert r["tracks"]["plays"] == [{"id": t["id"], "available": True, "title": t["title"], "artist": t["artist"], "plays": 5, "demos": 3, "downloads": 3}]
    assert [x["downloads"] for x in r["tracks"]["downloads"]] == [3, 1]
    assert r["artists"]["plays"][0]["count"] == 5 and len(r["artists"]["downloads"]) >= 1
    assert guest.post("/api/tracks/99999/play").status_code == 404 and values(report(admin), "plays") == 5


def test_asking_for_audio_again_counts_nothing(admin):
    guest, t = other(admin), by_title(admin, "Boten Anna")
    for _ in range(3):
        guest.get(f"/api/tracks/{t['id']}/demo", headers={"Range": "bytes=0-99"})
        guest.get(t["stream_url"])
    assert values(report(admin), "plays") == 0 and run(admin, "SELECT COUNT(*) FROM daily_tracks")[0][0] == 0


def test_accounts_count_once_a_day(admin, clock):
    start = values(report(admin), "new_accounts")
    ola = make_user(admin)
    r = report(admin)
    assert values(r, "new_accounts") == start + 1
    active = r["series"][-1]["active_accounts"]
    for _ in range(3):
        assert sign_in(other(admin), OLA).status_code == 200
    assert report(admin)["series"][-1]["active_accounts"] == active
    assert ola.post("/api/auth/register", json=OLA).status_code == 409
    assert admin.post("/api/users", json={"email": OLA["email"], "name": "Druga"}).status_code == 409
    assert values(report(admin), "new_accounts") == start + 1
    # Następny dzień: sesja sprzed SEEN_STEP odświeża aktywność raz, także przy równoległych żądaniach.
    clock(TODAY + timedelta(days=1))
    run(admin, "UPDATE sessions SET last_seen = '2026-01-01T00:00:00Z' WHERE user_id = ?", ola.user["id"])
    with ThreadPoolExecutor(4) as pool:
        assert all(r.status_code == 200 for r in pool.map(lambda _: ola.get("/api/me/library"), range(8)))
    assert run(admin, "SELECT active_accounts FROM daily_totals WHERE day = ?", ago(-1))[0][0] == 1


def test_nothing_says_whose_it_is(admin):
    ola = make_user(admin)
    ola.post(f"/api/tracks/{by_title(admin, 'Boten Anna')['id']}/play")
    columns = {r[1] for t in ("daily_tracks", "daily_totals", "daily_tracks_backup") for r in run(admin, f"PRAGMA table_info({t})")}
    assert columns == {"day", "track_id", "plays", "demos", "downloads", "new_accounts", "active_accounts"}
    assert not {"user", "users", "user_id"} & set(report(admin)) and OLA["email"] not in admin.get(URL).text
    assert admin.get(URL, params={"period": "1"}).status_code == 422
    for path in (URL, f"{URL}/settings", f"{URL}/csv?kind=tracks"):
        assert ola.get(path).status_code == 403 and other(admin).get(path).status_code == 401


def test_periods_and_comparison(admin):
    run(admin, "DELETE FROM daily_totals")
    fill(admin, range(7), plays=2, demos=1, active=3)
    fill(admin, range(7, 14), plays=1, active=2)
    r = report(admin, "7")
    assert (r["from"], r["to"], r["days"], r["days_with_data"], len(r["series"])) == (ago(6), ago(0), 7, 7, 7)
    assert r["totals"]["plays"] == {"value": 14, "previous": 7} and r["totals"]["demos"] == {"value": 7, "previous": 0}
    assert r["totals"]["active_accounts"] == {"value": 3.0, "previous": 2.0}  # średnio dziennie
    r = report(admin, "30")
    assert r["since"] == ago(13) and r["totals"]["plays"] == {"value": 21, "previous": None}  # za mało danych, żeby porównać
    assert [p["plays"] for p in r["series"]] == [None] * 16 + [1] * 7 + [2] * 7 and r["days_with_data"] == 14


def test_twelve_months(admin, clock):
    clock(date(2026, 12, 27))
    run(admin, "DELETE FROM daily_totals")
    fill(admin, range(0, 800), plays=1, active=2, today=date(2026, 12, 27))
    r = report(admin, "12m")
    assert (r["from"], r["to"], len(r["series"])) == ("2026-01-01", "2026-12-27", 12)
    assert [p["plays"] for p in r["series"]] == [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 27]
    assert r["totals"]["plays"] == {"value": 361, "previous": 361} and r["series"][3]["active_accounts"] == 2.0


def test_leap_day(admin, clock):
    clock(date(2028, 2, 29))
    r = report(admin, "12m")
    assert (r["from"], r["to"]) == ("2027-03-01", "2028-02-29")


@pytest.mark.parametrize("today, period, start, end, before, before_end", [
    ("2026-12-27", "2026-11", "2026-11-01", "2026-11-30", "2026-10-01", "2026-10-31"),   # cały miesiąc wobec całego poprzedniego
    ("2026-12-27", "2026-12", "2026-12-01", "2026-12-27", "2026-11-01", "2026-11-27"),   # trwający wobec tych samych dni
    ("2026-12-31", "2026-12", "2026-12-01", "2026-12-31", "2026-11-01", "2026-11-30"),   # ostatni dzień miesiąca: to już cały miesiąc
    ("2027-03-30", "2027-03", "2027-03-01", "2027-03-30", "2027-02-01", "2027-02-28"),   # poprzedni miesiąc jest krótszy
    ("2027-01-01", "2027-01", "2027-01-01", "2027-01-01", "2026-12-01", "2026-12-01"),   # pierwszy dzień roku
    ("2028-05-01", "2028-02", "2028-02-01", "2028-02-29", "2028-01-01", "2028-01-31"),
])
def test_span_of_a_month(clock, today, period, start, end, before, before_end):
    clock(date.fromisoformat(today))
    assert [d.isoformat() for d in trends.span(period)] == [start, end, before, before_end]


def test_chosen_month(admin, clock):
    clock(date(2026, 12, 27))
    run(admin, "DELETE FROM daily_totals")
    t = by_title(admin, "Boten Anna")
    fill(admin, range(0, 88), plays=1, downloads=2, active=2, track=t["id"], today=date(2026, 12, 27))   # od 1 października
    r = report(admin, "2026-11")
    assert (r["period"], r["from"], r["to"], r["days"], r["days_with_data"], len(r["series"])) == ("2026-11", "2026-11-01", "2026-11-30", 30, 30, 30)
    assert r["months"] == ["2026-12", "2026-11", "2026-10"] and r["since"] == "2026-10-01"
    assert r["totals"]["plays"] == {"value": 30, "previous": 31} and r["totals"]["active_accounts"] == {"value": 2.0, "previous": 2.0}
    assert r["tracks"]["plays"][0]["plays"] == 30 and r["artists"]["downloads"][0]["count"] == 60   # ranking tylko z tego miesiąca
    now = report(admin, "2026-12")
    assert (now["to"], now["days"]) == ("2026-12-27", 27) and now["totals"]["plays"] == {"value": 27, "previous": 27}
    assert report(admin, "2026-10")["totals"]["plays"] == {"value": 31, "previous": None}   # wrzesień: jeszcze bez danych
    empty = report(admin, "2026-08")
    assert [p["plays"] for p in empty["series"]] == [None] * 31 and empty["totals"]["plays"]["value"] is None and empty["tracks"]["plays"] == []


def test_month_that_cannot_be_shown(admin, clock):
    clock(date(2026, 12, 27))
    for bad in ("2027-01", "2026-13", "2026-00", "2026-1", "1999-12", "0000-01", "2026-11-01", "listopad"):
        for path in (URL, f"{URL}/csv?kind=days"):
            assert admin.get(path, params={"period": bad}).status_code == 422, bad


def test_no_data_is_not_zero(admin, clock):
    assert admin.put(f"{URL}/settings", json={"enabled": False}).json() == {"enabled": False, "keep_months": 24}
    clock(TODAY + timedelta(days=3))
    t = by_title(admin, "Boten Anna")
    admin.post(f"/api/tracks/{t['id']}/play")
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        trends.tick(conn)
    r = report(admin, "7")
    assert [p["plays"] for p in r["series"]] == [None, None, None, 0, None, None, None] and not r["enabled"] and r["since"] == TODAY.isoformat()
    assert by_title(admin, "Boten Anna")["plays"] == 1  # zwykły licznik działa dalej
    admin.put(f"{URL}/settings", json={"enabled": True})
    admin.post(f"/api/tracks/{t['id']}/play")
    assert [p["plays"] for p in report(admin, "7")["series"]] == [None, None, None, 0, None, None, 1]


def test_quiet_day_is_zero(admin, clock):
    clock(TODAY + timedelta(days=1))
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        trends.tick(conn)
    clock(TODAY + timedelta(days=2))
    assert [p["plays"] for p in report(admin, "7")["series"]][-3:] == [0, 0, 0]


def test_keeping_time(admin):
    fill(admin, [0, 400, 1000, 3000], plays=1)
    kept = lambda: [r[0] for r in run(admin, "SELECT day FROM daily_tracks ORDER BY day DESC")]  # noqa: E731
    put = lambda **s: admin.put(f"{URL}/settings", json=s)  # noqa: E731
    assert put(keep_months=None).json() == {"enabled": True, "keep_months": None} and len(kept()) == 4
    assert put(keep_months=60).status_code == 200 and kept() == [ago(0), ago(400), ago(1000)]
    assert put(keep_months=12).status_code == 200 and kept() == [ago(0)]
    for bad in ({"keep_months": 13}, {"enabled": "tak"}, {"inne": 1}):
        assert put(**bad).status_code == 422
    assert admin.get(f"{URL}/settings").json() == {"enabled": True, "keep_months": 12}


def test_reset_and_undo(admin, monkeypatch):
    t = by_title(admin, "Boten Anna")
    run(admin, "DELETE FROM daily_totals"); run(admin, "DELETE FROM daily_tracks")  # noqa: E702
    fill(admin, range(14), plays=2, demos=1, downloads=3, track=t["id"], new=1)
    run(admin, "UPDATE tracks SET plays = 28, downloads = 42 WHERE id = ?", t["id"])
    monkeypatch.setattr("melodex.stats_api.utcnow", lambda: f"{TODAY}T12:00:00Z")
    before = report(admin, "7")
    assert admin.post(f"{STATS}/reset", json={"password": ADMIN["password"], "plays": True}).status_code == 200
    r = report(admin, "7")
    assert [p["plays"] for p in r["series"]] == [None] * 6 + [0] and [p["demos"] for p in r["series"]] == [None] * 6 + [0]
    assert r["totals"]["plays"] == {"value": 0, "previous": None} and r["totals"]["downloads"] == before["totals"]["downloads"] == {"value": 21, "previous": 21}
    assert values(r, "new_accounts") == 7 and r["cleared"] == {"at": f"{TODAY}T12:00:00Z", "day": TODAY.isoformat(), "plays": True, "downloads": False}
    assert admin.post(f"/api/tracks/{t['id']}/play").status_code == 204
    assert admin.post(f"{STATS}/undo").status_code == 200
    r = report(admin, "7")
    assert r["cleared"] is None and r["totals"]["plays"] == {"value": 15, "previous": 14} and [p["plays"] for p in r["series"]] == [2] * 6 + [3]
    assert run(admin, "SELECT COUNT(*) FROM daily_tracks_backup")[0][0] == 0


def test_deleted_track_keeps_its_name(admin):
    t = by_title(admin, "Boten Anna")
    fill(admin, [0], plays=4, track=t["id"])
    run(admin, "DELETE FROM tracks WHERE id = ?", t["id"])
    top = report(admin)["tracks"]["plays"][0]
    assert (top["id"], top["title"], top["available"]) == (t["id"], t["title"], False)
    fill(admin, [0], plays=9, track=987654)  # utwór bez śladu w bazie nie psuje raportu
    assert report(admin)["tracks"]["plays"][0]["title"] is None


def table(r):
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv") and "attachment" in r.headers["content-disposition"]
    return list(csv.reader(io.StringIO(r.content.decode("utf-8-sig")), delimiter=";"))


def test_csv(admin, clock):
    t = by_title(admin, "Boten Anna")
    run(admin, "DELETE FROM daily_totals")
    fill(admin, range(3), plays=2, demos=1, downloads=1, track=t["id"], new=1, active=5)
    run(admin, "UPDATE tracks SET title = '=1+1' WHERE id = ?", t["id"])
    days = table(admin.get(f"{URL}/csv", params={"kind": "days", "period": "7"}))
    assert days[0][0] == "Dzień" and days[1] == [ago(6), "", "", "", "", ""] and days[-1] == [ago(0), "2", "1", "1", "1", "5"] and len(days) == 8
    assert table(admin.get(f"{URL}/csv", params={"kind": "tracks"}))[1] == [t["artist"], "'=1+1", "6", "3", "3"]
    assert admin.get(f"{URL}/csv", params={"kind": "konta"}).status_code == 422
    clock(date(2026, 12, 27))
    assert len(table(admin.get(f"{URL}/csv", params={"kind": "days", "period": "12m"}))) == 1 + 361


def test_csv_of_a_month(admin, clock):
    clock(date(2026, 12, 27))
    run(admin, "DELETE FROM daily_totals")
    t, u = by_title(admin, "Boten Anna"), by_title(admin, "Życie Nie Rozpieszcza")
    fill(admin, range(27, 57), plays=2, downloads=1, track=t["id"], today=date(2026, 12, 27))   # cały listopad
    fill(admin, range(0, 27), plays=5, track=u["id"], today=date(2026, 12, 27))                 # grudzień
    r = admin.get(f"{URL}/csv", params={"kind": "days", "period": "2026-11"})
    days = table(r)
    assert "melodex-statystyki-dni-2026-11.csv" in r.headers["content-disposition"]
    assert (len(days), days[1][:2], days[-1][:2]) == (31, ["2026-11-01", "2"], ["2026-11-30", "2"])
    assert table(admin.get(f"{URL}/csv", params={"kind": "tracks", "period": "2026-11"}))[1:] == [[t["artist"], t["title"], "60", "0", "30"]]


def test_migration(admin):
    path = admin.app_settings.db_path
    with db.closing(sqlite3.connect(path)) as conn:
        conn.executescript("DROP TABLE daily_tracks; DROP TABLE daily_totals; DROP TABLE daily_tracks_backup; PRAGMA user_version = 14;")
    db.init(path)
    r = report(admin)
    assert r["since"] == TODAY.isoformat() and r["totals"]["plays"] == {"value": 0, "previous": None}
