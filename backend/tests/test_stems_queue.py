"""Kolejka separacji w Ustawieniach: jedna lista ze zleceń w kontenerze i czekających w Melodexie."""
from __future__ import annotations

import json
import re

import pytest

from melodex import db, stems
from test_api import library, login, tracks  # noqa: F401 — fixture library
from test_stems import env  # noqa: F401

URL = "/api/settings/stems/queue"


class Worker:
    """Zachowanie prawdziwej usługi: /queue, /lyrics i /config."""
    def __init__(self):
        self.jobs, self.paused, self.full, self.old, self.offline = [], False, False, False, False

    def add(self, kind, key, status="queued", background=False, **more):
        self.jobs.append({"key": key, "kind": kind, "status": status, "progress": 0.4 if status == "processing" else 0.0, "error": None,
                          "title": "z kontenera", "artist": "x", "duration": 3, "background": background, "model": None, "created": 1.0, **more})

    def find(self, kind, key):
        found = [j for j in self.jobs if (j["kind"], j["key"]) == (kind, key)]
        if not found:
            raise stems.WorkerError(404, "Brak zadania")
        return found[0]

    def call(self, method, url, body=None, headers=None, timeout=10):
        path = url.split("?")[0]
        if self.offline:
            raise stems.Offline()
        if path == "/config":
            self.paused = json.loads(body)["paused"]
            return {}
        if path.startswith("/queue") and self.old:
            raise stems.WorkerError(404, "Not Found")
        if path == "/queue":
            return {"paused": self.paused, "jobs": [dict(j) for j in self.jobs]}
        if m := re.fullmatch(r"/lyrics/(\w+)", path):
            if method == "POST":
                if self.full:
                    raise stems.WorkerError(429, "Kolejka jest pełna")
                return self.add("lyrics", m[1])
            job = self.find("lyrics", m[1])
            return self.jobs.remove(job) if method == "DELETE" else {**job, "queue_position": 1}
        m = re.fullmatch(r"/queue/(\w+)/(\w+?)(/first)?", path)
        job = self.find(m[1], m[2])
        if not m[3]:
            return self.jobs.remove(job)
        if job["status"] != "queued":
            raise stems.WorkerError(404, "To zadanie już nie czeka")
        self.jobs.remove(job)
        self.jobs.insert(sum(j["status"] == "processing" for j in self.jobs), {**job, "background": False})


@pytest.fixture()
def q(env):  # noqa: F811
    c, _ = env
    login(c)
    w = Worker()
    c.app.state.stems.call = w.call
    items = tracks(c)["items"]
    conn = db.connect(c.app.state.settings.db_path)
    keys = {t["id"]: stems.StemsClient.key(conn.execute("SELECT * FROM tracks WHERE id=?", (t["id"],)).fetchone()) for t in items}
    yield c, w, conn, items, keys
    conn.close()


def wait_list(conn, track_id, manual=0, demand=0):
    conn.execute("INSERT INTO asr_jobs(track_id, mark, manual, demand, state) VALUES(?,'m',?,?,'waiting')", (track_id, manual, demand))


def shown(data):
    return [(x["kind"], x["key"], x["status"]) for x in data["items"]]


def test_only_for_admin_and_clear_errors(env):  # noqa: F811
    c, sock = env
    for method, url in (("GET", URL), ("PUT", URL), ("DELETE", URL), ("DELETE", f"{URL}/stems/1_1"), ("POST", f"{URL}/stems/1_1/first")):
        assert c.request(method, url, json={"paused": True} if method == "PUT" else None).status_code == 401
    login(c)
    none = {"paused": False, "total": 0, "items": []}
    assert c.get(URL).json() == {"state": "not_installed", **none}      # zwykły stan karty, nie błąd
    assert c.put(URL, json={"paused": True}).status_code == 503
    sock.parent.mkdir()
    assert c.get(URL).json() == {"state": "offline", **none}
    w = Worker()
    c.app.state.stems.call = w.call
    w.old = True
    assert c.get(URL).json() == {"state": "outdated", **none}
    r = c.put(URL, json={"paused": True})
    assert r.status_code == 409 and "Zaktualizuj" in r.json()["detail"] and not w.paused
    assert c.delete(f"{URL}/stems/..x").status_code == 422 and c.delete(f"{URL}/demo/1_1").status_code == 422


def test_one_list_with_names_and_fragments(q):
    c, w, conn, items, keys = q
    a, b, d = [t["id"] for t in items[:3]]
    w.add("stems", keys[a], "processing")
    w.add("stems", f"{b}_123")                      # fragment: klucz inny niż klucz utworu
    w.add("lyrics", keys[b], background=True)
    w.add("stems", "999999_1", "error", error="Nie udało się rozdzielić utworu")   # utworu nie ma już w bibliotece
    wait_list(conn, b)                              # ten sam, który jest już w kontenerze: bez powtórki
    wait_list(conn, d, manual=1)
    data = c.get(URL).json()
    assert shown(data) == [("stems", keys[a], "processing"), ("stems", f"{b}_123", "queued"), ("lyrics", keys[d], "queued"),
                           ("lyrics", keys[b], "queued"), ("stems", "999999_1", "error")]
    assert data["state"] == "online" and data["total"] == 5 and data["paused"] is False
    assert [x["part"] for x in data["items"]] == [False, True, False, False, False]
    assert data["items"][0]["title"] == items[0]["title"] and data["items"][0]["track_id"] == a
    assert data["items"][4]["title"] == "z kontenera" and data["items"][4]["track_id"] is None


def test_first_also_submits_what_melodex_still_holds(q):
    c, w, conn, items, keys = q
    a, b = items[0]["id"], items[1]["id"]
    w.add("stems", keys[a])
    wait_list(conn, b)
    w.full = True
    r = c.post(f"{URL}/lyrics/{keys[b]}/first")
    assert r.status_code == 409 and "pełną kolejkę" in r.json()["detail"]
    w.full = False
    r = c.post(f"{URL}/lyrics/{keys[b]}/first")
    assert r.status_code == 200 and shown(r.json())[0] == ("lyrics", keys[b], "queued")
    assert conn.execute("SELECT manual FROM asr_jobs WHERE track_id=?", (b,)).fetchone()[0] == 1   # koniec przebiegu go nie usunie
    assert shown(c.post(f"{URL}/stems/{keys[a]}/first").json())[0] == ("stems", keys[a], "queued")
    w.jobs[0]["status"] = "processing"
    assert c.post(f"{URL}/stems/{keys[a]}/first").status_code == 409


def test_remove_clear_and_pause(q):
    c, w, conn, items, keys = q
    a, b, d = [t["id"] for t in items[:3]]
    w.add("lyrics", keys[a], "processing")
    w.add("stems", keys[a])
    w.add("stems", keys[b], "error", error="x")
    w.add("lyrics", keys[b])
    for t in (a, b, d):
        wait_list(conn, t, manual=1)
    assert shown(c.delete(f"{URL}/lyrics/{keys[b]}").json()) == [
        ("lyrics", keys[a], "processing"), ("stems", keys[a], "queued"), ("lyrics", keys[d], "queued"), ("stems", keys[b], "error")]
    assert conn.execute("SELECT state FROM asr_jobs WHERE track_id=?", (b,)).fetchone()[0] == "done"
    assert c.delete(f"{URL}/stems/5_5").status_code == 200                              # skończyło się tuż przed kliknięciem
    assert c.put(URL, json={"paused": True}).json()["paused"] is True and w.paused
    assert c.put(URL, json={"paused": False}).json()["paused"] is False
    assert shown(c.delete(URL).json()) == [("lyrics", keys[a], "processing")]            # trwające kończy pracę
    assert [r[0] for r in conn.execute("SELECT track_id FROM asr_jobs WHERE state='waiting'")] == [a]
