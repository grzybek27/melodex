"""Ustawienia → System → „Dziennik zmian” (/api/settings/journal). Kontrakt: docs/API.md, „Dziennik zmian”."""
from __future__ import annotations

from typing import Literal

from fastapi import Depends, FastAPI, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool

from . import db, journal
from .panel_api import Offset

URL = "/api/settings/journal"


class Switch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: StrictBool


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    admin = [Depends(require_admin)]

    @app.get(URL, dependencies=admin)
    def get_journal(area: Literal["settings", "tracks", "shop", "accounts", "service", "system"] | None = None, actor: str | None = Query(None, max_length=200), q: str = Query("", max_length=200),
                    limit: int = Query(30, ge=1, le=200), offset: Offset = 0, conn=Depends(get_conn)):
        return JSONResponse(journal.page(conn, area, actor, q, limit, offset), headers={"Cache-Control": "no-store"})

    @app.put(URL, dependencies=admin)
    def put_journal(body: Switch, conn=Depends(get_conn)):
        """Po wyłączeniu nic nowego się nie zapisuje, a stare wpisy zostają. Samo wyłączenie też jest wpisem."""
        db.set_setting(conn, journal.SETTING, {"on": body.on})
        return {"on": journal.enabled(conn)}
