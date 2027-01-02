"""Scalanie utworów i łączenie wykonawców: kopia znika ze sklepu, jej ulubione, listy i liczniki przechodzą, a rozdzielenie oddaje dokładnie to samo."""
from __future__ import annotations

import shutil

import pytest

from melodex import db, edits, merges
from test_accounts import admin, make_user, other, query  # noqa: F401 — fixtures
from test_api import client, ffmpeg, library, tracks  # noqa: F401 — fixtures
from test_lists import add as add_to, new_list

URL, ARTISTS = "/api/settings/merges", "/api/settings/artist-merges"
EWA = {"email": "ewa@example.com", "name": "Ewa", "password": "haslo-ewy-1"}


def conn_of(c):
    return db.closing(db.connect(c.app_settings.db_path))


def run(c, sql, *args):
    with conn_of(c) as conn, db.transaction(conn):
        conn.execute(sql, args)


def dump(c):
    """Wszystko, co scalenie przenosi, bez kolejności wierszy."""
    out = {}
    for table in ("favorites", "list_items", "ratings", "user_keys", "pack_items", "history", "comments", "requests", "support_threads", "track_reports", "loops", "arrangements", "duets", "track_links", "track_labels", "daily_tracks", "track_merges", "artist_merges", "follows"):
        out[table] = sorted(map(repr, (tuple(r) for r in query(c, f"SELECT * FROM {table}"))))
    out["tracks"] = [tuple(r) for r in query(c, "SELECT id, artist, main_artist, own_artist, sort_artist, plays, downloads, rating_count, rating_avg, rating_score FROM tracks ORDER BY id")]
    return out


def seen(c):
    return {t["id"] for t in tracks(c, limit=100)["items"]}


def merge(c, keep, *copies, code=200):
    r = c.post(URL, json={"keep": keep, "copies": list(copies)})
    assert r.status_code == code, r.text
    return r.json()


@pytest.fixture()
def shop(admin):  # noqa: F811
    """Utwór w dwóch identycznych plikach i trzeci, gorszej jakości."""
    music = admin.app_settings.default_music_dir
    raw = next(p for p in music.rglob("*.mp3") if "Boten Anna" in p.name)
    for name in ("Kopia A.mp3", "Kopia B.mp3"):
        ffmpeg("-y", "-i", str(raw), "-c", "copy", "-metadata", "title=Powtórka", "-metadata", "artist=Zespół Dwa Razy", str(music / name))
    shutil.copyfile(music / "Kopia A.mp3", music / "Kopia B.mp3")
    ffmpeg("-y", "-i", str(music / "Kopia A.mp3"), "-b:a", "96k", str(music / "Kopia C.mp3"))
    admin.app.state.scanner.scan_blocking()
    admin.ids = [query(admin, "SELECT id FROM tracks WHERE path LIKE ?", f"%Kopia {x}.mp3")[0]["id"] for x in "ABC"]
    return admin


def test_copy_disappears_and_everything_moves_and_comes_back(shop):
    a, b, c = shop.ids
    ola, ewa = make_user(shop), make_user(shop, EWA)
    lst, both = new_list(ola, "Z kopią"), new_list(ola, "Z obiema")
    add_to(ola, lst, [b])
    add_to(ola, both, [a, b])
    assert ola.put(f"/api/me/favorites/{b}").status_code < 300 and ewa.put(f"/api/me/favorites/{a}").status_code < 300 and ewa.put(f"/api/me/favorites/{b}").status_code < 300
    for who, t, value in ((ola, b, 5), (ewa, a, 2), (ewa, b, 4)):
        assert who.put(f"/api/tracks/{t}/rating", json={"value": value}).status_code < 300
    run(shop, "UPDATE tracks SET plays = 3, downloads = 1 WHERE id = ?", a)
    run(shop, "UPDATE tracks SET plays = 10, downloads = 4 WHERE id = ?", b)
    run(shop, "INSERT INTO daily_tracks VALUES('2026-01-01', ?, 3, 1, 1), ('2026-01-01', ?, 7, 2, 4), ('2026-01-02', ?, 3, 0, 0)", a, b, b)
    run(shop, "INSERT INTO history(user_id, track_id, kind, at) VALUES(?, ?, 'play', '2026-01-01T00:00:00Z')", ola.user["id"], b)
    assert ola.post(f"/api/me/arrangements/{b}", json={"name": "Krótko", "parts": [[0, 1]]}).status_code == 201
    assert ola.post(f"/api/me/loops/{b}", json={"name": "Refren", "start": 0, "end": 1}).status_code == 201
    assert ola.post(f"/api/tracks/{b}/reports", json={"kind": "lyrics"}).status_code == 204
    run(shop, "INSERT INTO duets VALUES(?, ?, '[\"\", \"\"]', '[[\"la\", 1]]', '2026-01-01T00:00:00Z')", ola.user["id"], b)
    assert shop.post("/api/settings/track-links", json={"track_id": b}).status_code == 201
    before, everyone = dump(shop), seen(shop)

    assert merge(shop, a, b) == {"merged": 1}
    for who in (shop, ola, other(shop)):
        assert seen(who) == everyone - {b}                      # także u administratora
    assert merge(shop, a, b) == {"merged": 0}                   # drugi raz nic nie zmienia
    t = shop.get(f"/api/tracks/{a}").json()
    assert (t["plays"], t["downloads"]) == (13, 5)
    assert [tuple(r) for r in query(shop, "SELECT day, plays, demos, downloads FROM daily_tracks WHERE track_id = ? ORDER BY day", a)] == [("2026-01-01", 10, 3, 5), ("2026-01-02", 3, 0, 0)]
    assert [tuple(r) for r in query(shop, "SELECT rating_count, rating_avg FROM tracks WHERE id = ?", a)] == [(2, 3.5)]       # Ewa oceniła oba: liczy się ocena głównego
    assert [x["track_id"] if "track_id" in x else x["track"]["id"] for x in ola.get(f"/api/lists/{lst['id']}").json()["items"]] == [a]
    assert [x["name"] for x in ola.get(f"/api/me/loops/{a}").json()["items"]] == ["Refren"]
    assert [x["track"]["id"] for x in shop.get("/api/settings/reports").json()["items"]] == [a]
    shown = ola.get(f"/api/lists/{both['id']}").json()
    assert len(shown["items"]) == 1 and "ukryt" not in str(shown).lower() and shown["track_count"] == 1
    assert ola.get(f"/api/tracks/{b}").json()["id"] == a        # stary link
    assert f"#/t/{a}" in ola.get(f"/u/{b}").text
    assert query(shop, "SELECT COUNT(*) FROM tracks")[0][0] == len(everyone)       # plik zostaje w bibliotece

    assert shop.delete(f"{URL}/{b}").status_code == 204 and shop.delete(f"{URL}/{b}").status_code == 404
    after = dump(shop)
    assert {k: v for k, v in after.items() if v != before[k]} == {}
    assert seen(ola) == everyone and ola.get(f"/api/tracks/{b}").json()["id"] == b


def test_cleared_statistics_do_not_come_back(shop):
    a, b, _ = shop.ids
    run(shop, "UPDATE tracks SET plays = 10 WHERE id = ?", b)
    merge(shop, a, b)
    run(shop, "UPDATE tracks SET plays = 2 WHERE id = ?", a)    # wyczyszczone, a potem dwa nowe odsłuchy
    assert shop.delete(f"{URL}/{b}").status_code == 204
    assert [r[0] for r in query(shop, "SELECT plays FROM tracks WHERE id IN (?, ?) ORDER BY id", a, b)] == [0, 2]


def test_what_was_removed_after_merging_stays_removed(shop):
    a, b, _ = shop.ids
    ola = make_user(shop)
    ola.put(f"/api/me/favorites/{b}")
    merge(shop, a, b)
    assert ola.delete(f"/api/me/favorites/{a}").status_code < 300
    shop.delete(f"{URL}/{b}")
    assert query(shop, "SELECT COUNT(*) FROM favorites")[0][0] == 0


def test_chain_of_copies(shop):
    a, b, c = shop.ids
    ola = make_user(shop)
    ola.put(f"/api/me/favorites/{c}")
    before = dump(shop)
    merge(shop, b, c)
    merge(shop, c, a, code=409)                                 # kopia nie może być głównym utworem
    merge(shop, a, b)
    assert {(r["track_id"], r["into_id"]) for r in query(shop, "SELECT track_id, into_id FROM track_merges")} == {(b, a), (c, a)}
    item = shop.get(URL).json()
    assert item["total"] == 1 and item["items"][0]["track"]["id"] == a and {x["id"] for x in item["items"][0]["copies"]} == {b, c}
    assert shop.delete(f"{URL}/{b}").status_code == 204         # każdą kopię da się oddzielić osobno
    assert [r[0] for r in query(shop, "SELECT track_id FROM favorites")] == [a]
    assert shop.delete(f"{URL}/{c}").status_code == 204
    assert dump(shop) == before


def test_wrong_requests(shop):
    a, b, _ = shop.ids
    merge(shop, a, 999999, code=404)
    merge(shop, a, a, code=409)
    assert shop.post(URL, json={"keep": a, "copies": []}).status_code == 422
    assert query(shop, "SELECT COUNT(*) FROM track_merges")[0][0] == 0
    ola = make_user(shop)
    assert ola.post(URL, json={"keep": a, "copies": [b]}).status_code == 403 and other(shop).get(URL).status_code == 401


def test_identical_files_at_once(shop):
    a, b, c = shop.ids
    groups = shop.get("/api/settings/quality/duplicates").json()
    assert groups["total"] >= 1
    kinds = {frozenset(f["track"]["id"] for f in g["files"]): g["match"] for g in groups["items"]}
    assert kinds[frozenset((a, b, c))] == "tags"                # trzeci plik to inna jakość, więc tę grupę zostawiamy człowiekowi
    n = sum(1 for m in kinds.values() if m == "content")
    r = shop.post(f"{URL}/identical")
    assert r.status_code == 200 and r.json()["merged"] >= n and not {b, a} - seen(shop)
    merge(shop, a, c)
    r = shop.post(f"{URL}/identical").json()
    assert r["merged"] == 1 and len({a, b, c} & seen(shop)) == 1
    assert not [g for g in shop.get("/api/settings/quality/duplicates").json()["items"] if {f["track"]["id"] for f in g["files"]} & {a, b, c}]


def test_copy_returns_when_the_main_file_is_gone(shop):
    a, b, _ = shop.ids
    path = query(shop, "SELECT path FROM tracks WHERE id = ?", a)[0][0]
    merge(shop, a, b)
    raw = open(path, "rb").read()
    import os
    os.remove(path)
    shop.app.state.scanner.scan_blocking()
    ids = {r[0] for r in query(shop, "SELECT id FROM tracks WHERE path LIKE '%Kopia%'")}
    assert ids <= seen(shop) and len(ids) == 2                  # nagranie nie znika ze sklepu
    with open(path, "wb") as f:
        f.write(raw)
    shop.app.state.scanner.scan_blocking()
    assert query(shop, "SELECT COUNT(*) FROM tracks WHERE path LIKE '%Kopia%'")[0][0] == 3


def test_admin_can_still_write_with_merged_tracks(shop):
    """Administrator też czyta wtedy z widoku, a widoku nie da się zapisać."""
    a, b, c = shop.ids
    merge(shop, a, b)
    assert shop.patch(f"/api/tracks/{a}/edits", json={"title": "Nowy tytuł", "genre": "Disco"}).status_code == 200
    assert shop.get(f"/api/tracks/{a}").json()["title"] == "Nowy tytuł"
    assert shop.post("/api/edits", json={"ids": [a, c], "album": "Płyta"}).status_code == 200
    assert shop.put(f"/api/tracks/{a}/lyrics", json={"lines": [{"start": 0, "end": 1, "text": "la la la"}]}).status_code in (200, 204)
    assert shop.put(f"/api/tracks/{a}/content", json={"kinds": ["vulgar"]}).status_code == 200
    assert shop.put(f"/api/tracks/{a}/bpm", json={"value": 120}).status_code in (200, 204)
    assert shop.post("/api/visibility", json={"ids": [a], "state": "hidden"}).status_code == 200
    assert a not in seen(other(shop)) and b not in seen(other(shop)) and a in seen(shop)
    assert shop.post("/api/visibility", json={"ids": [a], "state": "visible"}).status_code == 200


# --- wykonawcy ------------------------------------------------------------------------------

@pytest.fixture()
def rap(admin, library):  # noqa: F811
    music = admin.app_settings.default_music_dir
    for title, artist in (("Raz", "2Pac"), ("Dwa", "Tupac"), ("Trzy", "2Pac feat. Ktoś"), ("Cztery", "Tupac Shakur")):
        ffmpeg("-y", "-i", str(library / "raw.mp3"), "-c", "copy", "-metadata", f"title={title}", "-metadata", f"artist={artist}", str(music / f"{title}.mp3"))
    admin.app.state.scanner.scan_blocking()
    return admin


def by_title(c):
    return {t["title"]: t["artist"] for t in tracks(c, limit=100)["items"] if t["title"] in ("Raz", "Dwa", "Trzy", "Cztery", "Pięć")}


def join(c, name, into, code=200):
    r = c.post(ARTISTS, json={"name": name, "into": into})
    assert r.status_code == code, r.text
    return r.json()


def test_artists_join_and_split(rap, library):  # noqa: F811
    ola, ewa = make_user(rap), make_user(rap, EWA)
    for who, name in ((ola, "2Pac"), (ewa, "2Pac"), (ewa, "Tupac")):
        assert who.put("/api/me/following", params={"artist": name}).status_code == 204
    before = dump(rap)
    r = join(rap, "2Pac", "Tupac")
    assert r["changed"] == 2 and r["items"] == [{"key": "2pac", "name": "2Pac", "into": "Tupac", "tracks": 2}]
    assert by_title(rap) == {"Raz": "Tupac", "Dwa": "Tupac", "Trzy": "Tupac feat. Ktoś", "Cztery": "Tupac Shakur"}
    assert {r["name"]: r["track_count"] for r in ola.get("/api/artists").json()["items"] if "pac" in r["name"].lower()} == {"Tupac": 3, "Tupac Shakur": 1}
    assert {(r["user_id"], r["artist"]) for r in query(rap, "SELECT user_id, artist FROM follows")} == {(ola.user["id"], "Tupac"), (ewa.user["id"], "Tupac")}
    assert tracks(ola, artist="2Pac")["total"] == 3             # stary adres wykonawcy
    # Nowy plik ze starą nazwą i ponowny skan
    ffmpeg("-y", "-i", str(library / "raw.mp3"), "-c", "copy", "-metadata", "title=Pięć", "-metadata", "artist=2PAC", str(rap.app_settings.default_music_dir / "Pięć.mp3"))
    rap.app.state.scanner.scan_blocking()
    assert by_title(rap)["Pięć"] == "Tupac"
    join(rap, "2Pac", "Tupac", code=409)
    join(rap, "Nie Ma Takiego", "Tupac", code=409)
    (rap.app_settings.default_music_dir / "Pięć.mp3").unlink()
    rap.app.state.scanner.scan_blocking()

    r = rap.delete(ARTISTS, params={"key": "2pac"})
    assert r.status_code == 200 and r.json() == {"items": []} and rap.delete(ARTISTS, params={"key": "2pac"}).status_code == 404
    assert {k: v for k, v in dump(rap).items() if v != before[k]} == {}


def test_joined_artists_join_another(rap):
    join(rap, "2Pac", "Tupac")
    join(rap, "Tupac", "Tupac Shakur")
    assert set(by_title(rap).values()) == {"Tupac Shakur", "Tupac Shakur feat. Ktoś"}
    assert rap.delete(ARTISTS, params={"key": "tupac"}).status_code == 200
    assert by_title(rap) == {"Raz": "Tupac Shakur", "Dwa": "Tupac", "Trzy": "Tupac Shakur feat. Ktoś", "Cztery": "Tupac Shakur"}


def test_downloaded_file_has_the_joined_artist(rap):
    join(rap, "2Pac", "Tupac")
    with conn_of(rap) as conn:
        row = conn.execute("SELECT * FROM tracks WHERE title = 'Raz'").fetchone()
        assert edits.for_download(conn, row, rap.app_settings.cover_edits).values["artist"] == "Tupac"
        assert edits.for_download(conn, conn.execute("SELECT * FROM tracks WHERE title = 'Dwa'").fetchone(), rap.app_settings.cover_edits) is None
        assert edits.in_file(conn, row)["artist"] == "2Pac"


def test_merged_copy_follows_its_artist_after_split(rap):
    ids = {r["title"]: r["id"] for r in query(rap, "SELECT id, title FROM tracks")}
    join(rap, "2Pac", "Tupac")
    merge(rap, ids["Dwa"], ids["Raz"])
    assert rap.delete(ARTISTS, params={"key": "2pac"}).status_code == 200
    assert rap.delete(f"{URL}/{ids['Raz']}").status_code == 204
    assert by_title(rap)["Raz"] == "2Pac"
    with conn_of(rap) as conn:
        assert merges.current(conn, ids["Raz"]) == ids["Raz"]
