"""Demo utworu z refrenem: odsłuch, poprawka administratora i ustawienia (/api/tracks/{id}/demo, /api/settings/demo)."""
from __future__ import annotations

import logging
import os
import shutil
from typing import Any

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from . import db, demo, pitch, processing
from .config import Settings

log = logging.getLogger(__name__)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) < 1e9


def register(app: FastAPI) -> None:
    from .main import get_conn, load_track, require_admin, serve_file  # main importuje ten moduł

    S: Settings = app.state.settings
    with db.closing(db.connect(S.db_path)) as conn:
        conn.executescript(demo.SCHEMA)
        saved = db.get_setting(conn, "demo", {})
    default_mb = int(os.environ.get("MELODEX_DEMO_CACHE_MB", "1024"))
    D = app.state.demo = demo.DemoService(S.data_dir / "cache" / "demo", lambda: db.connect(S.db_path), saved.get("limit_mb", default_mb))

    def check_semitones(n: int) -> None:
        if not pitch.MIN_SEMITONES <= n <= pitch.MAX_SEMITONES:
            raise HTTPException(422, f"Tonacja musi być w zakresie {pitch.MIN_SEMITONES}…+{pitch.MAX_SEMITONES} półtonów")

    def load(conn, track_id: int) -> tuple[dict, demo.Plan]:
        load_track(conn, track_id, S)  # 404: brak utworu, plik niedostępny lub poza biblioteką
        track = D.load(conn, track_id)
        if track is None:
            raise HTTPException(404, "Nie znaleziono utworu")
        return track, D.plan(track, D.settings(conn)["duration"])

    def allowed(conn, semitones: int) -> None:
        on = processing.features(conn)
        if not on["demo"]:
            raise HTTPException(403, "Odsłuch dem jest wyłączony")
        if semitones and not on["pitch"]:
            raise HTTPException(404, "Zmiana tonacji jest wyłączona")

    def info(conn, track_id: int, semitones: int = 0) -> dict:
        track, plan = load(conn, track_id)
        job = D.job(track_id, semitones)
        if D.ready(track, plan, semitones):
            status = "ready"
        elif job and job.status != "error":
            status = "processing"
        else:
            status = "error" if job or plan.error else "none"
        return {"status": status, "start": plan.start, "duration": plan.duration, "source": plan.source,
                "confidence": plan.confidence}

    def serve_demo(request: Request, conn, track_id: int, semitones: int = 0) -> Response:
        allowed(conn, semitones)
        track, plan = load(conn, track_id)
        if plan.source != "manual":  # refren z tekstu jest pewniejszy: brakujący tekst rozpozna się w tle, a demo poprawi samo
            app.state.processing.listened(conn, track_id, demo=True)
        if path := D.ready(track, plan, semitones):
            try:
                os.utime(path)  # ostatnio używany: sprzątanie usunie go później
                return serve_file(request, path, "audio/mpeg", None)
            except FileNotFoundError:  # usunięty przez sprzątanie w tej samej chwili
                pass
        try:
            job = D.request(track_id, semitones)
        except pitch.TooBusy:
            raise HTTPException(429, "Serwer przygotowuje już inne dema. Spróbuj za chwilę.")
        if job.status == "error":
            raise HTTPException(422, "Nie udało się przygotować dema tego utworu")
        return JSONResponse({"status": "processing"}, status_code=202, headers={"Cache-Control": "no-store"})

    app.state.serve_demo = serve_demo  # to samo oddaje /stream osobom bez pełnego dostępu (main.py)

    @app.api_route("/api/tracks/{track_id}/demo", methods=["GET", "HEAD"])
    def get_demo(track_id: int, request: Request, semitones: int = Query(0), conn=Depends(get_conn)):
        check_semitones(semitones)
        return serve_demo(request, conn, track_id, semitones)

    @app.get("/api/tracks/{track_id}/demo/info")
    def demo_info(track_id: int, semitones: int = Query(0), conn=Depends(get_conn)):
        check_semitones(semitones)
        allowed(conn, semitones)
        return info(conn, track_id, semitones)

    def changed(conn, track_id: int) -> dict:
        """Nowe demo robi się od razu; pełna kolejka nie szkodzi, bo zrobi się przy pierwszym odsłuchu."""
        D.forget(track_id)
        track, plan = load(conn, track_id)
        if not D.ready(track, plan, 0):
            try:
                D.request(track_id, 0)
            except pitch.TooBusy:
                pass
        return info(conn, track_id)

    @app.put("/api/tracks/{track_id}/demo", dependencies=[Depends(require_admin)])
    def put_demo(track_id: int, body: Any = Body(None), conn=Depends(get_conn)):
        track, _ = load(conn, track_id)
        body = body if isinstance(body, dict) else {}
        start, length = body.get("start"), body.get("duration")
        total = track["duration"]
        if not _number(start) or start < 0:
            raise HTTPException(422, "Podaj początek dema w sekundach")
        shortest = min(demo.MIN_SECONDS, total) if total else demo.MIN_SECONDS
        if length is not None and (not _number(length) or not shortest <= length <= demo.MAX_SECONDS):
            raise HTTPException(422, f"Długość dema musi być w zakresie {demo.MIN_SECONDS}–{demo.MAX_SECONDS} s")
        if total:
            wanted = length if length is not None else min(D.settings(conn)["duration"], total * demo.MAX_SHARE)
            if start + wanted > total + 0.05:
                raise HTTPException(422, "Demo nie mieści się w utworze")
            if length is None:
                length = wanted if wanted < D.settings(conn)["duration"] else None  # krótki utwór: nie rośnie z ustawieniem
        conn.execute("INSERT INTO track_demos(track_id, manual_start, manual_duration) VALUES(?, ?, ?) ON CONFLICT(track_id) "
                     "DO UPDATE SET manual_start=excluded.manual_start, manual_duration=excluded.manual_duration",
                     (track_id, start, length))
        return changed(conn, track_id)

    @app.delete("/api/tracks/{track_id}/demo", dependencies=[Depends(require_admin)])
    def delete_demo(track_id: int, conn=Depends(get_conn)):
        load(conn, track_id)
        conn.execute("UPDATE track_demos SET manual_start = NULL, manual_duration = NULL WHERE track_id = ?", (track_id,))
        return changed(conn, track_id)

    def settings_out(conn) -> dict:
        cfg = D.settings(conn)
        state = D.progress()
        return {"duration": cfg["duration"], "min_duration": demo.MIN_SECONDS, "max_duration": demo.MAX_SECONDS,
                "state": {"running": D.filling, **state}, "limit_mb": D.cache_limit // (1024 * 1024), "min_limit_mb": demo.MIN_LIMIT_MB, "max_limit_mb": demo.MAX_LIMIT_MB,
                "free_bytes": shutil.disk_usage(D.cache_dir).free, **D.usage()}

    @app.get("/api/settings/demo", dependencies=[Depends(require_admin)])
    def get_demo_settings(conn=Depends(get_conn)):
        return settings_out(conn)

    @app.put("/api/settings/demo", dependencies=[Depends(require_admin)])
    def put_demo_settings(body: Any = Body(None), conn=Depends(get_conn)):
        body = body if isinstance(body, dict) else {}
        cfg = D.settings(conn)
        if "duration" in body:
            if not _number(body["duration"]) or not demo.MIN_SECONDS <= body["duration"] <= demo.MAX_SECONDS:
                raise HTTPException(422, f"Długość dema musi być w zakresie {demo.MIN_SECONDS}–{demo.MAX_SECONDS} s")
            cfg["duration"] = body["duration"]
        if "limit_mb" in body:
            if not isinstance(body["limit_mb"], int) or not _number(body["limit_mb"]) or not demo.MIN_LIMIT_MB <= body["limit_mb"] <= demo.MAX_LIMIT_MB:
                raise HTTPException(422, f"Limit miejsca musi być w zakresie {demo.MIN_LIMIT_MB}–{demo.MAX_LIMIT_MB} MB")
            cfg["limit_mb"] = body["limit_mb"]
        db.set_setting(conn, "demo", {k: cfg[k] for k in ("duration", "limit_mb") if k in cfg})
        if "limit_mb" in body:
            D.set_limit(body["limit_mb"])
        D.poke()
        return settings_out(conn)
