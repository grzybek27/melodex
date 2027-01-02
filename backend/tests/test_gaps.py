"""Lista braków: liczenie, kolejka, podpowiedzi tylko z biblioteki, zapis zwykłymi poprawkami, pomijanie, włącznik."""
from __future__ import annotations

import shutil

import pytest

from melodex import db, gaps
from melodex.metadata import UNKNOWN_ARTIST
from melodex.text import fold, song_key
from test_accounts import admin, make_user, other, query  # noqa: F401 — fixtures
from test_api import by_title, client, library, tracks  # noqa: F401 — fixtures
from test_edits import ANNA, PEJA, covers, get, image, patch, put_cover, scan

URL = "/api/settings/gaps"
TEXT = "Pierwszy wers piosenki\nDrugi wers jest inny\nTrzeci kończy całość"


def run(c, sql, *args):
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        conn.execute(sql, args)


def counts(c):
    return c.get(URL).json()["counts"]


def ids(c, kind):
    r = c.get(f"{URL}/{kind}")
    assert r.status_code == 200, r.text
    return r.json()["ids"]


def one(c, kind, track_id):
    r = c.get(f"{URL}/{kind}/{track_id}")
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture()
def shop(admin, library):  # noqa: F811
    """`put(ścieżka, kolumny)` dokłada utwór o podanym opisie."""
    source = library / "music" / "Basshunter - Boten Anna (Official Video).mp3"
    music = admin.app_settings.default_music_dir

    def put(path, **columns):
        target = music / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(source, target)
        with open(target, "ab") as f:
            f.write(path.encode())           # każdy plik inny, więc skaner nie bierze go za przeniesiony
        scan(admin)
        track = query(admin, f"SELECT id FROM tracks WHERE path = '{target}'")[0][0]
        if "artist" in columns:
            columns |= {"main_artist": columns["artist"], "sort_artist": fold(columns["artist"])}
        if "title" in columns:
            columns |= {"sort_title": fold(columns["title"]), "song_key": song_key(columns["title"])}
        run(admin, f"UPDATE tracks SET {', '.join(f'{k} = ?' for k in columns)} WHERE id = ?", *columns.values(), track)
        return track
    admin.put_track = put
    return admin


def test_counts_queue_and_saving_by_ordinary_edits(shop):
    anna, flac = by_title(shop, ANNA)["id"], next(t["id"] for t in tracks(shop, limit=500)["items"] if t["has_cover"] and t["id"] != by_title(shop, PEJA)["id"])
    r = shop.get(URL).json()
    assert r["enabled"] and r["tracks"] == 4 and r["counts"] == {"cover": 2, "album": 3, "year": 3, "genre": 3, "lyrics": 4} and set(r["skipped"].values()) == {0}
    assert anna in ids(shop, "cover") and flac not in ids(shop, "cover") and {anna, flac} < set(ids(shop, "album"))
    assert one(shop, "year", anna)["missing"] and one(shop, "year", anna)["track"]["id"] == anna
    patch(shop, anna, album="Sing Along", year=2006, genre="Dance")
    put_cover(shop, anna, image())
    assert shop.put(f"/api/tracks/{anna}/lyrics", json={"text": TEXT}).status_code == 200
    assert counts(shop) == {"cover": 1, "album": 2, "year": 2, "genre": 2, "lyrics": 3}
    assert not any(one(shop, k, anna)["missing"] for k in gaps.KINDS)
    scan(shop)
    assert counts(shop)["year"] == 2 and get(shop, anna)["year"] == 2006


def test_decisions_and_junk(shop):
    peja, anna = by_title(shop, PEJA)["id"], by_title(shop, ANNA)["id"]
    for field, value in (("year", None), ("genre", ""), ("album", "")):
        patch(shop, peja, **{field: value})      # celowo puste: to nie brak
        assert peja not in ids(shop, field)
    run(shop, "UPDATE tracks SET album = 'Unknown Album' WHERE id = ?", anna)
    assert anna in ids(shop, "album")
    run(shop, "UPDATE tracks SET album = 'Prawdziwy' WHERE id = ?", anna)
    assert anna not in ids(shop, "album")
    run(shop, "INSERT INTO lyrics(track_id, text, source, updated_at) VALUES(?, '', 'asr', '2026-01-01T00:00:00Z')", anna)   # rozpoznawanie nie znalazło śpiewu
    assert anna not in ids(shop, "lyrics") and counts(shop)["lyrics"] == 3


def test_skips_are_per_kind(shop):
    anna = by_title(shop, ANNA)["id"]
    assert shop.post(f"{URL}/skips", json={"kind": "album", "id": anna}).status_code == 204
    assert shop.post(f"{URL}/skips", json={"kind": "album", "id": 10**9}).status_code == 204
    r = shop.get(URL).json()
    assert r["counts"]["album"] == 2 and r["skipped"] == {"cover": 0, "album": 1, "year": 0, "genre": 0, "lyrics": 0}
    assert anna not in ids(shop, "album") and anna in ids(shop, "year")
    assert shop.delete(f"{URL}/skips/year").status_code == 204 and counts(shop)["album"] == 2
    assert shop.delete(f"{URL}/skips/album").status_code == 204 and counts(shop)["album"] == 3
    patch(shop, anna, album="Coś")
    shop.post(f"{URL}/skips", json={"kind": "album", "id": anna})
    assert shop.get(URL).json()["skipped"]["album"] == 0      # nie brakuje, więc nie ma czego pomijać


def test_album_year_genre_hints(shop):
    put = shop.put_track
    a = put("Zespół/Dobra płyta (1998)/01 Raz.mp3", artist="Zespół", title="Raz", album="Dobra płyta", year=1998, genre="Pop")
    put("Zespół/Dobra płyta (1998)/02 Dwa.mp3", artist="Zespół", title="Dwa piosenki", album="Dobra płyta", year=1998, genre="Rock")
    put("Zespół/Inna/x.mp3", artist="Zespół", title="Zupełnie inny", album="Inna płyta", year=2001, genre="Rock")
    new = put("Zespół/Dobra płyta (1998)/03 Nowy.mp3", artist="Zespół", title="Nowy kawałek", album=None, year=None, genre=None)
    r = one(shop, "album", new)
    assert r["hints"][0] == {"value": "Dobra płyta", "why": "z tego samego folderu"} and [h["value"] for h in r["hints"]] == ["Dobra płyta", "Inna płyta"]
    assert sorted(r["known"]) == ["Dobra płyta", "Inna płyta"]
    assert one(shop, "year", new)["hints"] == [{"value": 1998, "why": "z nazwy folderu"}]
    assert one(shop, "genre", new)["hints"] == [{"value": "Rock", "why": "z innych utworów wykonawcy"}, {"value": "Pop", "why": "z innych utworów wykonawcy"}]
    patch(shop, new, album="dobra PŁYTA")
    assert one(shop, "year", new)["hints"][0] == {"value": 1998, "why": "z tego samego albumu"}
    # Inny plik tego samego utworu.
    twin = put("luzem/raz (Radio Edit).mp3", artist="Zespół", title="Nowy kawałek (Radio Edit)", album=None, year=None, genre=None)
    assert one(shop, "album", twin)["hints"][0]["value"] == "dobra PŁYTA"
    assert one(shop, "year", a)["missing"] is False
    # Cudzy utwór i nieznany wykonawca niczego nie podpowiadają.
    alone = put("rozne/plik.mp3", artist=UNKNOWN_ARTIST, title="Nowy kawałek", album=None, year=None, genre=None)
    assert [one(shop, k, alone)["hints"] for k in ("album", "year", "genre")] == [[], [], []]


def test_folder_name_as_album(shop):
    new = shop.put_track("Kapela/1987 - Początek/Jeden.mp3", artist="Kapela", title="Jeden jedyny", album=None, year=None)
    assert one(shop, "album", new)["hints"] == [{"value": "Początek", "why": "z nazwy folderu"}] and one(shop, "year", new)["hints"][0]["value"] == 1987


def test_cover_from_library(shop):
    a = shop.put_track("p/a.mp3", artist="Zespół", title="Pierwszy", album="Płyta")
    b = shop.put_track("p/b.mp3", artist="Zespół", title="Drugi", album="płyta")
    other_one = shop.put_track("p/c.mp3", artist="Inny", title="Trzeci", album="Płyta")
    assert one(shop, "cover", b)["from"] == []
    put_cover(shop, a, image(color=(0, 0, 220)))
    found = one(shop, "cover", b)["from"]
    assert [(x["id"], x["why"]) for x in found] == [(a, "ten sam album")] and shop.get(found[0]["cover_url"]).status_code == 200
    assert one(shop, "cover", other_one)["from"] == []
    assert shop.post(f"{URL}/cover", json={"id": b, "source": a}).json()["cover"]["edited"]
    assert len(covers(shop)) == 1 and get(shop, b)["has_cover"] and b not in ids(shop, "cover")      # jeden plik dla obu
    shop.delete(f"/api/tracks/{a}/cover")
    assert len(covers(shop)) == 1 and shop.get(get(shop, b)["cover_url"]).status_code == 200
    # Okładka z pliku staje się osobnym obrazem.
    peja = by_title(shop, PEJA)["id"]
    assert shop.post(f"{URL}/cover", json={"id": a, "source": peja}).status_code == 200 and len(covers(shop)) == 2
    assert shop.post(f"{URL}/cover", json={"id": 10**9, "source": peja}).status_code == 404 and len(covers(shop)) == 2
    assert shop.post(f"{URL}/cover", json={"id": a, "source": other_one}).status_code == 409


def test_lyrics_from_other_file(shop):
    a = shop.put_track("p/a.mp3", artist="Zespół", title="Ta piosenka")
    b = shop.put_track("p/b.mp3", artist="Zespół", title="Ta piosenka (Extended)")
    assert one(shop, "lyrics", b)["from"] == []
    assert shop.put(f"/api/tracks/{a}/lyrics", json={"text": TEXT}).status_code == 200
    assert [x["id"] for x in one(shop, "lyrics", b)["from"]] == [a]


def test_switch_validation_and_journal(shop):
    anna = by_title(shop, ANNA)["id"]
    for path in ("album/0", "nic", f"nic/{anna}"):
        assert shop.get(f"{URL}/{path}").status_code == 422
    assert shop.get(f"{URL}/album/{10**9}").status_code == 404
    assert shop.post(f"{URL}/skips", json={"kind": "nic", "id": anna}).status_code == 422
    assert shop.put(URL, json={"enabled": False}).json() == {"enabled": False} and shop.get(URL).json() == {"enabled": False}
    assert shop.get(f"{URL}/album").status_code == 409 and shop.get(f"{URL}/album/{anna}").status_code == 409
    assert shop.post(f"{URL}/cover", json={"id": anna, "source": anna}).status_code == 409
    patch(shop, anna, year=2006)        # zwykłe poprawianie działa dalej
    shop.put(URL, json={"enabled": True})
    peja = by_title(shop, PEJA)["id"]
    shop.post(f"{URL}/cover", json={"id": anna, "source": peja})
    last = shop.get("/api/settings/journal").json()["items"][:2]
    assert last[0]["text"] == "Zmieniono okładkę" and ANNA in last[0]["target"] and (last[1]["text"], last[1]["detail"]) == ("Lista braków", "włączono")


def test_hidden_copies_are_not_counted(shop):
    a = shop.put_track("p/a.mp3", artist="Zespół", title="Ten utwór", album=None)
    b = shop.put_track("p/b.mp3", artist="Zespół", title="Ten utwór", album=None)
    before = counts(shop)["album"]
    assert shop.post("/api/settings/merges", json={"keep": a, "copies": [b]}).status_code == 200
    assert counts(shop)["album"] == before - 1 and b not in ids(shop, "album")
