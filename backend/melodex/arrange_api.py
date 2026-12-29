"""Własny układ utworu: /api/tracks/{id}/arranged i zapisane układy /api/me/arrangements/{id}. Kontrakt: docs/API.md, „Własny układ utworu”."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import access, arrange, edits, loops, pitch, processing, tagcopy
from .config import MIME_TYPES, Settings
from .users_api import RowId

MINE = "/api/me/arrangements/{track_id}"
Second = Annotated[float, Field(ge=0, le=86400, allow_inf_nan=False)]
Name = Annotated[str, Path(max_length=24)]


class Arrangement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parts: list[tuple[Second, Second]] = Field(max_length=200)
    ending: StrictBool = False
    semitones: StrictInt = Field(0, ge=pitch.MIN_SEMITONES, le=pitch.MAX_SEMITONES)


class Saved(Arrangement):
    name: str = Field(max_length=500)


def register(app: FastAPI) -> None:
    from .main import download_name, get_conn, is_admin, load_track, require_user, send_download, serve_file  # main importuje ten moduł

    S: Settings = app.state.settings
    P: pitch.PitchService = app.state.pitch

    def switched_on(request: Request, conn=Depends(get_conn)) -> None:
        if not (processing.features(conn)["arrange"] or is_admin(request, conn)):
            raise HTTPException(404, "Własny układ utworu jest wyłączony")

    on = [Depends(switched_on)]

    def track_of(track_id: RowId, conn=Depends(get_conn)):
        return load_track(conn, track_id, S)

    def spec_of(conn, track, body: Arrangement) -> arrange.Spec:
        if body.semitones and not processing.features(conn)["pitch"]:
            raise HTTPException(404, "Zmiana tonacji jest wyłączona")
        try:
            return arrange.Spec(arrange.checked(body.parts, track["duration"]), body.ending, body.semitones)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    def out(track_id: int, name: str, job: pitch.Job) -> dict:
        url = f"/api/tracks/{track_id}/arranged/{name}" if job.status == "ready" else None
        return {"name": name, "label": arrange.label_of(job.semitones), "status": job.status, "progress": round(job.progress, 3), "error": job.error,
                "stream_url": url and f"{url}/stream", "download_url": url and f"{url}/file"}

    def find(conn, track, name: str) -> pitch.Job:
        m = arrange.NAME.fullmatch(name)
        if m and int(m[1]) and not processing.features(conn)["pitch"]:
            raise HTTPException(404, "Zmiana tonacji jest wyłączona")
        job = arrange.status(P, dict(track), int(m[1]), m[2]) if m and abs(int(m[1])) <= pitch.MAX_SEMITONES else None
        if job is None:
            raise HTTPException(404, "Tej wersji już nie ma. Przygotuj ją ponownie")
        return job

    def ready(job: pitch.Job) -> pitch.Job:
        if job.status != "ready":
            raise HTTPException(409, "Ta wersja nie jest jeszcze gotowa")
        P.touch(job)
        return job

    @app.post("/api/tracks/{track_id}/arranged", dependencies=on)
    def order(body: Arrangement, track=Depends(track_of), conn=Depends(get_conn)):
        spec = spec_of(conn, track, body)
        if arrange.unchanged(spec, track["duration"]):
            raise HTTPException(422, "To jest cały utwór bez zmian. Wytnij, przestaw albo powtórz którąś część")
        try:
            job = arrange.request(P, edits.in_file(conn, dict(track)), spec)
        except pitch.TooBusy:
            raise HTTPException(429, "Serwer przetwarza już inne utwory. Spróbuj za chwilę.") from None
        return JSONResponse(out(track["id"], spec.name, job), status_code=200 if job.status == "ready" else 202)

    @app.get("/api/tracks/{track_id}/arranged/{name}", dependencies=on)
    def status(name: Name, track=Depends(track_of), conn=Depends(get_conn)):
        return JSONResponse(out(track["id"], name, find(conn, track, name)), headers={"Cache-Control": "no-store"})

    @app.api_route("/api/tracks/{track_id}/arranged/{name}/stream", methods=["GET", "HEAD"], dependencies=on)
    def stream(name: Name, request: Request, track=Depends(track_of), conn=Depends(get_conn)):
        return serve_file(request, ready(find(conn, track, name)).out_path, MIME_TYPES[pitch.output_ext(track["format"])], None)

    @app.api_route("/api/tracks/{track_id}/arranged/{name}/file", methods=["GET", "HEAD"], dependencies=on)
    def file(name: Name, request: Request, track=Depends(track_of), conn=Depends(get_conn)):
        r, job = dict(track), ready(find(conn, track, name))
        label, ext = arrange.label_of(job.semitones), pitch.output_ext(r["format"])
        changes, st = edits.for_download(conn, r, S.cover_edits, label), job.out_path.stat()
        copy = tagcopy.make(tagcopy.FileSource(job.out_path, f"{job.out_path.name}-{st.st_ino}-{st.st_size}"), changes) if changes else None   # jak w mixes_api
        response = serve_file(request, job.out_path, MIME_TYPES[ext], f"{download_name(r).rsplit('.', 1)[0]} ({label}).{ext}", copy=copy)
        return send_download(request, conn, response, f"arr:{r['id']}:{name}", r["id"])

    # --- zapisane układy: tylko własne -------------------------------------------------------------------------------------

    def saved(call, *args) -> dict:
        try:
            return call(*args)
        except arrange.Missing:
            raise HTTPException(404, "Tego układu już nie ma. Odśwież stronę.") from None
        except arrange.Full as exc:
            raise HTTPException(409, str(exc)) from None

    def name_of(body: Saved) -> str:
        try:
            return loops.clean_name(body.name)
        except ValueError as exc:
            raise HTTPException(422, str(exc).replace("fragmentu", "układu")) from None

    @app.get(MINE)
    def mine(track=Depends(track_of), user=Depends(require_user), conn=Depends(get_conn)):
        return JSONResponse({"items": arrange.of_track(conn, user["id"], track["id"])}, headers={"Cache-Control": "no-store"})

    @app.post(MINE, status_code=201, dependencies=on)
    def add(body: Saved, track=Depends(track_of), user=Depends(require_user), conn=Depends(get_conn)):
        return saved(arrange.add, conn, user["id"], track["id"], name_of(body), spec_of(conn, track, body))

    @app.put(MINE + "/{item_id}", dependencies=on)
    def change(item_id: RowId, body: Saved, track=Depends(track_of), user=Depends(require_user), conn=Depends(get_conn)):
        return saved(arrange.change, conn, user["id"], track["id"], item_id, name_of(body), spec_of(conn, track, body))

    @app.delete(MINE + "/{item_id}", status_code=204)
    def remove(track_id: RowId, item_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        """Działa także po wyłączeniu funkcji i bez pliku utworu: swoje dane można usunąć zawsze."""
        arrange.remove(conn, user["id"], track_id, item_id)
        return Response(status_code=204)
