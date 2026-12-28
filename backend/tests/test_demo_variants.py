"""Inne wersje dema dla zwykłych kont: tonacja i instrumental, uprawnienia, limity i to, że zawsze jest to tylko fragment."""
from __future__ import annotations

import re
import threading
import time
from datetime import date

import pytest

from melodex import db, demo, demo_variants
from test_accounts import make_admin, make_user, me, other, query
from test_api import by_title, client, library  # noqa: F401 — fixtures
from test_demo import frequency, music, samples, song  # noqa: F401 — fixtures
from test_stems import Handler as StemsHandler, Server

SETTINGS = "/api/settings/demo/variants"
ADA = {"email": "ada@example.com", "name": "Ada", "password": "haslo-ady"}
START, LENGTH, MARGIN = 40, 15, demo_variants.MARGIN


class Worker(StemsHandler):
    """Atrapa separacji: ścieżką jest dokładnie ten dźwięk, który przyszedł, więc po częstotliwości widać, skąd go wycięto."""
    state: dict = {}

    def out(self, key):
        return {"status": self.state["status"], "progress": 0.5, "error": "model padł" if self.state["status"] == "error" else None,
                "queue_position": 0, "files": self.state.get("files") or ({"vocals": {}, "instrumental": {}} if self.state["status"] == "ready" else None), "key": key}

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/status":
            return self.reply(200, {"version": "t", "config": {}, "model": {"ready": True}})
        key, stem = re.fullmatch(r"/jobs/([^/]+)(?:/(\w+))?", path).groups()
        if key not in self.state["jobs"]:
            return self.reply(404, {"detail": "Brak zadania"})
        if stem:
            return self.reply(200, raw=self.state["jobs"][key], headers=[("Content-Type", "audio/flac")])
        self.reply(200, self.out(key))

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.state["full"]:
            self.state["full"] -= 1
            return self.reply(429, {"detail": "Kolejka separacji jest pełna."})
        key = self.path.split("?")[0].split("/")[2]
        self.state["jobs"][key] = body
        self.state["posts"].append((key, body))
        self.reply(202, self.out(key))


@pytest.fixture()
def shop(music, tmp_path, monkeypatch):  # noqa: F811
    """Sklep po założeniu konta administratora, z działającą separacją; `shop.track` to „Schodki” z demem 40–55 s."""
    monkeypatch.setattr(demo_variants, "POLL", 0.05)
    monkeypatch.setattr(demo_variants, "FULL_QUEUE_WAIT", 0.1)
    monkeypatch.setattr(demo_variants, "ONLINE_TTL", -1.0)
    make_admin(music)
    sock = tmp_path / "l" / "s.sock"
    sock.parent.mkdir()
    Worker.state = {"jobs": {}, "posts": [], "status": "ready", "full": 0}
    srv = Server(str(sock), Worker)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    music.app.state.stems.socket_path = sock
    music.worker, music.server = Worker.state, srv
    music.track = by_title(music, "Schodki")
    cut(music, music.track, START, LENGTH)
    yield music
    music.app.state.demo_variants.stop()
    srv.shutdown()
    srv.server_close()


def url(t, tail=""):
    return f"/api/tracks/{t['id']}/demo{tail}"


def cut(c, t, start, length=None):
    r = c.put(url(t), json={"start": start, "duration": length} if length else {"start": start})
    assert r.status_code == 200, r.text


def order(c, t, semitones=0, variant=""):
    return c.post(url(t), json={"semitones": semitones, "variant": variant})


def versions(c, t):
    r = c.get(url(t, "/variants"))
    assert r.status_code == 200, r.text
    return r.json()


def finished(c, t, semitones=0, variant=""):
    """Czeka na koniec przygotowania i zwraca pozycję z listy (None, gdy zadania nie ma)."""
    for _ in range(600):
        item = next((x for x in versions(c, t)["items"] if (x["semitones"], x["variant"]) == (semitones, variant)), None)
        if item is None or item["status"] in ("ready", "error"):
            return item
        time.sleep(0.05)
    raise AssertionError("wersja nie powstała na czas")


def make(c, t, semitones=0, variant=""):
    r = order(c, t, semitones, variant)
    assert r.status_code in (200, 202), r.text
    assert finished(c, t, semitones, variant)["status"] == "ready"
    return c.get(url(t), params={"semitones": semitones, "variant": variant})


def is_fragment(r, tmp_path, factor=1):
    """Dźwięk trwa tyle co demo i zaczyna się tam, gdzie ono."""
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg" and "content-disposition" not in r.headers
    x = samples(r.content, tmp_path)
    assert abs(len(x) / demo.RATE - LENGTH) < 0.3
    for at in (2.2, 12.2):
        assert abs(frequency(x, at) / factor - (400 + 10 * int(START + at))) < 16
    return True


# --- dźwięk ---------------------------------------------------------------------------

def test_instrumental_separates_only_the_fragment(shop, tmp_path):
    ola, t = make_user(shop), shop.track
    assert ola.get(url(t), params={"variant": "instrumental"}).status_code == 409 and not shop.worker["posts"]  # samo GET nic nie zleca
    r = make(ola, t, variant="instrumental")
    assert is_fragment(r, tmp_path)
    (key, sent), = shop.worker["posts"]
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        full_key = shop.app.state.stems.key(dict(conn.execute("SELECT * FROM tracks WHERE id = ?", (t["id"],)).fetchone()))
    assert key != full_key and re.fullmatch(r"\d{1,18}_\d{1,18}", key)
    assert abs(len(samples(sent, tmp_path)) / demo.RATE - (LENGTH + 2 * MARGIN)) < 0.2  # do kontenera nie poszedł cały utwór
    assert not list(shop.app.state.demo.cache_dir.glob("*.part"))
    params = {"variant": "instrumental"}
    part = ola.get(url(t), params=params, headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.content == r.content[100:200] and part.headers["content-range"].endswith(f"/{len(r.content)}")
    head = ola.head(url(t), params=params)
    assert head.content == b"" and head.headers["content-length"] == str(len(r.content))


@pytest.mark.parametrize("status", ["ready", "processing"])      # processing: ponowne rozdzielanie, a kontener dalej oddaje poprzednie ścieżki
def test_finished_full_stem_is_cut_to_the_fragment(shop, tmp_path, status):
    ola, t = make_user(shop), shop.track
    shop.worker.update(status=status, files={"vocals": {}, "instrumental": {}})
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        row = dict(conn.execute("SELECT * FROM tracks WHERE id = ?", (t["id"],)).fetchone())
    with open(row["path"], "rb") as f:
        shop.worker["jobs"][shop.app.state.stems.key(row)] = f.read()
    r = make(ola, t, variant="instrumental")
    assert is_fragment(r, tmp_path) and not shop.worker["posts"]
    assert not list(shop.app.state.demo.cache_dir.glob("*.part"))
    for tail in ("stream", "download"):
        assert ola.get(f"/api/tracks/{t['id']}/stems/instrumental/{tail}").status_code == 403


def test_instrumental_in_another_key_separates_once(shop, tmp_path):
    ola, t = make_user(shop), shop.track
    make(ola, t, variant="instrumental")
    assert is_fragment(make(ola, t, 12, "instrumental"), tmp_path, factor=2)
    assert len(shop.worker["posts"]) == 1
    assert versions(ola, t)["left"]["instrumental"] == 9  # ten sam utwór w innej tonacji nic już nie kosztuje


def test_other_key(shop, tmp_path):
    ola, t = make_user(shop), shop.track
    assert is_fragment(make(ola, t, 12), tmp_path, factor=2)
    assert versions(ola, t)["items"] == [{"semitones": 12, "variant": "", "status": "ready", "error": None}]
    assert order(ola, t, 12).status_code == 200


def test_moved_demo_replaces_old_versions(shop):
    ola, t = make_user(shop), shop.track
    make(ola, t, variant="instrumental")
    cut(shop, t, 20, LENGTH)
    assert ola.get(url(t), params={"variant": "instrumental"}).status_code == 409
    make(ola, t, variant="instrumental")
    names = [p.name for p in shop.app.state.demo.cache_dir.glob("*_instrumental.mp3")]
    assert len(names) == 1 and "_20000_" in names[0]


# --- kto może -------------------------------------------------------------------------

def test_guests_get_only_the_plain_demo(shop):
    guest, t = other(shop), shop.track
    make(shop, t, 2)
    assert order(guest, t, 2).status_code == 401 and guest.get(url(t, "/variants")).status_code == 401
    for params in ({"semitones": 2}, {"variant": "instrumental"}):
        assert guest.get(url(t), params=params).status_code == 401 and guest.get(url(t, "/info"), params=params).status_code == 401
    assert guest.get(url(t)).status_code in (200, 202)
    assert not any(f.startswith("demo-") for f in me(guest)["features"])


def test_levels_and_switches(shop):
    ola, full, t = make_user(shop), make_user(shop, ADA, can_download=True), shop.track
    has = lambda c: {f for f in me(c)["features"] if f.startswith("demo-")}  # noqa: E731
    assert has(ola) == has(full) == {"demo-keys", "demo-instrumental"}
    assert order(ola, t, variant="vocals").status_code == 403  # sam wokal trzeba włączyć
    assert shop.put(SETTINGS, json={"keys": "full", "instrumental": "full", "vocals": True}).status_code == 200
    assert has(ola) == set() and has(full) == {"demo-keys", "demo-instrumental", "demo-vocals"}
    assert order(ola, t, 2).status_code == order(ola, t, variant="instrumental").status_code == 403
    assert ola.get(url(t), params={"semitones": 2}).status_code == 403
    shop.put(SETTINGS, json={"keys": "off", "instrumental": "all"})
    assert has(ola) == {"demo-instrumental", "demo-vocals"} and has(full) == has(ola)
    assert order(full, t, 2).status_code == 403 and order(ola, t, 2, "instrumental").status_code == 403  # tonacja wymaga swojej zgody także tutaj
    assert make(ola, t, variant="vocals").status_code == 200
    # Globalne wyłączniki mają pierwszeństwo, także dla gotowych plików.
    shop.put("/api/settings/processing", json={"features": {"stems": False}})
    assert has(ola) == set() and ola.get(url(t), params={"variant": "vocals"}).status_code == 404
    shop.put("/api/settings/processing", json={"features": {"stems": True, "demo": False}})
    assert has(ola) == set() and ola.get(url(t), params={"variant": "vocals"}).status_code == 403


def test_bad_orders(shop):
    ola, t = make_user(shop), shop.track
    for body in ({}, {"semitones": 13}, {"semitones": -13}, {"semitones": 1.5}, {"semitones": True}, {"variant": "drums"}, {"variant": "../x"}):
        assert ola.post(url(t), json=body).status_code == 422, body
    assert ola.get(url(t), params={"variant": "drums"}).status_code == 422
    assert order(ola, {"id": 99999}, 2).status_code == 404


# --- limity ---------------------------------------------------------------------------

def test_daily_limits_count_only_new_orders(shop):
    ola, ada, t, second = make_user(shop), make_user(shop, ADA), shop.track, by_title(shop, "Piosenka")
    cut(shop, second, 0, LENGTH)
    shop.put(SETTINGS, json={"daily_instrumental": 1, "daily_keys": 1})
    make(ola, t, variant="instrumental")
    assert versions(ola, t)["left"] == {"keys": 1, "instrumental": 0}
    r = order(ola, second, variant="instrumental")
    assert r.status_code == 429 and "Dzienny limit" in r.json()["detail"]
    make(ada, t, variant="instrumental")  # gotowa wersja jest za darmo
    assert versions(ada, t)["left"]["instrumental"] == 1
    make(ola, t, 1)
    assert order(ola, t, 2).status_code == 429 and ola.get(url(t), params={"semitones": 2}).status_code == 429  # GET też zleca
    assert order(ola, t, 1).status_code == 200
    # Stan jest w bazie, więc restart nie zeruje limitu, a nowy dzień tak.
    day = date.today().isoformat()
    rows = query(shop, "SELECT day, kind, track_id, semitones FROM demo_orders ORDER BY kind")
    assert [tuple(r) for r in rows] == [(day, "instrumental", t["id"], 0), (day, "keys", t["id"], 1)]
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        conn.execute("UPDATE demo_orders SET day = '2000-01-01'")
        conn.commit()
    make(ola, second, variant="instrumental")
    assert query(shop, "SELECT COUNT(*) FROM demo_orders")[0][0] == 1
    shop.put(SETTINGS, json={"daily_instrumental": None})
    assert versions(ola, t)["left"]["instrumental"] is None
    assert shop.delete(f"/api/users/{ola.user['id']}").status_code == 204
    assert query(shop, "SELECT COUNT(*) FROM demo_orders")[0][0] == 0


def test_full_access_has_no_key_limit_and_admin_none(shop):
    full, t = make_user(shop, can_download=True), shop.track
    shop.put(SETTINGS, json={"daily_instrumental": 1, "daily_keys": 1})
    make(full, t, 1), make(full, t, 2)
    assert versions(full, t)["left"] == {"keys": None, "instrumental": 1}
    assert versions(shop, t)["left"] == {"keys": None, "instrumental": None}


def test_one_job_for_everyone_and_at_most_two_at_once(shop):
    ola, ada = make_user(shop), make_user(shop, ADA)
    items = [shop.track, by_title(shop, "Piosenka"), by_title(shop, "Życie Nie Rozpieszcza")]
    for t in items[1:]:
        cut(shop, t, 0)
    shop.worker["status"] = "queued"
    assert [order(ola, t, variant="instrumental").status_code for t in items] == [202, 202, 429]
    assert versions(ola, items[0])["left"]["instrumental"] == 8  # odrzucone zlecenie nie zużywa limitu
    assert order(ada, items[0], variant="instrumental").status_code == 202 and versions(ada, items[0])["left"]["instrumental"] == 10
    shop.worker["status"] = "ready"
    for t in items[:2]:
        assert finished(ola, t, variant="instrumental")["status"] == "ready"
    assert len(shop.worker["posts"]) == 2


# --- błędy ----------------------------------------------------------------------------

def test_failed_job_is_seen_by_its_author_and_can_be_repeated(shop):
    ola, ada, t = make_user(shop), make_user(shop, ADA), shop.track
    shop.worker["status"] = "error"
    assert order(ola, t, variant="instrumental").status_code == 202
    item = finished(ola, t, variant="instrumental")
    assert item["status"] == "error" and item["error"] == demo_variants.FAILED  # bez szczegółów technicznych
    assert versions(ada, t)["items"] == []
    shop.worker["status"] = "ready"
    make(ola, t, variant="instrumental")
    assert versions(ola, t)["left"]["instrumental"] == 9  # ponowienie nie liczy się drugi raz


def test_repeated_failures_wait(shop):
    ola, t = make_user(shop), shop.track
    shop.worker["status"] = "error"
    for _ in range(demo.MAX_FAILS):
        assert order(ola, t, variant="instrumental").status_code == 202
        assert finished(ola, t, variant="instrumental")["status"] == "error"
    assert order(ola, t, variant="instrumental").status_code == 422


def test_full_queue_of_the_container_is_waited_out(shop):
    shop.worker["full"] = 2
    assert make(make_user(shop), shop.track, variant="instrumental").status_code == 200


def test_without_container(shop):
    ola, t = make_user(shop), shop.track
    make(ola, t, variant="instrumental")
    shop.app.state.stems.socket_path = shop.app.state.stems.socket_path.with_name("brak.sock")
    r = order(ola, t, 1, "instrumental")
    assert r.status_code == 503 and r.json()["detail"] == demo_variants.OFFLINE
    v = versions(ola, t)
    assert v["available"] is False and [x["status"] for x in v["items"]] == ["ready"]  # gotowe nadal gra
    assert ola.get(url(t), params={"variant": "instrumental"}).status_code == 200
    assert shop.get(SETTINGS).json()["stems_online"] is False


# --- ustawienia -----------------------------------------------------------------------

def test_settings(shop):
    assert shop.get(SETTINGS).json() == {"keys": "all", "instrumental": "all", "vocals": False, "daily_keys": 100, "daily_instrumental": 10,
                                         "max_daily": 1000, "features": {"demo": True, "pitch": True, "stems": True}, "stems_online": True}
    for bad in ({"keys": "wszyscy"}, {"daily_keys": 0}, {"daily_instrumental": 1001}, {"daily_keys": True}, {"daily_keys": "5"}, {"vocals": 1}):
        assert shop.put(SETTINGS, json=bad).status_code == 422, bad
    r = shop.put(SETTINGS, json={"keys": None, "daily_keys": None, "daily_instrumental": 3}).json()
    assert (r["keys"], r["daily_keys"], r["daily_instrumental"], r["instrumental"]) == ("all", None, 3, "all")
    assert other(shop).get(SETTINGS).status_code == 401 and make_user(shop).put(SETTINGS, json={"keys": "all"}).status_code == 403


def test_administrator_can_repeat_failed_versions():
    s = demo_variants.StemDemos(None, None)
    job = s._jobs[7, 0, "instrumental"] = demo_variants.Job(7, 0, "instrumental", {1}, status="error", error="x", fails=3, sent=3)
    assert s.failed() == {7} and s.retry(8) is False
    assert s.retry(7) and (job.status, job.error, job.fails, job.sent, job.users) == ("queued", None, 0, 0, {1}) and s.failed() == set()
