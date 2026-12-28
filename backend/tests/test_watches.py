"""Obserwowanie gatunków i wyszukiwań: co jest nowe, zgodność dzwonka z „Moją muzyką”, limit, włącznik, kategoria, która zniknęła, koszt liczenia."""
from __future__ import annotations

import sqlite3
import time

import pytest

from melodex import db, live_rules, search, watches
from melodex.categories import folder_id
from test_accounts import OLA, admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import TRACK_KEYS, client, library, sine  # noqa: F401 — fixtures
from test_inbox import CHOICES, SET as INBOX, ago, box, read
from test_lists import ola  # noqa: F401 — fixtures
from test_panel import EWA, run

URL, SETTINGS = "/api/me/watches", "/api/settings/watches"
WATCH = {"id", "q", "category", "category_name", "gone", "total", "new", "since", "seen"}
OLD, FUTURE = "2020-01-01T00:00:00Z", "2999-01-01T00:00:00Z"


@pytest.fixture()
def shop(admin):
    """Stara biblioteka, więc wszystko, co dojdzie w teście, jest nowe."""
    run(admin, "UPDATE tracks SET added_at = ?", OLD)
    return admin


def watch(c, code=201, **body):
    r = c.post(URL, json=body)
    assert r.status_code == code, r.text
    return r.json()


def mine(c) -> list[dict]:
    r = c.get(URL)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
    assert me(c)["news"]["watched"] == sum(w["new"] for w in r.json()["items"])
    return r.json()["items"]


def new(c, w, **params) -> list[str]:
    r = c.get(f"{URL}/{w['id']}/new", params=params)
    assert r.status_code == 200 and r.json()["watch"]["id"] == w["id"], r.text
    assert all(set(t) == TRACK_KEYS for t in r.json()["items"])
    return [t["title"] for t in r.json()["items"]]


def seen(c, **body):
    assert c.post(f"{URL}/seen", json=body).status_code == 204


def arrive(c, *rows, at=None, folder=None) -> None:
    """Dochodzą utwory (tytuł, wykonawca, gatunek)."""
    with db.closing(db.connect(c.app_settings.db_path)) as conn, db.transaction(conn):
        for title, artist, genre in rows:
            search.index_track(conn, conn.execute(
                "INSERT INTO tracks(path, mtime, size, title, artist, main_artist, genre, year, folder, format, sort_title, sort_artist, added_at) "
                "VALUES(?, 0, 0, ?, ?, ?, ?, 2024, ?, 'mp3', ?, ?, ?)", (f"/x/{title}", title, artist, artist, genre, folder, title, artist, at or ago(600))).lastrowid)


def album(c) -> str:
    return next(f for (f,) in query(c, "SELECT DISTINCT folder FROM tracks") if f.endswith("Album FLAC"))


# --- co można obserwować ------------------------------------------------------------

def test_what_can_be_watched(admin, ola):
    genre = watch(ola, category="genre:Hip-Hop")
    assert set(genre) == WATCH and [genre[k] for k in ("q", "category", "category_name", "gone", "total", "new")] == ["", "genre:Hip-Hop", "Hip-Hop", False, 1, 0]
    assert watch(ola, 200, category="genre:Hip-Hop")["id"] == genre["id"]  # drugi raz to samo to dalej jedno obserwowanie
    assert watch(ola, category=folder_id(album(admin)))["category_name"] == "Album FLAC"
    assert watch(ola, category="decade:2010")["category_name"] == "Lata 2010."
    words = watch(ola, q="  Peja   gatunek:Hip-Hop ")
    assert (words["q"], words["category"], words["category_name"], words["total"]) == ("Peja gatunek:Hip-Hop", None, None, 1)
    assert watch(ola, 200, q="PEJA gatunek:hip-hop")["id"] == words["id"] != watch(ola, q="peja", category="genre:Hip-Hop")["id"]
    assert watch(ola, q="peja LUB anna")["total"] == 2 and watch(ola, q="peja lub anna")["total"] == 0  # małymi literami to zwykłe słowo
    kept = ola.get("/api/me/library").json()["watches"]
    assert len(kept) == 7 and kept[0] == {"id": genre["id"], "q": "", "category": "genre:Hip-Hop"} and kept[3] == {"id": words["id"], "q": words["q"], "category": None}
    for bad in ({}, {"q": "  "}, {"q": "!!!"}, {"q": "x" * 501}, {"q": None}, {"q": "a", "obce": 1}, {"q": "a", "seen": "wczoraj"}, {"category": "new"}, {"category": "popular"},
                {"category": "remix"}, {"category": "genre:Nie ma"}, {"category": "folder:0000"}, {"category": "decade:x"}, {"category": "cos"}):
        assert isinstance(watch(ola, 422, **bad)["detail"], (str, list)), bad
    assert len(mine(ola)) == 7


# --- nowe i widziane ------------------------------------------------------------------

def test_new_since_saving(shop, ola):
    genre, words = watch(ola, category="genre:Hip-Hop"), watch(ola, q="kapela")
    assert [w["new"] for w in mine(ola)] == [0, 0] and box(ola)["items"] == []  # to, co było w chwili zapisu, nie jest nowe
    first, second = ago(600), ago(300)
    arrive(shop, ("n1", "Kapela", "Hip-Hop"), ("n2", "Kapela", "Rock"), at=first)
    arrive(shop, ("n3", "Inni", "Hip-Hop"), at=second)
    assert [(w["id"], w["new"], w["total"]) for w in mine(ola)] == [(genre["id"], 2, 3), (words["id"], 2, 2)]
    assert new(ola, genre) == ["n3", "n1"] and new(ola, words) == ["n2", "n1"] and new(ola, genre, limit=1, offset=1) == ["n1"]
    assert ola.get(f"{URL}/{genre['id']}/new", params={"limit": 1}).json()["total"] == 2
    seen(ola, id=genre["id"], until=first)
    assert new(ola, genre) == ["n3"] and new(ola, genre, after=OLD) == ["n3", "n1"] and new(ola, words) == ["n2", "n1"]
    seen(ola, id=genre["id"], until=OLD)  # nie cofa
    assert new(ola, genre) == ["n3"]
    seen(ola, id=genre["id"], until=FUTURE)  # nie zasłania tego, co dopiero przyjdzie
    assert [(w["id"], w["new"]) for w in mine(ola)] == [(words["id"], 2), (genre["id"], 0)]  # najpierw te z nowościami
    arrive(shop, ("n4", "Inni", "Hip-Hop"), at=ago(5))
    assert new(ola, genre) == ["n4"]
    until = ola.get(URL).json()["until"]
    arrive(shop, ("n5", "Kapela", "Hip-Hop"), at=ago(2))
    seen(ola, until=until)
    assert [w["new"] for w in mine(ola)] == [1, 1] and new(ola, genre) == ["n5"]  # doszedł, zanim ktoś oznaczył wszystkie
    seen(ola)
    assert [w["new"] for w in mine(ola)] == [0, 0] and new(ola, genre) == []


def test_from_a_file_to_the_bell(shop, ola):
    genre, words = watch(ola, category="genre:Hip-Hop"), watch(ola, q="nowy hit")
    path = shop.app_settings.default_music_dir / "Nowy - Hit.mp3"
    sine(path, 1, extra=("-metadata", "artist=Nowy", "-metadata", "title=Hit", "-metadata", "genre=Hip-Hop"))
    shop.app.state.scanner.scan_blocking()
    assert new(ola, genre) == new(ola, words) == ["Hit"] and box(ola)["unread"] == 2
    path.unlink()
    shop.app.state.scanner.scan_blocking()
    assert [w["new"] for w in mine(ola)] == [0, 0] and box(ola)["unread"] == 0


def test_bell_and_my_music_agree(shop, ola):
    genre, words = watch(ola, category="genre:Hip-Hop"), watch(ola, q="kapela")
    arrive(shop, ("n1", "Kapela", "Hip-Hop"), ("n2", "Kapela", "Rock"))
    arrive(shop, ("n3", "Inni", "Hip-Hop"), at=ago(300))
    first, second = box(ola)["items"]
    assert (first["kind"], first["read"], first["data"]) == ("watched", False, {"id": genre["id"], "q": "", "category": "genre:Hip-Hop", "category_name": "Hip-Hop", "count": 2, "after": OLD})
    assert second["data"] == {"id": words["id"], "q": "kapela", "category": None, "category_name": None, "count": 2, "after": OLD}
    assert read(ola, first["id"])["unread"] == 1 and {w["id"]: w["new"] for w in mine(ola)} == {genre["id"]: 0, words["id"]: 2}
    assert new(ola, genre) == [] and new(ola, genre, after=first["data"]["after"]) == ["n3", "n1"]  # z przeczytanego wpisu dalej widać, o czym mówił
    seen(ola, id=words["id"])  # obejrzane w „Mojej muzyce”
    assert [i["read"] for i in box(ola)["items"]] == [True, True]
    arrive(shop, ("n4", "Inni", "Hip-Hop"), at=ago(5))
    again = box(ola)["items"][0]
    assert (again["read"], again["data"]["count"], len(box(ola)["items"])) == (False, 1, 2) and new(ola, genre, after=again["data"]["after"]) == ["n4"]  # ten sam wpis, znów nowy
    assert ola.delete(f"/api/me/inbox/{again['id']}").status_code == 204
    assert mine(ola)[0]["new"] == 0 and [i["data"]["id"] for i in box(ola)["items"]] == [words["id"]]  # usunięty nie wraca
    arrive(shop, ("n5", "Kapela", "Hip-Hop"), at=ago(2))
    assert box(ola)["unread"] == 2 and read(ola)["unread"] == 0 and [w["new"] for w in mine(ola)] == [0, 0]


def test_resigning_and_undo(shop, ola):
    w = watch(ola, category="genre:Hip-Hop")
    arrive(shop, ("n1", "Kapela", "Hip-Hop"))
    assert box(ola)["unread"] == 1
    removed = ola.delete(f"{URL}/{w['id']}")
    assert removed.status_code == 200 and removed.json() == {"q": "", "category": "genre:Hip-Hop", "category_name": "Hip-Hop", "since": w["since"], "seen": OLD}
    assert box(ola)["items"] == [] and mine(ola) == [] and ola.get("/api/me/library").json()["watches"] == []
    assert ola.delete(f"{URL}/{w['id']}").status_code == 404
    back = watch(ola, **removed.json())
    assert (back["new"], back["since"], box(ola)["unread"]) == (1, w["since"], 1)  # nowe dalej są nowe
    later = watch(ola, q="kapela", seen=FUTURE, since=FUTURE)
    assert max(later["seen"], later["since"]) <= ago(0)


def test_category_that_disappeared_and_came_back(shop, ola):
    folder = album(shop)
    watch(ola, category=folder_id(folder)), watch(ola, category="genre:Hip-Hop")
    run(shop, "DELETE FROM tracks")
    look = lambda: [(w["category_name"], w["gone"], w["total"], w["new"]) for w in mine(ola)]  # noqa: E731
    assert look() == [("Album FLAC", True, 0, 0), ("Hip-Hop", True, 0, 0)]
    first = mine(ola)[0]
    assert new(ola, first) == [] and watch(ola, **ola.delete(f"{URL}/{first['id']}").json())["category_name"] == "Album FLAC"  # cofnięcie działa także teraz
    arrive(shop, ("n1", "Kapela", "Hip-Hop"), folder=folder)
    assert look() == [("Album FLAC", False, 1, 1), ("Hip-Hop", False, 1, 1)] and box(ola)["unread"] == 2


# --- administrator, inni i usunięte konto -------------------------------------------------

def test_limit(admin, ola):
    assert admin.get(SETTINGS).json() == {"on": True, "limit": 20} and ola.get(SETTINGS).status_code == ola.put(SETTINGS, json={}).status_code == 403
    assert admin.put(SETTINGS, json={"limit": 2}).json() == {"on": True, "limit": 2}
    first = watch(ola, q="peja")
    watch(ola, q="anna")
    assert "to 2 na konto" in watch(ola, 422, q="lato")["detail"] and watch(ola, 200, q="Peja")["id"] == first["id"]
    admin.put(SETTINGS, json={"limit": 1})
    assert len(mine(ola)) == 2  # obniżenie niczego nie usuwa
    ola.delete(f"{URL}/{first['id']}")
    watch(ola, 422, q="lato")
    for bad in ({"limit": 0}, {"limit": 51}, {"limit": "5"}, {"limit": True}, {"on": 1}, {"obce": 1}):
        assert admin.put(SETTINGS, json=bad).status_code == 422, bad


def test_switch_keeps_everything(shop, ola):
    w = watch(ola, category="genre:Hip-Hop")
    arrive(shop, ("n1", "Kapela", "Hip-Hop"))
    assert box(ola)["unread"] == 1 and "watches" in me(ola)["features"]
    shop.put(SETTINGS, json={"on": False})
    got = me(ola)
    assert "watches" not in got["features"] and got["news"]["watched"] == 0 and "watched" not in got["inbox"]["kinds"] and box(ola)["items"] == []
    assert ola.get("/api/me/library").json()["watches"] == []
    refused = [ola.get(URL), ola.post(URL, json={"q": "peja"}), ola.delete(f"{URL}/{w['id']}"), ola.get(f"{URL}/{w['id']}/new"), ola.post(f"{URL}/seen", json={})]
    assert {r.status_code for r in refused} == {409} and "wyłączył" in refused[0].json()["detail"]
    arrive(shop, ("n2", "Kapela", "Hip-Hop"), at=ago(5))
    shop.put(SETTINGS, json={"on": True})
    assert mine(ola)[0]["new"] == 2 and [i["data"]["count"] for i in box(ola)["items"]] == [2]  # jeden wpis także o tym, co doszło w przerwie


def test_muted_under_the_bell(shop, ola):
    watch(ola, category="genre:Hip-Hop")
    arrive(shop, ("n1", "Kapela", "Hip-Hop"))
    ola.put(CHOICES, json={"watched": False})
    assert box(ola)["items"] == [] and mine(ola)[0]["new"] == 1
    ola.put(CHOICES, json={"watched": True})
    assert box(ola)["unread"] == 1
    shop.put(INBOX, json={"watched": False})
    assert box(ola)["items"] == [] and "watched" not in ola.get(CHOICES).json() and mine(ola)[0]["new"] == 1


def test_only_own(shop, ola):
    w = watch(ola, category="genre:Hip-Hop")
    arrive(shop, ("n1", "Kapela", "Hip-Hop"))
    for c in (make_user(shop, EWA), shop):  # administrator też nie widzi, kto co obserwuje
        assert c.delete(f"{URL}/{w['id']}").status_code == c.get(f"{URL}/{w['id']}/new").status_code == 404
        seen(c, id=w["id"])
        seen(c)
        assert mine(c) == [] and box(c)["items"] == []
    assert mine(ola)[0]["new"] == 1 and "watch" not in str(shop.get(f"/api/users/{ola.user['id']}").json())
    guest = other(shop)
    assert {guest.get(URL).status_code, guest.post(URL, json={"q": "peja"}).status_code, guest.delete(f"{URL}/{w['id']}").status_code} == {401}
    assert ola.request("DELETE", "/api/me", json={"password": OLA["password"]}).status_code == 204
    assert query(shop, "SELECT COUNT(*) FROM watches")[0][0] == query(shop, "SELECT COUNT(*) FROM inbox")[0][0] == 0


# --- koszt -----------------------------------------------------------------------------

@pytest.fixture()
def clock(monkeypatch):
    """Zegar, który stoi, dopóki test go nie przestawi."""
    now = [time.time()]
    monkeypatch.setattr(watches.time, "time", lambda: now[0])
    return now


def test_no_search_until_the_library_changes(shop, ola, clock, monkeypatch):
    calls, real = [], live_rules.added_after
    monkeypatch.setattr(live_rules, "added_after", lambda *a: calls.append(a) or real(*a))

    def searches() -> int:
        calls.clear()
        me(ola), box(ola), ola.get(URL)
        return len(calls)

    for q in ("kapela", "inni", "nikt"):
        watch(ola, q=q)
    assert searches() == 0
    arrive(shop, ("n1", "Kapela", "Rock"), ("n2", "Kapela", "Rock"))
    assert searches() == 3 and searches() == 0
    run(shop, "DELETE FROM tracks WHERE title = 'n1'")
    assert searches() == 3 and searches() == 0 and mine(ola)[0]["new"] == 1
    run(shop, "DELETE FROM tracks WHERE added_at = ?", OLD)
    assert searches() == 0  # o nowych nic to nie zmienia
    seen(ola)
    assert searches() == 0


def test_genre_that_comes_later(shop, ola, clock):
    """Gatunek z Navidrome, tempo i tekst nowy utwór dostaje dopiero jakiś czas po dodaniu."""
    arrive(shop, ("r", "Kapela", "Rock"), at=OLD)
    watch(ola, category="genre:Rock")
    arrive(shop, ("n1", "Kapela", None))
    assert mine(ola)[0]["new"] == 0
    run(shop, "UPDATE tracks SET genre = 'Rock' WHERE title = 'n1'")
    clock[0] += watches.RECHECK
    assert mine(ola)[0]["new"] == box(ola)["unread"] == 1


def test_busy_database(shop, ola):
    watch(ola, category="genre:Hip-Hop")
    ola.put(CHOICES, json={"watched": False})
    arrive(shop, ("n1", "Kapela", "Hip-Hop"))
    with db.closing(db.connect(shop.app_settings.db_path)) as conn, db.transaction(conn):
        started = time.monotonic()
        assert me(ola)["news"]["watched"] == 1 and time.monotonic() - started < 3
    assert mine(ola)[0]["new"] == 1


def test_migration(admin, ola):
    path = admin.app_settings.db_path
    for version in (32, db.SCHEMA_VERSION, db.SCHEMA_VERSION + 5):  # także baza, która ma już wyższy numer
        with db.closing(sqlite3.connect(path)) as conn:
            conn.executescript(f"DROP TABLE watches; PRAGMA user_version = {version};")
        db.init(path)
        watch(ola, q="peja")
        assert len(mine(ola)) == 1


def test_large_library_is_fast(shop, ola):
    """50 tysięcy utworów i 20 obserwowań: /api/auth/me, które strona woła co minutę, po zmianie w bibliotece i bez niej."""
    genres = ("Pop", "Rock", "Dance", "Disco")
    with db.closing(db.connect(shop.app_settings.db_path)) as conn, db.transaction(conn):
        conn.executemany(
            "INSERT INTO tracks(path, mtime, size, title, artist, main_artist, genre, year, duration, bitrate, sample_rate, format, has_cover, sort_title, sort_artist, added_at, folder) "
            "VALUES(?, 1, 1, ?, ?, ?, ?, ?, 200, 320, 44100, 'mp3', 1, ?, ?, ?, ?)",
            ((f"/m/{n % 200}/{n}.mp3", f"Noc {n}" if n % 3 else f"Lato {n}", f"Zespół {n % 900}", f"Zespół {n % 900}", genres[n % 4], 1970 + n % 55, f"noc {n}" if n % 3 else f"lato {n}",
              f"zespol {n % 900}", f"2020-02-{n % 28 + 1:02}T00:00:00Z", f"/m/{n % 200}") for n in range(50_000)))
        for table, extra, value in (("tracks_fts", "", ""), ("search_fts", ", lyrics", ", ''")):
            conn.execute(f"INSERT INTO {table}(rowid, title, artist, album, filename, genre{extra}) SELECT id, sort_title, sort_artist, '', '', lower(genre){value} FROM tracks WHERE path LIKE '/m/%'")
    words = ("noc", "lato", "zespol", "-lato", "zespol 7", "noc LUB lato", "gatunek:rock noc", "noc rok:2000-2010")
    for rule in [{"category": f"genre:{g}"} for g in genres] + [{"category": f"decade:{y}"} for y in range(1970, 2030, 10)] + [{"q": q} for q in words] + [
            {"category": "genre:Pop", "q": "noc"}, {"category": "genre:Dance", "q": "zespol"}]:
        watch(ola, **rule)
    assert len(mine(ola)) == 20

    def took(call) -> float:
        at = time.perf_counter()
        call()
        return (time.perf_counter() - at) * 1000

    look = lambda: me(ola)  # noqa: E731
    look()
    idle = min(took(look) for _ in range(5))
    arrive(shop, *((f"Noc świeża {n}", "Zespół", genres[n % 4]) for n in range(400)), at=ago(60))
    first = took(look)
    warm = min(took(look) for _ in range(5))
    listed = took(lambda: ola.get(URL))
    shop.put(SETTINGS, json={"on": False})
    without = min(took(look) for _ in range(5))
    print(f"\nbez funkcji {without:.0f} ms, bez nowości {idle:.0f} ms, zaraz po zmianie {first:.0f} ms, potem {warm:.0f} ms, zakładka {listed:.0f} ms")
    # Z dużym zapasem na zajęty kontener.
    assert idle < 300 and warm < 300 and first < 3000 and listed < 5000
