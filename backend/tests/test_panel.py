"""Panel użytkownika (etap 3): historia, statystyki, profil, urządzenia, obserwowani, polecane, tonacje, migracja v8 -> v9."""
from __future__ import annotations

import io
import sqlite3
import time
from datetime import date, timedelta

import pytest
from PIL import Image

from melodex import accounts, db, panel
from test_accounts import ADMIN, OLA, admin, make_user, me, other, query, sign_in  # noqa: F401 — fixtures
from test_api import TRACK_KEYS, by_title, client, library, tracks  # noqa: F401 — fixtures
from test_lists import ids, ola  # noqa: F401 — fixtures

EWA = {"email": "ewa@example.com", "name": "Ewa", "password": "haslo-ewy"}


def run(c, sql, *params):
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        conn.execute(sql, params)


def history(c, **params):
    r = c.get("/api/me/history", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def play(c, track_id, times=1):
    for _ in range(times):
        assert c.post(f"/api/tracks/{track_id}/play").status_code == 204
        run(c, "UPDATE history SET at = '2020-01-01T00:00:00Z' WHERE at > '2021'") if times > 1 else None


# --- historia ----------------------------------------------------------------------------

def test_history_of_plays_and_downloads(admin, ola, ids):
    assert history(ola) == {"enabled": True, "total": 0, "items": []}
    play(ola, ids[0])
    play(ola, ids[1])
    play(ola, ids[1])  # ponowione żądanie
    play(other(admin), ids[2])  # gość
    items = history(ola)["items"]
    assert [(i["kind"], i["track"]["id"]) for i in items] == [("play", ids[1]), ("play", ids[0])]
    assert set(items[0]) == {"id", "kind", "at", "track", "title", "artist"} and set(items[0]["track"]) == TRACK_KEYS
    assert query(admin, "SELECT plays FROM tracks WHERE id = ?", ids[1])[0][0] == 2  # licznik strony jak dotąd
    t = by_title(admin, "Boten Anna")["id"]
    assert admin.get(f"/api/tracks/{t}/download").status_code == 200
    admin.get(f"/api/tracks/{t}/download", headers={"Range": "bytes=100-200"})  # wznowienie
    peja = by_title(admin, "Życie Nie Rozpieszcza")["id"]
    assert admin.post("/api/download/zip", json={"ids": [t, peja]}).status_code == 200
    got = history(admin, kind="download")
    assert got["total"] == 2 and {i["track"]["id"] for i in got["items"]} == {t, peja}
    assert history(admin, kind="play")["total"] == 0 and history(ola)["total"] == 2  # każdy ma swoją
    page = history(ola, limit=1, offset=1)
    assert page["total"] == 2 and [i["track"]["id"] for i in page["items"]] == [ids[0]]
    assert ola.get("/api/me/history", params={"kind": "x"}).status_code == 422


def test_history_delete_and_switch(admin, ola, ids):
    for i in ids[:3]:
        play(ola, i)
    first = history(ola)["items"][0]["id"]
    admin.delete(f"/api/me/history/{first}")  # cudzej pozycji nie rusza
    assert history(ola)["total"] == 3
    assert ola.delete(f"/api/me/history/{first}").status_code == 204 and history(ola)["total"] == 2
    assert ola.put("/api/me/history/settings", json={"enabled": False}).json() == {"enabled": False}
    play(ola, ids[3])
    ola.post("/api/me/listened", json={"track_id": ids[0], "seconds": 2})
    got = history(ola)
    assert (got["enabled"], got["total"]) == (False, 2) and ola.get("/api/me/stats").json()["seconds"] == 0
    assert ola.put("/api/me/history/settings", json={"enabled": "tak"}).status_code == 422
    assert ola.delete("/api/me/history").status_code == 204 and history(ola)["total"] == 0
    ola.put("/api/me/history/settings", json={"enabled": True})
    play(ola, ids[3])
    assert history(ola)["total"] == 1


def test_history_keeps_gone_tracks_and_has_a_limit(admin, ola, ids, monkeypatch):
    play(ola, ids[0])
    title = history(ola)["items"][0]["title"]
    run(admin, "DELETE FROM tracks WHERE id = ?", ids[0])
    item = history(ola)["items"][0]
    assert item["track"] is None and item["title"] == title
    assert ola.get("/api/me/stats").json()["tracks"] == [] and ola.get("/api/me/stats").json()["plays"] == 1
    monkeypatch.setattr(panel, "HISTORY_MAX", 2)
    play(ola, ids[1])
    play(ola, ids[2])
    assert [i["track"]["id"] for i in history(ola)["items"]] == [ids[2], ids[1]]


def test_listened_adds_to_last_play(admin, ola):
    t = by_title(admin, "Boten Anna")
    say = lambda s, i=t["id"]: ola.post("/api/me/listened", json={"track_id": i, "seconds": s}).status_code  # noqa: E731
    seconds = lambda: query(admin, "SELECT seconds FROM history ORDER BY id DESC LIMIT 1")[0][0]  # noqa: E731
    assert say(5) == 204 and not query(admin, "SELECT 1 FROM history")  # nic nie grało
    play(ola, t["id"])
    say(1.5)
    say(1)
    assert seconds() == 2.5
    say(10_000)
    assert seconds() == pytest.approx(2 * t["duration"])
    run(admin, "UPDATE history SET seconds = 0, at = ?", accounts.iso(time.time() - 13 * 3600))
    say(1)
    assert seconds() == 0
    for bad in (-1, 1e9, None, "x"):
        assert say(bad) == 422
    r = ola.post("/api/me/listened", content='{"track_id": 1, "seconds": NaN}', headers={"Content-Type": "application/json"})
    assert r.status_code == 422


def test_my_stats(admin, ola, ids):
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        user = accounts.by_email(conn, OLA["email"])["id"]
        today = date(2026, 3, 15)
        rows = [("2026-03-15", ids[0], "play", 60), ("2026-03-15", ids[0], "play", 30), ("2026-02-14", ids[1], "play", 10),
                ("2026-02-13", ids[1], "play", 5), ("2026-03-10", ids[1], "download", 0), ("2025-04-01", ids[1], "play", 7),
                ("2025-03-31", ids[2], "play", 9)]
        conn.executemany("INSERT INTO history(user_id, at, track_id, kind, seconds) VALUES(?, ? || 'T12:00:00Z', ?, ?, ?)",
                         [(user, *r) for r in rows])
        month, year, ever = (panel.stats(conn, user, d, today) for d in (30, 365, 0))
        assert panel.stats(conn, user + 100, 0, today)["days"] == []
    assert (month["plays"], month["downloads"], month["seconds"]) == (3, 1, 100)  # od 14 lutego
    assert len(month["days"]) == 30 and month["days"][0] == {"date": "2026-02-14", "plays": 1, "seconds": 10}
    assert month["days"][-1] == {"date": "2026-03-15", "plays": 2, "seconds": 90} and month["tracks"] == [(ids[0], 2), (ids[1], 1)]
    assert len(year["days"]) == 12 and year["days"][0] == {"date": "2025-04-01", "plays": 1, "seconds": 7} and year["plays"] == 5
    assert year["days"][-1]["date"] == "2026-03-01" and year["days"][-2] == {"date": "2026-02-01", "plays": 2, "seconds": 15}
    assert len(ever["days"]) == 13 and ever["days"][0]["date"] == "2025-03-01" and ever["plays"] == 6
    assert all(set(a) == {"name", "plays"} for a in ever["artists"])


def test_stats_endpoint(ola, ids):
    play(ola, ids[0])
    for days, n in ((30, 30), (365, 12), (0, 1)):
        s = ola.get("/api/me/stats", params={"days": days}).json()
        assert set(s) == {"plays", "downloads", "seconds", "days", "artists", "tracks"} and len(s["days"]) == n and s["plays"] == 1
        assert s["days"][-1]["plays"] == 1 and s["tracks"][0]["track"]["id"] == ids[0] and s["tracks"][0]["plays"] == 1
    assert date.fromisoformat(ola.get("/api/me/stats").json()["days"][-1]["date"]) - date.today() < timedelta(days=1)
    assert ola.get("/api/me/stats", params={"days": 7}).status_code == 422


def test_reset_of_shop_stats_leaves_history(admin, ola, ids):
    play(ola, ids[0])
    r = admin.post("/api/settings/stats/reset", json={"password": ADMIN["password"], "plays": True, "downloads": True})
    assert r.status_code == 200 and history(ola)["total"] == 1


# --- profil ------------------------------------------------------------------------------

def test_name_and_email(admin, ola):
    r = ola.patch("/api/me", json={"name": "  Ola  Nowa "})
    assert r.status_code == 200 and r.json()["name"] == "Ola Nowa" == me(ola)["user"]["name"]
    for bad in ("", "x" * 41, "a\u202eb"):
        assert ola.patch("/api/me", json={"name": bad}).status_code == 422
    link = admin.post(f"/api/users/{ola.user['id']}/reset-link").json()["token"]
    change = lambda email, password=OLA["password"]: ola.put("/api/me/email", json={"email": email, "password": password})  # noqa: E731
    assert change("nowa@example.com", "zle").status_code == 403 and change("bez-malpy").status_code == 422
    assert change(ADMIN["email"]).status_code == 409
    r = change(" NOWA@example.com ")
    assert r.status_code == 200 and r.json()["email"] == "nowa@example.com" and me(ola)["user"]["email"] == "nowa@example.com"
    assert ola.post("/api/auth/reset", json={"token": link, "new_password": "calkiem-nowe"}).status_code == 404
    assert sign_in(other(admin), OLA).status_code == 401 and sign_in(other(admin), {**OLA, "email": "nowa@example.com"}).status_code == 200


def test_password_checks_share_login_limit(ola):
    for _ in range(3):
        assert ola.put("/api/me/email", json={"email": "x@example.com", "password": "zle"}).status_code == 403
    for _ in range(2):
        assert ola.request("DELETE", "/api/me", json={"password": "zle"}).status_code == 403
    assert ola.request("DELETE", "/api/me", json={"password": OLA["password"]}).status_code == 429 and sign_in(ola, OLA).status_code == 429


def picture(kind="PNG", size=(300, 200), **kw):
    out = io.BytesIO()
    Image.new("RGB", size, (200, 30, 90)).save(out, kind, **kw)
    return out.getvalue()


def test_avatar(admin, ola):
    guest = other(admin)
    url = f"/api/users/{ola.user['id']}/avatar"
    assert guest.get(url).status_code == 404
    exif = Image.Exif()
    exif[0x010E] = "tajny opis zdjecia"
    seen = set()
    for raw in (picture(), picture("JPEG", exif=exif), picture("WEBP")):
        r = ola.put("/api/me/avatar", content=raw, headers={"Content-Type": "image/png"})
        assert r.status_code == 200, r.text
        got = guest.get(r.json()["avatar_url"])
        assert got.status_code == 200 and got.headers["content-type"] == "image/webp" and "immutable" in got.headers["cache-control"]
        assert Image.open(io.BytesIO(got.content)).size == (256, 256) and b"tajny opis" not in got.content
        seen.add(r.json()["avatar_url"])
    assert len(seen) == 3 and "immutable" not in guest.get(url).headers["cache-control"]
    for bad in (b"", b"<svg onload=alert(1)>", picture("GIF"), picture()[:60], picture(size=(5000, 4000))):
        assert ola.put("/api/me/avatar", content=bad).status_code == 422
    assert ola.put("/api/me/avatar", content=b"x" * (512 * 1024 + 1)).status_code == 413
    assert me(ola)["user"]["avatar_url"] in seen  # nieudane próby niczego nie zmieniły
    assert ola.delete("/api/me/avatar").json()["avatar_url"] is None and guest.get(url).status_code == 404


def test_sessions(admin, ola):
    phone = other(admin)
    phone.headers["User-Agent"] = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605 Version/18.0 Mobile/15E148 Safari/604.1"
    assert sign_in(phone, OLA).status_code == 200
    items = ola.get("/api/me/sessions").json()["items"]
    assert [i["current"] for i in items] == [True, False] and items[1]["device"] == "Safari, iPhone"
    assert set(items[0]) == {"id", "current", "device", "ip", "created_at", "last_seen"} and items[0]["device"] == "Nieznane urządzenie"
    stored = {r[0] for r in query(admin, "SELECT token_hash FROM sessions")}
    assert not any(h in str(items) for h in stored)
    admin.delete(f"/api/me/sessions/{items[1]['id']}")  # cudzej sesji nie kończy
    assert me(phone)["user"]
    assert ola.delete(f"/api/me/sessions/{items[1]['id']}").status_code == 204 and me(phone)["user"] is None and me(ola)["user"]
    sign_in(phone, OLA)
    assert ola.delete("/api/me/sessions").status_code == 204
    assert me(phone)["user"] is None and me(ola)["user"] and me(admin)["user"]


def test_last_seen(admin, ola):
    old = "2026-01-01T00:00:00Z"
    run(admin, "UPDATE sessions SET last_seen = ?", old)
    ola.headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36 Edg/130.0"
    # Zajęta baza nie zatrzymuje żądania.
    with db.closing(db.connect(admin.app_settings.db_path)) as conn, db.transaction(conn):
        started = time.monotonic()
        assert me(ola)["user"] and time.monotonic() - started < 3
    assert old in [r[0] for r in query(admin, "SELECT last_seen FROM sessions")]
    item = ola.get("/api/me/sessions").json()["items"][0]
    assert item["last_seen"] > old and item["device"] == "Edge, Windows"


def test_delete_own_account(admin, ola, ids):
    t = ids[0]
    ola.put("/api/me/avatar", content=picture())
    play(ola, t)
    ola.put(f"/api/tracks/{t}/rating", json={"value": 5})
    ola.post(f"/api/tracks/{t}/comments", json={"text": "hej"})
    ola.put(f"/api/me/keys/{t}", json={"semitones": 2})
    ola.post(f"/api/me/arrangements/{t}", json={"name": "Krótko", "parts": [[0, 1]]})
    ola.post(f"/api/me/loops/{t}", json={"name": "Refren", "start": 0, "end": 1})
    ola.put("/api/me/following", params={"artist": "Basshunter"})
    assert admin.request("DELETE", "/api/me", json={"password": ADMIN["password"]}).status_code == 409  # ostatni administrator
    assert ola.request("DELETE", "/api/me", json={"password": OLA["password"]}).status_code == 204
    assert me(ola)["user"] is None and sign_in(ola, OLA).status_code == 401
    for table in ("avatars", "history", "ratings", "comments", "user_keys", "loops", "arrangements", "follows"):
        assert not query(admin, f"SELECT 1 FROM {table}"), table
    assert admin.get(f"/api/tracks/{t}").json()["rating"] is None


# --- obserwowani, tonacje -------------------------------------------------------------------

def test_following(admin, ola, ids):
    t = by_title(admin, "Boten Anna")
    put = lambda a: ola.put("/api/me/following", params={"artist": a}).status_code  # noqa: E731
    run(admin, "UPDATE tracks SET added_at = '2020-01-01T00:00:00Z'")
    assert put("Nie ma takiego") == 404 and put("") == 422
    assert put("Basshunter") == put("Basshunter") == 204
    one = {"artist": "Basshunter", "track_count": 1, "new_count": 0, "cover_track_ids": []}
    assert ola.get("/api/me/following").json() == {"items": [one]}
    assert ola.get("/api/me/following/new").json() == {"total": 0, "items": []}
    run(admin, "UPDATE tracks SET added_at = '2099-01-01T00:00:00Z' WHERE id = ?", t["id"])
    assert ola.get("/api/me/following").json()["items"][0]["new_count"] == 1
    run(admin, "UPDATE tracks SET added_at = ? WHERE id = ?", accounts.iso(time.time() - 5), t["id"])
    run(admin, "UPDATE follows SET since = '2025-01-01T00:00:00Z', seen = '2025-01-01T00:00:00Z'")
    assert ola.post("/api/me/following/seen").status_code == 204
    assert ola.get("/api/me/following").json()["items"][0]["new_count"] == 0
    new = ola.get("/api/me/following/new").json()  # lista nowych zostaje po obejrzeniu
    assert new["total"] == 1 and new["items"][0]["id"] == t["id"]
    assert ola.get("/api/me/library").json()["following"] == ["Basshunter"] and admin.get("/api/me/library").json()["following"] == []
    run(admin, "DELETE FROM tracks WHERE id = ?", t["id"])
    assert ola.get("/api/me/following").json()["items"][0]["track_count"] == 0
    for _ in range(2):
        assert ola.delete("/api/me/following", params={"artist": "Basshunter"}).status_code == 204
    assert ola.get("/api/me/following").json() == {"items": []}


def test_follow_limit(ola, monkeypatch):
    monkeypatch.setattr(panel, "MAX_FOLLOWS", 0)
    assert ola.put("/api/me/following", params={"artist": "Basshunter"}).status_code == 422
    assert ola.get("/api/me/library").json()["following"] == []


def test_track_keys(admin, ola, ids):
    put = lambda n, i=ids[0]: ola.put(f"/api/me/keys/{i}", json={"semitones": n}).status_code  # noqa: E731
    keys = lambda c=ola: c.get("/api/me/library").json()["keys"]  # noqa: E731
    assert put(3) == put(-2) == 204 and keys() == {str(ids[0]): -2} and keys(admin) == {}
    assert put(13) == put(-13) == 422 and put(1, 99999) == 404
    assert put(0) == 204 and keys() == {}
    put(5)
    assert ola.delete(f"/api/me/keys/{ids[0]}").status_code == 204 and keys() == {}


# --- polecane ------------------------------------------------------------------------------

def add_tracks(c, rows):
    """(tytuł, wykonawca, gatunek, odtworzenia) -> id"""
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        return [conn.execute(
            "INSERT INTO tracks(path, mtime, size, title, artist, main_artist, genre, format, sort_title, sort_artist, added_at, plays, song_key) "
            "VALUES(?, 0, 0, ?, ?, ?, ?, 'mp3', ?, ?, '2020-01-01T00:00:00Z', ?, ?)",
            (f"/x/{t}", t, a, a, g, t, a, p, t.split("|")[0])).lastrowid for t, a, g, p in rows]


def test_recommended(admin, ola):
    get = lambda **kw: ola.get("/api/me/recommended", params=kw).json()["items"]  # noqa: E731
    run(admin, "DELETE FROM tracks")
    abba = add_tracks(admin, [(f"a{n}", "ABBA", "Disco", 0) for n in range(6)])
    disco = add_tracks(admin, [("d1", "Boney M", "Disco", 0), ("d1|remix", "Boney M", "Disco", 0)])
    rock = add_tracks(admin, [("r1", "Queen", "Rock", 50), ("r2", "Queen", "Rock", 10)])
    assert [(i["track"]["id"], i["reason"]) for i in get(limit=2)] == [(r, {"kind": "popular", "name": None}) for r in rock]
    ola.put(f"/api/me/favorites/{abba[0]}")
    play(ola, abba[1])
    got = [(i["track"]["id"], i["reason"]["kind"], i["reason"]["name"]) for i in get()]
    assert got[:3] == [(i, "artist", "ABBA") for i in abba[2:5]]  # bez ulubionego i świeżo słuchanego, najwyżej 3
    assert got[3:] == [(disco[0], "genre", "Disco"), (rock[0], "popular", None), (rock[1], "popular", None)]  # jedna wersja utworu
    ola.put(f"/api/tracks/{disco[0]}/rating", json={"value": 1})
    ola.put("/api/me/following", params={"artist": "Queen"})
    got = [(i["track"]["id"], i["reason"]["kind"]) for i in get()]
    assert disco[0] not in [i for i, _ in got] and (rock[0], "artist") in got
    assert get() == get() and ola.get("/api/me/recommended", params={"limit": 0}).status_code == 422
    assert [i["reason"]["kind"] for i in admin.get("/api/me/recommended").json()["items"]][0] == "popular"  # cudze dane się nie liczą


# --- migracja -------------------------------------------------------------------------------

def test_migration_from_v8(admin, ola, ids):
    path = admin.app_settings.db_path
    ola.put(f"/api/me/favorites/{ids[0]}")
    keep = {"users": "id, email, name, password_hash, role, can_download, blocked, created_at", "favorites": "*", "settings": "*",
            "sessions": "id, token_hash, user_id, created_at, expires_at", "tracks": "id, path, title, plays, downloads, added_at"}
    with db.closing(sqlite3.connect(path)) as conn:
        dump = lambda: {t: conn.execute(f"SELECT {c} FROM {t} ORDER BY 1").fetchall() for t, c in keep.items()}  # noqa: E731
        conn.executescript(
            "".join(f"DROP TRIGGER tr_ratings_{t};" for t in ("insert", "update", "delete", "back"))
            + "".join(f"DROP TABLE {t};" for t in ("comment_reports", "comments", "ratings", "user_keys", "follows", "history", "avatars"))
            + "DROP INDEX ix_tracks_rated;"
            + "".join(f"ALTER TABLE {t} DROP COLUMN {c};" for t, c in (
                ("users", "avatar"), ("users", "history_on"), ("sessions", "user_agent"), ("sessions", "ip"), ("sessions", "last_seen"),
                ("tracks", "rating_count"), ("tracks", "rating_avg"), ("tracks", "rating_score"))) + "PRAGMA user_version = 8;")
        before = dump()
        db.init(path)
        db.init(path)
        assert dump() == before and conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert me(ola)["user"]["name"] == "Ola"  # stara sesja działa dalej
    s = ola.get("/api/me/sessions").json()["items"][0]
    assert s["current"] and s["last_seen"]
    play(ola, ids[0])
    assert history(ola)["total"] == 1 and ola.put(f"/api/tracks/{ids[0]}/rating", json={"value": 4}).json() == {"average": 4.0, "count": 1}
