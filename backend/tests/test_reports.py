"""Zgłaszanie pomyłek: kto może, co się zapisuje, powtórki, limit dnia, lista administratora i sprzątanie."""
from __future__ import annotations

import pytest

from melodex import reports, trends
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_lists import ids, ola  # noqa: F401 — fixtures
from test_merges import EWA, conn_of

URL = "/api/settings/reports"


def send(c, track_id, kind="mute", code=204, **more):
    r = c.post(f"/api/tracks/{track_id}/reports", json={"kind": kind, **more})
    assert r.status_code == code, r.text
    return r.json()["detail"] if code >= 400 else None


def page(c, **params):
    r = c.get(URL, params=params)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    return r.json()


def rows(c):
    return [(x["track"] and x["track"]["id"], [(r["kind"], r["at"], r["note"], r["user"]["name"]) for r in x["reports"]]) for x in page(c)["items"]]


def test_report_reaches_the_admin(admin, ola, ids):  # noqa: F811
    ewa = make_user(admin, EWA)
    a, b = ids[:2]
    assert page(admin) == {"on": True, "total": 0, "items": []}
    send(ola, a, "lyrics", note="  Druga zwrotka\r\nto inna piosenka ")
    send(ola, b, "mute", at=1.234, note="")
    send(ewa, b, "mute", at=0)
    send(ewa, b, "key", at=1)                      # przy tonacji miejsce nic nie znaczy
    names = (ola.user["name"], ewa.user["name"])
    assert rows(admin) == [(b, [("key", None, "", names[1]), ("mute", 0, "", names[1]), ("mute", 1.2, "", names[0])]),       # dwie osoby przed jedną
                           (a, [("lyrics", None, "Druga zwrotka\nto inna piosenka", names[0])])]
    d = page(admin, limit=1, offset=1)
    assert d["total"] == 2 and [x["track"]["id"] for x in d["items"]] == [a]
    assert set(d["items"][0]["reports"][0]["user"]) == {"id", "name", "email"}


def test_repeated_report_replaces_the_open_one(admin, ola, ids):  # noqa: F811
    send(ola, ids[0], "mute", at=1, note="stare")
    send(ola, ids[0], "mute", at=1.04, note="nowe")
    send(ola, ids[0], "mute", at=2)                 # inne miejsce to osobna pomyłka
    assert [r[:3] for r in rows(admin)[0][1]] == [("mute", 1, "nowe"), ("mute", 2, "")]
    first = page(admin)["items"][0]["reports"][0]["id"]
    assert admin.post(f"{URL}/done", json={"ids": [first]}).status_code == 204
    send(ola, ids[0], "mute", at=1, note="dalej źle")
    assert [r[2] for r in rows(admin)[0][1]] == ["dalej źle", ""]


def test_done_and_undone(admin, ola, ids):  # noqa: F811
    send(ola, ids[0], "tempo")
    send(ola, ids[0], "tags")
    seen = [r["id"] for r in page(admin)["items"][0]["reports"]]
    assert admin.post(f"{URL}/done", json={"ids": seen}).status_code == 204 and page(admin)["total"] == 0
    assert admin.post(f"{URL}/done", json={"ids": [seen[0], 999], "done": False}).status_code == 204
    assert [r["id"] for r in page(admin)["items"][0]["reports"]] == [seen[0]]
    for bad in ({"ids": []}, {"ids": [0]}, {"ids": ["1"]}, {}, {"ids": [1], "x": 1}):
        assert admin.post(f"{URL}/done", json=bad).status_code == 422, bad


def test_who_may_report(admin, ola, ids):  # noqa: F811
    guest = other(admin)
    send(guest, ids[0], code=401)
    assert "stronie utworu" in send(admin, ids[0], code=409)
    has = lambda c: "track-reports" in me(c)["features"]  # noqa: E731
    assert (has(guest), has(admin), has(ola)) == (False, False, True)
    send(ola, ids[0], "tags")
    assert admin.put(URL, json={"on": False}).json() == {"on": False}
    assert not has(ola) and "wyłączone" in send(ola, ids[0], code=409)
    assert page(admin)["on"] is False and page(admin)["total"] == 1          # zebrane zostają
    assert admin.put(URL, json={"on": "tak"}).status_code == 422


def test_wrong_reports(admin, ola, ids):  # noqa: F811
    send(ola, 999_999, code=404)
    assert "co jest nie tak" in send(ola, ids[0], "other", 422, note=" \n ")
    assert "500" in send(ola, ids[0], "tags", 422, note="x" * 501)
    assert "po końcu" in send(ola, ids[0], "mute", 422, at=80_000)
    for bad in ({"kind": "nic"}, {"at": -1}, {"at": "NaN"}, {"kind": "tags", "user_id": 1}):
        assert ola.post(f"/api/tracks/{ids[0]}/reports", json={"kind": "mute", **bad}).status_code == 422, bad
    assert admin.post("/api/visibility", json={"ids": [ids[1]], "state": "hidden"}).status_code == 200
    send(ola, ids[1], code=404)                      # ukryty utwór wygląda tak, jakby go nie było
    assert page(admin)["total"] == 0


@pytest.mark.parametrize("kind,feature", [("mute", "clean"), ("key", "pitch"), ("tempo", "bpm")])
def test_kind_of_a_switched_off_feature(admin, ola, ids, kind, feature):  # noqa: F811
    assert admin.put("/api/settings/processing", json={"features": {feature: False}}).status_code == 200
    send(ola, ids[0], kind, 409)
    send(ola, ids[0], "tags")


def test_daily_limit(admin, ola, ids, monkeypatch):  # noqa: F811
    monkeypatch.setattr(reports, "DAY_MAX", 2)
    send(ola, ids[0], "tags")
    send(ola, ids[0], "tempo")
    assert "jeden dzień" in send(ola, ids[1], "tags", 409)
    send(ola, ids[0], "tempo", note="poprawiony opis")       # zamiana własnego zgłoszenia nie przybywa
    with conn_of(admin) as conn:
        conn.execute("UPDATE track_reports SET created_at = '2026-01-01T00:00:00Z'")
    send(ola, ids[1], "tags")


def test_track_and_account_gone(admin, ola, ids):  # noqa: F811
    send(ola, ids[0], "tags")
    name = page(admin)["items"][0]["name"]
    with conn_of(admin) as conn:
        conn.execute("DELETE FROM main.tracks WHERE id = ?", (ids[0],))
    d = page(admin)
    assert d["total"] == 1 and d["items"][0]["track"] is None and d["items"][0]["name"] == name and " – " in name
    assert admin.delete(f"/api/users/{ola.user['id']}").status_code == 204
    assert page(admin)["items"] == [] and not query(admin, "SELECT 1 FROM track_reports")


def test_old_finished_reports_disappear(admin, ola, ids):  # noqa: F811
    for kind in ("tags", "tempo", "lyrics"):
        send(ola, ids[0], kind)
    with conn_of(admin) as conn:
        conn.execute("UPDATE track_reports SET created_at = '2020-01-01T00:00:00Z'")
        conn.execute("UPDATE track_reports SET done_at = '2020-02-01T00:00:00Z' WHERE kind = 'tags'")
        reports.finish(conn, [r[0] for r in conn.execute("SELECT id FROM track_reports WHERE kind = 'tempo'")], True)
        trends.tick(conn)
    assert {r[0] for r in query(admin, "SELECT kind FROM track_reports")} == {"tempo", "lyrics"}     # otwarte czekają, świeżo załatwione można cofnąć
