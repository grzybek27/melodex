"""Pełny utwór z linku: /api/settings/track-links (administrator) i /api/full/{token} (osoba z linkiem). Kontrakt: docs/API.md, „Pełny utwór z linku”.

Trasy /api/full oddają cały utwór bez konta, więc sprawdzają link przy każdym żądaniu. Utwór ukryty też zagra: administrator świadomie dał do niego link.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import db, media, track_links
from .users_api import RowId

URL = "/api/settings/track-links"
Token = Annotated[str, Path(max_length=100)]


class Switch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: StrictBool


class New(BaseModel):
    model_config = ConfigDict(extra="forbid")
    track_id: StrictInt = Field(ge=1, le=2**53)
    days: StrictInt = Field(7, ge=1, le=track_links.DAYS_MAX)
    plays: StrictInt | None = Field(None, ge=1, le=track_links.PLAYS_MAX)
    note: str = Field("", max_length=1000)


def register(app: FastAPI) -> None:
    from .main import current_user, file_response, get_conn, load_track, require_admin  # main importuje ten moduł

    S = app.state.settings
    admin = [Depends(require_admin)]

    def private(content: dict, status: int = 200) -> JSONResponse:
        return JSONResponse(content, status_code=status, headers={"Cache-Control": "no-store"})

    def out(r) -> dict:
        return {"id": r["id"], "path": f"#/pelny/{r['token']}", "track": {"id": r["track_id"], "title": r["title"], "artist": r["artist"]}, "note": r["note"], "until": r["until"], "plays": r["plays"], "plays_max": r["plays_max"],
                "created_at": r["created_at"], "last_at": r["last_at"], "author": r["author"],
                "state": "gone" if not r["present"] else "expired" if track_links.expired(r) else "spent" if track_links.spent(r) else "ok"}

    def whole(conn, track_id: int | None = None) -> JSONResponse:
        return private({"on": track_links.on(conn), "items": [out(r) for r in track_links.every(conn, track_id)]})

    # --- administrator ---------------------------------------------------------------

    @app.get(URL, dependencies=admin)
    def get_links(track_id: Annotated[int | None, Query(ge=1, le=2**53)] = None, conn=Depends(get_conn)):
        return whole(conn, track_id)

    @app.put(URL, dependencies=admin)
    def put_links(body: Switch, conn=Depends(get_conn)):
        track_links.switch(conn, body.on)
        return whole(conn)

    @app.post(URL, status_code=201, dependencies=admin)
    def add_link(body: New, request: Request, conn=Depends(get_conn)):
        if not track_links.on(conn):
            raise HTTPException(409, "Linki do pełnych utworów są wyłączone w ustawieniach")
        load_track(conn, body.track_id, S)
        user = current_user(request, conn)
        try:
            return private(out(track_links.add(conn, body.track_id, body.days, body.plays, body.note, user["name"] if user else "Administrator")), 201)
        except track_links.Refused as e:
            raise HTTPException(409, str(e))
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.delete(URL, dependencies=admin)
    def remove_dead(conn=Depends(get_conn)):
        """Tylko te, które i tak już nie działają."""
        track_links.remove_dead(conn)
        return whole(conn)

    @app.delete(URL + "/{link_id}", status_code=204, dependencies=admin)
    def remove_link(link_id: RowId, conn=Depends(get_conn)):
        track_links.remove(conn, link_id)
        return Response(status_code=204)

    # --- osoba z linkiem -------------------------------------------------------------

    def everything():
        """Połączenie, które zna też utwory ukryte przed gośćmi."""
        with db.closing(db.connect(S.db_path)) as conn:
            yield conn

    def opened(token: Token, conn=Depends(everything)):
        try:
            link, track_id = track_links.find(conn, token)
        except track_links.Closed as e:
            raise HTTPException(404, str(e))
        return link, load_track(conn, track_id, S)

    @app.get("/api/full/{token}")
    def look(found=Depends(opened)):
        link, t = found
        return private({"track": {"title": t["title"], "artist": t["artist"], "album": t["album"], "duration": t["duration"], "format": t["format"],
                                  "cover_url": f"/api/full/{link['token']}/cover?v={media.cover_version(t)}" if t["has_cover"] else None},
                        "until": link["until"], "left": None if link["plays_max"] is None else max(0, link["plays_max"] - link["plays"])})

    @app.get("/api/full/{token}/cover")
    def cover(size: int = Query(600, ge=64, le=1000), found=Depends(opened)):
        t = found[1]
        data = media.cover_jpeg(dict(t), size, S.cover_cache, S.cover_edits) if t["has_cover"] else None
        if data is None:
            raise HTTPException(404, "Brak okładki")
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})

    @app.post("/api/full/{token}/listen")
    def listen(found=Depends(opened), conn=Depends(everything)):
        link, t = found
        try:
            ticket = track_links.listen(conn, link["token"], t["duration"])
        except track_links.Closed as e:
            raise HTTPException(409, str(e))
        return private({"stream_url": f"/api/full/{link['token']}/stream?pass={ticket}", "left": None if link["plays_max"] is None else max(0, link["plays_max"] - link["plays"] - 1)})

    @app.api_route("/api/full/{token}/stream", methods=["GET", "HEAD"])
    def stream(request: Request, ticket: Annotated[str, Query(alias="pass", max_length=100)] = "", found=Depends(opened), conn=Depends(everything)):
        if not track_links.good_pass(conn, found[0]["token"], ticket):
            raise HTTPException(403, "Naciśnij „Odtwórz” na stronie z linku")
        response = file_response(request, found[1], attachment=False)
        response.headers["Cache-Control"] = "private, no-store"
        return response
