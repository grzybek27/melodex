"""Wersja utworu z wyciszonymi słowami (/api/tracks/{id}/clean). Gotowy plik oddaje mixes_api. Teksty i miejsca widzi tylko administrator."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

from . import clean, content, mixes, pitch, processing
from .config import Settings
from .content_api import Kind

Kinds = Annotated[list[Kind], Field(max_length=20)]


class CleanOrder(BaseModel):
    """`mixer`: plik z osobnym wokalem i podkładem dla miksera, inaczej zwykły utwór. `levelled`: mikser z wyrównanym podkładem."""
    kinds: Annotated[list[Kind], Field(min_length=1, max_length=20)] = ["vulgar"]
    semitones: int = Field(0, ge=pitch.MIN_SEMITONES, le=pitch.MAX_SEMITONES)
    mixer: bool = False
    levelled: bool = False


class Moment(BaseModel):
    start: float = Field(ge=0, le=86400, allow_inf_nan=False)
    end: float = Field(ge=0, le=86400, allow_inf_nan=False)
    kind: Kind

    @model_validator(mode="after")
    def order(self) -> "Moment":
        if self.end <= self.start:
            raise ValueError("koniec miejsca musi być po początku")
        return self


class Unplaced(BaseModel):
    kind: Kind
    text: str = Field(max_length=2000)


class PlacesEdit(BaseModel):
    """Całość ręcznych poprawek: dodane miejsca, pominięte miejsca automatu i załatwione treści bez czasu."""
    add: list[Moment] = Field([], max_length=500)
    skip: list[Moment] = Field([], max_length=500)
    done: list[Unplaced] = Field([], max_length=500)


class Verdict(BaseModel):
    track_id: int = Field(ge=1, le=2**53)
    place: Moment
    verdict: Literal["keep", "remove", "undo"]


def register(app: FastAPI) -> None:
    from .main import get_conn, has_full_access, is_admin, load_track, require_admin, track_out  # main importuje ten moduł

    S: Settings = app.state.settings
    C: clean.CleanService = app.state.clean

    def allowed(request: Request, conn, spec: mixes.Spec) -> None:
        on = processing.features(conn)
        if not is_admin(request, conn) and not (on["cleanmix"] or on["clean"]):
            raise HTTPException(403, "Wersje z wyciszonymi słowami są wyłączone")
        if spec.semitones and not on["pitch"]:
            raise HTTPException(404, "Zmiana tonacji jest wyłączona")

    def make(kinds: list[str], semitones: int, mixer: bool, levelled: bool) -> mixes.Spec:
        return mixes.Spec(semitones, None if mixer else (100, 100), content.mask(kinds), levelled=mixer and levelled)

    def may_order(request: Request, conn) -> bool:
        """Rozdzielanie i rozpoznawanie są drogie, więc prawo do nich jest takie samo jak do separacji."""
        return is_admin(request, conn) or (C.settings(conn)["access"] == "everyone" and has_full_access(request, conn))

    def out(request: Request, conn, track, spec: mixes.Spec) -> dict:
        full = has_full_access(request, conn)
        found = C.state(conn, track, spec, may_order=may_order(request, conn))
        found.pop("shared", None)
        if not (processing.features(conn)["content"] or is_admin(request, conn)):     # oznaczenia treści są wyłączone
            del found["present"]
        version, base = found.pop("version", None), f"/api/tracks/{track['id']}/mixes/{found['name']}"
        may_download = is_admin(request, conn) or processing.features(conn)["cleanmix"]
        return {**found, "can_order": found["can_order"] and full,
                "url": f"{base}/stream?v={version}" if version and full else None,
                "download_url": f"{base}/file" if version and full and spec.levels and may_download else None}

    @app.get("/api/tracks/{track_id}/clean")
    def status(track_id: int, request: Request, kinds: Annotated[list[Kind], Query(min_length=1, max_length=20)] = ["vulgar"],
               semitones: int = Query(0, ge=pitch.MIN_SEMITONES, le=pitch.MAX_SEMITONES), mixer: bool = False, levelled: bool = False, conn=Depends(get_conn)):
        """Co wiadomo o tej wersji i czego jej brakuje. Bez cytatów, dla każdego."""
        spec = make(kinds, semitones, mixer, levelled)
        allowed(request, conn, spec)
        return JSONResponse(out(request, conn, load_track(conn, track_id, S), spec), headers={"Cache-Control": "no-store"})

    @app.post("/api/tracks/{track_id}/clean")
    def order(track_id: int, body: CleanOrder, request: Request, conn=Depends(get_conn)):
        """Jedno zlecenie na wszystko: rozpoznanie czasów słów, rozdzielenie i miks, po kolei. Robi tylko to, czego brakuje."""
        spec = make(body.kinds, body.semitones, body.mixer, body.levelled)
        allowed(request, conn, spec)
        track = load_track(conn, track_id, S)
        now = C.state(conn, track, spec, may_order=may_order(request, conn))
        if now["status"] in ("none", "unchecked", "error") or now.get("shared") and may_order(request, conn):   # wspólna praca trwa: dopisz, co ma z niej powstać
            if not now["can_order"] and not now.get("shared"):
                raise HTTPException(409 if may_order(request, conn) else 403, now["message"] or "Tę wersję może przygotować tylko administrator.")
            try:
                C.order(conn, track, spec)
            except clean.Problem as exc:
                raise HTTPException(409, str(exc))
            except pitch.TooBusy:
                raise HTTPException(429, "Serwer przetwarza już inne utwory. Spróbuj za chwilę.")
        made = out(request, conn, track, spec)
        return JSONResponse(made, status_code=202 if made["status"] in ("queued", "processing") else 200)

    def places_out(conn, track) -> dict:
        a = C.analysis(conn, track)
        return {"checked": a.checked, "timed": a.timed, "length": a.length, "places": [p._asdict() for p in a.places], "skipped": [p._asdict() for p in a.skipped],
                "unplaced": [{"kind": kind, "text": text} for kind, text in a.lost], "edits": edits_out(C.edits(conn, track))}

    def edits_out(own: dict) -> dict:
        moments = lambda rows: [{"start": a, "end": b, "kind": k} for a, b, k in rows]  # noqa: E731
        return {"add": moments(own["add"]), "skip": moments(own["skip"]), "done": [{"kind": k, "text": t} for k, t in own["done"]]}

    @app.get("/api/tracks/{track_id}/clean/places", dependencies=[Depends(require_admin)])
    def places(track_id: int, conn=Depends(get_conn)):
        return JSONResponse(places_out(conn, load_track(conn, track_id, S)), headers={"Cache-Control": "no-store"})

    @app.put("/api/tracks/{track_id}/clean/places", dependencies=[Depends(require_admin)])
    def put_places(track_id: int, body: PlacesEdit, conn=Depends(get_conn)):
        track = load_track(conn, track_id, S)
        length = C.analysis(conn, track).length
        if length and any(m.start >= length for m in body.add):
            raise HTTPException(422, "To miejsce jest już po końcu utworu")
        C.save_edits(conn, track, {"add": [[m.start, m.end, m.kind] for m in body.add], "skip": [[m.start, m.end, m.kind] for m in body.skip],
                                   "done": [[d.kind, d.text] for d in body.done], "ok": C.edits(conn, track)["ok"]})
        return places_out(conn, track)

    @app.get("/api/settings/clean/review", dependencies=[Depends(require_admin)])
    def review(kind: Kind | None = None, after: str | None = Query(None, pattern=r"^\d{1,15}-\d{1,15}$"), limit: int = Query(30, ge=1, le=100), conn=Depends(get_conn)):
        """`next`: wartość `after` następnej strony; null = koniec."""
        mask = content.mask([kind]) if kind else content.rules.ALL
        found, more = C.review(conn, mask, after and tuple(map(int, after.split("-"))), limit)
        return JSONResponse({"items": [{"track": track_out(t), "places": [p._asdict() for p in places]} for t, places in found],
                             "next": more and "%d-%d" % more, "untimed": C.untimed(conn, mask)}, headers={"Cache-Control": "no-store"})

    @app.post("/api/settings/clean/review", status_code=204, dependencies=[Depends(require_admin)])
    def decide(body: Verdict, conn=Depends(get_conn)):
        track = conn.execute("SELECT * FROM tracks WHERE id = ?", (body.track_id,)).fetchone()      # plik nie musi być teraz dostępny
        if track is None:
            raise HTTPException(404, "Nie znaleziono utworu")
        C.decide(conn, track, (body.place.start, body.place.end, body.place.kind), body.verdict)
