"""Ustawienia pomocników sklepu (/api/settings/helpers). Kto jest pomocnikiem, ustala /api/users. Kontrakt: docs/KONTA.md, „Pomocnik”."""
from __future__ import annotations

from fastapi import Depends, FastAPI
from pydantic import BaseModel, ConfigDict, StrictBool

from . import helpers


class HelperSettings(BaseModel):
    """Pola pominięte zostają bez zmian."""
    model_config = ConfigDict(extra="forbid")
    on: StrictBool = True
    support: StrictBool = True
    requests: StrictBool = True
    access: StrictBool = True
    comments: StrictBool = True
    emails: StrictBool = False


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    @app.get("/api/settings/helpers", dependencies=[Depends(require_admin)])
    def get_settings(conn=Depends(get_conn)):
        return helpers.settings(conn)

    @app.put("/api/settings/helpers", dependencies=[Depends(require_admin)])
    def put_settings(body: HelperSettings, conn=Depends(get_conn)):
        return helpers.save_settings(conn, body.model_dump(exclude_unset=True))
