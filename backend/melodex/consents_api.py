"""Zgody na regulamin (/api/me/consents, /api/settings/pages/{id}/versions). Kontrakt: docs/API.md, „Zgody”."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from . import consents, pages

RowId = Annotated[int, Path(ge=1, le=2**53)]


class Accepted(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: StrictInt = Field(ge=1, le=2**53)
    version: StrictInt = Field(ge=1, le=2**53)


class Acceptance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accepted: list[Accepted] = Field(max_length=pages.MAX_PAGES)


def pairs(items: list[Accepted]) -> list[tuple[int, int]]:
    return [(a.id, a.version) for a in items]


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, require_user  # main importuje ten moduł

    @app.get("/api/me/consents")
    def mine(user=Depends(require_user), conn=Depends(get_conn)):
        return {"due": consents.due(conn, user), "items": consents.of_user(conn, user["id"])}

    @app.post("/api/me/consents")
    def accept(body: Acceptance, user=Depends(require_user), conn=Depends(get_conn)):
        try:
            consents.accept(conn, user, pairs(body.accepted))
        except consents.Missing:
            raise HTTPException(409, consents.CHANGED)
        return {"due": consents.due(conn, user), "items": consents.of_user(conn, user["id"])}

    @app.get("/api/me/consents/{page_id}/{version}")
    def text(page_id: RowId, version: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        found = consents.text_of(conn, user["id"], page_id, version)
        if found is None:
            raise HTTPException(404, "Nie ma takiej zgody")
        return found

    @app.get("/api/settings/pages/{page_id}/versions", dependencies=[Depends(require_admin)])
    def versions(page_id: RowId, conn=Depends(get_conn)):
        return {"items": consents.versions(conn, page_id)}
