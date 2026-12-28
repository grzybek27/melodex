"""Zarządzanie kontenerem separacji: modele, gotowe ścieżki, dziennik, restart i wybór modelu przy utworze."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

import pytest

from melodex import clean, db, stems
from test_api import library, login, tracks  # noqa: F401 — fixture library
from test_stems import env  # noqa: F401

URL = "/api/settings/stems"
MODELS = [{"id": i, "kind": k, "name": n, "ready": r} for i, k, n, r in (("kim", "stems", "Kim", True), ("drugi", "stems", "Drugi", True), ("nowy", "stems", "Nowy", False), ("cohere", "lyrics", "Cohere", True))]


class Worker:
    def __init__(self):
        self.asked, self.results, self.old, self.offline, self.places = [], [], False, False, 99

    def add(self, key, **more):
        self.results.append({"key": key, "title": "z kontenera", "artist": "x", "duration": 200, "size": 1000, "model": "Kim", "model_id": "kim", "level": True, "created": 1e9, "used": 1e9, **more})

    def call(self, method, url, body=None, headers=None, timeout=10):
        path = url.split("?")[0]
        if self.offline:
            raise stems.Offline()
        if path == "/status":
            return {"config": {"separation_model": "drugi"}, "models": MODELS, "mix": True} if not self.old else {"config": {}}
        if self.old and not path.startswith("/jobs"):
            raise stems.WorkerError(404, "Not Found")
        self.asked.append((method, path, {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}))
        if path == "/results":
            return {"items": self.results}
        if path == "/models/nie-ma":
            raise stems.WorkerError(404, "Nie ma takiego modelu")
        if path == "/models/kim":
            raise stems.WorkerError(409, "To podstawowy model, zawsze jest w kontenerze")
        if m := re.fullmatch(r"/jobs/(\w+)", path):
            if method == "DELETE":
                if not any(x["key"] == m[1] for x in self.results):
                    raise stems.WorkerError(404, "Brak zadania")
                self.results = [x for x in self.results if x["key"] != m[1]]
                return None
            if method == "POST":
                if not self.places:
                    raise stems.WorkerError(429, "Kolejka jest pełna")
                self.places -= 1
            return {"status": "queued", "progress": 0, "error": None, "queue_position": 1, "files": None}
        return {"ok": path}


@pytest.fixture()
def q(env):  # noqa: F811
    c, _ = env
    login(c)
    w = Worker()
    c.app.state.stems.call = w.call
    items = tracks(c)["items"]
    conn = db.connect(c.app.state.settings.db_path)
    keys = [stems.StemsClient.key(conn.execute("SELECT * FROM tracks WHERE id=?", (t["id"],)).fetchone()) for t in items]
    yield c, w, items, keys
    conn.close()


def test_only_for_admin(env):  # noqa: F811
    c, _ = env
    for method, url in (("post", "/models/x"), ("delete", "/models/x"), ("get", "/service/log"), ("post", "/service/restart"), ("get", "/results"), ("post", "/results/batch")):
        assert getattr(c, method)(URL + url).status_code == 401, url


def test_models_and_service(q):
    c, w, *_ = q
    assert c.post(f"{URL}/models/drugi").status_code == 202 and c.delete(f"{URL}/models/drugi").json() == {"ok": "/models/drugi"}
    assert c.post(f"{URL}/models/nie-ma").json()["detail"] == "Nie ma takiego modelu"
    r = c.delete(f"{URL}/models/kim")
    assert r.status_code == 409 and "podstawowy" in r.json()["detail"]
    assert c.post(f"{URL}/models/..%2Fconfig").status_code in (404, 405, 422)
    assert c.get(f"{URL}/service/log").status_code == 200 and c.post(f"{URL}/service/restart").status_code == 202
    w.old = True
    for r in (c.post(f"{URL}/models/drugi"), c.get(f"{URL}/service/log"), c.post(f"{URL}/results/batch", json={"action": "remove", "keys": ["1_1"]})):
        assert r.status_code == 409 and "Zaktualizuj" in r.json()["detail"]
    assert c.get(f"{URL}/results").json()["state"] == "outdated"
    w.offline = True
    assert c.get(f"{URL}/results").json() | {"state": ""} == {"state": "", "total": 0, "matched": 0, "size": 0, "offset": 0, "items": []}
    assert c.post(f"{URL}/service/restart").status_code == 503


def test_results_have_names_pages_and_marks(q):
    c, w, items, keys = q
    w.add(keys[0]); w.add(f"{items[1]['id']}_{10 ** 12 + 5}"); w.add(f"{items[1]['id']}_7"); w.add("999999_1", title="Żółw")
    d = c.get(f"{URL}/results").json()
    assert (d["state"], d["total"], d["size"]) == ("online", 4, 4000)
    assert [(x["part"], x["current"]) for x in d["items"]] == [(False, True), (True, False), (False, False), (False, False)]
    assert d["items"][0]["title"] == items[0]["title"] and d["items"][3] | {"title": ""} == {**d["items"][3], "title": "", "track_id": None, "cover_url": None}
    assert d["items"][0]["created"] == "2001-09-09T01:46:40Z"
    assert [x["title"] for x in c.get(f"{URL}/results", params={"q": "zolw"}).json()["items"]] == ["Żółw"]
    page = c.get(f"{URL}/results", params={"limit": 2, "offset": 2}).json()
    assert len(page["items"]) == 2 and page["matched"] == 4 and page["items"][1]["title"] == "Żółw"


def test_batch(q):
    c, w, items, keys = q
    for k in keys[:3]:
        w.add(k)
    w.add("999999_1")
    r = c.post(f"{URL}/results/batch", json={"action": "again", "keys": [keys[0], "999999_1"], "model": "drugi"}).json()
    assert (r["done"], r["skipped"]) == (1, 1) and "nadal są w bibliotece" in r["message"]
    method, path, query = [x for x in w.asked if x[0] == "POST"][-1]
    assert path == f"/jobs/{keys[0]}" and (query["model"], query["again"]) == ("drugi", "true")
    with db.closing(db.connect(c.app.state.settings.db_path)) as conn:
        assert db.get_setting(conn, clean.REDO) == {str(items[0]["id"]): [False, None]}     # wersje z wyciszeniami powstaną z nowych ścieżek
    w.places = 1
    r = c.post(f"{URL}/results/batch", json={"action": "again", "keys": keys[:3]}).json()
    assert (r["done"], r["skipped"]) == (1, 2) and "Zlecono 1 z 3" in r["message"]
    r = c.post(f"{URL}/results/batch", json={"action": "remove", "keys": [keys[0], "999999_1", "5_5"]}).json()
    assert (r["done"], r["skipped"]) == (2, 1) and [x["key"] for x in w.results] == keys[1:3]
    for bad in ({"action": "remove", "keys": []}, {"action": "x", "keys": ["1_1"]}, {"action": "again", "keys": ["1_1"], "model": "../x"}):
        assert c.post(f"{URL}/results/batch", json=bad).status_code == 422


def test_model_for_one_track_is_only_for_admin(q):
    c, w, items, keys = q
    t = items[0]["id"]
    d = c.get("/api/stems").json()
    assert d["models"] == [{"id": "kim", "name": "Kim"}, {"id": "drugi", "name": "Drugi"}] and d["model"] == "drugi"
    assert c.post(f"/api/tracks/{t}/stems", json={"model": "kim", "again": True}).status_code == 202
    assert w.asked[-1][2]["model"] == "kim" and w.asked[-1][2]["again"] == "true"
    c.post(f"/api/tracks/{t}/stems")
    assert not {"model", "again"} & set(w.asked[-1][2])
    c.put(URL, json={"access": "everyone"})
    c.post("/api/auth/logout")
    d = c.get("/api/stems").json()
    assert d["models"] == [] and d["model"] is None
    assert c.post(f"/api/tracks/{t}/stems", json={"again": True}).status_code in (401, 403)
