"""Tempo utworu: GET i PUT /api/tracks/{id}/bpm oraz postęp dla administratora, GET /api/settings/bpm."""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import bpm, processing


class BpmUpdate(BaseModel):
    """`value: null` przywraca wynik automatyczny. Pole jest wymagane, żeby pusty PUT niczego nie skasował."""
    value: float | None = Field(ge=bpm.LOW, le=bpm.HIGH, allow_inf_nan=False)


def register(app: FastAPI) -> None:
    from .main import get_conn, load_track, require_admin  # main importuje ten moduł

    state, S = app.state, app.state.settings

    def busy() -> bool:
        """Skan, zmiana tonacji, miks, demo i tonacja mają pierwszeństwo."""
        return bool(state.scanner.state.running or state.pitch._pending() or state.keys._waiting or state.keys._slot.locked() or state.demo._cpu.locked()
                    or any(j.status != "error" for j in list(state.demo._jobs.values())))

    B = state.bpm = bpm.BpmService(S.db_path, busy)

    def enabled(conn=Depends(get_conn)):
        if not processing.features(conn)["bpm"]:
            raise HTTPException(404, "Tempo utworów jest wyłączone")
        return conn

    @app.get("/api/tracks/{track_id}/bpm")
    def get_bpm(track_id: int, conn=Depends(enabled)):
        """Zapisany wynik od razu; brakujący jest liczony w tle, a odpowiedź to `processing`."""
        load_track(conn, track_id, S)
        return B.describe(conn, track_id)

    @app.put("/api/tracks/{track_id}/bpm", dependencies=[Depends(require_admin)])
    def put_bpm(track_id: int, body: BpmUpdate, conn=Depends(enabled)):
        load_track(conn, track_id, S)
        bpm.set_manual(conn, track_id, body.value)
        return B.describe(conn, track_id)

    @app.get("/api/settings/bpm", dependencies=[Depends(require_admin)])
    def summary(conn=Depends(get_conn)):
        return B.summary(conn)
