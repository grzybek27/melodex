"""Etap 2 list: kolejność, linki, listy publiczne, współtwórcy, import, migracja v7 -> v8."""
from __future__ import annotations

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from melodex import db, lists, matching
from test_accounts import OLA, admin, make_user, other, query, sign_in  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_lists import ITEM, SUMMARY, add, ids, new_list, ola  # noqa: F401 — fixtures

EWA = {"email": "ewa@example.com", "name": "Ewa Żuk", "password": "haslo-ewy"}


@pytest.fixture()
def ewa(admin):
    return make_user(admin, EWA)


def item_ids(c, lst):
    return [i["item_id"] for i in c.get(f"/api/lists/{lst['id']}").json()["items"]]


def share(c, lst, visibility="link"):
    r = c.patch(f"/api/lists/{lst['id']}/share", json={"visibility": visibility})
    assert r.status_code == 200, r.text
    return r.json()


def invite(c, lst):
    return c.post(f"/api/lists/{lst['id']}/share/invite").json()["invite_token"]


def block(admin, c, on=True):
    assert admin.patch(f"/api/users/{c.user['id']}", json={"blocked": on}).status_code == 200


# --- kolejność -------------------------------------------------------------------------

def test_order(ola, ids):
    lst = new_list(ola)
    url = f"/api/lists/{lst['id']}/order"
    add(ola, lst, ids[:3])
    a, b, c = item_ids(ola, lst)
    assert ola.put(url, json={"item_ids": [c, a, b]}).status_code == 204 and item_ids(ola, lst) == [c, a, b]
    add(ola, lst, [ids[3]])
    d = item_ids(ola, lst)[-1]
    assert item_ids(ola, lst) == [c, a, b, d]  # nowe na końcu, także po zmianie kolejności
    ola.request("DELETE", f"/api/lists/{lst['id']}/items", json={"item_ids": [a]})
    for stale in ([c, a, b, d], [c, b], [], [c, b, b], [c, b, d, d], [c, b, 9999]):
        r = ola.put(url, json={"item_ids": stale})
        assert r.status_code == 409 and isinstance(r.json()["detail"], str), stale
    assert item_ids(ola, lst) == [c, b, d]
    for bad in (None, ["x"], [0], [1] * 5001):
        assert ola.put(url, json={"item_ids": bad}).status_code == 422
    empty = new_list(ola, "pusta")
    assert ola.put(f"/api/lists/{empty['id']}/order", json={"item_ids": []}).status_code == 204


def test_order_against_concurrent_changes(ola, ids):
    """Zmiana kolejności i dodawanie naraz: 204 albo 409, nigdy zgubiona lub zdublowana pozycja."""
    lst = new_list(ola)
    add(ola, lst, ids[:2])
    before, gate = item_ids(ola, lst), threading.Barrier(4)

    def reorder(n):
        gate.wait()
        return ola.put(f"/api/lists/{lst['id']}/order", json={"item_ids": before[::-1] if n % 2 else before}).status_code

    def grow():
        gate.wait()
        return add(ola, lst, ids[2:4]).status_code

    with ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(reorder, n) for n in range(3)] + [pool.submit(grow)]
        assert {j.result() for j in jobs} <= {200, 204, 409}
    after = item_ids(ola, lst)
    assert sorted(after[:2]) == before and len(after) == 4 and len(set(after)) == 4


# --- link i listy publiczne ------------------------------------------------------------

def test_link_life(admin, ola, ids):
    guest, lst = other(admin), new_list(ola, "Na imprezę", description="opis")
    add(ola, lst, ids[:2])
    url = f"/api/lists/{lst['id']}/share"
    assert ola.get(url).json() == {"visibility": "private", "share_token": None, "invite_token": None, "members": []}
    assert ola.patch(url, json={"visibility": "wszyscy"}).status_code == 422
    first = share(ola, lst)["share_token"]
    assert len(first) >= 32
    shown = guest.get(f"/api/shared/{first}")
    assert shown.headers["cache-control"] == "no-store" and set(shown.json()) == SUMMARY | {"items"}
    data = shown.json()
    assert (data["role"], data["visibility"], data["owner"]) == ("viewer", "link", {"id": ola.user["id"], "name": "Ola"})
    assert all(set(i) == ITEM and i["added_by"] is None and i["track"] for i in data["items"]) and "@" not in shown.text
    assert ola.get(f"/api/shared/{first}").json()["role"] == "owner"
    assert guest.get("/api/shared").json() == {"total": 0, "items": []}  # z linkiem nie znaczy publiczna

    second = ola.post(url + "/link").json()["share_token"]
    assert second != first and guest.get(f"/api/shared/{first}").status_code == 404 and guest.get(f"/api/shared/{second}").status_code == 200
    assert share(ola, lst, "public")["share_token"] == second
    page = guest.get("/api/shared").json()
    assert page["total"] == 1 and set(page["items"][0]) == SUMMARY | {"share_token"} and page["items"][0]["share_token"] == second
    assert share(ola, lst, "private")["share_token"] == second
    missing = guest.get("/api/shared/zmyslony")
    for path in (second, first, "zmyslony", "%00", "ą", "None"):
        r = guest.get(f"/api/shared/{path}")
        assert r.status_code == 404 and r.json() == missing.json()
    assert guest.get("/api/shared").json()["total"] == 0
    share(ola, lst)
    assert ola.delete(f"/api/lists/{lst['id']}").status_code == 204 and guest.get(f"/api/shared/{second}").status_code == 404


def test_public_lists_search_and_pages(admin, ola, ewa):
    guest = other(admin)
    for c, name in ((ola, "Życie nocne"), (ola, "Rock"), (ewa, "Rockowe")):
        share(c, new_list(c, name), "public")
    names = lambda **p: {x["name"] for x in guest.get("/api/shared", params=p).json()["items"]}  # noqa: E731
    assert names() == {"Życie nocne", "Rock", "Rockowe"}
    assert names(q="ZYCIE") == {"Życie nocne"} and names(q="zuk") == {"Rockowe"} and names(q="rock ola") == {"Rock"} and names(q="brak") == set()
    assert guest.get("/api/shared", params={"q": "@example"}).json()["total"] == 0  # adresu e-mail nie da się wyszukać
    pages = [guest.get("/api/shared", params={"limit": 2, "offset": n}).json() for n in (0, 2, 4)]
    assert [p["total"] for p in pages] == [3, 3, 3] and [len(p["items"]) for p in pages] == [2, 1, 0]
    assert guest.get("/api/shared", params={"limit": 101}).status_code == 422
    assert guest.get("/api/shared", params={"offset": 10**30}).status_code == 422


def test_shared_view_hides_vanished_tracks(admin, ola):
    folder = admin.app_settings.default_music_dir
    all_tracks = tracks(admin, limit=50)["items"]
    peja = next(x for x in all_tracks if x["main_artist"].startswith("Peja"))
    boten = next(x for x in all_tracks if x["title"] == "Boten Anna")
    lst = new_list(ola)
    add(ola, lst, [peja["id"], boten["id"]])
    token = share(ola, lst, "public")["share_token"]
    (folder / "peja.mp3").unlink()
    admin.app.state.scanner.scan_blocking()
    guest = other(admin)
    shown = guest.get(f"/api/shared/{token}")
    assert peja["title"] not in shown.text and shown.json()["track_count"] == 1 == len(shown.json()["items"])
    assert guest.get("/api/shared").json()["items"][0]["track_count"] == 1
    assert ola.get(f"/api/lists/{lst['id']}").json()["track_count"] == 2  # właściciel nadal widzi, czego brakuje


# --- współtwórcy -----------------------------------------------------------------------

def test_invite_and_editing(admin, ola, ewa, ids):
    guest, lst = other(admin), new_list(ola)
    add(ola, lst, ids[:1])
    url = f"/api/lists/{lst['id']}"
    token = invite(ola, lst)
    assert guest.get(f"/api/invites/{token}").json() == {"list": {"name": lst["name"], "owner": {"id": ola.user["id"], "name": "Ola"}}}
    assert guest.post(f"/api/invites/{token}").status_code == 401 and ewa.get(url).status_code == 404
    for _ in range(2):  # powtórzenie nie jest błędem
        joined = ewa.post(f"/api/invites/{token}")
        assert joined.status_code == 200 and set(joined.json()) == SUMMARY and joined.json()["role"] == "editor"
    assert ola.post(f"/api/invites/{token}").json()["role"] == "owner"
    assert ola.get(url + "/share").json()["members"] == [{"id": ewa.user["id"], "name": "Ewa Żuk"}]
    for c, role in ((ola, "owner"), (ewa, "editor")):
        assert [(x["id"], x["role"], x["owner"]["name"]) for x in c.get("/api/lists").json()["items"]] == [(lst["id"], role, "Ola")]
        assert c.get("/api/me/library").json()["lists"][0]["role"] == role

    assert add(ewa, lst, ids[1:3]).json() == {"added": 2, "skipped": 0}
    items = ola.get(url).json()["items"]
    assert [i["added_by"]["name"] for i in items] == ["Ola", "Ewa Żuk", "Ewa Żuk"] and "@" not in ewa.get(url).text
    order = [i["item_id"] for i in items][::-1]
    assert ewa.put(url + "/order", json={"item_ids": order}).status_code == 204 and item_ids(ola, lst) == order
    assert ewa.request("DELETE", url + "/items", json={"item_ids": order[:1]}).status_code == 204

    # Nazwa, usuwanie i udostępnianie należą do właściciela.
    for method, path, body in (("PATCH", "", {"name": "x"}), ("DELETE", "", None), ("GET", "/share", None), ("PATCH", "/share", {"visibility": "public"}),
                               ("POST", "/share/link", None), ("POST", "/share/invite", None), ("DELETE", "/share/invite", None),
                               ("DELETE", f"/share/members/{ewa.user['id']}", None)):
        assert ewa.request(method, url + path, json=body).status_code == 403, (method, path)
        assert admin.request(method, url + path, json=body).status_code == 404, (method, path)  # obcy: jakby listy nie było
        assert guest.request(method, url + path, json=body).status_code == 401, (method, path)


def test_ending_cooperation(admin, ola, ewa, ids):
    lst = new_list(ola)
    url, token = f"/api/lists/{lst['id']}", invite(ola, lst)
    ewa.post(f"/api/invites/{token}")
    add(ewa, lst, ids[:1])
    assert ola.delete(url + "/membership").status_code == 409
    newer = invite(ola, lst)
    assert newer != token and ewa.get(f"/api/invites/{token}").status_code == 404
    out = ola.delete(url + "/share/invite").json()
    assert out["invite_token"] is None and len(out["members"]) == 1  # wyłączenie linku nikogo nie usuwa
    assert ewa.get(f"/api/invites/{newer}").status_code == 404 and ewa.post(f"/api/invites/{newer}").status_code == 404
    assert ola.delete(f"{url}/share/members/{ewa.user['id']}").json()["members"] == []
    assert ola.delete(f"{url}/share/members/{ewa.user['id']}").status_code == 200
    for r in (ewa.get(url), add(ewa, lst, ids[1:2]), ewa.put(url + "/order", json={"item_ids": []}), ewa.delete(url + "/membership")):
        assert r.status_code == 404
    assert ewa.get("/api/lists").json()["items"] == [] and ola.get(url).json()["items"][0]["added_by"]["name"] == "Ewa Żuk"
    ewa.post(f"/api/invites/{invite(ola, lst)}")
    assert ewa.delete(url + "/membership").status_code == 204 and ewa.get(url).status_code == 404


def test_blocked_and_deleted_accounts(admin, ola, ewa, ids):
    guest, lst = other(admin), new_list(ola)
    url, token, link = f"/api/lists/{lst['id']}", invite(ola, lst), share(ola, lst, "public")["share_token"]
    ewa.post(f"/api/invites/{token}")
    add(ewa, lst, ids[:1])

    block(admin, ewa)
    assert ewa.get(url).status_code == 401 and len(ola.get(url + "/share").json()["members"]) == 1
    block(admin, ewa, False)
    sign_in(ewa, EWA)

    block(admin, ola)  # listy zablokowanego konta znikają obcym, ale nie współtwórcom
    assert guest.get(f"/api/shared/{link}").status_code == 404 and guest.get("/api/shared").json()["total"] == 0
    assert guest.get(f"/api/invites/{token}").status_code == 404 and admin.post(f"/api/invites/{token}").status_code == 404
    assert ewa.get(url).status_code == 200 and add(ewa, lst, ids[1:2]).json()["added"] == 1
    block(admin, ola, False)
    assert guest.get(f"/api/shared/{link}").status_code == 200

    assert admin.delete(f"/api/users/{ewa.user['id']}").status_code == 204
    sign_in(ola, OLA)
    left = ola.get(url).json()["items"]
    assert len(left) == 2 and all(i["added_by"] is None for i in left) and ola.get(url + "/share").json()["members"] == []
    assert admin.delete(f"/api/users/{ola.user['id']}").status_code == 204
    assert guest.get(f"/api/shared/{link}").status_code == 404 and not query(admin, "SELECT 1 FROM list_items")


def test_member_limits(admin, ola, ewa, monkeypatch):
    lst, second = new_list(ola), new_list(ola, "druga")
    monkeypatch.setattr(lists, "MAX_MEMBERS", 1)
    token = invite(ola, lst)
    assert ewa.post(f"/api/invites/{token}").status_code == 200
    r = admin.post(f"/api/invites/{token}")
    assert r.status_code == 422 and "współtwórców" in r.json()["detail"]
    monkeypatch.setattr(lists, "MAX_LISTS", 1)
    assert ewa.post(f"/api/invites/{invite(ola, second)}").status_code == 422
    assert ewa.post(f"/api/invites/{token}").status_code == 200  # obecny współtwórca nadal wchodzi


# --- import ----------------------------------------------------------------------------

@pytest.fixture()
def shelf(tmp_path):
    db.init(tmp_path / "import.db")
    with db.closing(db.connect(tmp_path / "import.db")) as conn:
        for path, artist, title in (
                ("/music/Rock/Queen/01 - Intro.mp3", "Queen", "Intro"), ("/music/Pop/ABBA/01 - Intro.mp3", "ABBA", "Intro"),
                ("/music/ABBA - Waterloo (Official Video).mp3", "ABBA", "Waterloo"), ("/music/Kopie/ABBA - Waterloo (Official Video).mp3", "ABBA", "Waterloo"),
                ("/music/peja.mp3", "Peja, Słoń", "Życie Nie Rozpieszcza"), ("/music/2Pac ft. Ice Cube - Bow Down.mp3", "2Pac ft. Ice Cube", "Bow Down"),
                ("/music/Składanka/03.mp3", "Nieznany wykonawca", "Unikalny Tytuł"), ("/music/Boten Anna (Remix).mp3", "Basshunter", "Boten Anna (Remix)")):
            conn.execute("INSERT INTO tracks(path,mtime,size,title,artist,format,sort_title,sort_artist,added_at) VALUES(?,1,1,?,?,'mp3','','','x')",
                         (path, title, artist))
        yield conn


@pytest.mark.parametrize("entry, expected", [
    (("/music/Pop/ABBA/01 - Intro.mp3", "", ""), 2), (("C:\\Muzyka\\ABBA\\01 - Intro.mp3", "", ""), 2), (("file:///x/ABBA/01%20-%20Intro.mp3", "", ""), 2),
    (("01 - Intro.mp3", "", ""), None),                       # dwa takie pliki i nic ich nie rozróżnia
    (("01 - Intro.mp3", "ABBA", "Intro"), 2), (("Kopie/abba - waterloo (official video).MP3", "", ""), 4),
    (("inne/ABBA - Waterloo.mp3", "ABBA", "Waterloo"), 3),
    (("", "abba", "WATERLOO"), 3), (("", "ABBA", "Waterloo [HD]"), 3), (("", "", "ABBA - Waterloo"), 3),
    (("", "Peja", "Zycie nie rozpieszcza"), 5), (("", "Peja feat. Słoń", "Życie nie rozpieszcza"), 5),
    (("", "2Pac", "Bow Down"), 6), (("", "", "Unikalny tytuł"), 7), (("Składanka/03.mp3", "", "03"), 7),
    (("Składanka/03.mp3", "Inny", "Zupełnie inny"), None),    # „03.mp3” w podobnym folderze to nie dowód
    (("", "", "Intro"), None), (("", "Basshunter", "Boten Anna"), None), (("", "", ""), None), (("/", "?", "!!!"), None),
])
def test_matching(shelf, entry, expected):
    assert matching.match_entries(shelf, [entry]) == [expected]


def test_match_endpoint(admin, ola, ids):
    entries = [{"title": "Boten Anna", "artist": "Basshunter"}, {"path": "nie ma.mp3"}, {"path": "D:/x/peja.mp3", "artist": None}, {}]
    r = ola.post("/api/lists/match", json={"entries": entries})
    by_title = {t["title"]: t["id"] for t in tracks(admin, limit=50)["items"]}
    assert r.json() == {"track_ids": [by_title["Boten Anna"], None, by_title["Życie Nie Rozpieszcza"], None]}
    for bad in ([], [{}] * 501, None, ["x"]):
        assert ola.post("/api/lists/match", json={"entries": bad}).status_code == 422
    assert ola.post("/api/lists/match", json={"entries": [{"path": "x" * 10**5, "title": "(" * 10**5}]}).json() == {"track_ids": [None]}


# --- migracja --------------------------------------------------------------------------

def test_migration_from_v7(admin, ola, ids):
    lst = new_list(ola, "Stara", description="opis")
    add(ola, lst, [ids[2], ids[0], ids[1]])
    ola.put(f"/api/me/favorites/{ids[0]}")
    path = admin.app_settings.db_path
    keep = ("users", "sessions", "favorites", "settings", "lyrics", "gone_tracks")
    with db.closing(sqlite3.connect(path)) as conn:
        conn.executescript("""DROP TABLE list_members; DROP INDEX ix_lists_share; DROP INDEX ix_lists_invite; DROP INDEX ix_lists_public;
            ALTER TABLE lists DROP COLUMN share_token; ALTER TABLE lists DROP COLUMN invite_token; ALTER TABLE list_items DROP COLUMN position;
            ALTER TABLE tracks DROP COLUMN file_genre; ALTER TABLE tracks DROP COLUMN nav_genre; PRAGMA user_version = 7;""")
        dump = lambda: {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in keep}  # noqa: E731
        genres = conn.execute("SELECT id, genre, plays FROM tracks ORDER BY id").fetchall()
        before = dump()
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda _: db.init(path), range(3)))
    with db.closing(sqlite3.connect(path)) as conn:
        assert dump() == before and conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION == 8
        assert conn.execute("SELECT id, file_genre, plays FROM tracks ORDER BY id").fetchall() == genres
        assert conn.execute("SELECT COUNT(*) FROM tracks WHERE nav_genre IS NOT NULL").fetchone()[0] == 0
    full = ola.get(f"/api/lists/{lst['id']}").json()
    assert [i["track"]["id"] for i in full["items"]] == [ids[2], ids[0], ids[1]] and full["description"] == "opis"
    order = [i["item_id"] for i in full["items"]][::-1]
    assert ola.put(f"/api/lists/{lst['id']}/order", json={"item_ids": order}).status_code == 204
    db.init(path)  # ponowny start nie cofa kolejności
    assert item_ids(ola, lst) == order and share(ola, lst)["share_token"]
