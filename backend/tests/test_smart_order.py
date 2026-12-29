"""Najlepsza kolejność listy: wynik bliski najlepszemu możliwemu, przebieg tempa, nieznane utwory, dostęp i włącznik."""
from __future__ import annotations

import random
import time
from itertools import permutations

import pytest
from melodex import db, keys, pairing, smart_order
from melodex.smart_order import Song, arrange
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library  # noqa: F401 — fixtures
from test_lists import ids, ola  # noqa: F401 — fixtures
from test_panel import EWA

SETTINGS = "/api/settings/processing"


def some(n, seed=1):
    r = random.Random(seed)
    return [Song(i, (r.randrange(12), r.choice(("major", "minor"))), round(r.uniform(70, 170), 1), r.choice("ABCDEFGH")) for i in range(1, n + 1)]


def tempos(songs, found):
    by = {s.id: s.tempo for s in songs}
    return [by[i] for i in found["order"]]


def test_fit_means_the_same_as_in_matching():
    everyone = [(t, m) for t in range(12) for m in ("major", "minor")]
    songs = [Song(i, k) for i, k in enumerate(everyone)]
    fits = smart_order._tables(songs)[2]
    for i, k in enumerate(everyone):
        assert {everyone[j] for j in range(24) if fits[i, j]} == set(pairing.compatible(k))
    pairs = [(100, 106, True), (100, 107, False), (64, 128, True), (128, 64, True), (64, 140, False)]
    assert [bool(smart_order._tables([Song(1, None, a), Song(2, None, b)])[2][0, 1]) for a, b, _ in pairs] == [x for *_, x in pairs]


@pytest.mark.parametrize("pace", smart_order.PACES)
@pytest.mark.parametrize("first", [False, True])
def test_close_to_the_best_possible(pace, first):
    """Dla 7 utworów znamy najlepszy wynik, bo da się sprawdzić każdą kolejność."""
    worse = 0
    for seed in range(12):
        songs = some(7, seed)
        table = smart_order._costs(songs, pace)[0]
        cost = lambda way: sum(table[a, b] for a, b in zip(way, way[1:]))  # noqa: E731, B023
        best = min(cost(p) for p in permutations(range(7)) if not first or p[0] == 0)
        got = cost([i - 1 for i in arrange(songs, pace, first)["order"]])
        assert got <= best * 1.15 + 1e-6
        worse += got > best + 1e-6
    assert worse <= 3


@pytest.mark.parametrize("pace", smart_order.PACES)
def test_never_worse_and_stable(pace):
    for n in (0, 1, 2, 3, 40):
        songs = some(n, n)
        found = arrange(songs, pace)
        assert sorted(found["order"]) == [s.id for s in songs] and found == arrange(songs, pace) and found["of"] == max(0, n - 1)
        by = {s.id: s for s in songs}
        again = arrange([by[i] for i in found["order"]], pace)
        table = lambda x: smart_order._costs(x, pace)[0]  # noqa: E731
        cost = lambda x: sum(table(x)[i, i + 1] for i in range(len(x) - 1))  # noqa: E731
        assert cost([by[i] for i in found["order"]]) <= cost(songs) + 1e-6 and cost([by[i] for i in again["order"]]) <= cost([by[i] for i in found["order"]]) + 1e-6


def test_tempo_goes_one_way():
    songs = some(60, 5)
    up, down = tempos(songs, arrange(songs, "rising")), tempos(songs, arrange(songs, "falling"))
    assert all(b >= a * 0.98 for a, b in zip(up, up[1:])) and all(b <= a * 1.0205 for a, b in zip(down, down[1:]))


def test_smooth_order_fits_much_more_often():
    songs = some(60, 7)
    found = arrange(songs)
    assert found["after"] >= found["before"] + 20


def test_first_stays_and_unknown_go_last():
    songs = [Song(1), *some(6, 3)[1:], Song(7, (0, "major")), Song(8)]
    even, rising = arrange(songs, "even", True), arrange(songs, "rising", True)
    assert even["order"][0] == rising["order"][0] == 1
    assert even["order"][-1] == 8 and even["unknown"] == 1 and rising["order"][-2:] == [7, 8] and rising["unknown"] == 2
    assert arrange([Song(3), Song(1), Song(2)])["order"] == [3, 1, 2]
    assert arrange([Song(3), Song(1)], keep_first=True)["order"] == [3, 1]


def test_big_list_is_quick():
    songs, start = some(smart_order.MAX_ITEMS), time.monotonic()
    found = arrange(songs)
    assert time.monotonic() - start < 20 and found["after"] > found["before"] * 3


@pytest.fixture
def mine(admin, ola, ids):
    values = [((9, "minor"), 120.0), ((3, "major"), 80.0), ((0, "major"), 122.0)]
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        for t, ((tonic, mode), tempo) in zip(ids, values):
            mtime = conn.execute("SELECT mtime FROM tracks WHERE id = ?", (t,)).fetchone()[0]
            conn.execute("DELETE FROM track_keys WHERE track_id = ?", (t,))
            conn.execute("INSERT INTO track_keys(track_id, manual_tonic, manual_mode) VALUES(?, ?, ?)", (t, tonic, mode))
            conn.execute("UPDATE tracks SET bpm = ?, bpm_state = 1 WHERE id = ?", (tempo, t))
        conn.commit()
    lst = ola.post("/api/lists", json={"name": "Wesele"}).json()["id"]
    ola.post(f"/api/lists/{lst}/items", json={"track_ids": ids[:3]})
    ola.url = f"/api/lists/{lst}"
    return ola


def test_proposal_then_save(mine, ids):
    before = mine.get(mine.url).json()["items"]
    r = mine.post(f"{mine.url}/smart-order", json={}).json()
    a, b, c = (x["item_id"] for x in before)
    got = [x["item_id"] for x in r["items"]]
    assert got in ([b, a, c], [b, c, a], [a, c, b], [c, a, b]) and (r["before"], r["after"], r["of"], r["unknown"], r["changed"]) == (0, 1, 2, 0, True)
    facts = {x["item_id"]: x for x in r["items"]}
    assert (facts[a]["key"]["tonic"], facts[a]["key"]["mode"], facts[a]["bpm"], facts[a]["sure"]) == (9, "minor", 120.0, True)
    assert mine.get(mine.url).json()["items"] == before                       # sama propozycja niczego nie zapisuje
    assert mine.put(f"{mine.url}/order", json={"item_ids": got}).status_code == 204
    assert mine.post(f"{mine.url}/smart-order", json={}).json()["changed"] is False
    rising = mine.post(f"{mine.url}/smart-order", json={"pace": "rising"}).json()["items"]
    assert [x["bpm"] for x in rising] == [80.0, 120.0, 122.0]


def test_refusals(mine, admin):
    u, on = f"{mine.url}/smart-order", lambda **f: admin.put(SETTINGS, json={"features": f}).status_code
    ewa = make_user(admin, EWA)
    assert ewa.post(u, json={}).status_code == 404 and other(admin).post(u, json={}).status_code == 401 and mine.post(u, json={"pace": "x"}).status_code == 422
    has = lambda: "smart_order" in me(mine)["features"]  # noqa: E731
    assert has() and on(bpm=False) == 200
    r = mine.post(u, json={})
    assert r.status_code == 200 and all(x["bpm"] is None for x in r.json()["items"]) and mine.post(u, json={"pace": "rising"}).status_code == 409 and has()
    on(pitch=False)
    assert mine.post(u, json={}).status_code == 409 and not has()
    on(pitch=True, bpm=True, smart_order=False)
    assert mine.post(u, json={}).status_code == 404 and not has()


def test_missing_keys_are_ordered(mine, admin, ids):
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        conn.execute("DELETE FROM track_keys WHERE track_id = ?", (ids[2],))
        conn.commit()
    r = mine.post(f"{mine.url}/smart-order", json={}).json()
    assert r["waiting"] == 1 and r["after"] == 1                  # tempo się zgadza, a brak tonacji niczego nie przekreśla
    for _ in range(300):
        r = mine.post(f"{mine.url}/smart-order", json={}).json()
        if not r["waiting"]:
            break
        time.sleep(0.1)
    assert r["waiting"] == 0 and all(x["key"] for x in r["items"])


def test_unsure_is_marked(mine, admin, ids):
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        conn.execute("UPDATE tracks SET bpm_state = 0 WHERE id = ?", (ids[0],))
        conn.commit()
    marks = [x["sure"] for x in mine.post(f"{mine.url}/smart-order", json={}).json()["items"]]
    assert sorted(marks) == [False, True, True] and keys.SURE < 1
