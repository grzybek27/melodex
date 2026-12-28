"""Mikser w innej tonacji i pobieranie własnego miksu (/api/tracks/{id}/mixes)."""
from __future__ import annotations

from dataclasses import replace

from fastapi import Depends, FastAPI, HTTPException, Path, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictBool, StrictInt

from . import access, clean, content, db, edits, home, mixes, pitch, processing, stems, tagcopy
from .clean_api import Kinds
from .config import MIME_TYPES, Settings


class MixRequest(BaseModel):
    """Bez głośności: plik dla odtwarzacza (dwa tory). Z obiema: gotowy miks do pobrania. `levelled`: z wyrównanym podkładem."""
    semitones: StrictInt = 0
    vocals: StrictInt | None = None
    instrumental: StrictInt | None = None
    levelled: StrictBool = False
    remove: Kinds = []      # rodzaje treści, na których wokal cichnie


def register(app: FastAPI) -> None:
    from .main import download_name, get_conn, is_admin, load_track, send_download, serve_file  # main importuje ten moduł

    S: Settings = app.state.settings
    P: pitch.PitchService = app.state.pitch
    W: stems.StemsClient = app.state.stems
    C: clean.CleanService = app.state.clean

    def allowed(request: Request, conn, spec: mixes.Spec, play: bool = False) -> None:
        on = processing.features(conn)
        if spec.clean and not is_admin(request, conn) and not (on["cleanmix"] or play and on["clean"]):
            raise HTTPException(403, "Wersje z wyciszonymi słowami są wyłączone")
        if not spec.clean and not {**stems.DEFAULTS, **db.get_setting(conn, "stems", {})}["enabled"]:
            raise HTTPException(404, "Separacja jest wyłączona")
        if spec.semitones and not on["pitch"]:
            raise HTTPException(404, "Zmiana tonacji jest wyłączona")
        if spec.clean and spec.levels == (100, 100) and not spec.levelled:    # sam utwór z wyciszeniami, bez zmiany głośności
            return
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

    def clean_out(conn, track: dict, spec: mixes.Spec) -> dict:
        found = C.state(conn, track, spec, may_order=False, shared=False)      # postęp innego zlecenia nie zrobi tego pliku
        url = f"/api/tracks/{track['id']}/mixes/{found['name']}/file" if found["status"] == "ready" else None
        return {"name": found["name"], "label": found["label"], "status": found["status"], "progress": found["progress"], "url": url,
                "error": found["message"] if found["status"] in ("error", "none", "unchecked") else None, "muted": found["muted"], "unplaced": found["unplaced"]}

    def not_ready(conn, track_id: int) -> str:
        """Czemu nie ma jeszcze miksu z wyciszeniami. Do sekcji na stronie utworu odsyła tylko wtedy, gdy administrator jej nie ukrył."""
        shown = "clean" in home.track_sections(conn)
        if C.running(conn, track_id):
            return "Wersja z wyciszeniami jest jeszcze przygotowywana. " + ("Postęp widać w części „Bez wybranych treści”" if shown else "Spróbuj ponownie za kilka minut")
        return ("Najpierw przygotuj wersję z wyciszeniami w części „Bez wybranych treści”" if shown else
                "Ten utwór nie ma jeszcze wersji z wyciszeniami. Zwykłą pobierzesz po wyłączeniu „Odtwarzaj bez wybranych treści” w ustawieniach konta")

    @app.post("/api/tracks/{track_id}/mixes")
    def order(track_id: int, body: MixRequest, request: Request, conn=Depends(get_conn)):
        if (body.vocals is None) != (body.instrumental is None):
            raise HTTPException(422, "Podaj głośność wokalu i podkładu")
        if min(body.vocals or 0, body.instrumental or 0) < 0:
            raise HTTPException(422, "Głośność nie może być ujemna")
        spec = checked(mixes.Spec(body.semitones, None if body.vocals is None else (body.vocals, body.instrumental), content.mask(body.remove),
                                  levelled=body.levelled))
        allowed(request, conn, spec)
        r = dict(load_track(conn, track_id, S))
        if spec.clean:
            known = C.analysis(conn, r)
            if known.checked and not known.found(spec.clean):       # nie ma czego wyciszać: zwykły miks
                spec = checked(replace(spec, clean=0))
                allowed(request, conn, spec)
        if spec.levels:
            access.charge(request, conn, [item(track_id, clean.narrow(known, spec) if spec.clean else spec)], check=True)   # nie licz pliku, którego konto i tak nie pobierze
        try:
            if spec.clean:
                if (made := clean_out(conn, r, spec))["status"] in ("none", "unchecked", "error"):
                    if C.missing(conn, r, known, spec):       # drogie kroki zleca tylko /clean
                        raise clean.Problem(not_ready(conn, track_id))
                    C.order(conn, r, spec)
                    made = clean_out(conn, r, spec)
                return JSONResponse(made, status_code=200 if made["status"] == "ready" else 202)
            job = mixes.request(P, W, edits.in_file(conn, r), spec, ready_stems(r, spec))
        except clean.Problem as exc:
            raise HTTPException(409, str(exc))
        except pitch.TooBusy:
            raise HTTPException(429, "Serwer przetwarza już inne utwory. Spróbuj za chwilę.")
        return JSONResponse(out(r, spec, job), status_code=200 if job.status == "ready" else 202)

    def find(track_id: int, name: str, request: Request, conn, play: bool = False) -> tuple[dict, mixes.Spec, pitch.Job | None]:
        spec = checked(name)
        allowed(request, conn, spec, play)
        r = dict(load_track(conn, track_id, S))
        if spec.clean:
            spec = C.spec(conn, r, spec)
            return r, spec, mixes.status(P, r, spec, None) if spec.spans else None
        return r, spec, mixes.status(P, r, spec, ready_stems(r, spec))

    @app.get("/api/tracks/{track_id}/mixes/{name}")
    def status(track_id: int, request: Request, name: str = Path(max_length=32), conn=Depends(get_conn)):
        r, spec, job = find(track_id, name, request, conn)
        return JSONResponse(clean_out(conn, r, spec) if spec.clean else out(r, spec, job), headers={"Cache-Control": "no-store"})

    @app.api_route("/api/tracks/{track_id}/mixes/{name}/stream", methods=["GET", "HEAD"])
    def stream(track_id: int, request: Request, name: str = Path(max_length=32), conn=Depends(get_conn)):
        """Odtwarzanie utworu z wyciszonymi słowami. Własne głośności tylko do pobrania, bo to liczy limit."""
        r, spec, job = find(track_id, name, request, conn, play=True)
        if not spec.clean or spec.levels not in (None, (100, 100)):
            raise HTTPException(404, "Ten miks można tylko pobrać")
        if job is None or job.status != "ready":
            raise HTTPException(409, "Ta wersja nie jest jeszcze gotowa")
        P.touch(job)
        return serve_file(request, job.out_path, MIME_TYPES[mixes.extension(spec, r)], None)

    @app.api_route("/api/tracks/{track_id}/mixes/{name}/file", methods=["GET", "HEAD"])
    def file(track_id: int, request: Request, name: str = Path(max_length=32), conn=Depends(get_conn)):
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
        response = serve_file(request, job.out_path, MIME_TYPES[ext], f"{download_name(r).rsplit('.', 1)[0]} ({spec.label.replace(':', '')}).{ext}", copy=copy)
        return send_download(request, conn, response, item(track_id, spec), track_id)
