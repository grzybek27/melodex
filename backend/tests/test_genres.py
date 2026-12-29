"""Podpowiedzi gatunku: układanie propozycji, uczenie, pobieranie wag, praca w nocy, zatwierdzanie i cofanie, migracja."""
from __future__ import annotations

import hashlib
import http.server
import os
import sqlite3
import subprocess
import threading
from collections import Counter
from datetime import datetime

import numpy as np
import pytest

from melodex import db, genrenet, genres
from test_accounts import OLA, admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import by_title, client, library, tracks  # noqa: F401 — fixtures
from test_edits import patch, scan

URL = "/api/settings/genres"
NAMES = [f[0] for f in genres.FAMILIES]
HIPHOP, POP, TRANCE, HOUSE = (NAMES.index(n) for n in ("Hip-hop", "Pop", "Trance", "House"))


def sound(family, noise=0.0, seed=0):
    """(brzmienie jak w opisie słownym rodziny, ocena klasyfikatora)"""
    x = genres._words()[family] + noise * np.random.default_rng(seed).normal(size=640) / 25
    known = np.full(len(NAMES), 0.02)
    known[family] = 0.7
    return x / np.linalg.norm(x), known


# --- układanie propozycji -----------------------------------------------------------

def ranked(items, names=NAMES, examples=()):
    names, score = genres.rank(np.array([x for x, _ in items], np.float32), np.array([k for _, k in items], np.float32), names, list(examples))
    return [[names[i] for i in np.argsort(-row)[:2]] for row in score]


def test_every_family_recognises_its_own_description():
    assert genres._words().shape == (len(NAMES), 640) and genrenet.tuning()["families"].shape == (497, len(NAMES))
    assert [r[0] for r in ranked([sound(i) for i in range(len(NAMES))])] == NAMES


def test_learning_corrects_a_repeated_mistake_and_leaves_the_rest():
    club = [sound(TRANCE, 1.0, i) for i in range(12)]
    others = [sound(i) for i in range(len(NAMES)) if i != TRANCE]
    before = ranked(club + others)
    assert all(r[0] == "Trance" for r in before[:12])
    after = ranked(club + others, examples=[(i, "House") for i in range(8)])
    assert all("House" in r for r in after[8:12]) and sum(r[0] == "House" for r in after[8:12]) >= 3       # nieznane utwory tego samego brzmienia
    assert [r[0] for r in after[12:]] == [r[0] for r in before[12:]]


def test_own_name_becomes_a_proposal_after_a_few_examples():
    items = [sound(POP, 0.8, i) for i in range(8)]
    assert not any("Weselne" in r for r in ranked(items, examples=[(0, "Weselne"), (1, "weselne")]))
    after = ranked(items, examples=[(i, "Weselne") for i in range(6)])
    assert all("Weselne" in r for r in after[6:])


def test_spelling_follows_the_shop():
    names = genres.spelling(Counter({"Rap": 5, "HIP HOP": 9, "Rock": 3, "trance": 1, "Trance": 1, "Popielniczka": 50}))
    assert names[HIPHOP] == "HIP HOP" and "Rock" in names and "Rock i metal" not in names and names[TRANCE] == "Trance" and names[POP] == "Pop"
    assert len(set(map(genres.key, NAMES))) == len(NAMES)


# --- sieć ------------------------------------------------------------------------------

def test_windows_and_tiles():
    assert genrenet.windows(0) == genrenet.windows(12) == [0.0] and genrenet.windows(200) == [40.0, 100.0, 160.0] and genrenet.windows(30) == [6.0, 9.0]
    x = np.sin(2 * np.pi * 1000 * np.arange(20 * genrenet.RATE) / genrenet.RATE).astype(np.float32)
    tiles = genrenet.patches(x)
    assert tiles.shape == (8 * 126, 256)
    loud = tiles.reshape(8, 126, 256).mean((1, 2))
    assert loud.argmax() == 2                                # 1 kHz w trzecim rzędzie pasm


@pytest.mark.skipif(not os.environ.get("MELODEX_CLAP2"), reason="wagi 258 MB: MELODEX_CLAP2=plik")
def test_network_on_audio(tmp_path):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "aevalsrc='sin(2*PI*55*t)*exp(-8*mod(t,0.47))+0.1*random(0)*exp(-60*mod(t+0.235,0.47))':d=25", str(tmp_path / "x.wav")], check=True)
    service = genres.GenreService(tmp_path / "x.db", tmp_path)
    service.model = type(tmp_path)(os.environ["MELODEX_CLAP2"])
    found = service.listen(str(tmp_path / "x.wav"), 25)
    assert len(found["sound"]) == 640 and np.linalg.norm(found["sound"]) == pytest.approx(1, abs=1e-3)
    (names, score) = genres.rank(np.array([found["sound"]], np.float32), np.array([found["families"]], np.float32), NAMES, [])
    assert names[score[0].argmax()] in ("Techno", "House")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "anullsrc=d=8", str(tmp_path / "s.wav")], check=True)
    assert service.listen(str(tmp_path / "s.wav"), 8) is None


# --- pobieranie wag -------------------------------------------------------------------------

@pytest.fixture()
def origin(monkeypatch):
    """Serwer z plikiem dłuższym niż potrzebna część. `origin.mode`: range | whole | cut | bad"""
    data = os.urandom(300_000)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            server.seen.append(self.headers["Range"])
            body = {"range": data[:200_000], "whole": data, "cut": data[:150_000], "bad": data[1:200_001]}[server.mode]
            self.send_response(206 if server.mode != "whole" else 200)
            self.send_header("Content-Length", str(len(data) if server.mode == "whole" else 200_000))
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass

        def log_message(self, *args):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.mode, server.seen = "range", []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(genres, "MODEL_URL", f"http://127.0.0.1:{server.server_port}/x")
    monkeypatch.setattr(genres, "MODEL_BYTES", 200_000)
    monkeypatch.setattr(genres, "MODEL_SHA256", hashlib.sha256(data[:200_000]).hexdigest())
    yield server
    server.shutdown()


def step(c):
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        return c.app.state.genres.step(conn)


def state(c):
    r = c.get(URL + "/state")
    assert r.status_code == 200, r.text
    return r.json()


def test_download(admin, origin):
    svc = admin.app.state.genres
    assert step(admin) is None and origin.seen == []                      # domyślnie wyłączone: nic się nie pobiera
    assert admin.put(URL, json={"enabled": True}).json()["model"] == {"ready": False, "bytes": 200_000, "loaded": None, "error": None}
    for mode in ("range", "whole"):
        origin.mode = mode
        assert step(admin) == 0.0 and svc.ready() and origin.seen[-1] == "bytes=0-199999"
        svc.model.unlink()
    for mode in ("cut", "bad"):
        origin.mode = mode
        n = len(origin.seen)
        assert step(admin) is None and not svc.ready() and state(admin)["model"]["error"]
        assert step(admin) is None and len(origin.seen) == n + 1          # nie próbuje w kółko
        admin.post(URL + "/run")                                          # „Spróbuj ponownie”
    assert list(svc.model.parent.iterdir()) == []
    origin.mode = "range"
    assert step(admin) == 0.0 and state(admin)["model"] == {"ready": True, "bytes": 200_000, "loaded": None, "error": None}
    admin.put(URL, json={"enabled": False})
    assert step(admin) is None and not svc.model.exists()                 # wyłączenie zwalnia miejsce


def test_download_without_internet_or_space(admin, monkeypatch):
    monkeypatch.setattr(genres, "MODEL_URL", "http://127.0.0.1:9/x")
    admin.put(URL, json={"enabled": True})
    assert step(admin) is None and "internet" in state(admin)["model"]["error"]
    monkeypatch.setattr(genres, "MODEL_BYTES", 10**18)
    admin.post(URL + "/run")
    assert step(admin) is None and "miejsca" in state(admin)["model"]["error"]


# --- praca w tle i lista ------------------------------------------------------------------------

@pytest.fixture()
def shop(admin, monkeypatch):
    """Sieć zastąpiona gotowym brzmieniem: `shop.heard[id]` to rodzina, `shop.done` to kolejność liczenia. Trzy utwory bez gatunku, reszta ma Jazz."""
    svc = admin.app.state.genres
    monkeypatch.setattr(svc, "ready", lambda: True)
    admin.hour = 2
    monkeypatch.setattr(svc, "_now", lambda: datetime(2026, 1, 1, admin.hour, 30))
    query(admin, "UPDATE tracks SET genre = 'Jazz', file_genre = 'Jazz', plays = 0")
    admin.ids = [r["id"] for r in query(admin, "SELECT id FROM tracks ORDER BY id LIMIT 3")]
    a, b, c = admin.ids
    query(admin, "UPDATE tracks SET genre = NULL, file_genre = NULL WHERE id IN (?, ?)", a, b)
    query(admin, "UPDATE tracks SET genre = 'Other', file_genre = 'Other', plays = 5 WHERE id = ?", c)      # „Other” to też brak gatunku
    paths = {r["path"]: r["id"] for r in query(admin, "SELECT id, path FROM tracks")}
    admin.heard, admin.done = {a: HIPHOP, b: POP, c: TRANCE}, []

    def fake(path, duration):
        admin.done.append(paths[path])
        value = admin.heard.get(paths[path], POP)
        if isinstance(value, Exception):
            raise value
        return None if value is None else dict(zip(("sound", "families"), (x.tolist() for x in sound(value))))
    monkeypatch.setattr(svc, "listen", fake)
    admin.put(URL, json={"enabled": True})
    return admin


def finish(c):
    while step(c) is not None:
        pass


def listed(c, **params):
    r = c.get(URL, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def genre(c, track_id):
    return query(c, "SELECT genre FROM tracks WHERE id = ?", track_id)[0][0]


def test_only_tracks_without_genre_and_only_at_night(shop):
    a, b, c = shop.ids
    shop.hour = 12
    assert step(shop) is None and shop.done == [] and state(shop)["waiting"] == 3 and not state(shop)["night"]
    shop.hour = 2
    assert step(shop) is not None and shop.done == [c]                     # najpierw najczęściej słuchany
    shop.hour = 6
    assert step(shop) is None
    assert shop.post(URL + "/run").json()["now"] is True                   # „Policz teraz”
    finish(shop)
    assert shop.done == [c, a, b] and state(shop)["now"] is False
    r = listed(shop)
    assert [(i["id"], i["genres"][0]) for i in r["items"]] == [(c, "Trance"), (a, "Hip-hop"), (b, "Pop")] and r["total"] == r["without"] == 3 and r["waiting"] == 0
    assert all(len(set(i["genres"])) == 2 for i in r["items"]) and r["last"] is None
    assert [i["id"] for i in listed(shop, limit=1, offset=1)["items"]] == [a]
    finish(shop)
    assert len(shop.done) == 3


def test_gives_way_to_other_work(shop, monkeypatch):
    svc = shop.app.state.genres
    monkeypatch.setattr(svc, "_busy", lambda: True)
    assert step(shop) == genres.WAIT and shop.done == []
    monkeypatch.setattr(svc, "_busy", lambda: False)
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        db.set_setting(conn, "processing_run", {"tasks": ["lyrics"], "since": "", "until": None})
    assert step(shop) is None and shop.done == []


def test_failed_silent_and_changed_files(shop):
    a, b, c = shop.ids
    shop.heard |= {a: RuntimeError("zepsuty"), b: None}
    finish(shop)
    s = state(shop)
    assert sorted(shop.done) == sorted(shop.ids) and (s["failed"], s["waiting"]) == (1, 0) and [i["id"] for i in listed(shop)["items"]] == [c]
    shop.heard[a] = HOUSE
    shop.post(URL + "/run"); finish(shop)                                   # ponawia nieudane
    assert [i["id"] for i in listed(shop)["items"]] == [c, a]
    query(shop, "UPDATE tracks SET mtime = mtime + 1 WHERE id = ?", c)      # nowy plik: stary wynik już nie obowiązuje
    assert [i["id"] for i in listed(shop)["items"]] == [a] and state(shop)["waiting"] == 1


def test_approve_undo_and_file_untouched(shop):
    a, b, c = shop.ids
    finish(shop)
    one = shop.post(URL, json={"items": [{"id": a, "genre": "Hip-hop"}]}).json()
    two = shop.post(URL, json={"items": [{"id": b, "genre": " Weselne "}, {"id": c, "genre": "Trance"}, {"id": 99999, "genre": "Pop"}]}).json()
    assert (one["changed"], one["stale"], two["changed"], two["stale"]) == (1, 0, 2, 1)
    assert [genre(shop, i) for i in shop.ids] == ["Hip-hop", "Weselne", "Trance"]
    r = listed(shop)
    assert r["total"] == 0 and r["taught"] == 3 and r["last"]["id"] == two["undo"] and r["last"]["tracks"] == 2
    assert shop.get("/api/settings/edits").json()["total"] == 3
    assert shop.post(URL, json={"items": [{"id": a, "genre": "Pop"}]}).json() == {"changed": 0, "stale": 1, "undo": None}      # ma już gatunek
    scan(shop)
    assert genre(shop, a) == "Hip-hop"
    patch(shop, c, genre="House")
    assert shop.post(URL + "/undo", json={"id": two["undo"]}).json() == {"restored": 1, "skipped": 1} and genre(shop, c) == "House"
    assert shop.post(URL + "/undo", json={"id": one["undo"]}).json() == {"restored": 1, "skipped": 0}
    assert [i["id"] for i in listed(shop)["items"]] == [a, b] and shop.post(URL + "/undo", json={"id": one["undo"]}).status_code == 409


def test_approved_genres_teach(shop, monkeypatch):
    """Utwór poprawiony ręcznie na „Weselne” zmienia propozycje dla podobnego; jego brzmienie liczy się tylko po to."""
    monkeypatch.setattr(genres, "EXAMPLES", 1)
    more = query(shop, "SELECT id FROM tracks WHERE genre = 'Jazz' LIMIT 1")[0][0]
    a, b, c = shop.ids
    finish(shop)
    assert listed(shop)["items"][2]["genres"][0] == "Pop" and state(shop)["taught"] == 0
    patch(shop, more, genre="Weselne")
    assert state(shop)["waiting"] == 1
    finish(shop)
    r = {i["id"]: i["genres"] for i in listed(shop)["items"]}
    assert "Weselne" in r[b] and r[a][0] == "Hip-hop" and r[c][0] == "Trance" and set(r) == {a, b, c}


def test_cleared_on_purpose_is_left_alone(shop):
    a, *_ = shop.ids
    query(shop, "UPDATE tracks SET genre = 'Jazz', file_genre = 'Jazz' WHERE id = ?", a)
    patch(shop, a, genre=None)
    assert genre(shop, a) is None and state(shop)["without"] == state(shop)["waiting"] == 2


def test_skip(shop):
    a, b, c = shop.ids
    assert shop.post(URL + "/skips", json={"ids": [a, a, 99999]}).status_code == 204
    finish(shop)
    assert a not in shop.done and listed(shop)["skipped"] == 1 and [i["id"] for i in listed(shop)["items"]] == [c, b]
    assert shop.delete(URL + "/skips").status_code == 204
    finish(shop)
    assert listed(shop)["total"] == 3 and listed(shop)["skipped"] == 0


def test_turned_off_keeps_results(shop):
    finish(shop)
    shop.put(URL, json={"enabled": False})
    assert step(shop) is None and shop.post(URL + "/run").status_code == 409
    r = listed(shop)
    assert r["enabled"] is False and r["total"] == 3


def test_bad_requests_and_access(shop):
    a = shop.ids[0]
    for body in ({"items": []}, {"items": [{"id": a, "genre": " "}]}, {"items": [{"id": a, "genre": "x" * 101}]}, {"items": [{"id": 0, "genre": "Pop"}]}):
        assert shop.post(URL, json=body).status_code == 422, str(body)[:80]
    for c in (other(shop), make_user(shop)):
        assert c.get(URL).status_code in (401, 403) and c.put(URL, json={"enabled": False}).status_code in (401, 403)
    assert state(shop)["enabled"] is True


@pytest.mark.parametrize("version", [46, db.SCHEMA_VERSION, db.SCHEMA_VERSION + 5])
def test_migration(tmp_path, version):
    path = tmp_path / "m.db"
    db.init(path)
    conn = sqlite3.connect(path)
    conn.executescript(f"DROP TABLE track_sounds; DROP TABLE genre_skips; PRAGMA user_version = {version}")
    conn.close()
    db.init(path)
    with db.closing(db.connect(path)) as conn:
        assert {"track_sounds", "genre_skips"} <= {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_fast_on_big_library():
    import time
    rng = np.random.default_rng(1)
    x = rng.normal(size=(6000, 640)).astype(np.float32)
    x /= np.linalg.norm(x, axis=1, keepdims=True)
    begun = time.perf_counter()
    genres.rank(x, rng.random((6000, len(NAMES))).astype(np.float32), NAMES, [(i, NAMES[i % 16]) for i in range(3000)])
    assert time.perf_counter() - begun < 3
