"""Rozmowy klientów z obsługą: kto co widzi, liczniki, dzwonek, e-mail, ograniczenia i włącznik."""
from __future__ import annotations

import pytest

from melodex import db, support
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_joining import ewa  # noqa: F401 — fixtures
from test_lists import ola  # noqa: F401 — fixtures
from test_social import settings, smtp, text_of  # noqa: F401 — fixtures
from test_users import execute, url

MY, SET, ALL = "/api/me/support", "/api/settings/support", "/api/settings/support/threads"


def ask(c, text="Nie mogę pobrać pliku", subject="Pobieranie", **kw):
    r = c.post(MY, json={"subject": subject, "text": text, **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def reply(c, thread, text="Sprawdzamy", **kw):
    return c.post(f"{ALL}/{thread}", json={"text": text, **kw})


def bell(c):
    return [(i["data"]["id"], i["data"]["text"], i["read"]) for i in c.get("/api/me/inbox").json()["items"] if i["kind"] == "support_reply"]


def todo(c):
    return next((x["count"] for x in c.get("/api/settings/dashboard").json()["todo"] if x["kind"] == "support"), 0)


def news(c):
    return me(c)["news"]["support"]


def test_conversation_both_ways(admin, ola):
    assert "support" in me(ola)["features"] and "support" not in me(admin)["features"] and "support" not in me(other(admin))["features"]
    thread = ask(ola, " Nie\u202e działa \r\n<b>nic</b> ", "  Mój   problem ")
    assert todo(admin) == admin.get(SET).json()["waiting"] == 1
    row = admin.get(ALL).json()["items"][0]
    assert (row["subject"], row["last"], row["waiting"], row["user"]["email"]) == ("Mój problem", {"staff": False, "text": "Nie działa \n<b>nic</b>"}, True, ola.user["email"])
    assert reply(admin, thread).status_code == 200 and todo(admin) == 0
    assert news(ola) == 1 and bell(ola) == [(thread, "Sprawdzamy", False)] and me(ola)["inbox"]["unread"] == 1
    assert ola.post(f"{MY}/{thread}", json={"text": "Dziękuję"}).status_code == 200 and todo(admin) == 1
    for r in (ola.get(f"{MY}/{thread}"), admin.get(f"{ALL}/{thread}")):
        assert r.headers["cache-control"] == "no-store"
        assert [(m["staff"], m["text"]) for m in r.json()["messages"]] == [(False, "Nie działa \n<b>nic</b>"), (True, "Sprawdzamy"), (False, "Dziękuję")]
    assert "user" not in ola.get(f"{MY}/{thread}").json() and "news" not in admin.get(f"{ALL}/{thread}").json()


def test_only_own_conversations(admin, ola, ewa):
    thread = ask(ola, "Tajne")
    reply(admin, thread, "Też tajne")
    assert ewa.get(MY).json() == {"items": []} and bell(ewa) == [] and news(ewa) == 0
    for r in (ewa.get(f"{MY}/{thread}"), ewa.post(f"{MY}/{thread}", json={"text": "x"}), ewa.post(f"{MY}/{thread}/seen")):
        assert r.status_code == 404 and "ajne" not in r.text
    for method, path in (("GET", ALL), ("GET", f"{ALL}/{thread}"), ("POST", f"{ALL}/{thread}"), ("PATCH", f"{ALL}/{thread}"), ("DELETE", f"{ALL}/{thread}"), ("GET", SET), ("PUT", SET)):
        assert ola.request(method, path, json={"text": "x"}).status_code == 403
        assert other(admin).request(method, path, json={"text": "x"}).status_code == 401
    assert other(admin).get(MY).status_code == 401
    assert admin.get(f"{MY}/{thread}").status_code == 404  # administrator też czyta cudze tylko w Ustawieniach
    assert len(ola.get(f"{MY}/{thread}").json()["messages"]) == 2 and news(ola) == 1


def test_one_state_of_new(admin, ola):
    a, b = ask(ola), ask(ola, subject="Drugi")
    reply(admin, a); reply(admin, a, "Jeszcze jedno"); reply(admin, b)
    assert news(ola) == 2 and sorted(bell(ola)) == sorted([(a, "Jeszcze jedno", False), (b, "Sprawdzamy", False)])  # jeden wpis na rozmowę
    assert ola.post(f"{MY}/{a}/seen").status_code == 204
    assert news(ola) == 1 and me(ola)["inbox"]["unread"] == 1
    assert ola.post("/api/me/inbox/read", json={}).json()["unread"] == 0 and news(ola) == 0
    reply(admin, b, "I znowu")
    entry = next(i for i in ola.get("/api/me/inbox").json()["items"] if not i["read"])
    ola.delete(f"/api/me/inbox/{entry['id']}")
    assert news(ola) == 0 and reply(admin, b, "Nowe").status_code == 200 and (b, "Nowe", False) in bell(ola)


@pytest.mark.parametrize("off", ["konto", "rodzaj", "dzwonek"])
def test_answer_is_not_lost_without_the_bell(admin, ola, off):
    thread = ask(ola)
    switch = lambda on: (ola.put("/api/me/inbox/settings", json={"support_reply": on}) if off == "konto"  # noqa: E731
                         else admin.put("/api/settings/inbox", json={"on" if off == "dzwonek" else "support_reply": on}))
    assert switch(False).status_code == 200 and admin.get(SET).json()["bell"] is (off == "konto")
    assert reply(admin, thread, "Gotowe").status_code == 200
    assert news(ola) == 1 and ola.get(f"{MY}/{thread}").json()["messages"][-1]["text"] == "Gotowe"
    switch(True)
    assert bell(ola) == [(thread, "Gotowe", False)]


def test_close_reopen_and_delete(admin, ola):
    thread = ask(ola)
    assert admin.patch(f"{ALL}/{thread}", json={"closed": True}).json()["closed"] is True and todo(admin) == 0
    assert admin.get(ALL).json()["total"] == 0 and admin.get(ALL, params={"state": "closed"}).json()["total"] == 1
    assert ola.post(f"{MY}/{thread}", json={"text": "Jednak nie działa"}).json()["closed"] is False and todo(admin) == 1
    assert reply(admin, thread, "Już działa", close=True).json()["closed"] is True and ola.get(MY).json()["items"][0]["news"] is True
    assert admin.delete(f"{ALL}/{thread}").status_code == 204
    assert ola.get(MY).json() == {"items": []} and bell(ola) == [] and news(ola) == 0
    assert query(admin, "SELECT COUNT(*) FROM support_messages")[0][0] == 0
    assert {reply(admin, thread).status_code, admin.patch(f"{ALL}/{thread}", json={"closed": True}).status_code, admin.delete(f"{ALL}/{thread}").status_code} == {404}


def test_about_a_track(admin, ola):
    t = tracks(admin)["items"][0]
    thread = ask(ola, "Trzeszczy", "Problem z utworem", track_id=t["id"])
    assert admin.get(f"{ALL}/{thread}").json()["track"] == {"id": t["id"], "name": f"{t['artist']} – {t['title']}"}
    execute(admin, "DELETE FROM tracks")
    assert ola.get(f"{MY}/{thread}").json()["track"] == {"id": None, "name": f"{t['artist']} – {t['title']}"}
    assert ola.post(MY, json={"subject": "x", "text": "y", "track_id": t["id"]}).status_code == 409


def test_limits(admin, ola, ewa):
    for bad in ({"subject": " ", "text": "x"}, {"subject": "x", "text": " \n "}, {"subject": "x" * 101, "text": "x"}, {"subject": "x", "text": "x" * 2001}, {"text": "x"}, {"subject": "x", "text": "x", "user_id": 1}):
        assert ola.post(MY, json=bad).status_code == 422, bad
    made = [ask(ola) for _ in range(support.OPEN_MAX)]
    r = ola.post(MY, json={"subject": "x", "text": "x"})
    assert r.status_code == 409 and "otwartych rozmów" in r.json()["detail"]
    admin.patch(f"{ALL}/{made[0]}", json={"closed": True})
    ask(ola)
    assert ola.post(f"{MY}/{made[0]}", json={"text": "x"}).status_code == 409  # ponowne otwarcie też się liczy
    for _ in range(support.DAY_MAX - support.OPEN_MAX - 1):
        assert ola.post(f"{MY}/{made[1]}", json={"text": "x"}).status_code == 200
    assert "jutro" in ola.post(f"{MY}/{made[1]}", json={"text": "x"}).json()["detail"]
    ask(ewa)  # cudze wiadomości się nie liczą
    assert reply(admin, made[1]).status_code == 200
    execute(admin, "UPDATE support_messages SET at = '2020-01-01T00:00:00Z'")
    assert ola.post(f"{MY}/{made[1]}", json={"text": "x"}).status_code == 200


def test_blocked_and_deleted_account(admin, ola):
    thread = ask(ola)
    admin.patch(url(ola), json={"blocked": True})
    assert ola.post(MY, json={"subject": "x", "text": "x"}).status_code == ola.post(f"{MY}/{thread}", json={"text": "x"}).status_code == 401
    assert todo(admin) == 0 and admin.get(ALL).json()["items"][0]["user"]["blocked"] is True
    admin.delete(url(ola))
    assert admin.get(ALL).json()["total"] == 0 and query(admin, "SELECT COUNT(*) FROM support_messages")[0][0] == 0
    assert admin.post(MY, json={"subject": "x", "text": "x"}).status_code == 409


def test_answer_by_mail(admin, ola, smtp):
    thread = ask(ola)
    reply(admin, thread)
    admin.put("/api/settings/mail", json=settings(smtp))
    reply(admin, thread, "Plik już działa")
    assert len(smtp.got) == 1
    text = text_of(smtp.got[0])
    assert "Plik już działa" in text and "„Pobieranie”" in text and f"https://muzyka.example.com/#/me/wiadomosci/{thread}" in text
    admin.patch(url(ola), json={"blocked": True})
    assert reply(admin, thread).status_code == 200 and len(smtp.got) == 1


def test_switch_keeps_everything(admin, ola):
    thread = ask(ola)
    reply(admin, thread)
    assert admin.put(SET, json={"on": False}).json() == {"on": False, "bell": True, "mail": False, "waiting": 0}
    got = me(ola)
    assert "support" not in got["features"] and "support_reply" not in got["inbox"]["kinds"] and got["news"]["support"] == 0 and bell(ola) == []
    assert {ola.post(MY, json={"subject": "x", "text": "x"}).status_code, ola.post(f"{MY}/{thread}", json={"text": "x"}).status_code, reply(admin, thread).status_code} == {409}
    assert admin.get(ALL).json()["total"] == 1
    admin.put(SET, json={"on": True})
    assert news(ola) == 1 and bell(ola) == [(thread, "Sprawdzamy", False)]
    assert admin.put(SET, json={"on": 1}).status_code == 422


def test_tables_appear_in_a_newer_database(admin):
    path = admin.app_settings.db_path
    with db.closing(db.connect(path)) as conn:
        conn.executescript("DROP TABLE support_messages; DROP TABLE support_threads; DROP TABLE broadcasts; PRAGMA user_version = 32;")
    db.init(path)
    assert admin.get(ALL).json()["total"] == admin.get("/api/settings/broadcasts/sent").json()["total"] == 0
