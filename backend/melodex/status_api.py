"""Ustawienia → „Stan serwera” (/api/settings/status). Tylko administrator i tylko odczyt."""
from __future__ import annotations

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse

from . import status


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    S = app.state.status = status.StatusService(app.state.settings, app.state)

    @app.get("/api/settings/status", dependencies=[Depends(require_admin)])
    def get_status(conn=Depends(get_conn)):
        return JSONResponse(S.snapshot(conn), headers={"Cache-Control": "no-store"})
