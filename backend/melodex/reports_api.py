"""Zgłaszanie pomyłek: /api/tracks/{id}/reports (klient) i /api/settings/reports (administrator). Kontrakt: docs/API.md, „Zgłaszanie pomyłek”."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import db, reports
from .users_api import RowId

URL = "/api/settings/reports"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Report(Strict):
    kind: Literal[reports.KINDS]
    at: float | None = Field(None, ge=0, le=86400, allow_inf_nan=False)
    note: str = Field("", max_length=5000)


class Done(Strict):
    ids: list[Annotated[StrictInt, Field(ge=1, le=2**53)]] = Field(min_length=1, max_length=1000)
    done: StrictBool = True


class Switch(Strict):
    on: StrictBool


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, require_user, track_out  # main importuje ten moduł

    admin = [Depends(require_admin)]

    def private(content: dict) -> JSONResponse:
        return JSONResponse(content, headers={"Cache-Control": "no-store"})

    @app.post("/api/tracks/{track_id}/reports", status_code=204)
    def send(track_id: RowId, body: Report, user=Depends(require_user), conn=Depends(get_conn)):
        try:
            reports.send(conn, user, track_id, body.kind, body.at, body.note)
        except reports.Gone as e:
            raise HTTPException(404, e.args[0])
        except reports.No as e:
            raise HTTPException(409, e.args[0])
        except ValueError as e:
            raise HTTPException(422, str(e))
        return Response(status_code=204)

    @app.get(URL, dependencies=admin)
    def get_reports(limit: int = Query(20, ge=1, le=100), offset: Annotated[int, Query(ge=0, le=2**53)] = 0, conn=Depends(get_conn)):
        return private({"on": reports.enabled(conn), "total": reports.waiting(conn), "items": [
            {"track": track_out(t) if t else None, "name": rows[0]["track"], "reports": [
                {"id": r["id"], "kind": r["kind"], "at": r["at_sec"], "note": r["note"], "created_at": r["created_at"],
                 "user": {"id": r["user_id"], "name": r["name"], "email": r["email"]}} for r in rows]}
            for t, rows in reports.page(conn, limit, offset)]})

    @app.put(URL, dependencies=admin)
    def put_reports(body: Switch, conn=Depends(get_conn)):
        db.set_setting(conn, reports.SETTING, {"on": body.on})
        return private({"on": body.on})

    @app.post(f"{URL}/done", dependencies=admin, status_code=204)
    def finish(body: Done, conn=Depends(get_conn)):
        reports.finish(conn, body.ids, body.done)
        return Response(status_code=204)
