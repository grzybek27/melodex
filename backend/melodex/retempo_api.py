"""Utwór w innym tempie: /api/tracks/{id}/retimed. Kontrakt: docs/API.md, „Utwór w innym tempie”."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from . import bpm, edits, pitch, processing, retempo, tagcopy
from .config import MIME_TYPES, Settings
from .users_api import RowId

URL = "/api/tracks/{track_id}/retimed"
Name = Annotated[str, Path(max_length=12)]


class Retimed(BaseModel):
    model_config = ConfigDict(extra="forbid")
    speed: float = Field(ge=retempo.MIN_SPEED / 10, le=retempo.MAX_SPEED / 10, allow_inf_nan=False)      # procent zwykłego tempa
    semitones: StrictInt = Field(0, ge=pitch.MIN_SEMITONES, le=pitch.MAX_SEMITONES)


def register(app: FastAPI) -> None:
    from .main import download_name, get_conn, is_admin, load_track, send_download, serve_file  # main importuje ten moduł

    S: Settings = app.state.settings
    P: pitch.PitchService = app.state.pitch

    def switched_on(request: Request, conn=Depends(get_conn)) -> None:
        on = processing.features(conn)
        if not (on["retempo"] and on["tempo"] or is_admin(request, conn)):
            raise HTTPException(404, "Pobieranie w innym tempie jest wyłączone")

    on = [Depends(switched_on)]

    def track_of(track_id: RowId, conn=Depends(get_conn)):
        return load_track(conn, track_id, S)

    def in_tune(conn, semitones: int) -> None:
        if semitones and not processing.features(conn)["pitch"]:
            raise HTTPException(404, "Zmiana tonacji jest wyłączona")

    def out(track_id: int, speed: int, job: pitch.Job) -> dict:
        name = f"{job.semitones}-{speed}"
        url = f"/api/tracks/{track_id}/retimed/{name}" if job.status == "ready" else None
        return {"name": name, "label": retempo.label_of(speed, job.semitones), "speed": speed / 10, "semitones": job.semitones, "status": job.status,
                "progress": round(job.progress, 3), "error": job.error, "stream_url": url and f"{url}/stream", "download_url": url and f"{url}/file"}

    def find(conn, track, name: str) -> tuple[int, pitch.Job]:
        m = retempo.NAME.fullmatch(name)
        speed, semitones = (int(m[2]), int(m[1])) if m else (0, 0)
        in_tune(conn, semitones)
        job = retempo.status(P, dict(track), speed, semitones) if retempo.MIN_SPEED <= speed <= retempo.MAX_SPEED and abs(semitones) <= pitch.MAX_SEMITONES else None
        if job is None:
            raise HTTPException(404, "Tej wersji już nie ma. Przygotuj ją ponownie")
        return speed, job

    def ready(job: pitch.Job) -> pitch.Job:
        if job.status != "ready":
            raise HTTPException(409, "Ta wersja nie jest jeszcze gotowa")
        P.touch(job)
        return job

    @app.post(URL, dependencies=on)
    def order(body: Retimed, track=Depends(track_of), conn=Depends(get_conn)):
        speed = round(body.speed * 10)
        in_tune(conn, body.semitones)
        if speed == 1000:
            raise HTTPException(422, "To jest zwykłe tempo tego utworu. Wybierz inne")
        if (track["duration"] or 0) > pitch.MAX_DURATION:
            raise HTTPException(422, "Ten utwór jest za długi, żeby zmienić jego tempo")
        known = bpm.public(track) if processing.features(conn)["bpm"] else None
        try:
            job = retempo.request(P, edits.in_file(conn, dict(track)), speed, body.semitones, known["value"] if known and known["sure"] else None)
        except pitch.TooBusy:
            raise HTTPException(429, "Serwer przetwarza już inne utwory. Spróbuj za chwilę.") from None
        return JSONResponse(out(track["id"], speed, job), status_code=200 if job.status == "ready" else 202)

    @app.get(URL + "/{name}", dependencies=on)
    def status(name: Name, track=Depends(track_of), conn=Depends(get_conn)):
        return JSONResponse(out(track["id"], *find(conn, track, name)), headers={"Cache-Control": "no-store"})

    @app.api_route(URL + "/{name}/stream", methods=["GET", "HEAD"], dependencies=on)
    def stream(name: Name, request: Request, track=Depends(track_of), conn=Depends(get_conn)):
        return serve_file(request, ready(find(conn, track, name)[1]).out_path, MIME_TYPES[pitch.output_ext(track["format"])], None)

    @app.api_route(URL + "/{name}/file", methods=["GET", "HEAD"], dependencies=on)
    def file(name: Name, request: Request, track=Depends(track_of), conn=Depends(get_conn)):
        r = dict(track)
        speed, job = find(conn, track, name)
        ready(job)
        label, ext = retempo.label_of(speed, job.semitones), pitch.output_ext(r["format"])
        changes, st = edits.for_download(conn, r, S.cover_edits, label), job.out_path.stat()
        copy = tagcopy.make(tagcopy.FileSource(job.out_path, f"{job.out_path.name}-{st.st_ino}-{st.st_size}"), changes) if changes else None   # jak w mixes_api
        response = serve_file(request, job.out_path, MIME_TYPES[ext], f"{download_name(r).rsplit('.', 1)[0]} ({label}).{ext}", copy=copy)
        return send_download(request, conn, response, f"tempo:{r['id']}:{name}", r["id"])
