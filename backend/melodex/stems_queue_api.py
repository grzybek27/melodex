"""Kolejka kontenera separacji w Ustawieniach (/api/settings/stems/queue): podgląd, kolejność, usuwanie, wstrzymanie.

Zlecenia rozpoznawania tekstu trzyma Melodex (asr_jobs) i podaje je kontenerowi po trochu, a separacje od razu trafiają
do kontenera. Tutaj obie listy są jedną. Pełny widok z czasami, stronami i zmianami wielu zadań: stems_queue_view.py.
"""
from __future__ import annotations

import json
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Path
from pydantic import BaseModel

from . import asr, clean, stems, stems_queue_view

LIMIT = 200     # tyle pozycji pokazuje panel; `total` podaje wszystkie
Key = Path(pattern=r"^\d{1,18}_\d{1,18}$")
Kind = Literal["stems", "lyrics", "instruments"]


class QueueUpdate(BaseModel):
    paused: bool


def worker_queue(W: stems.StemsClient) -> dict:
    try:
        return W.call("GET", "/queue", timeout=5)
    except stems.WorkerError as exc:
        if exc.status == 404:   # kontener sprzed kolejki w panelu
            raise HTTPException(409, "Zaktualizuj kontener separacji, żeby zarządzać kolejką")
        raise


def whole_queue(conn, W: stems.StemsClient) -> dict:
    """{paused, items}: zadania z kontenera razem z tymi, które czekają jeszcze w Melodexie."""
    q = worker_queue(W)
    jobs = q["jobs"]
    ids = {int(j["key"].split("_")[0]) for j in jobs}
    tracks = {r["id"]: r for r in conn.execute(
        f"SELECT * FROM tracks WHERE id IN ({','.join('?' * len(ids))})", list(ids))} if ids else {}

    def item(j: dict, r) -> dict:
        # Klucz inny niż klucz utworu: fragment (demo) albo plik podmieniony od zlecenia.
        whole = r is not None and W.key(r) == j["key"]
        return {"kind": j["kind"], "key": j["key"], "track_id": r["id"] if r is not None else None,
                "title": r["title"] if r is not None else j["title"], "artist": r["artist"] if r is not None else j["artist"],
                "part": r is not None and not whole, **{k: j[k] for k in ("status", "progress", "error", "background", "duration")}}

    items = [item(j, tracks.get(int(j["key"].split("_")[0]))) for j in jobs]
    known = {j["key"] for j in jobs if j["kind"] == "lyrics"}
    # Zlecenia, na które w kontenerze nie ma jeszcze miejsca, w kolejności z pętli rozpoznawania.
    extra = []
    for r in conn.execute("SELECT t.*, j.manual, j.demand FROM asr_jobs j JOIN tracks t ON t.id = j.track_id "
                          "WHERE j.state='waiting' ORDER BY j.manual DESC, j.demand DESC, j.rowid"):
        if (key := W.key(r)) not in known:
            extra.append(item({"kind": "lyrics", "key": key, "status": "queued", "progress": 0.0, "error": None,
                               "background": not (r["manual"] or r["demand"]), "duration": r["duration"]}, r))
    rank = {"processing": 0, "queued": 1, "error": 3}
    items = sorted(items + extra, key=lambda x: (rank[x["status"]], x["status"] == "queued" and x["background"]))
    return {"paused": q["paused"], "items": items}


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    W: stems.StemsClient = app.state.stems
    A: asr.AsrService = app.state.asr
    C: clean.CleanService = app.state.clean
    ADMIN = [Depends(require_admin)]

    def lyrics_track(conn, key: str):
        """Utwór czekający na rozpoznanie pod tym kluczem albo None."""
        r = conn.execute("SELECT t.* FROM asr_jobs j JOIN tracks t ON t.id = j.track_id WHERE j.state='waiting' AND t.id=?",
                         (int(key.split("_")[0]),)).fetchone()
        return r if r is not None and W.key(r) == key else None

    def queue_out(conn) -> dict:
        q = whole_queue(conn, W)
        return {"state": "online", "paused": q["paused"], "total": len(q["items"]), "items": q["items"][:LIMIT]}

    @app.get("/api/settings/stems/queue", dependencies=ADMIN)
    def get_queue(conn=Depends(get_conn)):
        """Brak kontenera to zwykły stan karty w Ustawieniach, nie błąd. Zmiany kolejki zwracają wtedy 503 albo 409."""
        try:
            return queue_out(conn)
        except stems.Offline:
            state = "offline" if W.installed else "not_installed"
        except HTTPException:
            state = "outdated"
        return {"state": state, "paused": False, "total": 0, "items": []}

    @app.put("/api/settings/stems/queue", dependencies=ADMIN)
    def put_queue(body: QueueUpdate, conn=Depends(get_conn)):
        worker_queue(W)             # stary kontener odrzuciłby nieznane ustawienie mniej zrozumiałym komunikatem
        W.configure({"paused": body.paused})
        return queue_out(conn)

    @app.post("/api/settings/stems/queue/{kind}/{key}/first", dependencies=ADMIN)
    def move_first(kind: Kind, key: str = Key, conn=Depends(get_conn)):
        r = lyrics_track(conn, key) if kind == "lyrics" else None
        if r is not None:
            A.push(conn, r)
        try:
            W.call("POST", f"/queue/{kind}/{key}/first")
        except stems.WorkerError as exc:
            if exc.status != 404:
                raise
            raise HTTPException(409, "Kontener ma już pełną kolejkę. Usuń coś albo spróbuj za chwilę." if r is not None
                                else "To zadanie już nie czeka")
        return queue_out(conn)

    @app.delete("/api/settings/stems/queue/{kind}/{key}", dependencies=ADMIN)
    def remove(kind: Kind, key: str = Key, conn=Depends(get_conn)):
        """Przerywa albo usuwa z kolejki. Gotowe ścieżki i teksty zostają."""
        r = lyrics_track(conn, key) if kind == "lyrics" else None
        if r is not None:
            A.cancel(conn, r, only_job=True)
        else:
            stems_queue_view.forget_orders(C, conn, kind, key)
            drop(kind, key)
        return queue_out(conn)

    def drop(kind: str, key: str) -> None:
        try:
            W.call("DELETE", f"/queue/{kind}/{key}")
        except stems.WorkerError as exc:
            if exc.status != 404:   # skończyło się tuż przed kliknięciem
                raise

    @app.delete("/api/settings/stems/queue", dependencies=ADMIN)
    def clear(conn=Depends(get_conn)):
        """Usuwa wszystko, co czeka lub się nie udało, także teksty przygotowywane na zapas. Trwające zadanie kończy pracę."""
        jobs = worker_queue(W)["jobs"]
        running = [r["id"] for j in jobs if j["kind"] == "lyrics" and j["status"] == "processing" and (r := lyrics_track(conn, j["key"])) is not None]
        kept = json.dumps(running)
        busy = {stems_queue_view.id_of(j["key"]) for j in jobs if j["status"] == "processing" and j["kind"] != "instruments" and not stems_queue_view.is_fragment(j["key"])}
        C.drop(conn, lambda track_id: track_id not in busy, "words", "stems")      # także te, na które w kontenerze nie było jeszcze miejsca
        # Bieżący utwór z biblioteki przestaje do niej należeć, bo koniec przebiegu by go przerwał.
        conn.execute("UPDATE asr_jobs SET demand=1 WHERE state='waiting' AND manual=0 AND track_id IN (SELECT value FROM json_each(?))", (kept,))
        app.state.processing.drop_task(conn, "lyrics")
        app.state.processing.drop_task(conn, "clean")
        conn.execute("UPDATE asr_jobs SET state='done', manual=0, demand=0 WHERE state IN ('waiting', 'error') AND track_id NOT IN (SELECT value FROM json_each(?))", (kept,))
        for j in jobs:
            if j["status"] != "processing":
                drop(j["kind"], j["key"])
        return queue_out(conn)

    stems_queue_view.register(app, lambda: worker_queue(W), drop)
