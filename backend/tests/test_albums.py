"""Porządek w albumach: trafność, zatwierdzanie, cofanie, „to nie pomyłka”, porównywanie okładek w tle."""
from __future__ import annotations

import io
import shutil
import time

import pytest
from PIL import Image, ImageDraw

from melodex import albums, db
from melodex.metadata import UNKNOWN_ARTIST
from melodex.text import fold, song_key
from test_accounts import admin, make_user, other, query  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_edits import covers, get, put_cover, scan

URL = "/api/settings/albums"


# --- reguły -------------------------------------------------------------------------------

def rows(*items):
    """(wykonawca, album[, numer[, plik[, tytuł]]]) -> wiersze jak z albums._rows()."""
    out = []
    for i, (artist, album, *rest) in enumerate(items, 1):
        no, path, title = (*rest, None, None, None)[:3]
        path, title = path or f"/m/{fold(artist)}/plik{chr(96 + i % 26)}{i}.mp3", title or f"Utwor numer {chr(96 + i)}"
        folder, who = path.rsplit("/", 1)[0], fold(artist)
        out.append({"id": i, "title": title, "artist": artist, "main_artist": artist, "album": album, "track_no": no, "path": path, "song_key": song_key(title), "has_cover": 1,
                    "cover_edit": None, "mtime": 1.0, "key": albums.key(album), "folder": folder, "node": (f"?{folder}" if artist == UNKNOWN_ARTIST else who, albums._tight(albums.key(album)))})
    return out


def spelling(*items):
    return [(i["album"], i["sure"], [n["name"] for n in i["names"]]) for i in albums._spelling(albums._albums(rows(*items)))]


@pytest.mark.parametrize("name,expected", [("Sing Along!", "sing along"), ("SING  ALONG", "sing along"), ("Życie", "zycie"), ("÷", "÷"), ("---", ""), ("Unknown Album", ""), ("www.mp3.pl", ""), (None, "")])
def test_key(name, expected):
    assert albums.key(name) == expected


@pytest.mark.parametrize("a,b,same", [
    ("sing along", "sing allong", True), ("dobra plyta", "dobar plyta", True), ("the best of zespol", "the bset fo zespol", True),
    ("greatest hits 1", "greatest hits 2", False), ("greatest hits", "greatest hits 2", False), ("przeboje ii", "przeboje iii", False), ("skladanka a", "skladanka b", False),
    ("live", "life", False), ("sing along", "sing along", False), ("lato 2012", "lato 2013", False), ("zima", "lato i zima", False),
])
def test_typo(a, b, same):
    assert albums.typo(a, b) is same


def test_spelling_of_one_album():
    assert spelling(("Akcent", "Dobra Płyta"), ("Akcent", "DOBRA PLYTA"), ("akcent", "Dobra Płyta"), ("Akcent", "Inna")) == [("Dobra Płyta", True, ["Dobra Płyta", "DOBRA PLYTA"])]
    assert spelling(("Akcent", "Hands Up"), ("Akcent", "HandsUp!")) == [("Hands Up", True, ["Hands Up", "HandsUp!"])]
    assert spelling(("Akcent", "Dobra Płyta"), ("Akcent", "Dobra Płytta")) [0][1] is False            # literówka: tylko do sprawdzenia
    assert spelling(("Akcent", "Hity 1"), ("Akcent", "Hity 2"), ("Akcent", "Dobra Płyta"), ("Akcent", "Dobra Płyta")) == []


def test_same_title_of_different_artists_is_not_one_album():
    assert spelling(("Akcent", "Greatest Hits"), ("Boys", "GREATEST HITS"), ("Mig", "Greatest hits")) == []
    flat = [(a, n, None, f"/m/{a}.mp3") for a, n in (("Akcent", "Greatest Hits"), ("Boys", "GREATEST HITS"), ("Mig", "Przeboje"), ("Weekend", "Greatest hits"))]
    assert spelling(*flat) == []       # wspólny folder z różnymi albumami niczego nie znaczy
    assert spelling(*[(UNKNOWN_ARTIST, n, None, f"/m/{i}/x.mp3") for i, n in enumerate(("Hity", "HITY"))]) == []


def test_compilation_in_its_own_folder_is_only_a_suspicion():
    one = [(a, n, None, f"/m/Lato/{a}.mp3") for a, n in (("Akcent", "Lato w Mieście"), ("Boys", "Lato W Mieście"), ("Mig", "Lato w Mieście"))]
    assert spelling(*one) == [("Lato w Mieście", False, ["Lato w Mieście", "Lato W Mieście"])]


def numbers(*items):
    return [(i["repeated"], i["missing"], i["suggested"], i["sure"]) for i in albums._numbers(albums._albums(rows(*items)))]


def test_numbers():
    A = "Akcent", "Płyta"
    assert numbers((*A, 1), (*A, 2), (*A, 3)) == [] and numbers((*A, 7), (*A, 12)) == []              # dwa utwory z płyty to nie luka
    assert numbers((*A, 1), (*A, 2), (*A, 4)) == [([], [3], {}, False)]
    assert numbers((*A, 1), (*A, 2), (*A, 2)) == [([2], [], {}, False)]
    assert numbers((*A, 1), (*A, 2, None, "To samo"), (*A, 2, None, "To samo (Radio Edit)")) == []    # dwa pliki jednego utworu
    assert numbers((*A, 1, "/m/p/01 Raz.mp3"), (*A, None, "/m/p/02 - Dwa.mp3")) == [([], [], {2: 2}, True)]
    assert numbers((*A, None, "/m/p/Raz.mp3"), (*A, None, "/m/p/Dwa.mp3")) == []                      # żadnych numerów i skąd ich wziąć
    assert numbers(*[(*A, None, f"/m/p/{i} Utwór.mp3") for i in (9, 10, 11)]) == [([], [], {1: 9, 2: 10, 3: 11}, True)]
    assert numbers((*A, None, "/m/p/50 Cent.mp3"), (*A, 1, "/m/p/Raz.mp3"), (*A, 2, "/m/p/Dwa.mp3"))[0][2] == {}
    two = [(*A, n, f"/m/p/CD{d}/{n}.mp3") for d in (1, 2) for n in (1, 2, 3)]
    assert numbers(*two) == [] and numbers(*[(*A, n, f"/m/p/{d}{n}x.mp3") for d in "ab" for n in (1, 2, 3, 4)]) == []   # dwie płyty


def picture(seed, size=300, quality=90):
    im = Image.new("RGB", (size, size), [(200, 40, 40), (30, 60, 200), (20, 20, 20), (240, 240, 240)][seed])
    d = ImageDraw.Draw(im)
    d.ellipse([size * x // 10 for x in ((1, 1, 6, 6), (4, 3, 9, 9), (2, 5, 5, 8), (5, 1, 8, 9))[seed]], fill=[(250, 250, 0), (255, 255, 255), (120, 0, 0), (0, 0, 0)][seed])
    out = io.BytesIO()
    im.save(out, "JPEG", quality=quality)
    return out.getvalue()


def test_same_picture_in_other_size_is_the_same_cover():
    data = rows(*[("Akcent", "Płyta")] * 5)
    marks = {1: albums.mark_of(picture(0)), 2: albums.mark_of(picture(0, 900, 60)), 3: albums.mark_of(picture(1)), 4: albums.mark_of(picture(0, 120, 40)), 5: albums.mark_of(picture(2))}
    assert [[r["id"] for r in g] for g in albums._clusters(data, marks)] == [[1, 2, 4], [3], [5]]
    assert albums.mark_of(b"nie obraz") is None and albums.mark_of(None) is None


def test_fast_on_big_library():
    data = rows(*[(f"Zespół {i % 901}", f"Płyta numer {i % 2003} {'x' * (i % 3)}", i % 15 + 1) for i in range(20000)])
    start = time.perf_counter()
    groups = albums._albums(data)
    albums._spelling(groups), albums._numbers(groups)
    assert time.perf_counter() - start < 6


# --- API ------------------------------------------------------------------------------------

@pytest.fixture()
def shop(admin, library):  # noqa: F811
    source, music = library / "music" / "Basshunter - Boten Anna (Official Video).mp3", admin.app_settings.default_music_dir

    def put(*items):
        """(folder, wykonawca, tytuł, album, numer) -> id utworów."""
        targets = []
        for folder, artist, title, album, no in items:
            target = music / folder / f"{title}.mp3"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(source, target)
            with open(target, "ab") as f:
                f.write(str(target).encode())
            targets.append((target, artist, title, album, no))
        scan(admin)
        out = []
        with db.closing(db.connect(admin.app_settings.db_path)) as conn:
            for target, artist, title, album, no in targets:
                track = conn.execute("SELECT id FROM tracks WHERE path = ?", (str(target),)).fetchone()[0]
                conn.execute("UPDATE tracks SET artist = ?, main_artist = ?, sort_artist = ?, title = ?, sort_title = ?, song_key = ?, album = ?, track_no = ? WHERE id = ?",
                             (artist, artist, fold(artist), title, fold(title), song_key(title), album, no, track))
                out.append(track)
        return out
    admin.put_tracks = put
    return admin


def listed(c, **params):
    r = c.get(URL, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def fix(c, code=200, **body):
    r = c.post(URL, json={"items": [body]})
    assert r.status_code == code, r.text
    return r.json()


def compare(c):
    assert c.post(f"{URL}/compare").status_code == 202
    for _ in range(200):
        state = c.get(f"{URL}/compare").json()
        if not state["running"]:
            return state
        time.sleep(0.05)
    raise AssertionError(state)


def test_spelling_fix_undo_and_skip(shop):
    a, b, c = shop.put_tracks(("p", "Akcent", "Pierwszy utwór", "Dobra Płyta", 1), ("p", "Akcent", "Drugi utwór", "Dobra Płyta", 2), ("p", "Akcent", "Trzeci utwór", "dobra plyta", 3))
    r = listed(shop)
    assert r["enabled"] and {k: v["total"] for k, v in r["counts"].items()} == {"spelling": 1, "covers": 0, "numbers": 0} and r["last"] is None
    item = r["items"][0]
    assert item["album"] == "Dobra Płyta" and item["sure"] and item["artists"] == ["Akcent"] and item["total"] == 3 and {t["id"] for t in item["tracks"]} == {a, b, c}
    assert item["names"] == [{"name": "Dobra Płyta", "count": 2}, {"name": "dobra plyta", "count": 1}]
    assert listed(shop, kind="numbers")["items"] == []
    done = fix(shop, id=item["id"], name=" Dobra   Płyta ")
    assert (done["changed"], done["stale"]) == (1, 0) and get(shop, c)["album"] == "Dobra Płyta"
    assert fix(shop, id=item["id"], name="Dobra Płyta") == {"changed": 0, "stale": 1, "undo": None}      # już poprawione
    last = listed(shop)
    assert last["total"] == 0 and last["last"]["id"] == done["undo"] and last["last"]["tracks"] == 1
    assert shop.post(f"{URL}/undo", json={"id": done["undo"]}).json() == {"restored": 1, "skipped": 0} and get(shop, c)["album"] == "dobra plyta"
    assert shop.post(f"{URL}/undo", json={"id": done["undo"]}).status_code == 409
    assert shop.post(f"{URL}/skips", json={"ids": [item["id"]]}).status_code == 204
    r = listed(shop)
    assert r["total"] == 0 and r["skipped"] == 1
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        conn.execute("UPDATE tracks SET album = 'DOBRA PŁYTA' WHERE id = ?", (b,))
    assert listed(shop)["total"] == 1       # to już coś innego niż to, co odrzucono
    assert shop.delete(f"{URL}/skips").status_code == 204


def test_numbers_fix_reaches_download_and_survives_scan(shop):
    a, b, c = shop.put_tracks(("p", "Akcent", "Pierwszy utwór", "Płyta", 1), ("p", "Akcent", "Drugi utwór", "Płyta", 1), ("p", "Akcent", "Trzeci utwór", "Płyta", None))
    item = listed(shop, kind="numbers")["items"][0]
    assert item["repeated"] == [1] and item["missing"] == [] and item["suggested"] == {} and not item["sure"]
    done = fix(shop, id=item["id"], numbers={str(a): 1, str(b): 2, str(c): 3})
    assert done["changed"] == 2 and [get(shop, i)["track_no"] for i in (a, b, c)] == [1, 2, 3] and listed(shop)["total"] == 0
    edits = shop.get(f"/api/tracks/{b}/edits").json()["fields"]["track_no"]
    assert edits["value"] == 2 and edits["edited"]
    import mutagen
    data = shop.get(f"/api/tracks/{b}/download").content
    assert mutagen.File(io.BytesIO(data), easy=True)["tracknumber"] == ["2"]
    scan(shop)
    assert get(shop, b)["track_no"] == 2
    assert shop.post(f"{URL}/undo", json={"id": done["undo"]}).json() == {"restored": 2, "skipped": 0} and get(shop, c)["track_no"] is None
    assert shop.patch(f"/api/tracks/{b}/edits", json={"track_no": 5}).json()["fields"]["track_no"]["value"] == 5 and get(shop, b)["track_no"] == 5
    assert shop.patch(f"/api/tracks/{b}/edits", json={"track_no": 0}).status_code == 422
    assert not shop.patch(f"/api/tracks/{b}/edits", json={"reset": ["track_no"]}).json()["fields"]["track_no"]["edited"]


def test_covers_compare_fix_and_undo(shop):
    ids = shop.put_tracks(*[("p", "Akcent", f"Utwór {x}", "Płyta", i) for i, x in enumerate(("pierwszy", "drugi", "trzeci", "czwarty", "piąty"), 1)])
    for i, p in zip(ids, (picture(0), picture(0, 800), picture(0, 500, 70), picture(1))):
        put_cover(shop, i, p)
    state = listed(shop)["compare"]
    assert state == {"running": False, "done": 0, "total": 0, "waiting": 4, "failed": 0} and listed(shop)["total"] == 0
    assert compare(shop)["waiting"] == 0
    item = listed(shop, kind="covers")["items"][0]
    assert [x["count"] for x in item["covers"]] == [3, 1] and item["bare"] == 1 and item["sure"] and item["covers"][1]["track_id"] == ids[3]
    before = covers(shop)
    done = fix(shop, id=item["id"], track_id=ids[1])
    assert done["changed"] == 2 and get(shop, ids[4])["has_cover"] and covers(shop) == before      # stara okładka czeka na cofnięcie
    assert listed(shop, kind="covers")["total"] == 0 and compare(shop)["waiting"] == 0 and listed(shop, kind="covers")["total"] == 0
    shop.app.state.sweep_covers()
    assert covers(shop) == before
    assert shop.post(f"{URL}/undo", json={"id": done["undo"]}).json() == {"restored": 2, "skipped": 0} and not get(shop, ids[4])["has_cover"]
    compare(shop)
    again = listed(shop, kind="covers")["items"][0]
    assert again["id"] == item["id"] and covers(shop) == before
    assert fix(shop, id=item["id"], track_id=ids[4], code=409)       # ten utwór nie ma okładki
    assert fix(shop, id=item["id"], track_id=ids[3])["changed"] == 4


def test_new_covers_are_compared_after_scan(shop):
    a, b = shop.put_tracks(("p", "Akcent", "Pierwszy utwór", "Płyta", 1), ("p", "Akcent", "Drugi utwór", "Płyta", 2))
    compare(shop)
    put_cover(shop, a, picture(0)), put_cover(shop, b, picture(1))
    shop.app.state.scanner.after_scan()
    for _ in range(100):
        if listed(shop, kind="covers")["total"]:
            break
        time.sleep(0.05)
    assert listed(shop, kind="covers")["total"] == 1
    assert shop.delete(f"{URL}/compare").json()["running"] is False
    put_cover(shop, b, picture(2))
    shop.app.state.scanner.after_scan()
    time.sleep(0.3)
    assert listed(shop)["compare"]["waiting"] == 1       # po „Przerwij” nic nie rusza samo


def test_missing_file_is_not_taken_for_missing_cover(shop):
    peja = next(t for t in tracks(shop, limit=500)["items"] if t["has_cover"])
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        conn.execute("UPDATE tracks SET album = 'Jeden', artist = 'X', main_artist = 'X', has_cover = 1, path = path || '.nie-ma'")
    assert peja and compare(shop)["failed"] == 3 and len(query(shop, "SELECT * FROM cover_marks")) == 1      # obraz cover.jpg z folderu dalej jest


def test_validation_switch_and_journal(shop):
    shop.put_tracks(("p", "Akcent", "Pierwszy utwór", "Dobra Płyta", 1), ("p", "Akcent", "Drugi utwór", "dobra plyta", 2))
    mark = listed(shop)["items"][0]["id"]
    for body in ({}, {"name": " "}, {"name": "a", "track_id": 1}, {"numbers": {"1": 0}}, {"numbers": {"1": "x"}}, {"name": "x" * 301}):
        fix(shop, 422, id=mark, **body)
    assert shop.post(URL, json={"items": [{"id": "krótkie", "name": "a"}]}).status_code == 422
    assert fix(shop, id=mark, numbers={"1": 5})["stale"] == 1 and fix(shop, id="0" * 40, name="a")["stale"] == 1
    fix(shop, id=mark, name="Dobra Płyta")
    entry = shop.get("/api/settings/journal").json()["items"][0]
    assert (entry["text"], entry["target"]) == ("Porządek w albumach", "1 album")
    assert shop.put(URL, json={"enabled": False}).json() == {"enabled": False} and shop.get(URL).json() == {"enabled": False}
    assert fix(shop, 409, id=mark, name="a") and shop.post(f"{URL}/compare").status_code == 409
    for who in (other(shop), make_user(shop)):
        assert who.get(URL).status_code in (401, 403)
