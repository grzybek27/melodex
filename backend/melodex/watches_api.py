"""Obserwowanie gatunków i wyszukiwań (/api/me/watches, /api/settings/watches). Kontrakt: docs/KONTA.md, „Obserwowanie gatunków i wyszukiwań”."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import search, watches
from .panel_api import Limit, Offset, RowId

STAMP = r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$"
Stamp = Annotated[str, Field(pattern=STAMP)]
NO_WATCH = "Nie obserwujesz już tego"


class NewWatch(BaseModel):
    """Trzy ostatnie pola tylko przy cofaniu rezygnacji: dokładnie to, co zwrócił DELETE."""
    model_config = ConfigDict(extra="forbid")
    q: str = Field("", max_length=500)
    category: str | None = Field(None, max_length=500)
    category_name: str | None = Field(None, max_length=500)
    since: Stamp | None = None
    seen: Stamp | None = None


class Seen(BaseModel):
    """Bez `id`: wszystkie. `until`: data najnowszego obejrzanego utworu."""
    model_config = ConfigDict(extra="forbid")
    id: Annotated[int, Field(ge=1, le=2**53)] | None = None
    until: Stamp | None = None


class WatchSettings(BaseModel):
    """Pola pominięte zostają bez zmian."""
    model_config = ConfigDict(extra="forbid")
    on: StrictBool = True
    limit: StrictInt = Field(20, ge=1, le=watches.LIMIT_MAX)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, require_user, tracks_out  # main importuje ten moduł

    @app.exception_handler(watches.Off)
    def off(_request, _exc: watches.Off):
        return JSONResponse({"detail": "Administrator wyłączył obserwowanie gatunków i wyszukiwań. Odśwież stronę"}, status_code=409)

    def own(watch_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        row = watches.get(conn, user["id"], watch_id)
        if row is None:  # także cudze: 404 nie zdradza, że istnieje
            raise HTTPException(404, NO_WATCH)
        return row

    @app.get("/api/me/watches")
    def get_watches(user=Depends(require_user), conn=Depends(get_conn)):
        until = watches.newest(conn) or None  # przed liczeniem: to, co dojdzie w trakcie, zostanie nowe po oznaczeniu wszystkich
        return JSONResponse({"items": watches.summaries(conn, user["id"]), "until": until}, headers={"Cache-Control": "no-store"})

    @app.post("/api/me/watches")
    def add_watch(body: NewWatch, user=Depends(require_user), conn=Depends(get_conn)):
        try:
            watch_id, created = watches.add(conn, user["id"], body.q, body.category, body.model_dump(include={"category_name", "since", "seen"}))
        except (ValueError, watches.Full) as exc:
            raise HTTPException(422, str(exc))
        return JSONResponse(watches.describe(conn, own(watch_id, user, conn)), status_code=201 if created else 200)

    @app.delete("/api/me/watches/{watch_id}")
    def remove_watch(watch_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        removed = watches.remove(conn, user["id"], watch_id)
        if removed is None:
            raise HTTPException(404, NO_WATCH)
        return removed

    @app.get("/api/me/watches/{watch_id}/new")
    def new_tracks(after: Annotated[str | None, Query(pattern=STAMP)] = None, limit: Limit = 50, offset: Offset = 0, watch=Depends(own), conn=Depends(get_conn)):
        found = watches.new_ids(conn, watch, after)
        return JSONResponse({"watch": watches.describe(conn, watch), "total": len(found),
                             "items": tracks_out(app, conn, search.load_rows(conn, found[offset:offset + limit]))}, headers={"Cache-Control": "no-store"})

    @app.post("/api/me/watches/seen", status_code=204)
    def seen(body: Seen, user=Depends(require_user), conn=Depends(get_conn)):
        watches.allowed(conn)
        watches.mark_seen(conn, user["id"], body.id, body.until)
        return Response(status_code=204)

    @app.get("/api/settings/watches", dependencies=[Depends(require_admin)])
    def get_settings(conn=Depends(get_conn)):
        return watches.settings(conn)

    @app.put("/api/settings/watches", dependencies=[Depends(require_admin)])
    def put_settings(body: WatchSettings, conn=Depends(get_conn)):
        return watches.save_settings(conn, body.model_dump(exclude_unset=True))
