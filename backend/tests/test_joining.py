"""Prośby o pełny dostęp i kody dostępu: kto, ile razy, co dają i czego nie psują."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from melodex import accounts, joining
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_groups import add, day, rules, user
from test_limits import NOON, clock, limit  # noqa: F401 — fixtures
from test_lists import ola  # noqa: F401 — fixtures
from test_panel import EWA
from test_social import settings, smtp, text_of  # noqa: F401 — fixtures
from test_users import execute, log, url

J, ASK, CODE = "/api/settings/joining", "/api/me/access-request", "/api/me/code"


@pytest.fixture()
def ewa(admin):
    return make_user(admin, EWA)


def ask(c, note=""):
    return c.post(ASK, json={"note": note})


def decide(c, x, decision="grant", **kw):
    return c.post(f"{J}/requests/{x.user['id']}", json={"decision": decision, **kw})


def new(c, **kw):
    r = c.post(f"{J}/codes", json=kw)
    assert r.status_code == 201, r.text
    return r.json()["items"]


def use(c, code, **kw):
    return c.post(CODE, json={"code": code, **kw})


def codes(c):
    return c.get(f"{J}/codes").json()["items"]


# --- prośby -----------------------------------------------------------------------

def test_request_is_granted(admin, ola):
    assert "access-request" in me(ola)["features"] and me(ola)["access_request"] is None
    assert ask(ola, "  Gram na weselach\u202e  ").json()["status"] == "open"
    assert ask(ola, "Gram na weselach i festynach").status_code == 200  # poprawiona, nadal jedna
    items = admin.get(f"{J}/requests").json()
    assert items["total"] == 1 and items["items"][0]["note"] == "Gram na weselach i festynach" and items["items"][0]["user"]["email"] == ola.user["email"]
    assert {"kind": "access", "count": 1} in admin.get("/api/settings/dashboard").json()["todo"]
    assert decide(admin, ola, can_download=True, access_until="2099-01-01", download_limit=limit(5)).json() == {"total": 0, "groups": [], "items": []}
    assert rules(admin, ola) == (True, "2099-01-01", limit(5), None) and me(ola)["access_request"] is None
    assert ask(ola).status_code == 409 and decide(admin, ola, can_download=True).status_code == 404


def test_request_grants_group_and_leaves_old_one(admin, ola):
    demo, full = add(admin, "Goście"), add(admin, "DJ-e", can_download=True)
    admin.patch(url(ola), json={"group_id": demo})
    ask(ola)
    assert decide(admin, ola, group_id=full).status_code == 200 and rules(admin, ola)[3] == "DJ-e"
    x = make_user(admin, EWA)
    admin.patch(url(x), json={"group_id": demo})
    ask(x)
    assert decide(admin, x, can_download=True).status_code == 200 and rules(admin, x) == (True, None, None, None)


def test_declined_can_ask_again_later(admin, ola):
    ask(ola, "Proszę")
    assert decide(admin, ola, "decline", can_download=True).status_code == 422
    assert decide(admin, ola, "decline", answer="Napisz, gdzie grasz").status_code == 200
    mine = me(ola)["access_request"]
    assert (mine["status"], mine["answer"]) == ("declined", "Napisz, gdzie grasz") and mine["again_at"] > accounts.utcnow()
    assert ask(ola).status_code == 409
    execute(admin, "UPDATE access_requests SET decided_at = '2020-01-01T00:00:00Z'")
    assert ask(ola).status_code == 200 and me(ola)["access_request"]["status"] == "open"
    assert ola.delete(ASK).status_code == 204 and me(ola)["access_request"] is None
    assert ("Szef", "request_declined", ola.user["name"]) in log(admin)


def test_request_does_not_wait_for_nothing(admin, ola, ewa):
    ask(ola); ask(ewa)
    admin.patch(url(ola), json={"can_download": True})  # dostęp dany inną drogą
    admin.patch(url(ewa), json={"blocked": True})
    assert admin.get(J).json()["waiting"] == 0
    assert decide(admin, ola, "maybe").status_code == 422 and decide(admin, ola).status_code == 422
    assert ask(ola, "x" * 501).status_code == 409


def test_answer_by_mail(admin, ola, smtp):
    admin.put("/api/settings/mail", json=settings(smtp))
    ask(ola)
    decide(admin, ola, can_download=True, answer="Miłego grania")
    assert "pełny dostęp" in text_of(smtp.got[0]) and "Miłego grania" in text_of(smtp.got[0]) and len(smtp.got) == 1


def test_answer_under_the_bell(admin, ola, ewa):
    bell = lambda c: [(i["kind"], i["data"]) for i in c.get("/api/me/inbox").json()["items"] if i["kind"] == "access_reply"]  # noqa: E731
    ask(ola)
    decide(admin, ola, "decline", answer="  Napisz, gdzie grasz ")
    no = ("access_reply", {"ok": False, "until": None, "text": "Napisz, gdzie grasz"})
    assert bell(ola) == [no] and me(ola)["inbox"]["unread"] == 1 and bell(ewa) == []
    execute(admin, "UPDATE access_requests SET decided_at = '2020-01-01T00:00:00Z'")
    ask(ola)
    decide(admin, ola, can_download=True, access_until="2099-01-01")
    assert sorted(bell(ola), key=lambda x: x[1]["ok"]) == [no, ("access_reply", {"ok": True, "until": "2099-01-01", "text": None})]
    admin.put("/api/settings/inbox", json={"access_reply": False})
    ask(ewa)
    assert decide(admin, ewa, can_download=True).status_code == 200 and me(ewa)["access"] == "full"
    admin.put("/api/settings/inbox", json={"access_reply": True})
    assert bell(ewa) == []


# --- kody -------------------------------------------------------------------------

def test_code_gives_days_and_extends(admin, ola, clock):
    a, b = new(admin, note="Kwiecień", days=30, download_limit=limit(10), count=2)
    assert use(ola, a["code"].lower().replace("-", " "), check=True).json() == {"access_until": day(30), "download_limit": limit(10), "group": None}
    assert me(ola)["access"] == "demo" and codes(admin)[0]["used"] == 0
    assert use(ola, a["code"]).status_code == 200 and rules(admin, ola) == (True, day(30), limit(10), None)
    assert "masz już wykorzystany" in use(ola, a["code"]).json()["detail"]
    clock(NOON + timedelta(days=10))
    assert use(ola, b["code"]).json()["access_until"] == day(60)  # dni się dodają, nic nie przepada
    used = next(c for c in codes(admin) if c["id"] == a["id"])
    assert (used["state"], used["used"]) == ("used", 1)
    assert [u["name"] for u in admin.get(f"{J}/codes/{a['id']}/uses").json()["items"]] == [ola.user["name"]]
    assert (ola.user["name"], "code_used", ola.user["name"]) in log(admin)


def test_code_never_makes_access_worse(admin, ola, clock):
    short, forever = new(admin, days=5)[0], new(admin)[0]
    group = add(admin, can_download=True, days=3)
    to_group = new(admin, group_id=group)[0]
    admin.patch(url(ola), json={"can_download": True, "access_until": day(20)})
    assert "dłuższy" in use(ola, to_group["code"]).json()["detail"]
    admin.patch(url(ola), json={"can_download": True})
    for c in (short, to_group, forever):
        assert use(ola, c["code"]).status_code == 409
    assert {c["used"] for c in codes(admin)} == {0} and rules(admin, ola) == (True, None, None, None)


def test_code_with_group(admin, ola, clock):
    assert admin.post(f"{J}/codes", json={"group_id": add(admin, "Demo")}).status_code == 409
    group = add(admin, "DJ-e", can_download=True, days=14, visible=True)
    c = new(admin, group_id=group, max_uses=None)[0]
    assert use(ola, c["code"]).json() == {"access_until": day(14), "download_limit": None, "group": "DJ-e"} and rules(admin, ola)[3] == "DJ-e"
    assert admin.delete(f"/api/settings/groups/{group}").status_code == 409
    assert admin.patch(f"{J}/codes/{c['id']}", json={"active": False}).status_code == 204
    assert admin.delete(f"/api/settings/groups/{group}").status_code == 204 and codes(admin) == []
    assert rules(admin, ola)[:2] == (True, day(14))


def test_code_limits(admin, ola, ewa, clock):
    c = new(admin, code="Wesele-2027", max_uses=2, valid_until=day(3))[0]
    assert admin.post(f"{J}/codes", json={"code": "wesele 2027"}).status_code == 409
    off = new(admin)[0]
    admin.patch(f"{J}/codes/{off['id']}", json={"active": False})
    assert "wyłączony" in use(ola, off["code"]).json()["detail"]
    assert use(ola, "WESELE2027").status_code == 200
    clock(NOON + timedelta(days=4))
    assert "stracił ważność" in use(ewa, c["code"]).json()["detail"]
    assert admin.delete(f"{J}/codes/{c['id']}").status_code == 204 and use(ewa, c["code"]).status_code == 404
    assert me(ola)["access"] == "full"  # usunięcie kodu nie zabiera dostępu


def test_single_use_code_under_race(admin):
    c = new(admin)[0]
    people = [make_user(admin, {"email": f"o{i}@example.com", "name": f"O{i}", "password": "haslo-testowe"}) for i in range(4)]
    with ThreadPoolExecutor(4) as pool:
        assert sorted(r.status_code for r in pool.map(lambda x: use(x, c["code"]), people)) == [200, 409, 409, 409]


def test_guessing_is_limited(admin, ola, ewa):
    good = new(admin)[0]
    assert [use(ola, f"ZGADUJE{i}").status_code for i in range(11)] == [404] * 10 + [429]
    assert use(ola, good["code"]).status_code == 429 and use(ewa, good["code"]).status_code == 200


def test_switches_and_roles(admin, ola):
    c = new(admin)[0]
    assert use(admin, c["code"]).status_code == 409 and "access-codes" not in me(admin)["features"]
    assert other(admin).post(CODE, json={"code": c["code"]}).status_code == 401 and ola.get(f"{J}/codes").status_code == 403
    assert admin.put(J, json={"codes": False}).json() == {"requests": True, "codes": False, "waiting": 0}
    assert use(ola, c["code"]).status_code == 409 and "access-codes" not in me(ola)["features"]
    admin.put(J, json={"requests": False})
    assert ask(ola).status_code == 409 and "access-request" not in me(ola)["features"]
    admin.put(J, json={"codes": True})
    assert use(ola, c["code"]).status_code == 200


@pytest.mark.parametrize("body", [{"count": 0}, {"count": 201}, {"count": 2, "code": "WESELE"}, {"code": "abc"}, {"code": "<script>"}, {"days": 0}, {"max_uses": 0},
                                  {"valid_until": "2020-01-01"}, {"valid_until": "2099-02-30"}, {"group_id": 1, "days": 5}, {"note": "x" * 101}, {"cena": 5}])
def test_bad_codes(admin, body):
    assert admin.post(f"{J}/codes", json=body).status_code == 422 and codes(admin) == []


def test_random_codes_are_long(admin):
    made = {joining.key(joining.generate()) for _ in range(200)}
    assert len(made) == 200 and all(len(x) == 12 and set(x) <= set(joining.ALPHABET) for x in made)
