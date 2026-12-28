"""Endpointy separacji wokal/podkład (/api/stems, /api/tracks/{id}/stems, /api/settings/stems)."""
from __future__ import annotations

import json
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import access, db, edits, processing, stems, tagcopy
from .config import Settings


class StemsOrder(BaseModel):
    """Tylko dla administratora: inny model niż w ustawieniach i rozdzielenie gotowego utworu od nowa."""
    model: str | None = Field(None, pattern=r"^[a-z0-9_-]{1,40}$")
    again: bool = False


class StemsSettingsUpdate(BaseModel):
    """Pola pominięte zostają bez zmian. `worker` trafia do kontenera separacji i tam jest walidowane."""
    enabled: bool | None = None
    access: Literal["admin", "everyone"] | None = None
    max_minutes: int | None = Field(None, ge=1, le=60)
    worker: dict[str, str | int | bool] | None = None


def register(app: FastAPI) -> None:
    from .main import (  # main importuje ten moduł
        content_disposition, download_name, get_conn, has_full_access, is_admin, load_track, require_admin, send_download, serve_file)

    S: Settings = app.state.settings
    W: stems.StemsClient = app.state.stems

    @app.exception_handler(stems.Offline)
    def offline(_request: Request, _exc: stems.Offline):
        return JSONResponse({"detail": "Kontener separacji jest niedostępny"}, status_code=503)

    @app.exception_handler(stems.WorkerError)
    def worker_error(_request: Request, exc: stems.WorkerError):
        status = exc.status if exc.status < 500 or exc.status in (503, 507) else 502
        return JSONResponse({"detail": exc.detail}, status_code=status)

    def config(conn) -> dict:
        return {**stems.DEFAULTS, **db.get_setting(conn, "stems", {})}

    def may_order(request: Request, conn, cfg: dict) -> bool:
        return is_admin(request, conn) or (cfg["access"] == "everyone" and has_full_access(request, conn))

    def track(track_id: int, conn):
        if not config(conn)["enabled"]:
            raise HTTPException(404, "Separacja jest wyłączona")
        return load_track(conn, track_id, S)

    def offered(request: Request, conn, *names: str) -> bool:
        """Czy ta osoba ma którąś z funkcji słuchacza (Ustawienia → „Funkcje”)."""
        on = processing.features(conn)
        return is_admin(request, conn) or any(on[n] for n in names)

    def mixes() -> dict:
        """Kontener separacji sprzed miksera nie zna pliku z dwoma torami, a trochę nowszy: miksera z wyrównanym podkładem."""
        try:
            return W.status()
        except (stems.Offline, stems.WorkerError):
            return {}

    def job_out(r, job: dict) -> dict:
        base = f"/api/tracks/{r['id']}/stems"
        files = job["files"] or {}
        can = mixes() if files else {}
        return {"status": job["status"], "progress": job["progress"], "error": job["error"],
                "queue_position": job["queue_position"], "model": job.get("model"), "model_id": job.get("model_id"),
                "mix_url": f"{base}/mix/stream" if can.get("mix") else None,
                "mix_level_url": f"{base}/mix_level/stream" if can.get("mix_level") and "instrumental_level" in files else None,
                "stems": [{"id": s, "label": label.capitalize(), "size": files[s]["size"], "format": files[s]["ext"],
                           "stream_url": f"{base}/{s}/stream", "download_url": f"{base}/{s}/download"}
                          for s, label in stems.STEMS.items() if s in files]}

    # --- katalog ---------------------------------------------------------------------

    @app.get("/api/stems")
    def info(request: Request, conn=Depends(get_conn)):
        """Dla strony produktu: czy pokazać separację i czy ta osoba może ją zlecić."""
        cfg = config(conn)
        available, worker = False, {}
        if cfg["enabled"]:
            try:
                worker = W.status()
                available = True
            except (stems.Offline, stems.WorkerError):
                pass
        models = [{"id": m["id"], "name": m["name"]} for m in worker.get("models", ()) if m["kind"] == "stems" and m["ready"]] if is_admin(request, conn) else []
        return {"available": available, "models": models, "model": (worker.get("config") or {}).get("separation_model") if models else None, "can_order": bool(available and may_order(request, conn, cfg)),
                "max_minutes": cfg["max_minutes"]}

    @app.post("/api/tracks/{track_id}/stems")
    def order(track_id: int, request: Request, body: StemsOrder | None = None, conn=Depends(get_conn)):
        r = track(track_id, conn)
        cfg = config(conn)
        if not may_order(request, conn, cfg):
            raise HTTPException(401, "Separację może zlecić tylko administrator")
        if not r["duration"] or r["duration"] > cfg["max_minutes"] * 60:
            raise HTTPException(422, f"Separacja działa dla utworów do {cfg['max_minutes']} min")
        body = body or StemsOrder()
        if (body.model or body.again) and not is_admin(request, conn):
            raise HTTPException(403, "Model wybiera administrator")
        job = W.order(edits.in_file(conn, r), body.model, body.again)
        if job["status"] != "ready":
            app.state.clean.redo(conn, track_id, job)
        return JSONResponse(job_out(r, job), status_code=200 if job["status"] == "ready" else 202)

    @app.get("/api/tracks/{track_id}/stems")
    def status(track_id: int, conn=Depends(get_conn)):
        r = track(track_id, conn)
        job = W.job(r)
        if job is None:  # normalny stan strony produktu, nie błąd
            return {"status": "none", "progress": 0, "error": None, "queue_position": 0, "model": None, "model_id": None, "mix_url": None, "mix_level_url": None, "stems": []}
        return job_out(r, job)

    @app.delete("/api/tracks/{track_id}/stems", status_code=204, dependencies=[Depends(require_admin)])
    def cancel(track_id: int, conn=Depends(get_conn)):
        r = load_track(conn, track_id, S)
        app.state.clean.drop(conn, lambda i: i == track_id, "stems")
        W.cancel(r)
        return Response(status_code=204)

    def stem_name(r, stem: str, media_type: str | None) -> str:
        return f"{download_name(r).rsplit('.', 1)[0]} ({stems.STEMS[stem]}).{'flac' if media_type == 'audio/flac' else 'mp3'}"

    def serve(track_id: int, stem: str, request: Request, conn, attachment: bool) -> Response:
        if stem not in stems.STEMS:
            raise HTTPException(404, "Nieznana ścieżka")
        r = track(track_id, conn)
        item = f"stem:{track_id}:{stem}"
        if attachment:
            access.charge(request, conn, [item], check=True)  # przed otwarciem pliku w kontenerze separacji
            if changes := edits.for_download(conn, r, S.cover_edits, stems.STEMS[stem]):
                src = stems.StemSource(W, r, stem)
                if copy := tagcopy.make(src, changes) if src.size else None:
                    return send_download(request, conn, serve_file(request, None, src.media_type, stem_name(r, stem, src.media_type), copy=copy), item, track_id)
        code, headers, chunks = W.open_file(r, stem, request.method, request.headers)
        headers["Cache-Control"] = "no-cache"
        if attachment and code < 400:
            headers["Content-Disposition"] = content_disposition(stem_name(r, stem, headers.get("content-type")))
        response = StreamingResponse(chunks, status_code=code, headers=headers)
        return send_download(request, conn, response, item, track_id) if attachment else response

    @app.api_route("/api/tracks/{track_id}/stems/mix/stream", methods=["GET", "HEAD"])
    @app.api_route("/api/tracks/{track_id}/stems/mix_level/stream", methods=["GET", "HEAD"])
    def mix_stream(track_id: int, request: Request, conn=Depends(get_conn)):
        """Wokal i podkład (oryginalny albo wyrównany) w jednym pliku FLAC z 4 kanałami: przeglądarka sama ustawia ich głośność."""
        if not offered(request, conn, "mixer", "karaoke"):
            raise HTTPException(403, "Mikser jest wyłączony")
        code, headers, chunks = W.open_file(track(track_id, conn), request.url.path.split("/")[-2], request.method, request.headers)
        headers["Cache-Control"] = "no-cache"
        return StreamingResponse(chunks, status_code=code, headers=headers)

    @app.get("/api/tracks/{track_id}/karaoke")
    def karaoke(track_id: int, request: Request, conn=Depends(get_conn)):
        """Tekst z czasami. Cały tekst jest chroniony prawem autorskim, więc użytkownicy dostają go dopiero po włączeniu funkcji."""
        if not offered(request, conn, "karaoke"):
            raise HTTPException(403, "Karaoke jest wyłączone")
        load_track(conn, track_id, S)
        row = conn.execute("SELECT lines FROM lyrics WHERE track_id=?", (track_id,)).fetchone()
        lines = json.loads(row["lines"]) if row and row["lines"] else []
        return JSONResponse({"lines": [{k: x[k] for k in ("start", "end", "text")} for x in lines]}, headers={"Cache-Control": "no-store"})

    @app.api_route("/api/tracks/{track_id}/stems/{stem}/stream", methods=["GET", "HEAD"])
    def stream(track_id: int, stem: str, request: Request, conn=Depends(get_conn)):
        return serve(track_id, stem, request, conn, False)

    @app.api_route("/api/tracks/{track_id}/stems/{stem}/download", methods=["GET", "HEAD"])
    def download(track_id: int, stem: str, request: Request, conn=Depends(get_conn)):
        return serve(track_id, stem, request, conn, True)

    # --- ustawienia (administrator) -----------------------------------------------------

    def settings_out(conn) -> dict:
        try:
            worker, state = W.status(), "online"
        except (stems.Offline, stems.WorkerError):
            worker, state = None, "offline" if W.installed else "not_installed"
        return {**config(conn), "state": state, "worker": worker}

    @app.get("/api/settings/stems", dependencies=[Depends(require_admin)])
    def get_settings(conn=Depends(get_conn)):
        return settings_out(conn)

    @app.put("/api/settings/stems", dependencies=[Depends(require_admin)])
    def put_settings(body: StemsSettingsUpdate, conn=Depends(get_conn)):
        if body.worker:
            W.configure(body.worker)  # najpierw kontener: przy błędzie nic nie zapisujemy
        changes = body.model_dump(exclude_none=True, exclude={"worker"})
        if changes:
            db.set_setting(conn, "stems", {**config(conn), **changes})
        return settings_out(conn)

    @app.delete("/api/settings/stems/cache", dependencies=[Depends(require_admin)])
    def cache_clear():
        return W.clear_cache()
