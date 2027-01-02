"""Podział na głosy: PUT i DELETE /api/me/duets/{track_id}. Odczyt jest przy tekście karaoke. Kontrakt: docs/API.md, „Podział na głosy”."""
from __future__ import annotations

import json
import sqlite3
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from . import access, duets, processing
from .users_api import RowId

URL = "/api/me/duets/{track_id}"


class Duet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    names: list[Annotated[str, Field(max_length=500)]] = Field(default_factory=lambda: ["", ""], min_length=2, max_length=2)
    parts: list[Annotated[StrictInt, Field(ge=duets.NOBODY, le=duets.BOTH)]] = Field(min_length=1, max_length=duets.LINES_MAX)


def lines_of(conn: sqlite3.Connection, track_id: int) -> list[dict]:
    row = conn.execute("SELECT lines FROM lyrics WHERE track_id = ?", (track_id,)).fetchone()
    return [{k: x[k] for k in ("start", "end", "text")} for x in (json.loads(row["lines"]) if row and row["lines"] else [])]


def sung(conn: sqlite3.Connection, track_id: int, user: sqlite3.Row | None) -> dict:
    """Tekst do karaoke razem z podziałem tej osoby."""
    lines, admin = lines_of(conn, track_id), user is not None and user["role"] == "admin"
    duet = duets.of_track(conn, user["id"], track_id, [x["text"] for x in lines]) if user is not None and (admin or processing.features(conn)["duet"]) else None
    return {"lines": lines, **({"duet": duet} if duet else {})}


def register(app: FastAPI) -> None:
    from .main import get_conn, has_full_access, is_admin, load_track, require_user  # main importuje ten moduł

    @app.put(URL)
    def put_duet(track_id: RowId, body: Duet, request: Request, user=Depends(require_user), conn=Depends(get_conn)):
        on = processing.features(conn)
        if not (on["duet"] and on["karaoke"] or is_admin(request, conn)):
            raise HTTPException(404, "Podział na głosy jest wyłączony")
        if not has_full_access(request, conn):
            raise HTTPException(403, access.NO_ACCESS)
        load_track(conn, track_id, app.state.settings)
        try:
            duet = duets.save(conn, user["id"], track_id, body.names, body.parts, [x["text"] for x in lines_of(conn, track_id)])
        except duets.Changed:
            raise HTTPException(409, "Tekst tej piosenki właśnie się zmienił. Otwórz podział jeszcze raz.")
        except ValueError as e:
            raise HTTPException(422, str(e))
        return JSONResponse({"duet": duet}, headers={"Cache-Control": "no-store"})

    @app.delete(URL, status_code=204)
    def delete_duet(track_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        """Działa także po wyłączeniu funkcji: swoje dane można usunąć zawsze."""
        duets.remove(conn, user["id"], track_id)
        return Response(status_code=204)
