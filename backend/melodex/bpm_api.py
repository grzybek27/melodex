"""Tempo utworu: GET i PUT /api/tracks/{id}/bpm, metronom GET /api/tracks/{id}/beats oraz postęp dla administratora, GET /api/settings/bpm."""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import bpm, metronome, processing


class BpmUpdate(BaseModel):
    """`value: null` przywraca wynik automatyczny. Pole jest wymagane, żeby pusty PUT niczego nie skasował."""
    value: float | None = Field(ge=bpm.LOW, le=bpm.HIGH, allow_inf_nan=False)


def register(app: FastAPI) -> None:
    from .main import get_conn, is_admin, load_track, require_admin  # main importuje ten moduł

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

    @app.get("/api/tracks/{track_id}/beats")
    def get_beats(track_id: int, request: Request, conn=Depends(get_conn)):
        """Uderzenia całego utworu; pierwsze zapytanie zleca pracę, a odpowiedź to `processing`. Pełnego dostępu pilnuje access.FULL_ONLY."""
        on = processing.features(conn)
        if not (on[metronome.FEATURE] or on["arrange"] or is_admin(request, conn)):      # własny układ tnie na początku taktu
            raise HTTPException(403, "Metronom jest wyłączony")
        return B.rhythm(conn, load_track(conn, track_id, S))

    @app.put("/api/tracks/{track_id}/bpm", dependencies=[Depends(require_admin)])
    def put_bpm(track_id: int, body: BpmUpdate, conn=Depends(enabled)):
        load_track(conn, track_id, S)
        bpm.set_manual(conn, track_id, body.value)
        return B.describe(conn, track_id)

    @app.get("/api/settings/bpm", dependencies=[Depends(require_admin)])
    def summary(conn=Depends(get_conn)):
        return B.summary(conn)
