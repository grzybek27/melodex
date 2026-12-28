"""„Co pasuje do tego utworu”: zgodne tonacje, tempo z połową i podwojeniem, wybór i kolejność, goście i włączniki."""
from __future__ import annotations

import itertools
import sqlite3

import pytest

from melodex import db, home, keys, pairing, text
from melodex.metadata import UNKNOWN_ARTIST
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import TRACK_KEYS, by_title, client, library  # noqa: F401 — fixtures
from test_stage import switch

A_MINOR, C_MAJOR, D_MINOR, E_MINOR = (9, "minor"), (0, "major"), (2, "minor"), (4, "minor")
G_MAJOR, A_MAJOR = (7, "major"), (9, "major")
number = itertools.count(1)


@pytest.fixture()
def shop(admin, monkeypatch):
    """Pusta biblioteka; `shop.asked` to utwory, których tonację zlecono."""
    admin.asked = []
    monkeypatch.setattr(admin.app.state.keys, "request", lambda t: (admin.asked.append(t["id"]), "processing")[1])
    query(admin, "DELETE FROM tracks")
    return admin


def add(c, title, artist=None, key=A_MINOR, bpm=128.0, *, state=1, confidence=0.9, version=keys.ANALYSIS_VERSION, file=1.0, genre=None, plays=0):
    """Utwór z gotową tonacją i tempem; `file` to czas pliku, z którego policzono tonację (sam utwór ma 1)."""
    n, who = next(number), artist or f"Wykonawca utworu {title}"
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        track_id = conn.execute(
            "INSERT INTO tracks(path, mtime, size, title, artist, main_artist, genre, format, sort_title, sort_artist, added_at, plays, song_key, bpm, bpm_state) "
            "VALUES(?, 1, 0, ?, ?, ?, ?, 'mp3', ?, ?, '2020-01-01T00:00:00Z', ?, ?, ?, ?)",
            (f"/x/{n}", title, who, text.main_artist(who), genre, text.fold(title), text.fold(who), plays, text.song_key(title), bpm, state if bpm else None)).lastrowid
        if key:
            conn.execute("INSERT INTO track_keys(track_id, mtime, version, source, tonic, mode, confidence) VALUES(?, ?, ?, 'auto', ?, ?, ?)",
                         (track_id, file, version, *key, confidence))
    return track_id


def matches(c, track_id, **params):
    r = c.get(f"/api/tracks/{track_id}/matches", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def ids(c, track_id, **params):
    return [t["id"] for t in matches(c, track_id, **params)["items"]]


def fits(c, track_id):
    return {t["id"]: (t["fit"]["relation"], t["fit"]["pace"]) for t in matches(c, track_id)["items"]}


# --- zgodne tonacje i tempo ---------------------------------------------------------------

@pytest.mark.parametrize("place", range(12))
def test_compatible_keys_on_the_whole_circle(place):
    """Zapis z tagów, np. 8A, to miejsce na kole kwintowym: sąsiednie numery różnią się o kwintę, a A i B to para równoległa."""
    at = lambda n, letter: keys.parse_key(f"{n % 12 + 1}{letter}")  # noqa: E731
    for mine, twin in ("AB", "BA"):
        assert pairing.compatible(at(place, mine)) == {at(place, mine): "same", at(place, twin): "relative", at(place + 1, mine): "near", at(place - 1, mine): "near"}


def test_compatible_keys_by_name():
    assert pairing.compatible(A_MINOR) == {A_MINOR: "same", C_MAJOR: "relative", E_MINOR: "near", D_MINOR: "near"}
    assert pairing.compatible(C_MAJOR) == {C_MAJOR: "same", A_MINOR: "relative", G_MAJOR: "near", (5, "major"): "near"}


def test_every_key_in_the_library(shop):
    song = add(shop, "Źródło")
    other_keys = {add(shop, f"Tonacja {mode} {tonic}", key=(tonic, mode)): (tonic, mode) for mode in keys.MODES for tonic in range(12)}
    got = matches(other(shop), song)["items"]
    assert {other_keys[t["id"]]: t["fit"]["relation"] for t in got} == pairing.compatible(A_MINOR)
    assert [t["fit"]["relation"] for t in got][0] == "same" and other_keys[got[0]["id"]] == A_MINOR
    assert all((t["fit"]["key"]["tonic"], t["fit"]["key"]["mode"]) == other_keys[t["id"]] for t in got)


def test_tempo_with_half_and_double(shop):
    song = add(shop, "Źródło", bpm=100)
    want = {94: "same", 100: "same", 106: "same", 47: "half", 50: "half", 53: "half", 188: "double", 200: "double", 212: "double"}
    near = {add(shop, f"Tempo {bpm}", bpm=bpm): pace for bpm, pace in want.items()}
    for bpm in (93.9, 106.1, 46.9, 53.1, 187.9, 212.1, 75, 150, 25, 400):
        add(shop, f"Inne tempo {bpm}", bpm=bpm)
    assert fits(shop, song) == {i: ("same", pace) for i, pace in near.items()}
    slow = add(shop, "Dwa razy wolniej", bpm=50)
    assert fits(shop, slow)[song] == ("same", "double")


# --- wybór i kolejność --------------------------------------------------------------------

def test_answer_for_a_guest(shop):
    song, hit = add(shop, "Źródło", bpm=128), add(shop, "Trafiony", bpm=126.4, key=C_MAJOR)
    got = matches(other(shop), song)
    assert (got["key"], got["tempo"]) == ("used", "used") and [t["id"] for t in got["items"]] == [hit]
    item = got["items"][0]
    assert set(item) == TRACK_KEYS | {"fit"} and "path" not in item
    assert item["fit"] == {"key": {"tonic": 0, "mode": "major", "name": "C-dur (C)"}, "relation": "relative", "bpm": 126.4, "pace": "same"}
    guest = other(shop)
    assert guest.get("/api/tracks/999999/matches").status_code == 404
    for bad in (0, 51):
        assert guest.get(f"/api/tracks/{song}/matches", params={"limit": bad}).status_code == 422


def test_order_is_key_then_tempo_then_genre_then_popularity(shop):
    song = add(shop, "Źródło", genre="House")
    order = [
        add(shop, "Ten sam gatunek, popularny", genre="House", plays=5),
        add(shop, "Ten sam gatunek", genre="House", bpm=129),            # różnica poniżej 2% jest bez znaczenia
        add(shop, "Inny gatunek, bardzo popularny", genre="Rock", plays=900),
        add(shop, "Bez gatunku"),
        add(shop, "Tempo o 3%", genre="House", bpm=132, plays=900),
        add(shop, "Tempo o 5%", genre="House", bpm=134.4, plays=900),
        add(shop, "Połowa tempa", genre="House", bpm=64, plays=900),
        add(shop, "Sąsiednia tonacja, popularna", key=E_MINOR, genre="House", plays=901),
        add(shop, "Równoległa tonacja", key=C_MAJOR, genre="House", plays=900),
        add(shop, "Druga sąsiednia, inne tempo", key=D_MINOR, genre="House", bpm=132),
    ]
    assert ids(shop, song) == order == ids(other(shop), song)            # przy każdym odświeżeniu tak samo
    assert ids(shop, song, limit=3) == order[:3]
    nameless = add(shop, "Źródło bez gatunku", genre="Other")            # taka nazwa nic nie mówi, więc zostaje popularność
    more = [add(shop, "Też Other", genre="other", plays=950), add(shop, "Naprawdę Other", genre="Other", plays=1)]
    got = ids(shop, nameless, limit=50)
    assert got[0] == more[0] and got.index(more[1]) > got.index(order[2])


def test_one_version_of_a_song_and_two_tracks_of_an_artist(shop):
    song = add(shop, "Szkło i dym (Extended Mix)", "Pierwszy")
    add(shop, "Szkło i dym", "Pierwszy"), add(shop, "Szkło i dym (Remix)", "Ktoś inny")                  # to samo co na stronie utworu
    one = add(shop, "Morze świateł (Club Mix)", "Drugi", plays=9)
    add(shop, "Morze świateł", "Drugi", plays=8)
    two, _three = add(shop, "Drugi kawałek", "Drugi ft. Gość", plays=7), add(shop, "Trzeci kawałek", "Drugi", plays=6)
    own = [add(shop, f"Własny numer {n}", "Pierwszy", plays=3 - n) for n in range(3)]
    assert ids(shop, song) == [one, two, *own[:2]]


def test_short_titles_and_unknown_artists(shop):
    """Krótki tytuł nie ma rdzenia, a „Nieznany wykonawca” to nie jedna osoba."""
    song = add(shop, "Go", "Moby")
    copy = add(shop, "Go", "Moby")                                       # ten sam plik w drugim folderze
    others = [add(shop, f"Plik bez opisu {n}", UNKNOWN_ARTIST) for n in range(4)]
    assert ids(shop, song) == others and copy not in ids(shop, song)
    assert set(ids(shop, others[0])) == {song, *others[1:]}


def test_only_sure_key_and_tempo(shop):
    song = add(shop, "Źródło")
    add(shop, "Bez tonacji", key=None), add(shop, "Niepewna tonacja", confidence=keys.SURE - 0.01), add(shop, "Dawna analiza", version=keys.ANALYSIS_VERSION - 1)
    add(shop, "Podmieniony plik", file=0.5), add(shop, "Bez tempa", bpm=None), add(shop, "Niepewne tempo", state=0)
    edge, manual = add(shop, "Na progu", confidence=keys.SURE), add(shop, "Tempo od administratora", state=2)
    fixed = add(shop, "Tonacja od administratora", key=A_MAJOR, confidence=0.2, file=0.5)
    query(shop, "UPDATE track_keys SET manual_tonic = 9, manual_mode = 'minor' WHERE track_id = ?", fixed)
    assert set(ids(shop, song)) == {edge, manual, fixed}
    query(shop, "UPDATE track_keys SET manual_tonic = 3, manual_mode = 'major' WHERE track_id = ?", edge)         # poprawka wygrywa z automatem
    assert set(ids(shop, song)) == {manual, fixed}


# --- gdy znamy tylko jedno ----------------------------------------------------------------

def test_by_tempo_when_the_key_is_not_known(shop):
    known, any_key, slow = add(shop, "Znana tonacja"), add(shop, "Bez tonacji", key=None, bpm=130), add(shop, "Inne tempo", bpm=90)
    for title, state, more in (("Nierozpoznany", "unknown", {"key": None}), ("Niepewny", "unsure", {"confidence": 0.3})):
        got = matches(shop, add(shop, title, bpm=126, **more))
        assert (got["key"], got["tempo"]) == (state, "used") and slow not in [t["id"] for t in got["items"]]
        found = {t["id"]: t["fit"] for t in got["items"]}
        assert found[any_key] == {"key": None, "relation": None, "bpm": 130.0, "pace": "same"} and known in found


def test_by_key_when_the_tempo_is_not_known(shop):
    known, no_tempo, foreign = add(shop, "Znane tempo", bpm=90), add(shop, "Bez tempa", bpm=None, key=E_MINOR), add(shop, "Obca tonacja", key=A_MAJOR)
    for title, state, more in (("Bez rytmu", "unknown", {"bpm": None}), ("Niepewny", "unsure", {"state": 0})):
        got = matches(shop, add(shop, title, **more))
        assert (got["key"], got["tempo"]) == ("used", state) and foreign not in [t["id"] for t in got["items"]]
        found = {t["id"]: t["fit"] for t in got["items"]}
        assert found[no_tempo] == {"key": {"tonic": 4, "mode": "minor", "name": "e-moll (Em)"}, "relation": "near", "bpm": None, "pace": None} and known in found


def test_nothing_to_go_by(shop):
    alone = add(shop, "Jedyny utwór")
    assert matches(shop, alone) == {"key": "used", "tempo": "used", "items": []}            # biblioteka z jednym utworem
    blank = add(shop, "Nic nie wiadomo", key=None, bpm=None)
    assert matches(shop, blank) == {"key": "unknown", "tempo": "unknown", "items": []}
    query(shop, "DELETE FROM track_keys")                                                      # żadnych policzonych tonacji
    twin = add(shop, "Podobne tempo", key=None)
    assert ids(shop, alone) == [twin] and matches(shop, alone)["key"] == "unknown"


def test_missing_key_is_ordered_only_for_library_files(client, admin, monkeypatch):
    asked = []
    monkeypatch.setattr(admin.app.state.keys, "request", lambda t: (asked.append(t["id"]), "processing")[1])
    song, link = by_title(admin, "Boten Anna")["id"], by_title(admin, "zly-link")["id"]
    guest = other(admin)
    assert matches(guest, song) == {"key": "unknown", "tempo": "unknown", "items": []} and asked == [song]
    matches(guest, link)                                                                       # dowiązanie poza bibliotekę
    assert asked == [song]
    query(admin, "INSERT INTO track_keys(track_id, mtime, version, source, tonic, mode, confidence) SELECT id, mtime, ?, 'auto', 9, 'minor', 0.3 FROM tracks", keys.ANALYSIS_VERSION)
    assert matches(guest, song)["key"] == "unsure" and asked == [song]                       # policzona, choć niepewna
    query(admin, "DELETE FROM track_keys")
    switch(admin, pitch=False)
    assert matches(guest, song)["key"] == "off" and asked == [song]                          # rozpoznawanie wyłączone


# --- włączniki i ustawienia ---------------------------------------------------------------

def test_switch(shop):
    song, hit = add(shop, "Źródło"), add(shop, "Trafiony")
    guest, ola = other(shop), make_user(shop)
    assert all("matching" in me(c)["features"] and ids(c, song) == [hit] for c in (guest, ola, shop))
    switch(shop, matching=False)
    for c in (guest, ola):
        assert "matching" not in me(c)["features"]
        r = c.get(f"/api/tracks/{song}/matches")
        assert r.status_code == 404 and "wyłączone" in r.json()["detail"]
    assert "matching" in me(shop)["features"] and ids(shop, song) == [hit]                   # administrator sprawdza przed włączeniem
    switch(shop, matching=True)
    assert ids(guest, song) == [hit]


def test_key_or_tempo_switched_off(shop):
    song = add(shop, "Źródło")
    same_key, same_tempo = add(shop, "Tylko tonacja", bpm=90), add(shop, "Tylko tempo", key=A_MAJOR)
    guest = other(shop)
    assert ids(guest, song) == []
    switch(shop, pitch=False)
    got = matches(guest, song)
    assert (got["key"], got["tempo"]) == ("off", "used") and [t["id"] for t in got["items"]] == [same_tempo]
    switch(shop, bpm=False)
    assert matches(guest, song) == {"key": "off", "tempo": "off", "items": []}
    switch(shop, pitch=True)
    got = matches(guest, song)
    assert (got["key"], got["tempo"]) == ("used", "off") and [t["id"] for t in got["items"]] == [same_key] and "bpm" not in got["items"][0]
    switch(shop, bpm=True)                                                                     # wyłączenie niczego nie skasowało
    assert matches(guest, song) == {"key": "used", "tempo": "used", "items": []}


def test_place_on_the_track_page(shop):
    song, guest = add(shop, "Źródło"), other(shop)
    sections = lambda: guest.get(f"/api/tracks/{song}").json()["sections"]  # noqa: E731
    assert sections().index("matching") + 1 == sections().index("similar")
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:                            # układ zapisany, zanim powstała ta sekcja
        db.set_setting(conn, home.TRACK_SETTING, ["similar", "artist", "listen"])
    assert sections().index("matching") == sections().index("artist") + 1


def test_admin_sees_how_many_tracks_are_ready(shop):
    count = lambda: shop.get("/api/settings/processing").json()["library"]["matchable"]  # noqa: E731
    assert count() == 0
    add(shop, "Gotowy"), add(shop, "Drugi", state=2)
    add(shop, "Bez tonacji", key=None), add(shop, "Bez tempa", bpm=None), add(shop, "Niepewny", confidence=0.3), add(shop, "Niepewne tempo", state=0)
    assert count() == 2


# --- baza ---------------------------------------------------------------------------------

def test_index_is_used_also_through_a_view(shop):
    """Połączenie słuchacza może mieć w miejscu tabeli widok bez części utworów."""
    song, hidden, hit = add(shop, "Źródło"), add(shop, "Schowany"), add(shop, "Trafiony")
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        conn.execute(f"CREATE TEMP VIEW tracks AS SELECT * FROM main.tracks WHERE id <> {hidden}")
        track, seen = conn.execute("SELECT * FROM tracks WHERE id = ?", (song,)).fetchone(), []
        assert list(pairing.find(conn, track, A_MINOR, 128.0, 12)) == [hit] and pairing.ready(conn) == 2
        conn.set_trace_callback(seen.append)
        pairing.find(conn, track, A_MINOR, 128.0, 12)
        conn.set_trace_callback(None)
        plan = " ".join(r["detail"] for r in conn.execute("EXPLAIN QUERY PLAN " + next(s for s in seen if s.startswith("WITH"))))
        assert "ix_tracks_bpm" in plan, plan


def test_old_database_gets_the_index(tmp_path):
    path = tmp_path / "stara.db"
    db.init(path)
    conn = sqlite3.connect(path)
    conn.execute("DROP INDEX ix_tracks_bpm")
    conn.close()
    db.init(path)
    with db.closing(db.connect(path)) as conn:
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'ix_tracks_bpm'").fetchone()
