"""Wiadomości do klientów (/api/settings/broadcasts). Tylko administrator. Kontrakt: docs/API.md, „Wiadomości”."""
from __future__ import annotations

import sqlite3
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import broadcasts, db, inbox
from .users_api import RowId


class Switch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: StrictBool


class New(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(max_length=5000)
    text: str = Field(max_length=20_000)
    link: str = Field("", max_length=5000)
    group_id: StrictInt | None = Field(None, ge=1, le=2**53)


def out(b: sqlite3.Row) -> dict:
    return {"id": b["id"], "title": b["title"], "text": b["text"], "link": b["link"] or None, "group": b["audience"], "count": b["count"], "sent_at": b["sent_at"], "state": broadcasts.state(b)}


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    admin = [Depends(require_admin)]

    def private(content: dict, status: int = 200) -> JSONResponse:
        return JSONResponse(content, status_code=status, headers={"Cache-Control": "no-store"})

    def allowed(call, *args):
        try:
            return call(*args)
        except broadcasts.No as e:
            raise HTTPException(409, e.args[0])
        except ValueError as e:
            raise HTTPException(422, str(e))

    def settings_out(conn) -> dict:
        return {"on": broadcasts.enabled(conn), "bell": inbox.rings(conn, "broadcast")}

    @app.get("/api/settings/broadcasts", dependencies=admin)
    def get_switch(conn=Depends(get_conn)):
        return private(settings_out(conn))

    @app.put("/api/settings/broadcasts", dependencies=admin)
    def put_switch(body: Switch, conn=Depends(get_conn)):
        db.set_setting(conn, broadcasts.SETTING, {"on": body.on})
        return private(settings_out(conn))

    @app.get("/api/settings/broadcasts/audience", dependencies=admin)
    def audience(group_id: Annotated[int | None, Query(ge=1, le=2**53)] = None, conn=Depends(get_conn)):
        return private({"count": len(allowed(broadcasts.audience, conn, group_id))})

    @app.get("/api/settings/broadcasts/sent", dependencies=admin)
    def sent(limit: Annotated[int, Query(ge=1, le=100)] = 10, offset: Annotated[int, Query(ge=0, le=2**53)] = 0, conn=Depends(get_conn)):
        total, rows = broadcasts.page(conn, limit, offset)
        return private({"total": total, "items": [out(b) for b in rows]})

    @app.post("/api/settings/broadcasts/sent", status_code=201, dependencies=admin)
    def send(body: New, conn=Depends(get_conn)):
        return private(out(allowed(broadcasts.send, conn, body.title, body.text, body.link, body.group_id)), 201)

    @app.delete("/api/settings/broadcasts/sent/{broadcast_id}", status_code=204, dependencies=admin)
    def withdraw(broadcast_id: RowId, conn=Depends(get_conn)):
        if not broadcasts.withdraw(conn, broadcast_id):
            raise HTTPException(404, "Tej wiadomości już nie ma. Odśwież stronę.")
        return Response(status_code=204)
