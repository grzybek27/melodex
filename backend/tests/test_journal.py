"""Dziennik zmian: każda zmiana administratora i pomocnika ma wpis albo powód, czemu go nie ma; nieudane próby i hasła do niego nie trafiają."""
from __future__ import annotations

import pytest
from melodex import db, journal, processing
from test_access import ROUTES, all_routes
from test_accounts import PASSWORD, admin, make_user, me, other  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_helpers import KASIA
from test_lists import ids, ola  # noqa: F401 — fixtures

URL = "/api/settings/journal"


def read(c, **params):
    r = c.get(URL, params=params)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
    return r.json()


def last(c):
    e = read(c)["items"][0]
    return e["actor"], e["text"], e["target"], e["detail"]


def test_every_staff_change_is_known(client):
    staff = {x for kind, items in ROUTES.items() if kind == "admin" or kind.startswith("staff:") for x in items if not x.startswith("GET ")}
    known = set(journal.ENTRIES) | set(journal.SKIPPED)
    assert staff - known == set(), "nowa zmiana administratora: dopisz zdanie do journal.ENTRIES albo powód do SKIPPED"
    assert known - staff == set() and not set(journal.ENTRIES) & set(journal.SKIPPED)
    assert {e[0] for e in journal.ENTRIES.values()} <= set(journal.AREAS) and known <= {f"{m} {p}" for m, p in all_routes(client.app)}
    assert set(journal.FEATURES) == set(processing.FEATURES) | {"clean_smooth"}


def test_who_changed_what(admin, ids):
    assert read(admin)["items"] == [] or read(admin)["on"]
    who, t = admin.user["name"], admin.get(f"/api/tracks/{ids[0]}").json()
    old = f"{t['artist']} – {t['title']}"
    assert admin.patch(f"/api/tracks/{ids[0]}/edits", json={"title": "Nowy tytuł", "year": 1999}).status_code == 200
    assert last(admin) == (who, "Poprawiono opis", old, "tytuł, rok")
    assert admin.put("/api/settings/processing", json={"features": {"karaoke": True, "tempo": False, "duet": False}}).status_code == 200
    assert last(admin)[1:] == ("Funkcje", "", "włączono: Karaoke; wyłączono: Pętla i tempo, Podział na głosy")
    assert admin.put("/api/settings/reports", json={"on": False}).status_code == 200 and last(admin)[1:] == ("Zgłaszanie pomyłek", "", "wyłączono")
    pack = admin.post("/api/packs", json={"name": "Wesele"}).json()["id"]
    assert last(admin)[1:3] == ("Utworzono paczkę", "Wesele")
    assert admin.delete(f"/api/packs/{pack}").status_code in (200, 204) and last(admin)[1:3] == ("Usunięto paczkę", "Wesele")     # nazwa sprzed usunięcia
    assert admin.post("/api/visibility", json={"ids": ids[:2], "state": "hidden"}).status_code == 200 and last(admin)[1:] == ("Zmieniono widoczność", "2 utwory", "ukryte")
    assert admin.post("/api/visibility", json={"ids": ids[:1], "state": "visible"}).status_code == 200 and last(admin)[2] == f"{t['artist']} – Nowy tytuł"


def test_files_say_what_was_approved(admin, ids):
    """Opis powstaje przed zmianą i nie może się wywrócić na żadnym kształcie zgody."""
    with db.closing(db.connect(admin.app.state.settings.db_path)) as conn:
        name = journal._track_name(conn, ids[0])
        say = lambda route, **body: journal.ENTRIES[f"{route.split()[0]} /api/settings/files{route.split()[1]}"][2](conn, {}, body)
        assert say("POST /write", items=[{"id": ids[0], "mark": "x"}]) == (name, "") and say("POST /write", all="x") == ("wszystkie z listy", "")
        assert say("POST /trash", ids=ids[:2]) == ("2 utwory", "") and say("POST /trash", all="x") == ("wszystkie z listy", "")
        conn.execute("INSERT INTO file_writes(id, track_id, path, at, state, title, artist, fields, old_mark) VALUES(77, 1, '/x', 'x', 'done', 'Tytuł', 'Zespół', '{}', 'x')")
        assert say("POST /history/undo", ids=[77]) == ("Zespół – Tytuł", "") and say("POST /trash/restore", ids=[5]) == ("1 utwór", "")
    assert admin.put("/api/settings/files", json={"on": True, "asr": False}).status_code == 200
    assert last(admin)[1] == "Zapisywanie poprawek w plikach" and last(admin)[3].startswith("włączono")
    assert admin.put("/api/settings/files", json={"on": True, "asr": True}).status_code == 200 and last(admin)[3] == "rozpoznane teksty: tak"


def test_failed_changes_and_visitors_leave_nothing(admin, ola, ids):
    before = read(admin)["total"]
    assert admin.patch("/api/tracks/999999/edits", json={"title": "x"}).status_code == 404 and admin.put("/api/settings/reports", json={"on": "tak"}).status_code == 422
    assert admin.put("/api/settings/reports", content=b"{zle", headers={"content-type": "application/json"}).status_code == 422
    for c, code in ((ola, 403), (other(admin), 401)):
        assert c.put("/api/settings/reports", json={"on": False}).status_code == code == c.get(URL).status_code == c.put(URL, json={"on": False}).status_code
    ola.put(f"/api/me/favorites/{ids[0]}"); ola.post("/api/me/listened", json={"track_id": ids[0], "seconds": 60}); ola.get(f"/api/tracks/{ids[0]}/stream")
    assert read(admin)["total"] == before


def test_accounts_and_helpers_are_in_the_same_list(admin, ola):
    helper = make_user(admin, KASIA, helper=True)
    asked = ola.post("/api/requests", json={"title": "Brakujący", "artist": "Zespół"}).json()
    rid = admin.get("/api/requests").json()["items"][0]["id"]
    assert asked and helper.patch(f"/api/requests/{rid}", json={"status": "talks"}).status_code == 204
    e = read(admin)["items"][0]
    assert (e["actor"], e["helper"], e["area"], e["target"], e["detail"]) == (KASIA["name"], True, "service", "Zespół – Brakujący", "w trakcie")
    assert admin.patch(f"/api/users/{ola.user['id']}", json={"can_download": True}).status_code == 200
    e = read(admin, area="accounts")["items"][0]                # w tej samej sekundzie kolejność wpisów z obu dzienników jest dowolna
    assert (e["action"], e["text"], e["area"], e["target"]) == ("access_on", None, "accounts", ola.user["name"])
    everything = read(admin, limit=200)
    assert everything["total"] == len(everything["items"]) and len({x["id"] for x in everything["items"]}) == everything["total"] and {admin.user["name"], KASIA["name"]} <= set(everything["actors"])
    assert {x["area"] for x in read(admin, area="service")["items"]} == {"service"} and {x["actor"] for x in read(admin, actor=KASIA["name"])["items"]} == {KASIA["name"]}
    assert [x["target"] for x in read(admin, q="zespol brakuj")["items"]] == ["Zespół – Brakujący"] and read(admin, q="nie ma takiego")["total"] == 0
    pages = [read(admin, limit=1, offset=i)["items"][0]["id"] for i in range(everything["total"])]
    assert pages == [x["id"] for x in everything["items"]]


def test_switch_and_limit(admin, monkeypatch):
    assert admin.put(URL, json={"on": False}).json() == {"on": False} and last(admin)[1:] == ("Dziennik zmian", "", "wyłączono")
    n = read(admin)["total"]
    admin.put("/api/settings/reports", json={"on": False})
    assert read(admin)["total"] == n
    admin.put(URL, json={"on": True})
    assert last(admin)[1:] == ("Dziennik zmian", "", "włączono")
    monkeypatch.setattr(journal, "KEEP", 3)
    for on in (True, False) * 3:
        admin.put("/api/settings/reports", json={"on": on})
    assert read(admin, area="settings")["total"] == 3


def test_no_secrets(admin):
    admin.put("/api/settings/mail", json={"host": "poczta.example.com", "port": 587, "username": "sklep", "password": "tajne-haslo", "sender": "sklep@example.com"})
    admin.put("/api/settings/navidrome", json={"url": "http://127.0.0.1:1", "username": "x", "password": "tajne-haslo"})
    assert "tajne" not in admin.get(URL, params={"limit": 200}).text and "poczta.example" not in admin.get(URL, params={"limit": 200}).text


def test_broken_journal_does_not_stop_the_change(admin, monkeypatch):
    def broken(*_):
        raise RuntimeError("zepsute")
    monkeypatch.setitem(journal.ENTRIES, "PUT /api/settings/reports", ("settings", "Zgłaszanie pomyłek", broken))
    assert admin.put("/api/settings/reports", json={"on": False}).json()["on"] is False and last(admin)[1:3] == ("Zgłaszanie pomyłek", "")
