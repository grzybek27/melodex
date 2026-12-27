"""Mikser w innej tonacji i pobieranie własnego miksu (/api/tracks/{id}/mixes)."""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Path, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictBool, StrictInt

from . import access, db, edits, mixes, pitch, processing, stems, tagcopy
from .config import MIME_TYPES, Settings


class MixRequest(BaseModel):
    """Bez głośności: plik dla odtwarzacza (dwa tory). Z obiema: gotowy miks do pobrania. `levelled`: z wyrównanym podkładem."""
    semitones: StrictInt = 0
    vocals: StrictInt | None = None
    instrumental: StrictInt | None = None
    levelled: StrictBool = False


def register(app: FastAPI) -> None:
    from .main import download_name, get_conn, is_admin, load_track, send_download, serve_file  # main importuje ten moduł

    S: Settings = app.state.settings
    P: pitch.PitchService = app.state.pitch
    W: stems.StemsClient = app.state.stems

    def allowed(request: Request, conn, spec: mixes.Spec) -> None:
        on = processing.features(conn)
        if not {**stems.DEFAULTS, **db.get_setting(conn, "stems", {})}["enabled"]:
            raise HTTPException(404, "Separacja jest wyłączona")
        if spec.semitones and not on["pitch"]:
            raise HTTPException(404, "Zmiana tonacji jest wyłączona")
        wanted = ("mixdown",) if spec.levels else ("mixer", "karaoke")
        if not (is_admin(request, conn) or any(on[f] for f in wanted)):
            raise HTTPException(403, "Pobieranie miksu jest wyłączone" if spec.levels else "Mikser jest wyłączony")

    def checked(name_or_spec) -> mixes.Spec:
        spec = mixes.parse(name_or_spec) if isinstance(name_or_spec, str) else name_or_spec
        if spec is None:
            raise HTTPException(404, "Nie ma takiego miksu")
        if spec.problem:
            raise HTTPException(422, spec.problem)
        return spec

    def item(track_id: int, spec: mixes.Spec) -> str:
        return f"mix:{track_id}:{spec.name}"

    def ready_stems(track: dict, spec: mixes.Spec) -> dict:
        job, worker = W.job(track), W.status()
        if job is None or job["status"] != "ready" or not worker.get("mix"):
            raise HTTPException(409, "Najpierw rozdziel utwór na wokal i podkład")
        if spec.levelled and not (spec.backing in job["files"] and worker.get("mix_level")):
            raise HTTPException(409, "Ten utwór nie ma wyrównanego podkładu. Rozdziel go ponownie")
        return job

    def out(track: dict, spec: mixes.Spec, job: pitch.Job | None) -> dict:
        if job is None:   # normalny stan strony produktu, nie błąd
            return {"name": spec.name, "label": spec.label, "status": "none", "progress": 0, "error": None, "url": None}
        ready = job.status == "ready"
        url = f"/api/tracks/{track['id']}/mixes/{spec.name}/file" if ready else None
        return {"name": spec.name, "label": spec.label, "status": job.status, "progress": round(job.progress, 3), "error": job.error, "url": url}

    @app.post("/api/tracks/{track_id}/mixes")
    def order(track_id: int, body: MixRequest, request: Request, conn=Depends(get_conn)):
        if (body.vocals is None) != (body.instrumental is None):
            raise HTTPException(422, "Podaj głośność wokalu i podkładu")
        if min(body.vocals or 0, body.instrumental or 0) < 0:
            raise HTTPException(422, "Głośność nie może być ujemna")
        spec = checked(mixes.Spec(body.semitones, None if body.vocals is None else (body.vocals, body.instrumental), body.levelled))
        allowed(request, conn, spec)
        r = dict(load_track(conn, track_id, S))
        if spec.levels:
            access.charge(request, conn, [item(track_id, spec)], check=True)   # nie licz pliku, którego konto i tak nie pobierze
        try:
            job = mixes.request(P, W, edits.in_file(conn, r), spec, ready_stems(r, spec))
        except pitch.TooBusy:
            raise HTTPException(429, "Serwer przetwarza już inne utwory. Spróbuj za chwilę.")
        return JSONResponse(out(r, spec, job), status_code=200 if job.status == "ready" else 202)

    def find(track_id: int, name: str, request: Request, conn) -> tuple[dict, mixes.Spec, pitch.Job | None]:
        spec = checked(name)
        allowed(request, conn, spec)
        r = dict(load_track(conn, track_id, S))
        return r, spec, mixes.status(P, r, spec, ready_stems(r, spec))

    @app.get("/api/tracks/{track_id}/mixes/{name}")
    def status(track_id: int, request: Request, name: str = Path(max_length=12), conn=Depends(get_conn)):
        r, spec, job = find(track_id, name, request, conn)
        return JSONResponse(out(r, spec, job), headers={"Cache-Control": "no-store"})

    @app.api_route("/api/tracks/{track_id}/mixes/{name}/file", methods=["GET", "HEAD"])
    def file(track_id: int, request: Request, name: str = Path(max_length=12), conn=Depends(get_conn)):
        """Plik miksera do odtwarzacza albo gotowy miks jako pobranie."""
        r, spec, job = find(track_id, name, request, conn)
        if job is None or job.status != "ready":
            raise HTTPException(409, "Ten miks nie jest jeszcze gotowy")
        P.touch(job)
        ext = mixes.extension(spec, r)
        if not spec.levels:
            return serve_file(request, job.out_path, MIME_TYPES[ext], None)
        changes, st = edits.for_download(conn, r, S.cover_edits, spec.label), job.out_path.stat()
        copy = tagcopy.make(tagcopy.FileSource(job.out_path, f"{job.out_path.name}-{st.st_ino}-{st.st_size}"), changes) if changes else None   # wersja jak w pitch_download
        response = serve_file(request, job.out_path, MIME_TYPES[ext], f"{download_name(r).rsplit('.', 1)[0]} ({spec.label}).{ext}", copy=copy)
        return send_download(request, conn, response, item(track_id, spec), track_id)
