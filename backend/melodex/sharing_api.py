"""Ustawienia → Użytkownicy → „Dzielenie konta” (/api/settings/sharing). Kontrakt: docs/API.md, „Dzielenie konta”."""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import sharing
from .users_api import RowId

URL = "/api/settings/sharing"


class Change(BaseModel):
    """Pola pominięte zostają bez zmian."""
    model_config = ConfigDict(extra="forbid")
    on: StrictBool = True
    limit: StrictInt = Field(3, ge=sharing.LIMITS[0], le=sharing.LIMITS[1])


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    admin = [Depends(require_admin)]

    def out(conn) -> JSONResponse:
        return JSONResponse({**sharing.settings(conn), "items": sharing.found(conn)}, headers={"Cache-Control": "no-store"})

    @app.get(URL, dependencies=admin)
    def get_sharing(conn=Depends(get_conn)):
        return out(conn)

    @app.put(URL, dependencies=admin)
    def put_sharing(body: Change, conn=Depends(get_conn)):
        sharing.save_settings(conn, body.model_dump(exclude_unset=True))
        return out(conn)

    @app.post(URL + "/{user_id}/fine", status_code=204, dependencies=admin)
    def it_is_fine(user_id: RowId, conn=Depends(get_conn)):
        if not sharing.fine(conn, user_id):
            raise HTTPException(404, "Tego ostrzeżenia już nie ma")
        return Response(status_code=204)
