"""Wersja bez perkusji i bez basu (/api/tracks/{id}/instruments). Osobny dodatek, domyślnie wyłączony.

Liczy je kontener separacji osobnym, lżejszym modelem i trzyma obok wokalu i podkładu. Rozdzielanie na wokal i podkład działa
tak samo z tym dodatkiem i bez niego.
"""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from . import access, db, edits, processing, stems, tagcopy
from .config import Settings

NAMES = {"no_drums": "bez perkusji", "no_bass": "bez basu"}
MODEL = "scformer"
URL = "/api/tracks/{track_id}/instruments"
NO_STORE = {"Cache-Control": "no-store"}


def register(app: FastAPI) -> None:
    from .main import content_disposition, download_name, get_conn, has_full_access, is_admin, load_track, send_download, serve_file  # main importuje ten moduł

    S: Settings = app.state.settings
    W: stems.StemsClient = app.state.stems

    def track_of(track_id: int, conn=Depends(get_conn)):
        if not processing.features(conn)["instruments"]:
            raise HTTPException(404, "Wersje bez perkusji i bez basu są wyłączone")
        return load_track(conn, track_id, S)

    def config(conn) -> dict:
        return {**stems.DEFAULTS, **db.get_setting(conn, "stems", {})}

    def may_order(request: Request, conn) -> bool:
        """Zlecać mogą te same osoby co rozdzielanie na wokal i podkład."""
        return is_admin(request, conn) or (config(conn)["access"] == "everyone" and has_full_access(request, conn))

    def out(track_id: int, job: dict) -> dict:
        files, base = job["files"] or {}, f"/api/tracks/{track_id}/instruments"
        return {"status": job["status"], "progress": job["progress"], "error": job["error"], "queue_position": job["queue_position"],
                "versions": [{"id": n, "label": label.capitalize(), "size": files[n]["size"], "format": files[n]["ext"],
                              "stream_url": f"{base}/{n}/stream", "download_url": f"{base}/{n}/download"} for n, label in NAMES.items() if n in files]}

    def model_state() -> dict:
        """Czy kontener może przyjąć zlecenie. state: ready | outdated (stara wersja kontenera) | model (brak modelu) | downloading | offline."""
        try:
            s = W.status()
        except (stems.Offline, stems.WorkerError):
            return {"state": "offline"}
        if s.get("instruments"):
            return {"state": "ready"}
        found = next((m for m in s.get("models", ()) if m["id"] == MODEL), None)
        if found is None:
            return {"state": "outdated"}
        d = found.get("download") or {}
        return {"state": "downloading", "download": d["progress"]} if d.get("active") else {"state": "model", "error": d.get("error")}

    @app.get(URL)
    def status(request: Request, track=Depends(track_of), conn=Depends(get_conn)):
        can, limit = may_order(request, conn), config(conn)["max_minutes"]
        try:
            job = W.instruments(track)
        except stems.Offline:
            return JSONResponse({"status": "none", "versions": [], "can_order": can, "max_minutes": limit, "worker": {"state": "offline"}}, headers=NO_STORE)
        body = out(track["id"], job) if job else {"status": "none", "progress": 0, "error": None, "queue_position": 0, "versions": []}
        # Stan kontenera liczy też zajęte miejsce, więc pytamy o niego tylko przed zleceniem.
        return JSONResponse({**body, "can_order": can, "max_minutes": limit, "worker": model_state() if body["status"] in ("none", "error") else {"state": "ready"}}, headers=NO_STORE)

    @app.post(URL)
    def order(request: Request, track=Depends(track_of), conn=Depends(get_conn)):
        if not may_order(request, conn):
            raise HTTPException(403, "Wersję bez perkusji i bez basu może zlecić tylko administrator")
        limit = config(conn)["max_minutes"]
        if not track["duration"] or track["duration"] > limit * 60:
            raise HTTPException(422, f"Działa dla utworów do {limit} min")
        try:
            job = W.order_instruments(edits.in_file(conn, track))
        except stems.WorkerError as exc:
            if exc.status in (404, 405):
                raise HTTPException(409, "Zaktualizuj kontener separacji, żeby korzystać z tej funkcji") from None
            raise
        return JSONResponse({**out(track["id"], job), "can_order": True, "max_minutes": limit, "worker": {"state": "ready"}}, status_code=200 if job["status"] == "ready" else 202)

    def file_name(track, name: str, media_type: str | None) -> str:
        return f"{download_name(track).rsplit('.', 1)[0]} ({NAMES[name]}).{'flac' if media_type == 'audio/flac' else 'mp3'}"

    def serve(track, name: str, request: Request, conn, attachment: bool) -> Response:
        if name not in NAMES:
            raise HTTPException(404, "Nieznana wersja")
        track_id, item = track["id"], f"stem:{track['id']}:{name}"
        if attachment:
            access.charge(request, conn, [item], check=True)  # przed otwarciem pliku w kontenerze separacji
            if changes := edits.for_download(conn, track, S.cover_edits, NAMES[name]):
                src = stems.StemSource(W, track, name, "instruments")
                if copy := tagcopy.make(src, changes) if src.size else None:
                    return send_download(request, conn, serve_file(request, None, src.media_type, file_name(track, name, src.media_type), copy=copy), item, track_id)
        code, headers, chunks = W.open_file(track, name, request.method, request.headers, "instruments")
        headers["Cache-Control"] = "no-cache"
        if attachment and code < 400:
            headers["Content-Disposition"] = content_disposition(file_name(track, name, headers.get("content-type")))
        response = StreamingResponse(chunks, status_code=code, headers=headers)
        return send_download(request, conn, response, item, track_id) if attachment else response

    @app.api_route(URL + "/{name}/stream", methods=["GET", "HEAD"])
    def stream(name: str, request: Request, track=Depends(track_of), conn=Depends(get_conn)):
        return serve(track, name, request, conn, False)

    @app.api_route(URL + "/{name}/download", methods=["GET", "HEAD"])
    def download(name: str, request: Request, track=Depends(track_of), conn=Depends(get_conn)):
        return serve(track, name, request, conn, True)
