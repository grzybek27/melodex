"""Podobne brzmienie z Navidrome z wtyczką AudioMuse-AI: wykrycie, strona utworu, polecane, awarie, pamięć odpowiedzi."""
from __future__ import annotations

import time

import pytest

from melodex import accounts, db, navidrome
from test_accounts import admin, me, other, query  # noqa: F401 — fixtures
from test_api import TRACK_KEYS, by_title, client, library, tracks  # noqa: F401 — fixtures
from test_lists import ids, ola  # noqa: F401 — fixtures
from test_navidrome import URL, connect, nav, song, sync, wait  # noqa: F401 — fixtures
from test_panel import add_tracks, run


@pytest.fixture()
def shop(admin, nav):
    """Sześć utworów, z których pięć zna Navidrome. n: tytuł -> id"""
    run(admin, "DELETE FROM tracks")
    rows = [("Boten", "Anna", "Dance", 0), ("Boten|remix", "Anna", "Dance", 0), ("Sen", "Bas", "Rock", 0), ("Las", "Cyk", "Pop", 0),
            ("Mur", "Dag", "Folk", 90), ("Obcy", "Ewa", "Folk", 80)]
    admin.n = dict(zip((r[0] for r in rows), add_tracks(admin, rows)))
    nav.songs = [song(i, a, t) for i, (t, a, _g, _p) in enumerate(rows[:5], 1)] + [song(9, "Nikt", "Spoza sklepu")]
    nav.sonic = {"s1": [("s9", 0.99), ("s1", 1.0), ("s2", 0.95), ("s4", 0.6), ("s3", 0.8)], "s3": [("s2", 0.9), ("s1", 0.7)]}
    assert connect(admin, nav).status_code == 200
    admin.state = wait(admin)["state"]
    return admin


def similar(c, track_id, **params):
    r = c.get(f"/api/tracks/{track_id}/similar", params=params)
    assert r.status_code == 200, r.text
    return [(t["id"], t["similarity"]) for t in r.json()["items"]]


def asked(nav):
    return [q["id"] for e, q in nav.calls if e == "getSonicSimilarTracks"]


def test_similar_tracks(shop, nav):
    n, guest = shop.n, other(shop)
    assert shop.state["similar"] == {"linked": 5} and "similar" in me(guest)["features"]
    # Bez utworów spoza sklepu, bez niego samego i bez jego innej wersji, najbliższe pierwsze.
    assert similar(guest, n["Boten"]) == [(n["Sen"], 0.8), (n["Las"], 0.6)] == similar(shop, n["Boten"])
    assert asked(nav) == ["s1"]  # drugi raz z pamięci
    assert similar(guest, n["Boten"], limit=1) == [(n["Sen"], 0.8)]
    assert similar(guest, n["Sen"]) == [(n["Boten|remix"], 0.9)]  # jedna, bliższa wersja
    assert similar(guest, n["Obcy"]) == [] and asked(nav) == ["s1", "s3"]  # Navidrome go nie zna, więc nie pytamy
    item = guest.get(f"/api/tracks/{n['Boten']}/similar").json()["items"][0]
    assert set(item) == TRACK_KEYS | {"similarity"}
    assert guest.get("/api/tracks/99999/similar").status_code == 404
    for bad in (0, 51, "x"):
        assert guest.get(f"/api/tracks/{n['Boten']}/similar", params={"limit": bad}).status_code == 422


def test_without_plugin(shop, nav):
    n, nav.sonic = shop.n, None
    assert sync(shop)["similar"] is None and "similar" not in me(shop)["features"]
    assert similar(shop, n["Boten"]) == [] and asked(nav) == []
    nav.sonic = {"s1": [("s3", 0.8)]}  # wtyczka włączona: wystarczy pobrać jeszcze raz
    assert sync(shop)["similar"] == {"linked": 5} and similar(shop, n["Boten"]) == [(n["Sen"], 0.8)]


def test_old_navidrome_without_extensions_still_gives_genres(shop, nav):
    nav.broken = lambda endpoint, q: (404, {}, b"404 page not found") if endpoint == "getOpenSubsonicExtensions" else None
    st = sync(shop)
    assert st["error"] is None and st["similar"] is None


def test_not_analysed_yet(shop, nav):
    n = shop.n
    assert similar(shop, n["Las"]) == [] == similar(shop, n["Las"]) and asked(nav) == ["s4"]  # nie pytamy w kółko
    nav.sonic["s4"] = [("s3", 0.5)]
    shop.app.state.sonic._skip.clear()
    assert similar(shop, n["Las"]) == [(n["Sen"], 0.5)]


def test_server_down(shop, nav):
    n = shop.n
    similar(shop, n["Boten"])
    nav.broken = lambda endpoint, q: (502, {}, b"zle")
    run(shop, "UPDATE sonic_similar SET at = '2020-01-01T00:00:00Z'")
    before = len(nav.calls)
    assert similar(shop, n["Boten"]) == [(n["Sen"], 0.8), (n["Las"], 0.6)]  # stara odpowiedź jest lepsza niż żadna
    for _ in range(3):
        r = shop.get(f"/api/tracks/{n['Sen']}/similar")
        assert r.status_code == 503 and isinstance(r.json()["detail"], str)
    assert len(nav.calls) == before + 1  # przez minutę nie męczymy serwera, który nie działa
    assert sync(shop)["error"] and "similar" in me(shop)["features"]  # chwilowa awaria nie wyłącza funkcji


def test_strange_answers(shop, nav):
    n, one = shop.n, {"entry": {"id": "s3"}, "similarity": 5}
    ok = {"status": "ok", "version": "1.16.1"}
    import json
    for matches in (None, "x", [None, 1, {}, {"entry": "x"}, {"entry": {"id": 7}}, {"entry": {"id": "s4"}, "similarity": "duzo"}, one], {"a": 1}):
        nav.broken = lambda e, q, m=matches: (200, {}, json.dumps({"subsonic-response": {**ok, "sonicMatch": m}}).encode()) \
            if e == "getSonicSimilarTracks" else None
        run(shop, "DELETE FROM sonic_similar")
        assert similar(shop, n["Boten"]) == ([(n["Sen"], 1.0), (n["Las"], 0.0)] if isinstance(matches, list) else [])


def test_disconnect_forgets(shop, nav):
    similar(shop, shop.n["Boten"])
    shop.delete(URL)
    assert "similar" not in me(shop)["features"] and similar(shop, shop.n["Boten"]) == []
    assert not query(shop, "SELECT 1 FROM sonic_similar") and not query(shop, "SELECT 1 FROM tracks WHERE nav_id IS NOT NULL")


def test_answer_from_previous_server_is_dropped(shop, nav, monkeypatch):
    real = navidrome.call

    def slow(server, endpoint, **kw):
        out = real(server, endpoint, **kw)
        if endpoint == "getSonicSimilarTracks":
            run(shop, "UPDATE settings SET value = json_set(value, '$.id', 'inne') WHERE key = 'navidrome'")
        return out
    monkeypatch.setattr(navidrome, "call", slow)
    similar(shop, shop.n["Boten"])
    assert not query(shop, "SELECT 1 FROM sonic_similar")


def test_recommended_by_sound(shop, nav):
    from test_accounts import make_user
    n, ola = shop.n, make_user(shop)
    get = lambda: [(i["track"]["id"], i["reason"]) for i in ola.get("/api/me/recommended").json()["items"]]  # noqa: E731
    ola.put(f"/api/me/favorites/{n['Boten']}")
    assert all(r["kind"] != "similar" for _, r in get())  # pierwsze wejście nie czeka na Navidrome
    for _ in range(200):
        if query(shop, "SELECT 1 FROM sonic_similar"):
            break
        time.sleep(0.02)
    got = get()
    why = {"kind": "similar", "name": "Boten"}
    assert (n["Sen"], why) in got[:3] and (n["Las"], why) in got[:3] and got.index((n["Sen"], why)) < got.index((n["Las"], why))
    assert (n["Mur"], {"kind": "popular", "name": None}) in got and asked(nav) == ["s1"]
    ola.put(f"/api/tracks/{n['Las']}/rating", json={"value": 1})  # nielubianego nie wciśnie nawet podobne brzmienie
    assert n["Las"] not in [i for i, _ in get()]


def test_migration_from_v9(shop, nav):
    path = shop.app_settings.db_path
    with db.closing(db.connect(path)) as conn:
        conn.executescript("DROP TABLE sonic_similar; DROP INDEX ix_tracks_nav_id; ALTER TABLE tracks DROP COLUMN nav_id; PRAGMA user_version = 9;")
    db.init(path)
    db.init(path)
    assert similar(shop, shop.n["Boten"]) == []
    sync(shop)
    assert similar(shop, shop.n["Boten"]) == [(shop.n["Sen"], 0.8), (shop.n["Las"], 0.6)]


def path(c, a, b, status=200, **params):
    r = c.get(f"/api/tracks/{a}/path", params={"to": b, **params})
    assert r.status_code == status, r.text
    return ([t["id"] for t in r.json()["items"]], r.json()["total"]) if status == 200 else r.json()["detail"]


def test_path(shop, nav):
    n = shop.n
    nav.paths = {("s1", "s4"): ["s1", "s2", "s9", "s5", "s3", "s5", "s4"]}
    # Kolejność z Navidrome, bez utworu spoza sklepu, powtórki i drugiej wersji początku.
    assert path(shop, n["Boten"], n["Las"]) == ([n["Boten"], n["Mur"], n["Sen"], n["Las"]], 6)
    assert nav.calls[-1][1]["count"] == "25"
    path(shop, n["Boten"], n["Las"], count=10)
    assert nav.calls[-1][1]["count"] == "10"
    assert set(shop.get(f"/api/tracks/{n['Boten']}/path", params={"to": n["Las"]}).json()["items"][0]) == TRACK_KEYS
    assert other(shop).get(f"/api/tracks/{n['Boten']}/path", params={"to": n["Las"]}).status_code == 401


def test_path_always_has_both_ends(shop, nav):
    n = shop.n
    for way in (["s3"], ["s4", "s3", "s1"], ["s1", "s3"]):
        nav.paths = {("s1", "s4"): way}
        assert path(shop, n["Boten"], n["Las"]) == ([n["Boten"], n["Sen"], n["Las"]], 3)
    nav.paths = {("s1", "s4"): ["s1", "s9", "s4"]}  # całego środka nie ma w sklepie
    assert path(shop, n["Boten"], n["Las"]) == ([n["Boten"], n["Las"]], 3)


def test_path_is_never_longer_than_asked(shop, nav):
    n = shop.n
    nav.paths = {("s1", "s4"): ["s3", *(f"x{i}" for i in range(8)), "s5"]}  # dziesięć utworów bez obu końców
    assert path(shop, n["Boten"], n["Las"], count=10) == ([n["Boten"], n["Sen"], n["Mur"], n["Las"]], 10)


def test_path_refusals(shop, nav):
    n = shop.n
    before = len(nav.calls)
    assert "różne" in path(shop, n["Sen"], n["Sen"], 422)
    path(shop, n["Sen"], 99999, 404)
    path(shop, 99999, n["Sen"], 404)
    for bad in ({"count": 9}, {"count": 51}, {"to": "x"}, {"to": 10**30}):
        assert shop.get(f"/api/tracks/{n['Sen']}/path", params={"to": n["Las"], **bad}).status_code == 422
    path(shop, n["Sen"], n["Obcy"], 409)
    assert len(nav.calls) == before  # nic z tego nie wymaga pytania Navidrome
    path(shop, n["Sen"], n["Las"], 409)  # niezanalizowany
    nav.paths = {("s3", "s4"): ["s3", "s4"]}
    path(shop, n["Sen"], n["Las"], 409)
    nav.paths = {("s3", "s4"): ["s3", "s5", "s4"]}  # odmowa nie blokuje następnej próby
    assert path(shop, n["Sen"], n["Las"])[1] == 3
    nav.broken = lambda endpoint, q: (502, {}, b"zle")
    before = len(nav.calls)
    for _ in range(3):
        path(shop, n["Sen"], n["Las"], 503)
    assert len(nav.calls) == before + 1


def test_path_without_plugin(shop, nav):
    nav.sonic = None
    sync(shop)
    path(shop, shop.n["Sen"], shop.n["Las"], 409)


def test_path_strange_answers(shop, nav):
    import json
    n = shop.n
    for matches in (None, "x", {"a": 1}, [], [None, 1, {}, {"entry": "x"}, {"entry": {"id": 7}}]):
        nav.broken = lambda e, q, m=matches: (200, {}, json.dumps({"subsonic-response": {"status": "ok", "version": "1.16.1", "sonicMatch": m}}).encode())
        path(shop, n["Boten"], n["Las"], 409)
