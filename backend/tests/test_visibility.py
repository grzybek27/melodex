"""Ukrywanie i premiery: ukryty utwór nigdzie nie wycieka do słuchacza, premiera otwiera się sama, a nowe pliki mogą czekać na decyzję administratora."""
from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import melodex
from melodex import db, digest, uploads, visibility, visibility_api
from test_access import ROUTES, all_routes, request
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import by_title, client, ffmpeg, library, sine, tracks  # noqa: F401 — fixtures
from test_helpers import KASIA
from test_home import layout
from test_lists import add, new_list
from test_share import EWA, share
from test_uploads import send

DO, SET = "/api/visibility", "/api/settings/visibility"
# Każde słowo jest niepowtarzalne: gdy pojawi się w jakiejkolwiek odpowiedzi, wiadomo, skąd się wzięło.
SECRET = {"title": "Skarbiec Zaklęty", "artist": "Widmowy Zespół", "album": "Płyta Niewidka", "genre": "Gatunekwidmo"}
WORDS = ("skarbiec", "zaklęty", "zaklety", "widmowy", "niewidk", "gatunekwidmo", "sezamowe")


def run(c, sql, *args):
    with db.closing(db.connect(c.app_settings.db_path)) as conn, db.transaction(conn):
        conn.execute(sql, args)


def set_to(c, ids, state, at=None, code=200, **more):
    r = c.post(DO, json={"ids": ids, "state": state, **({"at": at} if at else {}), **more})
    assert r.status_code == code, r.text
    return r.json()


def later(**delta) -> str:
    return (datetime.now(timezone.utc) + timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


def scan(c):
    c.app.state.scanner.scan_blocking()


def add_file(c, name, **tags):
    music = c.app_settings.default_music_dir
    raw = c.app_settings.data_dir / "surowy.mp3"
    if not raw.exists():
        sine(raw, 3, 523)
    ffmpeg("-i", str(raw), "-c", "copy", "-id3v2_version", "3", *(x for k, v in tags.items() for x in ("-metadata", f"{k}={v}")), str(music / name))
    return music / name


def words_in(data: bytes | str) -> list[str]:
    text = (data.decode("utf-8", "replace") if isinstance(data, bytes) else data).lower()
    text += re.sub(r"\\u([0-9a-f]{4})", lambda m: chr(int(m[1], 16)), text)
    return [w for w in WORDS if w in text]


@pytest.fixture()
def shop(admin):
    path = add_file(admin, "skarbiec.mp3", **SECRET)
    path.with_suffix(".lrc").write_text("[00:00.50]sezamowe zaklęcie otwiera ciężkie wrota\n", encoding="utf-8")
    scan(admin)
    # Domyślnie wyłączone trasy też mają odpowiadać, bo inaczej 403 zasłoniłoby przeciek.
    assert admin.put("/api/settings/processing", json={"features": {"karaoke": True, "stage_text": True, "content": True, "bpm": True}}).status_code == 200
    admin.path, admin.secret = path, by_title(admin, SECRET["title"])["id"]
    admin.rest = [t["id"] for t in tracks(admin, limit=500)["items"] if t["id"] != admin.secret]
    return admin


@pytest.fixture()
def everywhere(shop):
    """Utwór jest już wszędzie, gdzie słuchacz mógłby na niego trafić: ulubione, listy, paczka, historia, oceny, komentarze, półka strony głównej."""
    ola, ewa = make_user(shop, can_download=True), make_user(shop, EWA, can_download=True)
    t, (a, b, *_) = shop.secret, shop.rest
    for c in (ola, ewa):
        assert c.put(f"/api/me/favorites/{t}").status_code == c.put(f"/api/me/favorites/{a}").status_code == 204
        assert c.put(f"/api/tracks/{t}/rating", json={"value": 5}).status_code == 200
        assert c.post(f"/api/tracks/{t}/comments", json={"text": "Dobre."}).status_code == 201
        assert c.put(f"/api/me/keys/{t}", json={"semitones": 2}).status_code in (200, 204)
        assert c.post(f"/api/me/loops/{t}", json={"name": "Wejście", "start": 0, "end": 1}).status_code == 201
        assert c.post(f"/api/tracks/{t}/play").status_code == 204
        assert c.post("/api/me/listened", json={"track_id": t, "seconds": 60}).status_code == 204
        assert c.put("/api/me/following", params={"artist": SECRET["artist"]}).status_code == 204
    ola.comment = ewa.get(f"/api/tracks/{t}/comments").json()["items"][-1]["id"]
    assert ewa.post(f"/api/comments/{ola.comment}/report").status_code == 204
    ola.watch = ola.post("/api/me/watches", json={"q": "skarb"}).json()["id"]
    ola.list = new_list(ola)
    assert add(ola, ola.list, [a, t, b]).json()["added"] == 3
    ola.token = share(ola, ola.list, "public")["share_token"]
    ola.live = ola.post("/api/live-lists", json={"name": "Żywa", "rule": {"q": "", "category": None, "sort": "title", "limit": 100}}).json()
    pack = shop.post("/api/packs", json={"name": "Wesele", "track_ids": [t, a]}).json()
    assert shop.patch(f"/api/packs/{pack['id']}", json={"visible": True}).status_code == 200
    ola.pack = pack["id"]
    admins = new_list(shop, "Na stronę główną")
    add(shop, admins, [t, b])
    share(shop, admins, "public")
    assert shop.put("/api/settings/home", json=layout("picked", "new", list_id=admins["id"], title="Polecamy")).status_code == 200
    for table in ("follows", "watches"):
        run(shop, f"UPDATE {table} SET since = '2020-01-01T00:00:00Z', seen = '2020-01-01T00:00:00Z'")
    return ola


# --- nic nie wycieka ------------------------------------------------------------------------

def test_the_secret_is_really_everywhere(shop, everywhere):
    """Bez tego następny test mógłby przechodzić dlatego, że utworu nigdzie nie było."""
    ola = everywhere
    for url in (f"/api/tracks/{shop.secret}", "/api/tracks", "/api/me/favorites", f"/api/lists/{ola.list['id']}", f"/api/lists/{ola.live['id']}", f"/api/packs/{ola.pack}",
                f"/api/shared/{ola.token}", "/api/me/history", "/api/me/following/new", "/api/me/inbox", "/api/home", "/api/artists", "/api/genres",
                f"/api/lists/{ola.list['id']}/stage", f"/api/me/watches/{ola.watch}/new", f"/u/{shop.secret}"):
        assert words_in(ola.get(url).content), url


@pytest.mark.parametrize("state", ["hidden", "groups"])
@pytest.mark.parametrize("who", ["guest", "user", "helper"])
def test_hidden_track_is_nowhere(shop, everywhere, who, state):
    ola, t = everywhere, shop.secret
    group = shop.post("/api/settings/groups", json={"name": "Sezamowe konta"}).json()["items"][0]["id"]
    assert set_to(shop, [t], state, **({"groups": [group]} if state == "groups" else {})) == {"changed": 1, "premiere": None}
    c = ola if who == "user" else other(shop) if who == "guest" else make_user(shop, KASIA, helper=True, can_download=True)
    real = {"track_id": t, "list_id": ola.list["id"], "token": ola.token, "pack_id": ola.pack, "user_id": ola.user["id"], "semitones": 2, "stem": "vocals", "name": "0v0i100", "kind": "logo",
            "slug": "nie-ma", "thread_id": 1, "session_id": 1, "entry_id": 1, "comment_id": 1, "request_id": 1, "item_id": 1, "code_id": 1, "group_id": 1, "page_id": 1, "version": 1, "broadcast_id": 1, "key": "1_1", "watch_id": ola.watch, "loop_id": 1}
    rules = {x: kind for kind, items in ROUTES.items() for x in items}
    asked = 0
    for method, path in all_routes(shop.app):
        rule = rules[f"{method} {path}"]
        if method != "GET" or rule == "admin":
            continue
        urls = {path.format(**real), path.format(**{**real, "list_id": ola.live["id"]})}
        for url in urls:
            r = c.get(url, params={"to": shop.rest[0]} if path.endswith("/path") else None)
            asked += 1
            content = r.content
            if r.content[:2] == b"PK":   # w spakowanym pliku nazw nie widać, dopiero po rozpakowaniu
                with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                    content = b"\n".join([n.encode() + b"\n" + z.read(n) for n in z.namelist()])
            known = {"widmowy"} if path in ("/api/me/library", "/api/me/following", "/api/me/export") else set()      # tego wykonawcę ta osoba sama obserwuje, więc zna jego nazwę
            assert r.status_code < 500 and not set(words_in(content)) - known, (url, r.status_code, words_in(content))
            assert not words_in(str(dict(r.headers))), url
            if path.startswith("/api/tracks/{track_id}"):
                assert r.status_code == (401 if who == "guest" and rule == "user" else 403 if who == "guest" and rule == "full" else 404), (url, r.status_code, r.text[:200])
    assert asked > 60
    for method, path in all_routes(shop.app):   # zapis też go nie widzi
        if "{track_id}" in path and method != "GET" and rules[f"{method} {path}"] != "admin":
            r = request(c, method, path, t)
            assert r.status_code in (401, 403, 404, 422) or method == "DELETE", (method, path, r.status_code)
            assert not words_in(r.content), (method, path)
    for method, path in all_routes(shop.app):   # dla administratora nic się nie zmienia
        if method == "GET" and path == "/api/tracks/{track_id}":
            mine = shop.get(path.format(**real)).json()
            assert (mine.get("hidden"), mine.get("groups")) == (({"premiere": None, "waiting": False}, None) if state == "hidden" else (None, [{"id": group, "name": "Sezamowe konta"}]))


def test_search_does_not_betray_it(shop, everywhere):
    ola, t = everywhere, shop.secret
    asked = [{"q": "skarbiec"}, {"q": "Widmowy"}, {"q": "sezamowe"}, {"q": "tekst:zaklęcie"}, {"q": "album:niewidka"}, {"q": "gatunek:gatunekwidmo"}, {"q": "skar"}, {"q": "-peja"}, {"artist": SECRET["artist"]},
             {"category": f"genre:{SECRET['genre']}"}, {"sort": "added", "order": "desc"}, {"sort": "plays", "order": "desc"}, {"limit": 2, "offset": 2}, {}]
    before = [tracks(ola, **p) for p in asked]
    assert [p for p, r in zip(asked[:11], before) if t not in [x["id"] for x in r["items"]]] == []
    set_to(shop, [t], "hidden")
    after = [tracks(ola, **p) for p in asked]
    for p, b, r in zip(asked, before, after):
        assert t not in [x["id"] for x in r["items"]] and r["total"] == b["total"] - 1, p
        assert len(r["items"]) == min(r["limit"], max(0, r["total"] - r["offset"])), p   # strona wyników nie ma dziur
    assert not words_in(ola.get("/api/suggest", params={"q": "widmovy zespol"}).content)
    match = ola.post("/api/lists/match", json={"entries": [{"artist": SECRET["artist"], "title": SECRET["title"]}, {"path": str(shop.path)}]})
    assert match.status_code == 200 and str(t) not in re.findall(r'"id":\s*(\d+)', match.text)
    pasted = ola.post("/api/lists/paste", json={"lines": [f"{SECRET['artist']} - {SECRET['title']}", SECRET["title"]]})
    assert [x["tracks"] for x in pasted.json()["items"]] == [[], []]
    preview = ola.post("/api/live-lists/preview", json={"rule": {"q": "skarbiec", "category": None, "sort": "title", "limit": 100}})
    assert preview.status_code == 200 and not words_in(preview.content.replace(b"skarbiec", b""))
    assert not words_in(ola.get("/api/requests/matches", params={"title": SECRET["title"], "artist": SECRET["artist"]}).content)
    assert ola.post("/api/requests", json={"title": "Skarbiec", "artist": "Ktoś"}).status_code == 201   # prośba o niego nie kończy się słowami „mamy to”
    assert [x["total"] for x in (tracks(shop, **p) for p in asked)] == [b["total"] for b in before]     # administrator widzi wszystko


def test_counts_do_not_betray_it(shop, everywhere):
    ola = everywhere
    n = len(shop.rest)
    health, stats = ola.get("/api/health").json()["tracks"], ola.get("/api/stats").json()
    set_to(shop, [shop.secret], "hidden")
    assert (health, ola.get("/api/health").json()["tracks"], shop.get("/api/health").json()["tracks"]) == (n + 1, n, n + 1)
    now = ola.get("/api/stats").json()
    assert now["tracks"] == stats["tracks"] - 1 and shop.get("/api/stats").json()["tracks"] == n + 1
    lst = next(x for x in ola.get("/api/me/library").json()["lists"] if x["id"] == ola.list["id"])
    assert lst["track_count"] == 2
    seen, mine = (c.get(f"/api/packs/{ola.pack}").json() for c in (ola, shop))
    assert [(p["track_count"], p["hidden"], p["missing"], len(p["items"])) for p in (seen, mine)] == [(1, 0, 0, 1), (2, 1, 0, 2)]
    assert shop.get("/api/settings/packs").json()["items"][0]["hidden"] == 1
    assert ola.get("/api/me/history").json()["total"] == 0 and me(ola)["news"].get("followed", 0) == 0


def test_zip_download_and_plays(shop, everywhere):
    ola, t, a = everywhere, shop.secret, shop.rest[0]
    set_to(shop, [t], "hidden")
    count = lambda i: query(shop, "SELECT plays, downloads FROM tracks WHERE id = ?", i)[0][:]  # noqa: E731
    before = count(t)
    assert ola.post(f"/api/tracks/{t}/play").status_code == ola.get(f"/api/tracks/{t}/download").status_code == ola.get(f"/api/tracks/{t}/stream").status_code == 404
    assert ola.post("/api/me/listened", json={"track_id": t, "seconds": 60}).status_code in (204, 404)
    r = ola.post("/api/download/zip", json={"ids": [t, a]})
    assert r.status_code in (200, 404) and b"skarbiec" not in r.content.lower() and "Skarbiec".encode() not in r.content
    assert tuple(count(t)) == tuple(before)
    plays, downloads = count(a)
    assert ola.post(f"/api/tracks/{a}/play").status_code == 204 and ola.get(f"/api/tracks/{a}/download").status_code == 200   # zapis na połączeniu, które nie zna ukrytych
    assert tuple(count(a)) == (plays + 1, downloads + 1)


def test_no_listener_route_opens_its_own_connection():
    """Połączenie słuchacza musi iść przez get_conn albo open_conn, bo tylko one zasłaniają ukryte utwory. Nowe miejsce: sprawdź, kto je woła."""
    allowed = {"main.py": 2,          # przygotowanie przy starcie i open_conn
               "brand_api.py": 1, "demo_api.py": 2, "edits_api.py": 2, "packs_api.py": 1, "pitch_api.py": 1, "profile_api.py": 1, "dashboard_api.py": 1,
               "track_links_api.py": 1,  # link od administratora działa też dla utworu ukrytego (test_track_links.py)
               "tv_api.py": 1}           # telewizor nie ma konta: owner() zasłania utwory oczami tego, kto połączył ekran (test_tv.py)
    folder = Path(melodex.__file__).parent
    found = {p.name: p.read_text(encoding="utf-8").count("db.connect(") for p in folder.glob("*.py") if p.name == "main.py" or p.name.endswith("_api.py")}
    assert {k: v for k, v in found.items() if v} == allowed


# --- listy: ukryty utwór trzyma swoje miejsce --------------------------------------------------

def test_lists_keep_the_place(shop, everywhere):
    ola, t, (a, b, *_) = everywhere, shop.secret, shop.rest
    url = f"/api/lists/{ola.list['id']}"
    order = lambda c=ola: [i["track"]["id"] for i in c.get(url).json()["items"]]  # noqa: E731
    items = lambda: [i["item_id"] for i in ola.get(url).json()["items"]]  # noqa: E731
    assert order() == [a, t, b] and ola.get(url).json()["unavailable"] == 0
    set_to(shop, [t], "hidden")
    full = ola.get(url).json()
    assert order() == [a, b] and full["unavailable"] == 1 and full["track_count"] == 2
    assert "unavailable" not in ola.get(f"/api/shared/{ola.token}").json()
    fav = ola.get("/api/me/favorites").json()
    assert [i["track"]["id"] for i in fav["items"]] == [a] and fav["unavailable"] == 1
    x, y = items()
    assert ola.put(f"{url}/order", json={"item_ids": [y, x]}).status_code == 204 and order() == [b, a]
    assert ola.put(f"{url}/order", json={"item_ids": [y]}).status_code == 409
    c = shop.rest[2]
    assert add(ola, ola.list, [t, c]).json() == {"added": 1, "skipped": 1}      # ukrytego nie da się dodać drugi raz
    set_to(shop, [t], "visible")
    assert order() == [b, a, t, c] and ola.get(url).json()["unavailable"] == 0  # stał za „a” i nadal za nim stoi
    assert t in [i["track"]["id"] for i in ola.get("/api/me/favorites").json()["items"]]


def test_removed_while_hidden(shop, everywhere):
    """Ukryty, a potem skasowany z dysku: lista nie obiecuje, że wróci na swoje miejsce."""
    ola = everywhere
    set_to(shop, [shop.secret], "hidden")
    shop.path.unlink()
    scan(shop)
    full = ola.get(f"/api/lists/{ola.list['id']}").json()
    assert (len(full["items"]), full["unavailable"]) == (2, 0) and ola.get("/api/me/favorites").json()["unavailable"] == 0
    assert not words_in(str(full))


def test_live_list_forgets_it_at_once(shop, everywhere):
    ola, t = everywhere, shop.secret
    ids = lambda c=ola: {i["track"]["id"] for i in c.get(f"/api/lists/{ola.live['id']}").json()["items"]}  # noqa: E731
    assert t in ids()
    set_to(shop, [t], "hidden")
    assert t not in ids() and len(ids()) == len(shop.rest)   # wynik trzymany w pamięci nie przeżywa ukrycia
    set_to(shop, [t], "visible")
    assert t in ids()


# --- premiera ---------------------------------------------------------------------------------

def test_premiere_opens_itself_and_is_news(shop, everywhere):
    ola, t = everywhere, shop.secret
    run(shop, "UPDATE tracks SET added_at = '2026-01-01T00:00:00Z'")
    assert ola.post("/api/me/following/seen").status_code == 204
    run(shop, "UPDATE follows SET seen = '2026-06-01T00:00:00Z', since = '2026-06-01T00:00:00Z'")
    at = later(hours=2)
    assert set_to(shop, [t], "premiere", at) == {"changed": 1, "premiere": at}
    assert shop.get(f"/api/tracks/{t}").json()["hidden"] == {"premiere": at, "waiting": False}
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        assert visibility.publish_due(conn) == 0 and ola.get(f"/api/tracks/{t}").status_code == 404
        run(shop, "UPDATE hidden_tracks SET until = ? WHERE track_id = ?", later(minutes=-3), t)
        run(shop, "UPDATE follows SET seen = ?", later(minutes=-1))   # Ola sprawdziła nowości już po godzinie premiery, ale jeszcze przed nią samą
        assert visibility.publish_due(conn) == 1 and visibility.publish_due(conn) == 0
    got = ola.get(f"/api/tracks/{t}").json()
    assert got["added_at"] >= later(minutes=-1) and "hidden" not in got   # nowość od chwili, w której się pojawił, a nie od wgrania pliku
    assert [x["id"] for x in ola.get("/api/me/following/new").json()["items"]] == [t]
    assert "Widmowy" in ola.get("/api/me/inbox").text
    assert tracks(ola, sort="added", order="desc")["items"][0]["id"] == t


def test_hidden_for_a_while_is_not_news(shop):
    t = shop.secret
    run(shop, "UPDATE tracks SET added_at = '2026-01-01T00:00:00Z' WHERE id = ?", t)
    set_to(shop, [t], "hidden")
    set_to(shop, [t], "visible")
    assert shop.get(f"/api/tracks/{t}").json()["added_at"] == "2026-01-01T00:00:00Z"


def test_cancelled_premiere_keeps_the_date(shop):
    """Pomyłkowa premiera znanego utworu, zaraz odwołana, nie robi z niego nowości. Utwór dodany przed chwilą jest nią dalej."""
    old, new = shop.secret, shop.rest[0]
    run(shop, "UPDATE tracks SET added_at = '2026-01-01T00:00:00Z' WHERE id = ?", old)
    run(shop, "UPDATE tracks SET added_at = ? WHERE id = ?", later(hours=-5), new)
    set_to(shop, [old, new], "premiere", later(days=2))
    set_to(shop, [old, new], "visible")
    added = [shop.get(f"/api/tracks/{i}").json()["added_at"] for i in (old, new)]
    assert added[0] == "2026-01-01T00:00:00Z" and added[1] >= later(minutes=-1)


def test_premiere_waits_for_a_missing_file(shop):
    t, path = shop.secret, shop.path
    set_to(shop, [t], "premiere", later(hours=1))
    away = path.with_suffix(".schowany")
    path.rename(away)
    scan(shop)
    assert shop.get(SET).json()["total"] == 0
    run(shop, "UPDATE hidden_tracks SET until = '2026-01-01T00:00:00Z'")
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        assert visibility.publish_due(conn) == 0
        away.rename(path)
        scan(shop)
        assert other(shop).get(f"/api/tracks/{t}").status_code == 404   # wrócił tak samo ukryty, z tym samym numerem
        assert visibility.publish_due(conn) == 1
    assert other(shop).get(f"/api/tracks/{t}").status_code == 200


def test_bad_requests(shop):
    t = shop.secret
    for body in ({}, {"ids": [], "state": "hidden"}, {"ids": [t]}, {"ids": [t], "state": "gone"}, {"ids": ["x"], "state": "hidden"}, {"ids": list(range(1, visibility_api.BULK_MAX + 2)), "state": "hidden"},
                 {"ids": [t], "state": "premiere"}, {"ids": [t], "state": "premiere", "at": "2027-01-01T10:00:00"}, {"ids": [t], "state": "premiere", "at": later(hours=-1)},
                 {"ids": [t], "state": "premiere", "at": later(days=6 * 366)}, {"ids": [t], "state": "hidden", "co": 1}):
        r = shop.post(DO, json=body)
        assert r.status_code == 422, body
    r = shop.post(DO, json={"ids": [t, 99999], "state": "hidden"})
    assert r.status_code == 409 and "Odśwież" in r.json()["detail"] and query(shop, "SELECT COUNT(*) FROM hidden_tracks")[0][0] == 0   # wszystko albo nic
    assert set_to(shop, [t], "premiere", "2027-06-01T12:00:00+02:00")["premiere"] == "2027-06-01T10:00:00Z"
    user, guest = make_user(shop), other(shop)
    for c, code in ((user, 403), (guest, 401)):
        assert c.post(DO, json={"ids": [t], "state": "visible"}).status_code == c.get(SET).status_code == c.put(SET, json={"hide_new": True}).status_code == code


def test_settings_list(shop):
    ids = [shop.secret, *shop.rest][:4]
    assert shop.get(SET).json() == {"hide_new": False, "total": 0, "planned": 0, "limited": 0, "items": []}
    assert set_to(shop, ids[:2], "hidden")["changed"] == 2 and set_to(shop, ids[:2], "hidden")["changed"] == 0
    set_to(shop, [ids[2]], "premiere", later(days=9))
    set_to(shop, [ids[3]], "premiere", later(days=2))
    d = shop.get(SET).json()
    assert (d["total"], d["planned"]) == (4, 2) and [x["id"] for x in d["items"]][:2] == [ids[3], ids[2]] and all("hidden" in x for x in d["items"])
    assert [x["id"] for x in shop.get(SET, params={"limit": 1, "offset": 1}).json()["items"]] == [ids[2]]
    assert set_to(shop, ids, "visible")["changed"] == 4 and shop.get(SET).json()["total"] == 0
    assert set_to(shop, ids, "visible")["changed"] == 0


# --- nowe pliki czekają na decyzję ----------------------------------------------------------------

def todo(c):
    return {x["kind"]: x["count"] for x in c.get("/api/settings/dashboard").json()["todo"]}


def test_new_files_wait_when_asked(shop):
    assert shop.put(SET, json={"hide_new": "tak"}).status_code == 422
    assert shop.put(SET, json={"hide_new": True}).json() == {"hide_new": True}
    guest = other(shop)
    n = guest.get("/api/health").json()["tracks"]
    add_file(shop, "nowy-1.mp3", title="Nowy Pierwszy", artist="Kapela")
    add_file(shop, "nowy-2.mp3", title="Nowy Drugi", artist="Kapela")
    scan(shop)
    one, two = by_title(shop, "Nowy Pierwszy"), by_title(shop, "Nowy Drugi")
    assert one["hidden"] == {"premiere": None, "waiting": True} and guest.get("/api/health").json()["tracks"] == n
    assert todo(shop)["visibility"] == 2 and {x["id"] for x in shop.get(SET).json()["items"]} == {one["id"], two["id"]}
    scan(shop)
    assert todo(shop)["visibility"] == 2                            # kolejne skanowanie niczego nie zmienia
    assert set_to(shop, [one["id"]], "hidden")["changed"] == 1      # decyzja „zostaje ukryty” kończy przypomnienie
    assert todo(shop)["visibility"] == 1 and by_title(shop, "Nowy Pierwszy")["hidden"]["waiting"] is False
    run(shop, "UPDATE tracks SET added_at = '2026-01-01T00:00:00Z'")
    set_to(shop, [one["id"], two["id"]], "visible")
    assert "visibility" not in todo(shop)
    assert guest.get(f"/api/tracks/{one['id']}").json()["added_at"] > "2026-06-01" < guest.get(f"/api/tracks/{two['id']}").json()["added_at"]   # dla słuchaczy oba są nowe
    assert shop.put(SET, json={"hide_new": False}).json() == {"hide_new": False}
    add_file(shop, "nowy-3.mp3", title="Nowy Trzeci", artist="Kapela")
    scan(shop)
    assert guest.get(f"/api/tracks/{by_title(shop, 'Nowy Trzeci')['id']}").status_code == 200


def test_changed_file_stays_as_it_was(shop):
    """Poprawiony albo podmieniony plik ani nie odsłania utworu, ani go nie ukrywa."""
    set_to(shop, [shop.secret], "hidden")
    shop.put(SET, json={"hide_new": True})
    add_file(shop, "skarbiec.mp3", **{**SECRET, "title": "Skarbiec Zaklęty 2"})
    scan(shop)
    assert other(shop).get(f"/api/tracks/{shop.secret}").status_code == 404 and shop.get(f"/api/tracks/{shop.secret}").json()["title"] == "Skarbiec Zaklęty 2"
    assert all(other(shop).get(f"/api/tracks/{i}").status_code == 200 for i in shop.rest)


@pytest.mark.parametrize("scan_between", [False, True])
def test_new_file_of_a_hidden_song(shop, scan_between):
    """Poprawiony plik pod inną nazwą to dla biblioteki nowy utwór, a mimo to nie może pokazać się przed premierą."""
    def replace(old: Path, name: str, title: str) -> dict:
        old.unlink()
        if scan_between:
            scan(shop)
        add_file(shop, name, **{**SECRET, "title": title})
        scan(shop)
        return by_title(shop, title)

    at, guest = later(days=2), other(shop)
    set_to(shop, [shop.secret], "premiere", at)
    new = replace(shop.path, "skarbiec-master.mp3", "Skarbiec Zaklęty (Master)")
    assert new["id"] != shop.secret and new["hidden"] == {"premiere": at, "waiting": False} and guest.get(f"/api/tracks/{new['id']}").status_code == 404
    assert [x["id"] for x in shop.get(SET).json()["items"]] == [new["id"]] and "visibility" not in todo(shop)
    set_to(shop, [new["id"]], "visible")
    third = replace(shop.path.with_name("skarbiec-master.mp3"), "skarbiec-3.mp3", "Skarbiec Zaklęty (Radio Edit)")
    assert guest.get(f"/api/tracks/{third['id']}").status_code == 200   # liczy się ostatnia wersja, a ta była już widoczna


def test_only_the_same_song_stays_hidden(shop):
    set_to(shop, [shop.secret], "hidden")
    add_file(shop, "cudzy.mp3", title=SECRET["title"], artist="Zupełnie Kto Inny")
    add_file(shop, "poprawiony.mp3", **{**SECRET, "title": "SKARBIEC ZAKLETY"})
    scan(shop)
    found = {t["artist"]: t for t in tracks(shop, q="skarbiec", limit=50)["items"] if t["id"] != shop.secret}
    assert set(found) == {"Zupełnie Kto Inny", SECRET["artist"]} and "hidden" not in found["Zupełnie Kto Inny"]
    assert found[SECRET["artist"]]["hidden"] == {"premiere": None, "waiting": True} and todo(shop)["visibility"] == 1    # o nowym pliku decyduje administrator


def test_uploaded_file_waits_too(shop, monkeypatch):
    monkeypatch.setattr(uploads, "RESERVE", 0)
    assert shop.put("/api/settings/uploads", json={"on": True, "folder": str(shop.app_settings.uploads_dir)}).status_code == 200

    def upload(name, **tags):
        path = add_file(shop, name, **tags)
        data = path.read_bytes()
        path.unlink()
        r = send(shop, name, data)
        assert r.status_code == 200 and r.json()["status"] == "added", r.text
        return r.json()["track"]

    at, guest = later(days=2), other(shop)
    set_to(shop, [shop.secret], "premiere", at)
    better = upload("lepszy.mp3", **{**SECRET, "title": "Skarbiec Zaklęty (Master)"})
    assert better["hidden"] == {"premiere": at, "waiting": False} and "hidden" not in upload("inny.mp3", title="Zupełnie Inny", artist="Kapela")
    assert shop.put(SET, json={"hide_new": True}).status_code == 200
    new = upload("nowy.mp3", title="Nowy", artist="Kapela")
    assert new["hidden"] == {"premiere": None, "waiting": True} and todo(shop)["visibility"] == 1
    assert [guest.get(f"/api/tracks/{t['id']}").status_code for t in (better, new)] == [404, 404]
    assert [x["track"]["id"] for x in shop.get("/api/uploads").json()["items"] if "hidden" in x["track"]] == [new["id"], better["id"]]
    assert shop.delete(f"/api/uploads/tracks/{new['id']}").status_code == 204 and "visibility" not in todo(shop)


# --- wiadomości o utworze ----------------------------------------------------------------------------

def test_bell_forgets_it(shop, everywhere):
    ola = everywhere
    mine = lambda: [i["data"] for i in ola.get("/api/me/inbox").json()["items"] if i["kind"] in ("followed", "watched")]  # noqa: E731
    entry = mine()
    assert len(entry) == 2 and {"artist": SECRET["artist"], "count": 1} in entry      # obserwowany wykonawca i obserwowane wyszukiwanie
    assert mine() == entry
    set_to(shop, [shop.secret], "hidden")
    assert mine() == [] and me(ola)["inbox"]["unread"] == 0
    set_to(shop, [shop.secret], "visible")
    assert mine() == entry


def test_answer_waits_for_the_track(shop):
    """Zgłoszenie oznaczone ukrytym utworem: kto na niego czeka, dostaje odpowiedź dopiero razem z utworem."""
    ola, ewa = make_user(shop), make_user(shop, EWA)
    rid = ola.post("/api/requests", json={"title": SECRET["title"], "artist": SECRET["artist"]}).json()["id"]
    at = later(days=1)
    set_to(shop, [shop.secret], "premiere", at)
    item = lambda: shop.get("/api/requests").json()["items"][0]  # noqa: E731
    assert item()["candidate"]["hidden"] == {"premiere": at, "waiting": False}
    assert shop.patch(f"/api/requests/{rid}", json={"status": "added", "track_id": shop.secret, "reply": "Już jest!"}).status_code == 204
    run(shop, "UPDATE requests SET updated_at = '2026-01-01T00:00:00Z'")
    assert (item()["status"], item()["track"]["hidden"]["premiere"]) == ("added", at)

    def seen_by(c):
        r = c.get("/api/me/requests").json()["items"][0]
        return r["status"], r["reply"], r["track"] and r["track"]["id"], r["news"], me(c)["news"]["requests"], [i["kind"] for i in c.get("/api/me/inbox").json()["items"]]

    waits, told = ("talks", None, None, False, 0, []), ("added", "Już jest!", shop.secret, True, 1, ["request"])
    assert seen_by(ola) == waits and ola.post("/api/me/requests/seen").status_code == 204    # zajrzenie nie gasi odpowiedzi, której jeszcze nie widać
    assert ewa.put(f"/api/requests/{rid}/vote").status_code == 204 and seen_by(ewa) == waits
    assert ewa.get("/api/requests/matches", params={"title": SECRET["title"]}).json()["items"][0]["status"] == "talks"
    set_to(shop, [shop.secret], "visible")
    assert seen_by(ola) == seen_by(ewa) == told
    set_to(shop, [shop.secret], "hidden")
    assert seen_by(ola) == waits


def test_helper_knows_the_answer_but_not_the_track(shop):
    """Pomocnik odpowiada na pytania, więc zna prawdziwy stan zgłoszenia. Samego utworu nie widzi, a jego poprawki niczego nie gubią."""
    ola, kasia = make_user(shop), make_user(shop, KASIA, helper=True)
    rid = ola.post("/api/requests", json={"title": "Dawno obiecany"}).json()["id"]
    item = lambda c: c.get("/api/requests").json()["items"][0]  # noqa: E731
    state = lambda c: (item(c)["status"], item(c)["reply"], item(c)["track"] and item(c)["track"]["id"], item(c)["waits"])  # noqa: E731
    assert item(kasia)["waits"] is False
    set_to(shop, [shop.secret], "hidden")
    assert shop.patch(f"/api/requests/{rid}", json={"status": "added", "track_id": shop.secret, "reply": "Już jest!"}).status_code == 204
    assert state(shop) == ("added", "Już jest!", shop.secret, True) and state(kasia) == ("added", "Już jest!", None, True)
    assert not words_in(kasia.get("/api/requests").content) and kasia.get("/api/requests", params={"status": "added"}).json()["total"] == 1
    assert kasia.patch(f"/api/requests/{rid}", json={"title": "Obiecany", "artist": "", "reply": item(kasia)["reply"]}).status_code == 204
    assert state(shop) == ("added", "Już jest!", shop.secret, True)
    assert kasia.patch(f"/api/requests/{rid}", json={"status": "added", "track_id": shop.secret}).status_code == 404
    mine = ola.get("/api/me/requests").json()["items"][0]
    assert (mine["status"], mine["reply"], mine["track"], mine["news"]) == ("talks", None, None, False) and "waits" not in mine
    set_to(shop, [shop.secret], "visible")
    assert state(shop) == state(kasia) == ("added", "Już jest!", shop.secret, False)


def test_helper_moderates_without_the_title(shop, everywhere):
    kasia = make_user(shop, KASIA, helper=True)
    names = lambda: [c.get("/api/comments/reported").json()["items"][0]["target"]["name"] for c in (shop, kasia)]  # noqa: E731
    assert names() == [SECRET["title"]] * 2
    set_to(shop, [shop.secret], "hidden")
    assert names() == [SECRET["title"], None]
    shop.path.unlink()
    scan(shop)
    assert names() == [SECRET["title"], None]      # tytuł usuniętego utworu zostaje w bazie, ale ten był ukryty
    assert kasia.post(f"/api/comments/{everywhere.comment}/dismiss").status_code == 204
    assert kasia.get("/api/comments/reported").json()["total"] == 0


def test_link_preview_example_is_a_track_that_clients_see(shop):
    look = lambda: shop.get("/api/settings/link-preview").json()["example"]  # noqa: E731
    first = look()["id"]
    set_to(shop, [first], "hidden")
    assert look()["id"] != first


# --- e-mail z nowościami i połączenia ----------------------------------------------------------------

def test_digest_content(shop, everywhere):
    set_to(shop, [shop.secret], "hidden")
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        visibility.only_visible(conn, None)
        found = digest.content(conn, everywhere.user["id"], "2020-01-01T00:00:00Z", 50)
    assert found["total"] == len(shop.rest) and not words_in(str([tuple(r) for _, rows in found["parts"] for r in rows]))


def test_a_shop_without_hidden_tracks_pays_nothing(shop):
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        visibility.only_visible(conn, None)
        assert conn.execute("SELECT COUNT(*) FROM temp.sqlite_master").fetchone()[0] == 0
        set_to(shop, [shop.secret], "hidden")
        visibility.only_visible(conn, None)
        assert conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == len(shop.rest)
        assert conn.execute("SELECT COUNT(*) FROM main.tracks").fetchone()[0] == len(shop.rest) + 1
