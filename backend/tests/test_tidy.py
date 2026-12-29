"""Porządki w opisach: trafność reguł, zatwierdzanie po jednym i wiele naraz, cofanie, odrzucanie."""
from __future__ import annotations

import shutil

import pytest

from melodex import db, tidy
from melodex.metadata import UNKNOWN_ARTIST as NONE
from test_accounts import admin, make_user, other, query  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_edits import patch, scan

LIB = [("Akcent", "Przekorny los"), ("Akcent", "Życie to są chwile"), ("Akcent", "Królowa Nocy"), ("Akcent", "Granica"), ("Rick Astley", "Together Forever"),
       ("Rick Astley", "Whenever You Need Somebody"), ("Zero", "Inny"), ("Opera", "Magiczny flet")]


def suggest(*rows, edited=()):
    """Propozycje dla `rows` (wykonawca, tytuł) w bibliotece LIB: [(rodzaj, pewne, wykonawca, tytuł)]."""
    data = [{"id": i, "artist": a, "main_artist": None if a == NONE else a, "title": t, "edited": i in edited} for i, (a, t) in enumerate([*rows, *LIB])]
    found = {s.track_id: tuple(s)[1:] for s in tidy.suggest(data)}
    assert all(i < len(rows) for i in found), found   # dobre opisy zostają w spokoju
    return [found.get(i) for i in range(len(rows))]


@pytest.mark.parametrize("title,expected", [
    ("Akcent Granica", (True, "Akcent", "Granica")),
    ("akcent - Krolowa nocy", (True, "Akcent", "Królowa Nocy")),        # pisownia z utworu, który już jest
    ("Akcent Kylie", (True, "Akcent", "Kylie")),
    ("Rick Astley Never Gonna Give You Up", (True, "Rick Astley", "Never Gonna Give You Up")),
    ("Rick Astley (Live) Official Video", None), ("Zero Bania u Cygana", (False, "Zero", "Bania u Cygana")),   # jeden utwór to za mało na pewność
    ("Opera Amsterdam", (False, "Opera", "Amsterdam")),
    ("Magiczny flet", (False, "Opera", "Magiczny flet")),               # ten sam tytuł u jednego wykonawcy
    ("Akcent", None), ("Akcent & Boys Razem", None), ("Akcent feat. Boys Razem", None), ("Akcentowany refren", None), ("Coś zupełnie innego", None), ("!!!", None),
])
def test_artist_from_title(title, expected):
    got = suggest((NONE, title))[0]
    if title.startswith("Rick Astley (Live)"):
        assert got[0] == "unknown" and got[3] == "(Live)"
    else:
        assert got == (expected and ("unknown", *expected))


def test_swapped():
    # Poprawny zapis też jest w bibliotece, więc wiadomo, kto jest wykonawcą.
    assert suggest(("Zycie to sa chwile", "Akcent")) == [("swapped", True, "Akcent", "Życie to są chwile")]
    # Bez niego to tylko podejrzenie.
    assert suggest(("Wolność", "Akcent")) == [("swapped", False, "Akcent", "Wolność")]
    assert suggest(("Boys/Weekend/Mig", "Akcent"), ("Wolność", "Zero"), ("Akcent", "Akcent"), ("Rick Astley", "Akcent")) == [None] * 4
    # Remis: do wyboru oba zapisy, chyba że jeden zgubił polskie znaki albo jest częstszy.
    assert suggest(("Cypis", "Impra Jest Tu"), ("Impra Jest Tu", "Cypis")) == [("swapped", False, "Impra Jest Tu", "Cypis"), ("swapped", False, "Cypis", "Impra Jest Tu")]
    assert suggest(("Monika", "Kto się urodził"), ("Kto sie urodzil", "Monika")) == [None, ("swapped", False, "Monika", "Kto się urodził")]
    assert suggest(("Qbik", "Pory Roku"), ("Qbik", "Pory roku"), ("Pory Roku", "Qbik")) == [None, None, ("swapped", False, "Qbik", "Pory Roku")]


@pytest.mark.parametrize("title,expected", [
    ("Golden Official Lyric Video | Demon Hunters | Sony", (True, "Golden")), ("RS7 (prod. X) Official BOA Video feat. Quebo", (True, "RS7 (prod. X) feat. Quebo")),
    ("In My Cabana.mp3", (True, "In My Cabana")), ("La Cintura (320 kbps) (", (True, "La Cintura")), ("Dogs Out (Original version) Full HD 1080p", (True, "Dogs Out (Original version)")),
    ("Ktoś – Róże", (True, "Róże")), ("Za Krokiem Krok TEKST", (False, "Za Krokiem Krok")), ("Gustaw TEKST PIOSENKI", (False, "Gustaw")), ("Lato Audio)", (False, "Lato")),
    ("Tekst", None), ("Official Girl", None), ("Video Killed the Radio Star", None), ("Ktoś", None), ("Song (Remix) [Extended]", None), ("Mr. T.", None), ("99 Luftballons", None),
])
def test_leftovers(title, expected):
    assert suggest(("Ktoś", title)) == [expected and ("leftover", expected[0], "Ktoś", expected[1])]


def test_edited_tracks_teach_but_are_left_alone():
    assert suggest((NONE, "Akcent Granica"), edited={0}) == [None]
    assert suggest(("Nowy", "Raz"), ("Nowy", "Dwa"), (NONE, "Nowy Raz"), edited={0, 1})[2] == ("unknown", True, "Nowy", "Raz")


def test_fast_on_big_library():
    import time
    rows = [{"id": i, "artist": NONE if i % 4 == 0 else f"Zespół {i % 901}", "main_artist": None if i % 4 == 0 else f"Zespół {i % 901}", "title": f"Zespół {i % 901} Piosenka {i}", "edited": 0} for i in range(20000)]
    start = time.perf_counter()
    assert len(tidy.suggest(rows)) > 4000
    assert time.perf_counter() - start < 5


# --- API --------------------------------------------------------------------------------

@pytest.fixture()
def shop(admin, library):  # noqa: F811
    """Trzy zwykłe utwory Akcentu, jeden bez wykonawcy, jeden zamieniony i jeden z dopiskiem."""
    music = admin.app_settings.db_path.parent.parent / "music"
    music = music if music.is_dir() else next(p for p in admin.app_settings.db_path.parents if (p / "music").is_dir()) / "music"
    source = library / "music" / "Basshunter - Boten Anna (Official Video).mp3"
    names = [("Akcent", "Granica"), ("Akcent", "Życie to są chwile"), ("Akcent", "Królowa Nocy"), ("Akcent", "Kylie"), (NONE, "Akcent Krolowa Nocy"), ("Zycie to sa chwile", "Akcent"), ("Ktoś", "Róże.mp3")]
    for i in range(len(names)):
        shutil.copy(source, music / f"Plik{i} - Tytul{i}.mp3")
    scan(admin)
    with db.closing(db.connect(admin.app_settings.db_path)) as conn, db.transaction(conn):
        from melodex.text import fold, main_artist
        for i, (artist, title) in enumerate(names):
            conn.execute("UPDATE tracks SET artist = ?, sort_artist = ?, main_artist = ?, title = ?, sort_title = ? WHERE title = ?",
                         (artist, fold(artist), None if artist == NONE else main_artist(artist), title, fold(title), f"Tytul{i}"))
    return admin


def listed(c, **params):
    r = c.get("/api/settings/tidy", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def pick(*items):
    return {"items": [{k: i[k] for k in ("id", "old", "new")} for i in items]}


def names(c):
    return {t["id"]: (t["artist"], t["title"]) for t in tracks(c, limit=500)["items"]}


def test_list(shop):
    r = listed(shop)
    assert {k: v["total"] for k, v in r["counts"].items()} == {"unknown": 1, "swapped": 1, "leftover": 1} and r["total"] == 3 and r["skipped"] == 0 and r["last"] is None
    assert [i["new"] for i in r["items"]] == [{"artist": "Akcent", "title": "Królowa Nocy"}, {"artist": "Akcent", "title": "Życie to są chwile"}, {"artist": "Ktoś", "title": "Róże"}]
    assert [i["kind"] for i in listed(shop, kind="swapped")["items"]] == ["swapped"]
    assert [i["id"] for i in listed(shop, limit=1, offset=1)["items"]] == [r["items"][1]["id"]]
    assert shop.get("/api/settings/tidy?kind=nic").status_code == 422


def test_approve_and_undo(shop):
    before = names(shop)
    items = listed(shop)["items"]
    first = shop.post("/api/settings/tidy", json=pick(items[0])).json()
    rest = shop.post("/api/settings/tidy", json=pick(*items[1:], items[1])).json()
    assert (first["changed"], first["stale"], rest["changed"], rest["stale"]) == (1, 0, 2, 0)
    now = names(shop)
    assert all(now[i["id"]] == (i["new"]["artist"], i["new"]["title"]) for i in items)
    r = listed(shop)
    assert r["total"] == 0 and r["last"]["id"] == rest["undo"] and r["last"]["tracks"] == 2
    assert shop.get("/api/settings/edits").json()["total"] == 3       # zwykłe poprawki, widoczne na wspólnej liście
    assert items[0]["id"] in [t["id"] for t in tracks(shop, artist="Akcent")["items"]] and items[0]["id"] in [t["id"] for t in tracks(shop, q="akcent krolowa")["items"]]
    scan(shop)
    assert names(shop)[items[0]["id"]] == ("Akcent", "Królowa Nocy")
    # Starsze zatwierdzenie da się cofnąć mimo nowszego.
    assert shop.post("/api/settings/tidy/undo", json={"id": first["undo"]}).json() == {"restored": 1, "skipped": 0}
    assert names(shop)[items[0]["id"]] == before[items[0]["id"]] and listed(shop)["last"]["id"] == rest["undo"]
    assert shop.post("/api/settings/tidy/undo", json={"id": rest["undo"]}).json() == {"restored": 2, "skipped": 0}
    assert names(shop) == before and query(shop, "SELECT * FROM track_edits") == [] and [i["id"] for i in listed(shop)["items"]] == [i["id"] for i in items]
    assert shop.post("/api/settings/tidy/undo", json={"id": rest["undo"]}).status_code == 409


def test_changed_meanwhile_is_not_overwritten(shop):
    a, b, _ = listed(shop)["items"]
    patch(shop, a["id"], title="Mój tytuł")
    gone = {**b, "id": 99999}
    r = shop.post("/api/settings/tidy", json=pick(a, b, gone)).json()
    assert (r["changed"], r["stale"]) == (1, 2) and names(shop)[a["id"]] == (NONE, "Mój tytuł")
    assert a["id"] not in [i["id"] for i in listed(shop)["items"]]      # poprawiony ręcznie nie dostaje propozycji
    patch(shop, b["id"], title="Późniejsza poprawka")
    r = shop.post("/api/settings/tidy/undo", json={"id": r["undo"]}).json()
    assert r == {"restored": 1, "skipped": 1} and names(shop)[b["id"]] == (b["old"]["artist"], "Późniejsza poprawka")
    r = shop.post("/api/settings/tidy", json=pick(gone)).json()
    assert r == {"changed": 0, "stale": 1, "undo": None} and listed(shop)["last"] is None


def test_other_edits_survive(shop):
    """Album poprawiony wcześniej zostaje po zatwierdzeniu i po cofnięciu; cofanie zmiany wielu naraz działa osobno."""
    a = listed(shop)["items"][0]
    bulk = shop.post("/api/edits", json={"ids": [a["id"]], "album": "Złote"}).json()["undo"]
    token = shop.post("/api/settings/tidy", json=pick(a)).json()["undo"]
    assert shop.get("/api/settings/edits").json()["last_bulk"]["id"] == bulk
    shop.post("/api/settings/tidy/undo", json={"id": token})
    assert [(r["field"], r["value"]) for r in query(shop, "SELECT * FROM track_edits")] == [("album", "Złote")]


def test_skip(shop):
    a, b, c = listed(shop)["items"]
    assert shop.post("/api/settings/tidy/skips", json=pick(a, b, a)).status_code == 204
    r = listed(shop)
    assert [i["id"] for i in r["items"]] == [c["id"]] and r["skipped"] == 2 and r["counts"]["unknown"]["total"] == 0
    assert shop.delete("/api/settings/tidy/skips").status_code == 204
    assert listed(shop)["total"] == 3 and listed(shop)["skipped"] == 0


def test_undo_expires_and_is_limited(shop, monkeypatch):
    a = listed(shop)["items"][0]
    monkeypatch.setattr(tidy.HISTORY, "limit", 2)
    tokens = []
    for title in ("Raz", "Dwa", "Trzy"):
        old = dict(zip(("artist", "title"), names(shop)[a["id"]]))
        tokens.append(shop.post("/api/settings/tidy", json={"items": [{"id": a["id"], "old": old, "new": {"artist": "Akcent", "title": title}}]}).json()["undo"])
    assert shop.post("/api/settings/tidy/undo", json={"id": tokens[0]}).status_code == 409
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        db.set_setting(conn, "tidy_undo", [{**x, "at": "2020-01-01T00:00:00Z"} for x in db.get_setting(conn, "tidy_undo")])
    assert listed(shop)["last"] is None and shop.post("/api/settings/tidy/undo", json={"id": tokens[2]}).status_code == 409


def test_bad_requests_and_access(shop):
    a = listed(shop)["items"][0]
    for body in ({"items": []}, {"items": [{**pick(a)["items"][0], "new": {"artist": " ", "title": "x"}}]}, {"items": [{**pick(a)["items"][0], "new": {"artist": "x" * 301, "title": "x"}}]}, {"items": pick(a)["items"] * 501}):
        assert shop.post("/api/settings/tidy", json=body).status_code == 422, str(body)[:80]
    for c in (other(shop), make_user(shop)):
        assert c.get("/api/settings/tidy").status_code in (401, 403) and c.post("/api/settings/tidy", json=pick(a)).status_code in (401, 403)
    assert query(shop, "SELECT * FROM track_edits") == []


def test_many_artists_at_once(shop):
    """Ponad 20 nazw idzie przez jedno wspólne ujednolicenie; pisownia ma wyjść taka sama."""
    ids = list(names(shop))
    items = [{"id": i, "old": dict(zip(("artist", "title"), names(shop)[i])), "new": {"artist": f"Zespol {n}" if n % 2 else f"Zespół {n - 1 if n else 1}", "title": f"T{n}"}} for n, i in enumerate(ids)]
    assert shop.post("/api/settings/tidy", json={"items": items}).json()["changed"] == len(ids)
    from melodex import artists
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        assert artists.unify(conn) == 0
