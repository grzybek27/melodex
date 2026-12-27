"""Jeden wykonawca mimo różnej pisowni: scalanie po skanie, wycofanie, poprawki administratora, obserwowani i stare adresy."""
from __future__ import annotations

import sqlite3
import unicodedata

import pytest

from melodex import artists, db, edits
from test_accounts import admin, make_user, query  # noqa: F401 — fixtures
from test_api import client, ffmpeg, library, tracks  # noqa: F401 — fixtures
from test_edits import found, get, patch, scan

PLAIN, POLISH = "Andrzej Rybinski", "Andrzej Rybiński"


@pytest.fixture()
def add(admin, library):  # noqa: F811
    """add(plik, wykonawca): nowy utwór w bibliotece, bez skanu."""
    music = admin.app_settings.default_music_dir

    def add(name, artist):
        ffmpeg("-y", "-i", str(library / "raw.mp3"), "-c", "copy", "-metadata", f"title={name}", "-metadata", f"artist={artist}", str(music / f"{name}.mp3"))
        return music / f"{name}.mp3"
    return add


def spelled(c):
    return {t["title"]: t["artist"] for t in tracks(c, limit=100)["items"] if "ybi" in t["artist"].lower()}


def names(c):
    return {a["name"]: a["track_count"] for a in c.get("/api/artists").json()["items"] if "ybi" in a["name"].lower()}


def tid(c, title):
    return next(t["id"] for t in tracks(c, limit=100)["items"] if t["title"] == title)


def test_polish_letters_make_one_artist(admin, add):
    before = admin.get("/api/stats").json()["artists"]
    first, *_ = add("Raz", PLAIN), add("Dwa", PLAIN), add("Trzy", POLISH), add("Cztery", f"{PLAIN} feat. Ktoś"), add("Pięć", "ANDRZEJ RYBINSKI")
    add("Obcy", "Andrzej Rybicki")
    raw = first.read_bytes()
    scan(admin)
    assert names(admin) == {POLISH: 5, "Andrzej Rybicki": 1} and admin.get("/api/stats").json()["artists"] == before + 2
    assert spelled(admin) == {"Raz": POLISH, "Dwa": POLISH, "Trzy": POLISH, "Cztery": f"{POLISH} feat. Ktoś", "Pięć": POLISH, "Obcy": "Andrzej Rybicki"}
    assert first.read_bytes() == raw                                           # plik zostaje, jaki był
    assert len(found(admin, "rybinski")) == len(found(admin, "rybiński")) == 5
    for name in (PLAIN, POLISH, "andrzej rybinski"):                           # stare adresy i zakładki
        assert tracks(admin, artist=name)["total"] == 5, name
    assert tracks(admin, artist="Andrzej")["total"] == 0
    assert scan(admin) == (0, 0, 0) and names(admin)[POLISH] == 5
    with db.closing(db.connect(admin.app_settings.db_path)) as conn, db.transaction(conn):
        assert artists.unify(conn) == 0                                        # drugi raz nie ma nic do zrobienia


def test_spelling_returns_when_the_reason_is_gone(admin, add):
    add("Raz", PLAIN)
    scan(admin)
    assert names(admin) == {PLAIN: 1}
    polish = add("Trzy", POLISH)
    scan(admin)
    assert names(admin) == {POLISH: 2}
    polish.unlink()
    scan(admin)
    assert names(admin) == {PLAIN: 1} and query(admin, "SELECT own_artist FROM tracks WHERE title = 'Raz'")[0]["own_artist"] is None


def test_same_letters_written_in_two_ways(admin, add):
    add("Raz", unicodedata.normalize("NFD", POLISH)), add("Dwa", POLISH)
    scan(admin)
    assert names(admin) == {POLISH: 2}


def test_admin_spelling_wins_and_can_be_undone(admin, add):
    add("Raz", PLAIN), add("Dwa", POLISH)
    scan(admin)
    one = tid(admin, "Raz")
    field = admin.get(f"/api/tracks/{one}/edits").json()["fields"]["artist"]
    assert field == {"value": POLISH, "file": PLAIN, "edited": False}
    patch(admin, one, artist="Andrzej RYBINSKI")
    assert set(spelled(admin).values()) == {"Andrzej RYBINSKI"}
    scan(admin)
    assert set(spelled(admin).values()) == {"Andrzej RYBINSKI"}
    patch(admin, one, reset=["artist"])
    assert set(spelled(admin).values()) == {POLISH}
    patch(admin, one, artist="Ktoś Inny")
    assert get(admin, one)["artist"] == "Ktoś Inny" and names(admin) == {POLISH: 1}
    patch(admin, one, reset=["artist"])
    assert names(admin) == {POLISH: 2} and query(admin, "SELECT COUNT(*) AS n FROM track_edits")[0]["n"] == 0


def test_followers_move_to_the_common_name(admin, add):
    add("Raz", PLAIN)
    scan(admin)
    ola = make_user(admin)
    assert ola.put("/api/me/following", params={"artist": PLAIN}).status_code in (200, 204) or ola.put("/api/me/following", json={"artist": PLAIN}).status_code in (200, 204)
    add("Dwa", POLISH)
    scan(admin)
    assert [r["artist"] for r in query(admin, "SELECT artist FROM follows")] == [POLISH]


def test_update_merges_without_scan(admin, add):
    add("Raz", PLAIN), add("Dwa", POLISH)
    scan(admin)
    path = admin.app_settings.db_path
    with db.closing(sqlite3.connect(path)) as conn:                            # baza sprzed tej wersji
        conn.executescript(f"UPDATE tracks SET artist = '{PLAIN}', main_artist = '{PLAIN}' WHERE title = 'Raz'; ALTER TABLE tracks DROP COLUMN own_artist; PRAGMA user_version = 14;")
    db.init(path)
    db.init(path)
    assert names(admin) == {POLISH: 2} and [r["own_artist"] for r in query(admin, "SELECT own_artist FROM tracks WHERE title = 'Raz'")] == [PLAIN]


def test_different_people_stay_apart(admin, add):
    add("Raz", "Kat"), add("Dwa", "Kate"), add("Trzy", "Kat & Roman")
    scan(admin)
    assert {"Kat", "Kate", "Kat & Roman"} <= {a["name"] for a in admin.get("/api/artists").json()["items"]}


def test_bulk_edit_and_undo_with_common_spelling(admin, add):
    for name, artist in (("Raz", PLAIN), ("Dwa", POLISH), ("Trzy", "Ktoś")):
        add(name, artist)
    scan(admin)
    before = query(admin, "SELECT id, artist, main_artist, own_artist FROM tracks ORDER BY id")
    ids = [tid(admin, "Raz"), tid(admin, "Trzy")]
    done = admin.post("/api/edits", json={"ids": ids, "artist": "Andrzej RYBINSKI"}).json()
    assert done["changed"] == 2 and names(admin) == {"Andrzej RYBINSKI": 3}      # trzeci utwór dostał pisownię administratora
    assert admin.post("/api/edits/undo", json={"id": done["undo"]}).json() == {"restored": 2, "skipped": 0}
    assert [tuple(r) for r in query(admin, "SELECT id, artist, main_artist, own_artist FROM tracks ORDER BY id")] == [tuple(r) for r in before]


def test_file_on_disk_keeps_its_own_spelling(admin, add):
    add("Raz", PLAIN), add("Dwa", POLISH)
    scan(admin)
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        row = conn.execute("SELECT * FROM tracks WHERE title = 'Raz'").fetchone()
        assert row["artist"] == POLISH and edits.in_file(conn, row)["artist"] == PLAIN
