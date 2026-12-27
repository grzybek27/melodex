"""Kończące się dostępy: kto jest na liście, od kiedy liczą się dni, grupy, jedna transakcja, Pulpit i dzwonek."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from melodex import ending, users
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_groups import add, day, put, rules
from test_limits import NOON, clock, limit  # noqa: F401 — fixtures
from test_lists import ola  # noqa: F401 — fixtures
from test_panel import EWA
from test_users import log, url

URL = "/api/settings/ending"


@pytest.fixture()
def ewa(admin):
    return make_user(admin, EWA)


def give(c, x, until, **more):
    assert c.patch(url(x), json={"can_download": True, "access_until": until, **more}).status_code == 200


def look(c, days=14):
    d = c.get(URL, params={"days": days}).json()
    return {k: [(p["name"], p["days"]) for p in d[k]["items"]] for k in ("soon", "ended")}


def extend(c, *people, by="30d", **kw):
    r = c.post(f"{URL}/extend", json={"people": [{"id": x.user["id"], "access_until": until} for x, until in people], "by": by, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def result(d):
    return [(p["to"], p["reason"]) for p in d["people"]]


def test_only_for_admin(admin, ola):
    for method, path in (("GET", URL), ("PUT", URL), ("POST", f"{URL}/extend")):
        assert ola.request(method, path, json={}).status_code == 403 and other(admin).request(method, path, json={}).status_code == 401


def test_who_is_on_the_list(admin, ola, ewa, clock):
    give(admin, ola, day(14))
    give(admin, ewa, day(0))  # ostatni dzień jeszcze trwa
    assert look(admin) == {"soon": [("Ewa", 0), ("Ola", 14)], "ended": []} and look(admin, 7)["soon"] == [("Ewa", 0)]
    clock(NOON + timedelta(days=1))
    assert look(admin) == {"soon": [("Ola", 13)], "ended": [("Ewa", -1)]}
    clock(NOON + timedelta(days=28))
    assert look(admin)["ended"] == [("Ola", -14)] and look(admin, 30)["ended"] == [("Ola", -14), ("Ewa", -28)]  # ostatnio zakończone najpierw
    clock(NOON)
    admin.patch(url(ola), json={"blocked": True})
    admin.patch(url(ewa), json={"can_download": False})
    assert look(admin) == {"soon": [], "ended": []}
    admin.patch(url(ola), json={"blocked": False, "role": "admin", "can_download": True, "access_until": None})
    assert look(admin) == {"soon": [], "ended": []}
    assert admin.get(URL, params={"days": 0}).status_code == 422


def test_days_count_from_the_end_or_from_today(admin, ola, ewa, clock):
    give(admin, ola, day(5), download_limit=limit(3))
    give(admin, ewa, day(2))
    clock(NOON + timedelta(days=4))
    both = (ola, day(5)), (ewa, day(2))
    before = log(admin)
    assert result(extend(admin, *both, check=True)) == [(day(35), None), (day(34), None)]
    assert log(admin) == before and rules(admin, ola)[1] == day(5)  # podgląd niczego nie zmienia
    d = extend(admin, *both)
    assert d["changed"] == 2 and d["people"][0] == {"id": ola.user["id"], "name": "Ola", "from": day(5), "to": day(35), "group": None, "reason": None}
    assert rules(admin, ola) == (True, day(35), limit(3), None) and me(ewa)["access"] == "full"
    assert log(admin)[:2] == [("Szef", "access_on", "Ewa"), ("Szef", "access_on", "Ola")]
    assert admin.get("/api/users/log").json()["items"][1]["detail"] == f"do {date.fromisoformat(day(35)):%d.%m.%Y}"
    assert result(extend(admin, *both)) == [(None, "Dostęp tej osoby zmienił się w międzyczasie")] * 2  # drugie kliknięcie nie dodaje dni
    assert rules(admin, ola)[1] == day(35)


def test_calendar_months_date_and_forever(admin, ola, clock):
    assert [ending._months(date(2026, 11, 30), 3), ending._months(date(2028, 2, 29), 12)] == [date(2027, 2, 28), date(2029, 2, 28)]
    give(admin, ola, "2026-12-31")
    assert result(extend(admin, (ola, "2026-12-31"), by="3m", check=True)) == [("2027-03-31", None)]
    assert result(extend(admin, (ola, "2026-12-31"), by="1y", check=True)) == [("2027-12-31", None)]
    assert result(extend(admin, (ola, "2026-12-31"), by="date", until="2026-12-30")) == [(None, "Dostęp trwa już do 31.12.2026")]  # nigdy nie skraca
    assert result(extend(admin, (ola, "2026-12-31"), by="date", until="2027-02-01")) == [("2027-02-01", None)]
    assert result(extend(admin, (ola, "2027-02-01"), by="forever")) == [(None, None)] and rules(admin, ola)[:2] == (True, None)
    assert log(admin)[0] == ("Szef", "access_on", "Ola")
    give(admin, ola, "9999-12-31")
    assert result(extend(admin, (ola, "9999-12-31"), by="1y")) == [(None, "Tego terminu nie da się już przedłużyć")]
    bad = lambda **kw: admin.post(f"{URL}/extend", json={"people": [{"id": 1, "access_until": day(1)}], **kw}).status_code  # noqa: E731
    assert {bad(by="date"), bad(by="30d", until=day(9)), bad(by="date", until=day(-1)), bad(by="date", until="2027-02-30"), bad(by="5d"), bad(by="30d", x=1)} == {422}


def test_group_decides_until_admin_says_otherwise(admin, ola, ewa, clock):
    group = add(admin, "Radio", can_download=True, access_until=day(3), download_limit=limit(10))
    for x in (ola, ewa):
        admin.patch(url(x), json={"group_id": group})
    assert [p["group"] for p in admin.get(URL).json()["soon"]["items"]] == ["Radio", "Radio"]
    assert result(extend(admin, (ola, day(3)))) == [(None, "Termin ustala grupa „Radio”")] and rules(admin, ola)[1::2] == (day(3), "Radio")
    assert extend(admin, (ola, day(3)), leave_group=True)["people"][0]["group"] == "Radio"
    assert rules(admin, ola) == (True, day(33), limit(10), None) and rules(admin, ewa) == (True, day(3), limit(10), "Radio")
    assert log(admin)[:2] == [("Szef", "access_on", "Ola"), ("Szef", "group_off", "Ola")]
    put(admin, group, "Radio", can_download=True, access_until=day(50))  # przedłużona cała grupa
    assert rules(admin, ewa)[1] == day(50) and rules(admin, ola)[1] == day(33) and look(admin)["soon"] == []


def test_skipped_people_do_not_stop_the_rest(admin, ola, ewa, clock):
    for x in (ola, ewa):
        give(admin, x, day(1))
    admin.patch(url(ewa), json={"blocked": True})
    people = [{"id": i, "access_until": day(1)} for i in (admin.user["id"], 999, ewa.user["id"], ola.user["id"])]
    d = admin.post(f"{URL}/extend", json={"people": people, "by": "30d"}).json()
    assert d["changed"] == 1 and [p["reason"] for p in d["people"]] == [users.ALWAYS_FULL, users.NO_USER, "Konto jest zablokowane", None]


def test_error_reverts_everybody(admin, ola, ewa, clock, monkeypatch):
    for x in (ola, ewa):
        give(admin, x, day(1))
    before, real, calls = log(admin), users.apply, []

    def broken(*args):
        calls.append(real(*args))
        if len(calls) == 2:
            raise RuntimeError("dysk")

    monkeypatch.setattr(users, "apply", broken)
    with pytest.raises(RuntimeError):
        extend(admin, (ola, day(1)), (ewa, day(1)))
    assert rules(admin, ola)[1] == rules(admin, ewa)[1] == day(1) and log(admin) == before


def test_dashboard_reminder_and_its_switch(admin, ola, ewa, clock):
    todo = lambda: [x for x in admin.get("/api/settings/dashboard").json()["todo"] if x["kind"] == "ending"]  # noqa: E731
    give(admin, ola, day(8))
    give(admin, ewa, day(-0))
    assert todo() == [{"kind": "ending", "count": 1}]
    assert admin.put(URL, json={"reminder": False}).json() == {"reminder": False} and todo() == []
    assert admin.get(URL).json()["reminder"] is False and len(look(admin)["soon"]) == 2  # sama lista zostaje
    admin.put(URL, json={"reminder": True})
    clock(NOON + timedelta(days=1))
    assert todo() == [{"kind": "ending", "count": 1}]  # Ewie już minął, Oli zostało 7 dni
    extend(admin, (ola, day(8)))
    assert todo() == []


def test_entry_under_the_bell_disappears(admin, ola, ewa, clock):
    bell = lambda c: [i["data"] for i in c.get("/api/me/inbox").json()["items"] if i["kind"] == "access"]  # noqa: E731
    give(admin, ola, day(3))
    give(admin, ewa, day(0))
    clock(NOON + timedelta(days=2))
    assert bell(ola) == [{"until": day(3), "ended": False}] and bell(ewa) == [{"until": day(0), "ended": True}]
    assert me(ola)["inbox"]["unread"] == 1
    extend(admin, (ola, day(3)), (ewa, day(0)))
    assert bell(ola) == bell(ewa) == [] and me(ola)["inbox"]["unread"] == 0
