"""Konto pomocnika: rola, działy, co widzi i podpisy. Które trasy są dla niego otwarte, sprawdza test_access.py."""
from __future__ import annotations

import pytest

from melodex import db, helpers
from test_accounts import admin, make_user, me, query  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_groups import add as add_group
from test_lists import ids, ola  # noqa: F401 — fixtures
from test_requests import ask as wish
from test_social import say, settings, smtp, text_of  # noqa: F401 — fixtures
from test_support import ALL, MY, ask, reply
from test_users import execute, names, url

SET, JOIN = "/api/settings/helpers", "/api/settings/joining/requests"
KASIA = {"email": "kasia@example.com", "name": "Kasia", "password": "haslo-kasi"}
ALL_ON = {"on": True, "support": True, "requests": True, "access": True, "comments": True, "emails": False}


@pytest.fixture()
def kasia(admin):
    return make_user(admin, KASIA, helper=True)


def change(c, x, **changes):
    return c.patch(url(x), json=changes)


def entries(c):
    return [(e["actor"], e["action"], e["target"], e["detail"]) for e in c.get("/api/users/log").json()["items"]]


def test_settings(admin):
    assert admin.get(SET).json() == ALL_ON
    assert admin.put(SET, json={"emails": True, "access": False}).json() == {**ALL_ON, "emails": True, "access": False} == admin.get(SET).json()
    assert admin.put(SET, json={"on": False}).json()["access"] is False  # pominięte zostaje
    for bad in ({"on": 1}, {"support": None}, {"haslo": True}):
        assert admin.put(SET, json=bad).status_code == 422


def test_role(admin, ola, kasia):
    assert kasia.get("/api/auth/me").json()["user"] | {"role": "user", "helper": True} == me(kasia)["user"]
    assert names(admin, role="helper") == ["Kasia"] and names(admin, role="user") == ["Ola"] and names(admin, role="admin") == ["Szef"]
    assert change(admin, ola, helper=True).json()["helper"] is True and change(admin, ola, helper=True).status_code == 200
    assert change(admin, kasia, helper=False).json()["helper"] is False and "desk" not in me(kasia)
    assert entries(admin)[:3] == [("Szef", "helper_off", "Kasia", None), ("Szef", "helper_on", "Ola", None), ("Szef", "helper_on", "Kasia", None)]
    # awans na administratora kończy pomaganie; po powrocie to zwykłe konto
    assert change(admin, ola, role="admin").json()["helper"] is False
    assert change(admin, ola, helper=True).status_code == 409
    assert change(admin, ola, role="user").json()["helper"] is False
    assert change(admin, ola, role="user", helper=True).json()["helper"] is True
    assert change(admin, ola, role="admin", helper=True).status_code == 409
    assert [e[1] for e in entries(admin)][:3] == ["helper_on", "role_user", "role_admin"]
    assert admin.patch(f"/api/users/{me(admin)['user']['id']}", json={"helper": True}).status_code == 409


def test_new_account(admin):
    r = admin.post("/api/users", json={"email": "nowy@example.com", "name": "Nowy", "helper": True, "can_download": True})
    assert r.status_code == 201 and r.json()["user"]["helper"] is True and r.json()["user"]["can_download"] is True
    assert entries(admin)[0][1:] == ("created", "Nowy", "jako pomocnik")
    assert admin.post("/api/users", json={"email": "b@example.com", "name": "B", "helper": True, "role": "admin"}).status_code == 422
    assert admin.post("/api/users", json={"email": "c@example.com", "name": "C"}).json()["user"]["helper"] is False
    assert admin.post("/api/users/bulk", json={"ids": [1], "helper": True}).status_code == 422  # zbiorczo tylko dostęp


def test_helper_cannot_make_helpers(admin, ola, kasia):
    assert change(kasia, ola, helper=True).status_code == change(kasia, kasia, role="admin").status_code == 403
    r = kasia.patch("/api/me", json={"name": "Kasia", "helper": True, "role": "admin"})
    assert me(kasia)["user"]["role"] == "user", r.text


def test_desk_counts_what_waits(admin, ola, kasia, ids):
    assert me(kasia)["desk"] == {"areas": list(helpers.AREAS), "waiting": dict.fromkeys(helpers.AREAS, 0)}
    assert "desk" not in me(ola) and "desk" not in me(admin)
    ask(ola)
    wish(ola)
    ola.post("/api/me/access-request", json={"note": "Gram na weselach"})
    comment = say(ola, f"/api/tracks/{ids[0]}/comments", "głupoty")
    kasia.post(f"/api/comments/{comment['id']}/report")
    kasia.post("/api/me/access-request", json={"note": "Też chcę"})     # tej sama nie załatwi
    assert me(kasia)["desk"]["waiting"] == dict.fromkeys(helpers.AREAS, 1)
    admin.put(SET, json={"requests": False, "comments": False})
    assert me(kasia)["desk"] == {"areas": ["support", "access"], "waiting": {"support": 1, "access": 1}}
    admin.put(SET, json={"on": False})
    assert "desk" not in me(kasia)
    admin.put(SET, json={"on": True})
    change(admin, kasia, blocked=True)
    assert "desk" not in me(kasia) and kasia.get(ALL).status_code == 401


# --- wiadomości --------------------------------------------------------------------------

def test_answers_are_signed_for_staff_only(admin, ola, kasia):
    thread = ask(ola)
    assert reply(admin, thread, "Sprawdzam").status_code == reply(kasia, thread, "Gotowe").status_code == 200
    author = lambda c: [m.get("author") for m in c.get(f"{ALL}/{thread}").json()["messages"]]  # noqa: E731
    assert author(admin) == [None, None, "Kasia"] and author(kasia) == [None, "Szef", None]
    assert admin.get(ALL).json()["items"][0]["last"]["author"] == "Kasia" and kasia.get(ALL).json()["items"][0]["last"]["author"] is None
    for r in (ola.get(MY), ola.get(f"{MY}/{thread}"), ola.get("/api/me/inbox")):
        assert "Kasia" not in r.text and "Szef" not in r.text and "author" not in r.text
    execute(admin, "UPDATE support_messages SET author_id = NULL, author = NULL")  # wpisy sprzed pomocników
    assert author(admin) == [None, None, None] and author(kasia) == [None, "Administrator", "Administrator"]


def test_helper_closes_but_does_not_delete_or_switch(admin, ola, kasia):
    thread = ask(ola)
    assert kasia.patch(f"{ALL}/{thread}", json={"closed": True}).json()["closed"] is True
    assert kasia.delete(f"{ALL}/{thread}").status_code == kasia.put("/api/settings/support", json={"on": False}).status_code == 403
    assert ola.get(f"{MY}/{thread}").status_code == 200


def test_answer_by_mail_goes_to_the_client(admin, ola, kasia, smtp):
    """Pomocnik nie zna adresu, ale e-mail i tak dochodzi."""
    assert admin.put("/api/settings/mail", json=settings(smtp)).status_code == 200
    admin.put("/api/settings/support", json={"mail": True})
    thread = ask(ola)
    r = reply(kasia, thread, "Gotowe")
    assert "@" not in r.text
    assert len(smtp.got) == 1 and ola.user["email"].encode() in smtp.got[0]
    assert "Gotowe" in text_of(smtp.got[0]) and "Kasia" not in text_of(smtp.got[0])


# --- adresy e-mail --------------------------------------------------------------------------

def test_emails_only_when_the_admin_agrees(admin, ola, kasia):
    thread = ask(ola)
    ola.post("/api/me/access-request", json={"note": ""})
    places = lambda c: [c.get(ALL), c.get(f"{ALL}/{thread}"), reply(c, thread), c.patch(f"{ALL}/{thread}", json={"closed": False}), c.get(JOIN)]  # noqa: E731
    for r in places(kasia):
        assert r.status_code == 200 and "example.com" not in r.text
    for r in places(admin):
        assert ola.user["email"] in r.text
    admin.put(SET, json={"emails": True})
    for r in places(kasia):
        assert ola.user["email"] in r.text
    admin.put(SET, json={"emails": False})
    answered = kasia.post(f"{JOIN}/{ola.user['id']}", json={"decision": "decline"})
    assert answered.status_code == 200 and "example.com" not in answered.text


# --- prośby o dostęp --------------------------------------------------------------------------

def test_helper_gives_access(admin, ola, kasia):
    group = add_group(admin, "DJ-e", note="tylko znajomi", can_download=True, days=30)
    add_group(admin, "Demo")
    ola.post("/api/me/access-request", json={"note": ""})
    got = kasia.get(JOIN).json()
    assert [(g["id"], g["name"], g["days"]) for g in got["groups"]] == [(group, "DJ-e", 30)] and "znajomi" not in str(got)
    assert kasia.post(f"{JOIN}/{ola.user['id']}", json={"decision": "grant", "group_id": group, "answer": "Miłego grania"}).json()["items"] == []
    assert me(ola)["access"] == "full" and entries(admin)[0][0] == "Kasia"


def test_nobody_decides_about_themselves(admin, kasia):
    kasia.post("/api/me/access-request", json={"note": ""})
    own = f"{JOIN}/{kasia.user['id']}"
    for decision in ({"decision": "grant", "can_download": True}, {"decision": "decline"}):
        r = kasia.post(own, json=decision)
        assert r.status_code == 409 and r.json()["detail"] == helpers.OWN_REQUEST
    assert me(kasia)["access"] == "demo" and me(kasia)["access_request"]["status"] == "open"
    assert admin.post(own, json={"decision": "grant", "can_download": True}).status_code == 200 and me(kasia)["access"] == "full"


# --- komentarze i zgłoszenia utworów -------------------------------------------------------------

def test_removed_comments_and_requests_are_logged(admin, ola, kasia, ids):
    place, before = f"/api/tracks/{ids[0]}/comments", len(entries(admin))
    first, long, own = say(ola, place, "głupoty\ni  bzdury"), say(ola, place, "a" * 200), say(kasia, place, "moje")
    assert all(c["can_delete"] for c in kasia.get(place).json()["items"]) and not any(c["can_delete"] for c in ola.get(place).json()["items"] if c["author"]["name"] == "Kasia")
    assert ola.post(f"/api/comments/{own['id']}/report").status_code == 204
    assert kasia.get("/api/comments/reported").json()["total"] == 1
    for c in (first, long, own):
        assert kasia.delete(f"/api/comments/{c['id']}").status_code == 204
    request = wish(ola)
    assert kasia.delete(f"/api/requests/{request['id']}").status_code == 204 == kasia.delete(f"/api/requests/{request['id']}").status_code
    found = entries(admin)[:len(entries(admin)) - before]
    assert found == [("Kasia", "request_deleted", f"{request['artist']} – {request['title']}", None), ("Kasia", "comment_deleted", "Ola", f"„{'a' * 79}…”"),
                     ("Kasia", "comment_deleted", "Ola", "„głupoty i bzdury”")]  # własny komentarz to nie moderacja
    admin.put(SET, json={"comments": False})
    left = say(ola, place)
    assert kasia.delete(f"/api/comments/{left['id']}").status_code == 403 and not kasia.get(place).json()["items"][0]["can_delete"]
    assert ola.delete(f"/api/comments/{left['id']}").status_code == 204 and len(entries(admin)) == before + 3


def test_columns_appear_in_a_newer_database(admin, ola):
    ask(ola)
    path = admin.app_settings.db_path
    with db.closing(db.connect(path)) as conn:
        conn.executescript("ALTER TABLE users DROP COLUMN helper; ALTER TABLE support_messages DROP COLUMN author; ALTER TABLE support_messages DROP COLUMN author_id; PRAGMA user_version = 32;")
    db.init(path)
    assert me(ola)["user"]["helper"] is False and names(admin, role="helper") == []
    assert reply(admin, 1).status_code == 200 and query(admin, "SELECT author FROM support_messages WHERE staff")[0][0] == "Szef"
