"""Ukrywanie utworów i premiery: /api/visibility i /api/settings/visibility. Tylko administrator. Kontrakt: docs/API.md, „Ukrywanie i premiery”."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool

from . import groups, search, visibility

BULK_MAX = 5000   # tyle najwyżej ma album na stronie wykonawcy, a zmiana ma objąć go w całości
GONE = "Części z tych utworów nie ma już w bibliotece. Odśwież stronę i spróbuj ponownie."


class Change(BaseModel):
    """`at`: chwila premiery ze strefą czasową, tylko przy `premiere`. `groups`: przy `groups` wymagane, a przy `premiere` zawęża ją do tych grup."""
    model_config = ConfigDict(extra="forbid")
    ids: list[Annotated[int, Field(ge=1, le=2**53)]] = Field(min_length=1, max_length=BULK_MAX)
    state: Literal["visible", "groups", "hidden", "premiere"]
    at: AwareDatetime | None = None
    groups: list[Annotated[int, Field(ge=1, le=2**53)]] = Field([], max_length=groups.MAX)


class VisibilitySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hide_new: StrictBool


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, tracks_out  # main importuje ten moduł

    admin = [Depends(require_admin)]

    def moment(at: datetime | None) -> str:
        if at is None:
            raise HTTPException(422, "Podaj dzień i godzinę premiery")
        try:
            return visibility.moment(at)
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    @app.post("/api/visibility", dependencies=admin)
    def change(body: Change, conn=Depends(get_conn)):
        if body.state == "groups" and not body.groups:
            raise HTTPException(422, "Wybierz przynajmniej jedną grupę")
        if body.groups and body.state not in ("groups", "premiere"):
            raise HTTPException(422, "Grupy wybiera się tylko przy „Tylko dla grup” i przy premierze")
        until = moment(body.at) if body.state == "premiere" else None
        try:
            changed = visibility.show(conn, body.ids) if body.state == "visible" else visibility.limit(conn, body.ids, body.groups) if body.state == "groups" \
                else visibility.hide(conn, body.ids, until, body.groups)
        except visibility.Gone:
            raise HTTPException(409, GONE)
        except visibility.NoGroup:
            raise HTTPException(409, groups.GONE)
        return {"changed": changed, "premiere": until}

    @app.get("/api/settings/visibility", dependencies=admin)
    def hidden(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0, le=2**53), group: int | None = Query(None, ge=1, le=2**53), conn=Depends(get_conn)):
        counts, ids = visibility.listed(conn, limit, offset, group)
        return JSONResponse({**visibility.settings(conn), **counts, "items": tracks_out(app, conn, search.load_rows(conn, ids))}, headers={"Cache-Control": "no-store"})

    @app.put("/api/settings/visibility", dependencies=admin)
    def put_settings(body: VisibilitySettings, conn=Depends(get_conn)):
        return visibility.save_settings(conn, body.model_dump())
