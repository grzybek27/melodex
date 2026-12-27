"""Poprawianie wielu utworów naraz: wszystko albo nic, dokładne cofnięcie i jedna wspólna okładka na dysku."""
from __future__ import annotations

import os
import time

import pytest

from melodex import db, edits
from test_accounts import admin, make_user, other, query  # noqa: F401 — fixtures
from test_api import by_title, client, library, tracks  # noqa: F401 — fixtures
from test_edits import ANNA, PEJA, covers, found, get, image, near, patch, pixel, put_cover, scan

DUMP = "SELECT * FROM track_edits ORDER BY track_id, field"
STATE = "SELECT id, title, artist, main_artist, sort_artist, album, year, genre, has_cover, cover_edit FROM tracks ORDER BY id"


@pytest.fixture()
def many(admin):
    admin.ids = [t["id"] for t in tracks(admin, limit=500)["items"]]
    return admin


def state(c):
    return [tuple(r) for r in query(c, DUMP)], [tuple(r) for r in query(c, STATE)]


def send(c, ids, code=200, **body):
    r = c.post("/api/edits", json={"ids": ids, **body})
    assert r.status_code == code, r.text
    return r.json()


def upload(c, **kw):
    r = c.put("/api/edits/cover", content=image(**kw), headers={"Content-Type": "image/png"})
    assert r.status_code == 200, r.text
    return r.json()["cover"]


def undo(c, token):
    return c.post("/api/edits/undo", json={"id": token})


def age(c, *names):
    old = time.time() - 2 * edits.UNUSED_AFTER
    for n in names or covers(c):
        os.utime(c.app_settings.cover_edits / n, (old, old))


def test_common_fields_and_exact_undo(many):
    peja, anna = by_title(many, PEJA)["id"], by_title(many, ANNA)["id"]
    patch(many, peja, album="Moja płyta", title="Mój tytuł")
    put_cover(many, peja, image(color=(0, 0, 220)))
    with db.closing(db.connect(many.app_settings.db_path)) as conn:
        conn.execute("UPDATE track_edits SET at = '2020-01-01T00:00:00Z'")
    before, own = state(many), covers(many)
    cover = upload(many)
    out = send(many, many.ids + many.ids[:1], artist="  Wspólny   Zespół ", album="Składanka", year=1999, genre=None, cover=cover)
    assert out["changed"] == len(many.ids)
    for i in many.ids:
        t = get(many, i)
        assert (t["artist"], t["album"], t["year"], t["genre"]) == ("Wspólny Zespół", "Składanka", 1999, None)
        assert near(pixel(many.get(t["cover_url"]).content), (0, 200, 0))
    assert get(many, peja)["title"] == "Mój tytuł" and sorted(found(many, "wykonawca:wspolny")) == sorted(many.ids)
    # Jeden plik okładki i jedna miniatura na wszystkie utwory; poprzednia okładka czeka na cofnięcie.
    assert covers(many) == sorted([*own, f"{cover}.jpg"]) and len(list(many.app_settings.cover_cache.glob(f"*_e{cover}_*"))) == 1
    age(many)
    scan(many)
    assert covers(many) == sorted([*own, f"{cover}.jpg"]) and get(many, anna)["artist"] == "Wspólny Zespół"
    last = many.get("/api/settings/edits").json()["last_bulk"]
    assert last["id"] == out["undo"] and last["tracks"] == len(many.ids) and last["fields"] == ["artist", "album", "year", "genre", "cover"]

    assert undo(many, "inny").status_code == 409
    assert undo(many, out["undo"]).json() == {"restored": len(many.ids), "skipped": 0}
    assert state(many) == before and covers(many) == own and found(many, "wykonawca:wspolny") == []
    assert near(pixel(many.get(get(many, peja)["cover_url"]).content), (0, 0, 220))
    assert undo(many, out["undo"]).status_code == 409 and many.get("/api/settings/edits").json()["last_bulk"] is None


def test_undo_keeps_later_changes(many):
    peja, anna = by_title(many, PEJA)["id"], by_title(many, ANNA)["id"]
    out = send(many, [peja, anna], album="Wspólny", year=1990)
    with db.closing(db.connect(many.app_settings.db_path)) as conn:  # późniejsza, ręczna poprawka
        conn.execute("UPDATE track_edits SET at = '2020-01-01T00:00:00Z'")
        last = db.get_setting(conn, edits._UNDO)
        db.set_setting(conn, edits._UNDO, {**last, "at": "2020-01-01T00:00:00Z"})
    edits_for, edits.UNDO_FOR = edits.UNDO_FOR, 10**10
    try:
        patch(many, anna, album="Ręczny")
        assert undo(many, out["undo"]).json() == {"restored": 2, "skipped": 1}
    finally:
        edits.UNDO_FOR = edits_for
    assert (get(many, anna)["album"], get(many, anna)["year"]) == ("Ręczny", None)
    assert (get(many, peja)["album"], get(many, peja)["year"]) == ("Testowy", 2012)


def test_all_or_nothing(many, monkeypatch):
    before = state(many)
    assert "nie ma już" in send(many, [*many.ids, 9999], 409, album="X")["detail"]
    assert "Okładka" in send(many, many.ids, 409, album="X", cover="w-0123456789abcdef")["detail"]
    calls, real = [], edits._apply
    monkeypatch.setattr(edits, "_apply", lambda *a, **k: 1 / 0 if len(calls) == 2 else calls.append(real(*a, **k)))
    with pytest.raises(ZeroDivisionError):
        send(many, many.ids, album="X")
    assert len(calls) == 2 and state(many) == before and many.get("/api/settings/edits").json()["last_bulk"] is None


@pytest.mark.parametrize("body", [{"artist": " "}, {"artist": None}, {"year": 99}, {"genre": "x" * 101}, {"album": "a\u202eb"}, {"cover": "../../x"}, {"cover": "7-0123456789abcdef"}, {}])
def test_bad_values(many, body):
    send(many, many.ids, 422, **body)
    assert query(many, DUMP) == []


def test_limits(many):
    send(many, [], 422, album="X")
    send(many, list(range(1, edits.BULK_MAX + 2)), 422, album="X")
    assert many.put("/api/edits/cover", content=b"nie obraz").status_code == 422 and covers(many) == []
    assert other(many).post("/api/edits", json={"ids": many.ids, "album": "X"}).status_code == 401
    assert make_user(many, can_download=True).post("/api/edits", json={"ids": many.ids, "album": "X"}).status_code == 403


def test_shared_cover_outlives_single_changes(many):
    a, b = many.ids[:2]
    cover = upload(many)
    send(many, [a, b], cover=cover)
    put_cover(many, a, image(color=(9, 9, 9)))        # jeden utwór dostaje własną
    assert f"{cover}.jpg" in covers(many) and near(pixel(many.get(get(many, b)["cover_url"]).content), (0, 200, 0))
    many.delete(f"/api/tracks/{a}/cover")
    assert covers(many) == [f"{cover}.jpg"]
    many.delete(f"/api/tracks/{b}/cover")             # ostatni utwór: plik znika
    assert covers(many) == [] and not list(many.app_settings.cover_cache.glob("*_e*"))


def test_replaced_covers_go_away_when_undo_is_gone(many):
    first, second = upload(many), None
    send(many, many.ids, cover=first)
    second = upload(many, color=(0, 0, 220))
    out = send(many, many.ids, cover=second)
    assert covers(many) == sorted([f"{first}.jpg", f"{second}.jpg"])   # pierwsza czeka na „Cofnij”
    send(many, many.ids, album="Nowsza zmiana")
    assert covers(many) == [f"{second}.jpg"] and undo(many, out["undo"]).status_code == 409
    unused = upload(many)
    age(many)
    scan(many)
    assert unused != second and covers(many) == [f"{second}.jpg"]


def test_preview_changes_nothing(many):
    peja, anna = by_title(many, PEJA)["id"], by_title(many, ANNA)["id"]
    patch(many, anna, album="Testowy")
    before = state(many)
    out = many.post("/api/edits/preview", json={"ids": [peja, anna], "album": "Testowy", "year": 2012, "cover": True}).json()
    assert out["total"] == 2 and out["changed"] == 2 and out["cover"] == {"mixed": True, "track_id": None, "changes": 2}
    assert out["fields"]["album"] == {"mixed": False, "value": "Testowy", "distinct": 1, "examples": ["Testowy"], "changes": 0}
    assert set(out["fields"]["year"].pop("examples")) == {2012, None}
    assert out["fields"]["year"] == {"mixed": True, "value": None, "distinct": 2, "changes": 1}
    assert out["fields"]["artist"]["mixed"] and out["fields"]["artist"]["changes"] == 0
    assert state(many) == before
    assert send(many, [peja, anna], album="Testowy") == {"changed": 0, "undo": None}


def test_many_tracks_quickly(many):
    with db.closing(db.connect(many.app_settings.db_path)) as conn, db.transaction(conn):
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(tracks)") if r["name"] not in ("id", "path")]
        for n in range(edits.BULK_MAX):
            conn.execute(f"INSERT INTO tracks(id, path, {', '.join(cols)}) SELECT {10000 + n}, path || '{n}', {', '.join(cols)} FROM tracks WHERE id = ?", (many.ids[0],))
    ids, at = list(range(10000, 10000 + edits.BULK_MAX)), time.monotonic()
    out = send(many, ids, artist="Duży Zespół", album="A", year=2000, genre="G", cover=upload(many))
    saved = time.monotonic() - at
    assert out["changed"] == edits.BULK_MAX and undo(many, out["undo"]).json()["restored"] == edits.BULK_MAX
    print("zapis i cofnięcie", saved, time.monotonic() - at)
    assert saved < 20 and query(many, DUMP) == []
