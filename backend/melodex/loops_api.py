"""Zapisane fragmenty: /api/me/loops/{track_id}. Kontrakt: docs/API.md, „Zapisane fragmenty”."""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from . import loops, processing
from .users_api import RowId

URL = "/api/me/loops/{track_id}"
Second = Field(ge=0, le=86400, allow_inf_nan=False)


class Loop(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=500)
    start: float = Second
    end: float = Second
    tempo: StrictInt = Field(100, ge=loops.SLOWEST, le=loops.FASTEST)


def register(app: FastAPI) -> None:
    from .main import get_conn, is_admin, load_track, require_user  # main importuje ten moduł

    def switched_on(request: Request, conn=Depends(get_conn)) -> None:
        on = processing.features(conn)
        if not (on["loops"] and on["tempo"] or is_admin(request, conn)):
            raise HTTPException(404, "Zapisywanie fragmentów jest wyłączone")

    def track(track_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        return load_track(conn, track_id, app.state.settings)

    def saved(call, *args) -> dict:
        try:
            return call(*args)
        except loops.Missing:
            raise HTTPException(404, "Tego fragmentu już nie ma. Odśwież stronę.")
        except loops.Full as e:
            raise HTTPException(409, str(e))
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.get(URL)
    def get_loops(t=Depends(track), user=Depends(require_user), conn=Depends(get_conn)):
        return JSONResponse({"items": loops.of_track(conn, user["id"], t["id"])}, headers={"Cache-Control": "no-store"})

    @app.post(URL, status_code=201, dependencies=[Depends(switched_on)])
    def add_loop(body: Loop, t=Depends(track), user=Depends(require_user), conn=Depends(get_conn)):
        return saved(loops.add, conn, user["id"], t, body.name, body.start, body.end, body.tempo)

    @app.put(URL + "/{loop_id}", dependencies=[Depends(switched_on)])
    def change_loop(loop_id: RowId, body: Loop, t=Depends(track), user=Depends(require_user), conn=Depends(get_conn)):
        return saved(loops.change, conn, user["id"], t, loop_id, body.name, body.start, body.end, body.tempo)

    @app.delete(URL + "/{loop_id}", status_code=204)
    def remove_loop(track_id: RowId, loop_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        """Działa także po wyłączeniu funkcji i bez pliku utworu: swoje dane można usunąć zawsze."""
        loops.remove(conn, user["id"], track_id, loop_id)
        return Response(status_code=204)
