"""Kosz na usunięte listy: pełny powrót, zajęte id, limity, termin, cudzy kosz, włącznik, usunięte konta i kopia zapasowa."""
from __future__ import annotations

import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from melodex import db, list_trash, lists, trends
from test_accounts import OLA, admin, make_user, me, other, query, sign_in  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_backup import boss, make, reboot, restore as restore_backup  # noqa: F401 — fixtures
from test_home import layout, shop
from test_lists import add, ids, new_list, ola  # noqa: F401 — fixtures
from test_live_lists import live, opened, run, switch
from test_share import ewa, invite, item_ids, share  # noqa: F401 — fixtures
from test_users import days_ago

URL, SETTINGS = "/api/me/deleted-lists", "/api/settings/list-trash"


def drop(c, lst) -> int | None:
    """Usuwa listę; id w koszu albo None."""
    r = c.delete(f"/api/lists/{lst['id']}")
    assert r.status_code == 200, r.text
    return r.json()["trash_id"]


def trash(c) -> list[dict]:
    r = c.get(URL)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
    return r.json()["items"]


def names(c) -> list[str]:
    return [x["name"] for x in trash(c)]


def back(c, trash_id, code=200, **body) -> dict:
    r = c.post(f"{URL}/{trash_id}/restore", json=body)
    assert r.status_code == code, r.text
    return r.json()


def rows(c, list_id) -> list[list[tuple]]:
    """Cała lista prosto z bazy: wiersze każdej tabeli, która do niej należy."""
    return [[tuple(r) for r in query(c, sql, list_id)] for sql in (
        "SELECT * FROM lists WHERE id = ?", "SELECT * FROM list_items WHERE list_id = ? ORDER BY id", "SELECT * FROM list_members WHERE list_id = ? ORDER BY user_id",
        "SELECT * FROM comments WHERE list_id = ? ORDER BY id", "SELECT * FROM comment_reports WHERE comment_id IN (SELECT id FROM comments WHERE list_id = ?) ORDER BY 1, 2")]


def aged(c, days):
    run(c, "UPDATE deleted_lists SET deleted_at = ?", days_ago(days))


def say(c, token, text="Świetna lista"):
    r = c.post(f"/api/shared/{token}/comments", json={"text": text})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture()
def band(admin, ola, ewa, ids):
    """Publiczna lista Oli i Ewy: własna kolejność, notatki, półtony, komentarze i zgłoszenie."""
    lst = new_list(ola, "Koncert", description="Sobota,\n20:00")
    assert ewa.post(f"/api/invites/{invite(ola, lst)}").status_code == 200
    add(ola, lst, ids[:2])
    add(ewa, lst, ids[2:4])
    order = item_ids(ola, lst)[::-1]
    assert ola.put(f"/api/lists/{lst['id']}/order", json={"item_ids": order}).status_code == 204
    assert ewa.patch(f"/api/lists/{lst['id']}/items/{order[1]}", json={"note": "wejście po „czterech”", "semitones": -2}).status_code == 200
    lst["token"] = share(ola, lst, "public")["share_token"]
    say(ola, lst["token"])
    mean = say(ewa, lst["token"], "Zgłoszony\nkomentarz")
    assert ola.post(f"/api/comments/{mean['id']}/report").status_code == 204
    return lst


# --- powrót ---------------------------------------------------------------------------

def test_shared_list_comes_back_whole(admin, ola, ewa, ids, band):
    guest, url = other(admin), f"/api/lists/{band['id']}"
    shown = lambda c: (c.get(url).json(), c.get(f"/api/shared/{band['token']}").json(), c.get(f"/api/shared/{band['token']}/comments").json())  # noqa: E731
    before, stored, invited = [shown(ola), shown(ewa)], rows(admin, band["id"]), ola.get(f"{url}/share").json()["invite_token"]
    assert [len(part) for part in stored] == [1, 4, 1, 2, 1]

    n = drop(ola, band)
    assert rows(admin, band["id"]) == [[]] * 5  # znika od razu wszędzie
    assert ola.get(url).status_code == ewa.get(url).status_code == guest.get(f"/api/shared/{band['token']}").status_code == guest.get(f"/api/invites/{invited}").status_code == 404
    assert ola.get("/api/me/library").json()["lists"] == ewa.get("/api/me/library").json()["lists"] == [] and guest.get("/api/shared").json()["total"] == 0
    assert admin.get("/api/comments/reported").json()["total"] == 0
    (item,) = trash(ola)
    assert item.pop("deleted_at").endswith("Z")
    assert item == {"id": n, "name": "Koncert", "track_count": 4, "days_left": 30, "shared": True, "live": False}

    summary = back(ola, n)
    assert summary["id"] == band["id"] and summary["role"] == "owner" and trash(ola) == []
    assert rows(admin, band["id"]) == stored and [shown(ola), shown(ewa)] == before
    assert guest.get(f"/api/shared/{band['token']}").status_code == 200 and guest.get("/api/shared").json()["total"] == 1
    assert admin.post(f"/api/invites/{invited}").status_code == 200  # dawne zaproszenie też działa
    kept = item_ids(ola, band)
    assert ewa.request("DELETE", f"{url}/items", json={"item_ids": kept[:1]}).status_code == 204  # i dalej układają ją razem
    assert add(ewa, band, ids).json() == {"added": 1, "skipped": 3} and item_ids(ola, band)[:3] == kept[1:]
    assert admin.get("/api/comments/reported").json()["total"] == 1


def test_live_list_comes_back_with_its_conditions(admin, ola):
    lst = live(ola, "Same hity", q="peja", limit=25)
    before = opened(ola, lst)
    n = drop(ola, lst)
    assert [(x["live"], x["shared"], x["track_count"]) for x in trash(ola)] == [(True, False, before["track_count"])]
    switch(admin, on=False)  # bez nowych takich list, ale dawna wraca
    back(ola, n)
    assert opened(ola, lst) == before and before["rule"]["q"] == "peja"


def test_lost_track_stays_on_the_list(admin, ola, ids):
    lst = new_list(ola)
    add(ola, lst, ids[:2])
    n = drop(ola, lst)
    run(admin, "DELETE FROM tracks WHERE id = ?", ids[0])
    back(ola, n)
    gone, here = opened(ola, lst)["items"]
    assert gone["track"] is None and gone["title"] and here["track"]["id"] == ids[1]


def test_taken_ids(admin, ola, ewa, band):
    before, items, comments = opened(ola, band), item_ids(ola, band), query(admin, "SELECT id, text FROM comments ORDER BY id")
    n = drop(ola, band)
    run(admin, "INSERT INTO lists(id, owner_id, name, created_at, updated_at) VALUES(?, ?, 'Cudza', '', '')", band["id"], ewa.user["id"])
    run(admin, "INSERT INTO list_items(id, list_id, track_id, added_at) VALUES(?, ?, 1, '')", items[0], band["id"])
    run(admin, "INSERT INTO comments(id, user_id, track_id, text, created_at) VALUES(?, ?, 1, 'Inny', '')", comments[0]["id"], ewa.user["id"])
    new = back(ola, n)
    assert new["id"] != band["id"] and ola.get(f"/api/lists/{band['id']}").status_code == 404  # cudza lista zostaje cudza
    after = opened(ola, new)
    strip = lambda full: [{k: v for k, v in i.items() if k != "item_id"} for i in full["items"]]  # noqa: E731
    assert strip(after) == strip(before) and [i["item_id"] for i in after["items"]][1:] == items[1:] and after["items"][0]["item_id"] != items[0]
    assert other(admin).get(f"/api/shared/{band['token']}").json()["id"] == new["id"] and ewa.get(f"/api/lists/{new['id']}").json()["role"] == "editor"
    texts = [r["text"] for r in query(admin, "SELECT text FROM comments WHERE list_id = ?", new["id"])]
    assert sorted(texts) == sorted(c["text"] for c in comments) and admin.get("/api/comments/reported").json()["total"] == 1
    assert query(admin, "SELECT name FROM lists WHERE id = ?", band["id"])[0]["name"] == "Cudza"


def test_home_shelf(admin, ids):
    home_url, lst = "/api/settings/home", new_list(admin, "Na witrynę")
    add(admin, lst, ids[:2])
    pick = lambda i: admin.put(home_url, json=layout("picked", list_id=i))  # noqa: E731
    shelf = lambda: [t["id"] for t in (shop(other(admin))["picked"] or {"items": []})["items"]]  # noqa: E731
    assert pick(lst["id"]).status_code == 200 and shelf() == ids[:2]
    n = drop(admin, lst)
    assert shelf() == [] and admin.get(home_url).json()["list_id"] is None
    back(admin, n)
    assert shelf() == ids[:2]
    n = drop(admin, lst)
    run(admin, "INSERT INTO lists(id, owner_id, name, created_at, updated_at) VALUES(?, ?, 'Inna', '', '')", lst["id"], admin.user["id"])
    new = back(admin, n)
    assert new["id"] != lst["id"] and shelf() == ids[:2] and admin.get(home_url).json()["list_id"] == new["id"]
    # Sklep wybrał w międzyczasie co innego: powrót listy tego nie zmienia.
    other_list = new_list(admin, "Nowa witryna")
    add(admin, other_list, [ids[3]])
    n = drop(admin, new)
    pick(other_list["id"])
    back(admin, n)
    assert shelf() == [ids[3]]


def test_every_table_with_a_list_is_covered(client):
    """Nowa tabela z kluczem do listy, jej pozycji albo komentarza musi trafić też do migawki w list_trash.py."""
    every = [r["name"] for r in query(client, "SELECT name FROM sqlite_master WHERE type = 'table'")]
    refs = lambda table: {t for t in every if any(k["table"] == table for k in query(client, f"PRAGMA foreign_key_list({t})"))}  # noqa: E731
    assert refs("lists") == {"list_items", "list_members", "comments"} and refs("comments") == {"comment_reports"} and refs("list_items") == set()


def test_only_one_of_two_restores_wins(ola, ids):
    lst = new_list(ola)
    add(ola, lst, ids[:3])
    n, gate = drop(ola, lst), threading.Barrier(2)

    def go(_):
        gate.wait()
        return ola.post(f"{URL}/{n}/restore").status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(go, range(2))) == [200, 404]
    assert len(ola.get("/api/lists").json()["items"]) == 1 and len(item_ids(ola, lst)) == 3


# --- limity ---------------------------------------------------------------------------

def test_own_limit(ola, monkeypatch):
    first = new_list(ola, "Pierwsza")
    n = drop(ola, first)
    monkeypatch.setattr(lists, "MAX_LISTS", 1)
    second = new_list(ola, "Druga")
    assert "Usuń jedną z nich" in back(ola, n, 422)["detail"] and names(ola) == ["Pierwsza"]
    drop(ola, second)
    assert back(ola, n)["name"] == "Pierwsza" and names(ola) == ["Druga"]


def test_live_limit(admin, ola):
    switch(admin, limit=1)
    n = drop(ola, live(ola, "Pierwsza"))
    second = live(ola, "Druga")
    assert "zamień ją na zwykłą" in back(ola, n, 422)["detail"] and names(ola) == ["Pierwsza"]
    plain = drop(ola, new_list(ola, "Zwykła"))
    assert back(ola, plain)["name"] == "Zwykła"  # zwykłych list ten limit nie dotyczy
    assert ola.post(f"/api/live-lists/{second['id']}/freeze").status_code == 200
    assert back(ola, n)["live"] is True


def test_limit_of_a_member_does_not_lock_the_list(admin, ola, ewa, ids, monkeypatch):
    lst = new_list(ola, "Razem")
    assert ewa.post(f"/api/invites/{invite(ola, lst)}").status_code == 200
    add(ewa, lst, ids[:1])
    n = drop(ola, lst)
    monkeypatch.setattr(lists, "MAX_LISTS", 1)
    assert ewa.post(f"/api/invites/{invite(admin, new_list(admin))}").status_code == 200  # zajęła zwolnione miejsce
    r = back(ola, n, 409)
    assert r["detail"].startswith("Ewa Żuk współtworzy już 1 list") and "bez tej osoby" in r["detail"] and names(ola) == ["Razem"] and ola.get("/api/lists").json()["items"] == []
    assert ola.post(f"{URL}/{n}/restore", json={"without_full": "tak"}).status_code == 422
    back(ola, n, without_full=True)
    assert ola.get(f"/api/lists/{lst['id']}/share").json()["members"] == [] and ewa.get(f"/api/lists/{lst['id']}").status_code == 404
    assert opened(ola, lst)["items"][0]["added_by"] == {"id": ewa.user["id"], "name": "Ewa Żuk"}


def test_trash_has_a_limit(ola, ewa, monkeypatch):
    """Najstarsze znikają pierwsze, ostatnio usunięta zostaje zawsze, a kosz innej osoby się nie liczy."""
    full = lambda c: c.get(URL).json()["nearly_full"]  # noqa: E731
    drop(ewa, new_list(ewa, "Ewy"))
    drop(ola, new_list(ola, "A"))
    assert not full(ola)
    monkeypatch.setattr(list_trash, "ENTRIES_MAX", 2)
    for name in ("B", "C"):
        drop(ola, new_list(ola, name))
    assert names(ola) == ["C", "B"] and full(ola) and not full(ewa)
    monkeypatch.setattr(list_trash, "BYTES_MAX", 1)
    drop(ola, new_list(ola, "D"))
    assert names(ola) == ["D"] and names(ewa) == ["Ewy"] and full(ewa)


def test_largest_list_fits(ola):
    lst = new_list(ola)
    with db.closing(db.connect(ola.app_settings.db_path)) as conn, db.transaction(conn):
        conn.executemany("INSERT INTO list_items(list_id, track_id, added_by, added_at, position, note, semitones) VALUES(?, ?, ?, '2026-12-28T10:00:00Z', ?, ?, -2)",
                         [(lst["id"], 100_000 + i, ola.user["id"], i, "ż" * 200) for i in range(lists.MAX_ITEMS)])
    before, start = rows(ola, lst["id"]), time.monotonic()
    n = drop(ola, lst)
    assert query(ola, "SELECT size FROM deleted_lists")[0]["size"] < list_trash.BYTES_MAX / 5
    back(ola, n)
    assert time.monotonic() - start < 15 and rows(ola, lst["id"]) == before  # zwykle ułamek sekundy; zapas na zajęty kontener


# --- termin ---------------------------------------------------------------------------

def test_thirty_days(ola, ids):
    n = drop(ola, new_list(ola))
    left = []
    for days in (0, 0.5, 1.01, 29.01, 29.99):
        aged(ola, days)
        left += [x["days_left"] for x in trash(ola)]
    assert left == [30, 30, 29, 1, 1]
    back(ola, n)
    n = drop(ola, new_list(ola, "Za późno"))
    aged(ola, 30.01)
    assert back(ola, n, 404)["detail"] == "Tej listy nie ma już w koszu"
    assert trash(ola) == [] and not query(ola, "SELECT 1 FROM deleted_lists")


def test_ticker_empties_old_trash(ola, band):
    drop(ola, band)
    aged(ola, 30.01)
    drop(ola, new_list(ola, "Świeża"))
    with db.closing(db.connect(ola.app_settings.db_path)) as conn:
        trends.tick(conn)
    assert [r["name"] for r in query(ola, "SELECT name FROM deleted_lists")] == ["Świeża"] and not query(ola, "SELECT 1 FROM deleted_list_comments")


# --- kto widzi kosz -------------------------------------------------------------------

def test_trash_is_private(admin, ola, ewa, band):
    n = drop(ola, band)
    for c in (ewa, admin):  # także współtwórczyni i administrator
        assert trash(c) == [] and back(c, n, 404) == back(c, 999, 404)
        assert c.delete(f"{URL}/{n}").status_code == c.delete(URL).status_code == 204
    assert names(ola) == ["Koncert"]
    for path in (f"/api/users/{ola.user['id']}", "/api/users", "/api/users/log", "/api/settings/dashboard", SETTINGS):
        assert "Koncert" not in admin.get(path).text, path
    assert ewa.delete(f"/api/lists/{band['id']}").status_code == 404
    back(ola, n)
    assert ewa.delete(f"/api/lists/{band['id']}").status_code == 403 and trash(ewa) == []  # współtwórca nadal nie usuwa cudzej listy


def test_purge(ola, ewa):
    a, b = (drop(ola, new_list(ola, name)) for name in "AB")
    drop(ewa, new_list(ewa, "Ewy"))
    assert ola.delete(f"{URL}/{a}").status_code == ola.delete(f"{URL}/{a}").status_code == 204 and names(ola) == ["B"]
    back(ola, a, 404)
    assert ola.delete(URL).status_code == 204 and trash(ola) == [] and names(ewa) == ["Ewy"]
    back(ola, b, 404)


# --- włącznik -------------------------------------------------------------------------

def test_switch(admin, ola):
    kept = drop(ola, new_list(ola, "Przed"))
    assert admin.get(SETTINGS).json() == {"on": True} and ola.get(URL).json()["on"] is True and "list_trash" in me(ola)["features"]
    for bad in ({}, {"on": "nie"}, {"on": None}, {"on": False, "days": 1}):
        assert admin.put(SETTINGS, json=bad).status_code == 422, bad
    assert admin.put(SETTINGS, json={"on": False}).json() == admin.get(SETTINGS).json() == {"on": False}
    assert "list_trash" not in me(ola)["features"] and ola.get(URL).json()["on"] is False
    lst = new_list(ola, "Po")
    r = ola.delete(f"/api/lists/{lst['id']}", params={"promised": True})  # strona sprzed zmiany obiecała powrót
    assert r.status_code == 409 and "Nic nie usunięto" in r.json()["detail"] and opened(ola, lst)["name"] == "Po"
    assert drop(ola, lst) is None and names(ola) == ["Przed"]
    assert back(ola, kept)["name"] == "Przed"  # wyłączenie nikomu nic nie kasuje
    admin.put(SETTINGS, json={"on": True})
    assert ola.delete(f"/api/lists/{new_list(ola)['id']}", params={"promised": True}).json()["trash_id"]


# --- konta i kopia --------------------------------------------------------------------

def test_deleted_member(admin, ola, ewa, ids, band):
    n = drop(ola, band)
    assert admin.delete(f"/api/users/{ewa.user['id']}").status_code == 204
    assert [r["user_id"] for r in query(admin, "SELECT user_id FROM deleted_list_comments")] == [ola.user["id"]]  # jej komentarz nie czeka w cudzym koszu
    back(ola, n)
    full = opened(ola, band)
    assert [i["added_by"] and i["added_by"]["name"] for i in full["items"]] == [None, None, "Ola", "Ola"] and full["items"][1]["semitones"] == -2
    assert ola.get(f"/api/lists/{band['id']}/share").json()["members"] == []
    assert [c["text"] for c in ola.get(f"/api/shared/{band['token']}/comments").json()["items"]] == ["Świetna lista"]


def test_deleted_owner(admin, ola, band):
    drop(ola, band)
    assert admin.delete(f"/api/users/{ola.user['id']}").status_code == 204
    assert not query(admin, "SELECT 1 FROM deleted_lists") and not query(admin, "SELECT 1 FROM deleted_list_comments")


def test_backup_keeps_the_trash(boss, ids):
    ola = make_user(boss)
    lst = new_list(ola, "W kopii")
    add(ola, lst, ids[:2])
    n, name = drop(ola, lst), make(boss)
    assert ola.delete(URL).status_code == 204
    assert restore_backup(boss, name).status_code == 202
    ola = other(reboot(boss))
    assert sign_in(ola, OLA).status_code == 200 and names(ola) == ["W kopii"]
    back(ola, n)
    assert [i["track"]["id"] for i in opened(ola, lst)["items"]] == ids[:2]


def test_migration(client):
    path = client.app_settings.db_path
    for version in (32, db.SCHEMA_VERSION, db.SCHEMA_VERSION + 5):  # także baza, która ma już wyższy numer
        with db.closing(sqlite3.connect(path)) as conn:
            conn.executescript(f"DROP TABLE deleted_list_comments; DROP TABLE deleted_lists; PRAGMA user_version = {version};")
        db.init(path)
        assert query(client, "SELECT COUNT(*) FROM deleted_lists")[0][0] == query(client, "SELECT COUNT(*) FROM deleted_list_comments")[0][0] == 0
