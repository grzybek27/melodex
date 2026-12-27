"""Oznaczanie treści dla administratora: /api/tracks/{id}/content i /api/settings/content. Słuchacze dostają sam wynik w `Track.content`."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Path
from pydantic import BaseModel, Field

from . import content

RowId = Annotated[int, Path(ge=1, le=2**53)]
Kind = Literal["vulgar", "sex", "violence", "drugs", "alcohol", "hate", "selfharm"]


class ContentUpdate(BaseModel):
    """`kinds: null` przywraca wynik automatyczny, pusta lista znaczy „nic takiego tu nie ma”. Pole jest wymagane."""
    kinds: list[Kind] | None = Field(max_length=20)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    C = app.state.content = content.ContentService(app.state.settings.db_path)
    admin = [Depends(require_admin)]

    def described(conn, track_id: int) -> dict:
        out = content.describe(conn, track_id)
        if out is None:
            raise HTTPException(404, "Nie znaleziono utworu")
        return out

    @app.get("/api/tracks/{track_id}/content", dependencies=admin)
    def get_content(track_id: RowId, conn=Depends(get_conn)):
        """Z linijkami tekstu, więc tylko dla administratora."""
        return described(conn, track_id)

    @app.put("/api/tracks/{track_id}/content", dependencies=admin)
    def put_content(track_id: RowId, body: ContentUpdate, conn=Depends(get_conn)):
        content.set_manual(conn, track_id, body.kinds)
        return described(conn, track_id)

    @app.get("/api/settings/content", dependencies=admin)
    def summary(conn=Depends(get_conn)):
        return C.summary(conn)

    @app.post("/api/settings/content/check", status_code=202, dependencies=admin)
    def check_again(conn=Depends(get_conn)):
        C.again(conn)
        return C.summary(conn)
