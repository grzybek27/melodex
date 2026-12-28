"""Kolejka separacji w Ustawieniach: jedna lista ze zleceń w kontenerze i czekających w Melodexie."""
from __future__ import annotations

import json
import re
from datetime import timedelta

import pytest

from melodex import clean, db, stems, stems_queue_view
from test_api import library, login, tracks  # noqa: F401 — fixture library
from test_stems import env  # noqa: F401

URL = "/api/settings/stems/queue"
VIEW, BATCH = f"{URL}/view", f"{URL}/batch"
RUN = {"tasks": ["lyrics"], "source": "manual", "since": "", "started": "2026-01-01T00:00:00Z", "until": None, "done": {}, "failed": {}}


class Worker:
    """Zachowanie prawdziwej usługi: /queue, /jobs, /lyrics, /config i /status. history=None: wersja, która nie mierzy zadań."""
    def __init__(self):
        self.jobs, self.paused, self.full, self.old, self.offline = [], False, False, False, False
        self.history, self.places = None, 99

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
            return {"paused": self.paused, "jobs": [dict(j) for j in self.jobs], **({} if self.history is None else {"history": self.history})}
        if path == "/status":
            return {"version": "t", "config": {"threads": 2}, "system": {"cpus": 4, "memory": {"total": 8, "available": 6}, "disk": {"total": 9, "free": 5}},
                    "jobs": {"active": "1_1", "queued": 3}}
        if m := re.fullmatch(r"/jobs/(\w+)", path):
            if method == "GET":
                return self.find("stems", m[1])
            if method == "DELETE":
                return self.jobs.remove(self.find("stems", m[1]))
            if self.full:
                raise stems.WorkerError(429, "Kolejka jest pełna")
            self.jobs = [j for j in self.jobs if (j["kind"], j["key"]) != ("stems", m[1])]
            self.add("stems", m[1])
            return {"status": "queued", "files": None}
        if m := re.fullmatch(r"/lyrics/(\w+)", path):
            if method == "POST":
                if self.full or sum(j["status"] == "queued" for j in self.jobs) >= self.places:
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
    assert c.get(VIEW).status_code == 401 and c.post(BATCH, json={"action": "retry", "failed": True}).status_code == 401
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


def test_removed_work_does_not_come_back(q):
    """Usunięte rozdzielanie albo rozpoznawanie nie wraca do kolejki ze zlecenia wersji bez niepożądanych treści, które na nie czeka."""
    c, w, conn, items, keys = q
    a, b, d = [t["id"] for t in items[:3]]
    name = "0v100i100c1"

    def orders(**steps):
        conn.execute("DELETE FROM clean_jobs")
        for t, step in zip((a, b, d), steps.values()):
            conn.execute("INSERT INTO clean_jobs(track_id, name) VALUES(?, ?)", (t, name))
            c.app.state.clean._steps[(t, name)] = {"step": step, "status": "queued", "progress": 0, "queue_position": 0}

    def ended():
        return {r[0] for r in conn.execute("SELECT track_id FROM clean_jobs WHERE error = ?", (clean.REMOVED,))}

    orders(a="stems", b="stems", d="words")
    w.add("stems", keys[a], "error", error="x")            # krzyżyk przy starym błędzie usuwa tylko wpis z listy „Nieudane”, a zlecenie czeka już na następną próbę
    c.delete(f"{URL}/stems/{keys[a]}")
    w.add("stems", keys[a], "error", error="x")
    assert c.post(BATCH, json={"action": "remove", "failed": True}).json()["done"] == 1
    w.add("stems", f"{a}_1")                               # zadanie sprzed podmiany pliku
    c.delete(f"{URL}/stems/{a}_1")
    assert ended() == set() and w.jobs == []
    w.add("stems", keys[a]); w.add("stems", keys[b])
    c.delete(f"{URL}/stems/{b}_{10 ** 12 + 5}")            # fragment dema
    c.delete(f"{URL}/lyrics/{keys[b]}")
    assert ended() == set()
    c.delete(f"{URL}/stems/{keys[a]}")
    assert ended() == {a}
    wait_list(conn, d, manual=1)
    c.delete(f"{URL}/lyrics/{keys[d]}")
    assert ended() == {a, d}
    c.post(BATCH, json={"action": "remove", "items": refs(("stems", keys[b]))})
    assert ended() == {a, b, d}

    orders(a="stems", b="words", d="stems")
    c.delete(f"/api/tracks/{a}/stems")
    assert ended() == {a}
    orders(a="stems", b="words", d="stems")
    w.jobs.clear()
    w.add("stems", keys[a], "processing")
    c.delete(URL)                                          # „Wyczyść kolejkę” zostawia to, co właśnie trwa
    assert ended() == {b, d}


# --- pełny widok: strony, czasy, zmiany wielu zadań ------------------------------------------

def done(kind, key, duration, seconds, model=None, finished=1000.0):
    return {"kind": kind, "key": key, "model": model, "title": "z kontenera", "artist": "x", "duration": duration, "seconds": seconds, "finished": finished}


def refs(*pairs):
    return [{"kind": kind, "key": key} for kind, key in pairs]


def waiting(c, **params):
    return [(x["kind"], x["key"], x["position"], x["starts_in"], x["takes"]) for x in c.get(VIEW, params=params).json()["waiting"]["items"]]


def test_view_states(env):  # noqa: F811
    c, sock = env
    login(c)
    assert c.get(VIEW).json()["state"] == "not_installed"
    sock.parent.mkdir()
    assert c.get(VIEW).json()["state"] == "offline"
    assert c.post(BATCH, json={"action": "retry", "failed": True}).status_code == 503
    w = Worker()
    c.app.state.stems.call = w.call
    w.old = True
    d = c.get(VIEW).json()
    assert d["state"] == "outdated" and d["worker"]["queued"] == 3 and d["worker"]["disk"] == {"total": 9, "free": 5} and d["worker"]["active"] == "stems"
    assert c.post(BATCH, json={"action": "retry", "failed": True}).status_code == 409
    w.old = False
    d = c.get(VIEW).json()
    assert d["state"] == "online" and d["waiting"]["items"] == d["now"] == d["failed"]["items"] == [] and d["seconds"] == 0
    for body in ({"action": "first", "failed": True}, {"action": "remove"}, {"action": "remove", "items": refs(("stems", "x"))}, {"action": "x", "failed": True},
                 {"action": "remove", "items": refs(("stems", "1_1")) * 501}):
        assert c.post(BATCH, json=body).status_code == 422, body
    for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}, {"kind": "x"}):
        assert c.get(VIEW, params=params).status_code == 422, params


def test_view_estimates_from_measurements_and_pages(q):
    c, w, conn, items, keys = q
    a, b, d = [t["id"] for t in items[:3]]
    conn.execute("UPDATE tracks SET duration=100 WHERE id=?", (d,))
    w.history = [done("stems", f"{a}_5", 100, 200), done("lyrics", "999999_1", 100, 50, "cohere")]
    w.add("stems", keys[a], "processing", duration=100, elapsed=50.0, progress=0.5)
    w.add("stems", keys[b], duration=10)
    wait_list(conn, d, manual=1)
    r = c.get(VIEW).json()
    assert [(x["key"], x["left"], x["elapsed"]) for x in r["now"]] == [(keys[a], 50, 50.0)]      # własne tempo zadania
    assert waiting(c) == [("stems", keys[b], 1, 50, 20), ("lyrics", keys[d], 2, 70, 50)]
    assert r["seconds"] == 120 and r["pace"] == {"stems": 2.0, "lyrics": 0.5} and r["worker"]["cpus"] == 4
    assert r["recent"][0] == {"kind": "stems", "key": f"{a}_5", "track_id": a, "title": items[0]["title"], "artist": items[0]["artist"], "part": False,
                              "cover_url": items[0]["cover_url"], "duration": 100, "seconds": 200, "finished": "1970-01-01T00:16:40Z"}
    assert r["recent"][1]["track_id"] is None and r["recent"][1]["title"] == "z kontenera"
    assert waiting(c, limit=1, offset=1) == [("lyrics", keys[d], 2, 70, 50)]
    assert waiting(c, kind="lyrics") == waiting(c, q=items[2]["title"].upper()) == [("lyrics", keys[d], 2, 70, 50)]
    found = c.get(VIEW, params={"kind": "lyrics"}).json()["waiting"]
    assert (found["total"], found["matched"]) == (2, 1)
    assert waiting(c, q="zzz") == waiting(c, q="?!") == waiting(c, q=items[2]["title"], kind="stems") == []
    w.paused = True
    r = c.get(VIEW).json()
    assert [x["starts_in"] for x in r["waiting"]["items"]] == [None, None] and r["paused"] and r["seconds"] == 120


def test_view_does_not_guess(q):
    c, w, conn, items, keys = q
    a, b, d = [t["id"] for t in items[:3]]
    w.add("lyrics", keys[a], "processing", duration=100, progress=0.5)      # stary kontener: bez czasu startu i pomiarów
    w.add("stems", keys[b])
    wait_list(conn, a, manual=1)
    wait_list(conn, d, manual=1)
    r = c.get(VIEW).json()
    assert r["now"][0]["left"] is None and r["seconds"] is None and r["recent"] is None and r["pace"] == {"stems": None, "lyrics": None}
    assert [x["starts_in"] for x in r["waiting"]["items"]] == [None, None]
    db.set_setting(conn, "asr_pace", 2.0)                                   # tempo tekstów Melodex mierzy sam
    r = c.get(VIEW).json()
    assert r["now"][0]["left"] == 100 and [x["starts_in"] for x in r["waiting"]["items"]] == [100, None] and r["seconds"] is None


def test_newest_measurements_weigh_most_and_fragments_count_separately():
    history = [done("stems", "1_1", 100, 400)] * 3 + [done("stems", "1_1", 100, 200)] * 20 + [done("stems", f"1_{10 ** 12}", 30, 300)]
    pace = stems_queue_view.paces(history)
    assert 3.2 < pace["stems"] < 3.4 and pace["fragment"] == 10       # po trzech wolniejszych utworach średnia jest już blisko nowego tempa


def test_library_run_is_listed_and_can_be_changed(q):
    c, w, conn, items, keys = q
    db.set_setting(conn, "processing_run", RUN)
    r = c.get(VIEW).json()
    order = [x["key"] for x in r["waiting"]["items"]]
    assert sorted(order) == sorted(keys.values()) and r["library"] == len(order) and all(x["background"] for x in r["waiting"]["items"])
    assert c.post(BATCH, json={"action": "remove", "items": refs(("lyrics", order[0]))}).json() == {"done": 1, "skipped": 0, "message": None}
    assert [x[1] for x in waiting(c)] == order[1:]
    assert c.post(BATCH, json={"action": "first", "items": refs(("lyrics", order[-1]))}).json()["done"] == 1
    assert [x[1] for x in waiting(c)] == [order[-1], *order[1:-1]] and w.jobs[0]["key"] == order[-1]
    w.jobs[0]["status"] = "processing"
    assert shown(c.delete(URL).json()) == [("lyrics", order[-1], "processing")]
    assert db.get_setting(conn, "processing_run") is None and waiting(c) == []


def test_work_beyond_the_night_window_has_no_start_time(q):
    c, w, conn, items, keys = q
    conn.execute("UPDATE tracks SET duration=600")
    db.set_setting(conn, "asr_pace", 1.0)
    P = c.app.state.processing
    db.set_setting(conn, "processing_run", {**RUN, "until": (P.now() + timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M")})
    starts = [x[3] for x in waiting(c)]
    assert starts[:2] == [0, 600] and set(starts[2:]) <= {None}


def test_many_first_keep_order_and_make_room(q):
    c, w, conn, items, keys = q
    a, b, d = [t["id"] for t in items[:3]]
    for t in (a, b, d):
        wait_list(conn, t, manual=1)
    w.add("lyrics", keys[a])
    w.places = 1                                    # kontener ma miejsce na jedno czekające zadanie
    r = c.post(BATCH, json={"action": "first", "items": refs(("lyrics", keys[d]), ("lyrics", keys[b]))})
    assert r.json() == {"done": 2, "skipped": 0, "message": None}
    assert [j["key"] for j in w.jobs] == [keys[d]] and [x[1] for x in waiting(c)] == [keys[d], keys[b], keys[a]]
    assert c.post(BATCH, json={"action": "first", "items": refs(("stems", "5_5"))}).json() == {"done": 0, "skipped": 1, "message": "Część zadań już nie czeka"}


def test_failed_reasons_retry_and_dismiss(q):
    c, w, conn, items, keys = q
    a, b, d = [t["id"] for t in items[:3]]
    part = f"{b}_{10 ** 12 + 5}"
    w.add("stems", keys[a], "error", error="Nie udało się rozdzielić utworu", reason="memory")
    w.add("stems", part, "error", error="Nie udało się rozdzielić utworu")
    wait_list(conn, d)
    conn.execute("UPDATE asr_jobs SET state='error'")
    db.set_setting(conn, "asr_errors", {str(d): {"reason": "unreadable", "text": None}})
    failed = c.get(VIEW).json()["failed"]
    assert failed["total"] == 3 and [(x["key"], x["part"], x["retry"]) for x in failed["items"]] == [(part, True, False), (keys[a], False, True), (keys[d], False, True)]
    assert failed["items"][0]["error"] == "Nie udało się rozdzielić utworu." and "RAM" in failed["items"][1]["error"] and "otworzyć pliku" in failed["items"][2]["error"]
    w.full = True
    r = c.post(BATCH, json={"action": "retry", "items": refs(("stems", keys[a]))}).json()
    assert r["done"] == 0 and "pełna" in r["message"]
    w.full = False
    r = c.post(BATCH, json={"action": "retry", "failed": True}).json()
    assert (r["done"], r["skipped"]) == (2, 1) and "nikt nie czeka" in r["message"]     # wersji dema nikt już nie zamawia
    assert [x[1] for x in waiting(c)] == [keys[a], keys[d]]
    assert db.get_setting(conn, clean.REDO) == {str(a): [False, None]}                 # wersje z wyciszeniami powstaną z nowych ścieżek
    assert c.post(BATCH, json={"action": "remove", "failed": True}).json()["done"] == 1 and c.get(VIEW).json()["failed"] == {"total": 0, "items": []}
    conn.execute("UPDATE asr_jobs SET state='error'")
    assert c.post(BATCH, json={"action": "remove", "items": refs(("lyrics", keys[d]))}).json()["done"] == 1
    assert conn.execute("SELECT state FROM asr_jobs WHERE track_id=?", (d,)).fetchone()[0] == "done"


def test_clearing_the_queue_stops_versions_made_ahead(q):
    c, w, conn, items, keys = q
    db.set_setting(conn, "processing_run", {**RUN, "tasks": ["key", "clean"]})
    assert c.delete(URL).status_code == 200
    assert db.get_setting(conn, "processing_run")["tasks"] == ["key"]
