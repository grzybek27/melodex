"""Personalizacja (/api/me/prefs, /api/me/genres/new, /api/settings/personal). Kontrakt: docs/KONTA.md, „Personalizacja”."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import prefs
from .home_api import Section


class Prefs(BaseModel):
    """Pola pominięte zostają bez zmian. `sections`: null = układ sklepu."""
    model_config = ConfigDict(extra="forbid")
    sections: list[Section] | None = Field(None, max_length=50)
    genres: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field([], max_length=200)
    tiles: Literal["small", "normal", "large"] = "normal"
    start: Literal["home", "foryou", "favorites", "lists", "new", "genres", "artists"] = "home"


class Switches(BaseModel):
    """Pola pominięte zostają bez zmian."""
    model_config = ConfigDict(extra="forbid")
    on: StrictBool = True
    layout: StrictBool = True
    genres: StrictBool = True
    followed: StrictBool = True
    tiles: StrictBool = True
    start: StrictBool = True
    hint: StrictBool = True


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, require_user, tracks_out  # main importuje ten moduł

    def out(conn, user) -> JSONResponse:
        return JSONResponse(prefs.view(conn, user["id"]), headers={"Cache-Control": "no-store"})

    @app.get("/api/me/prefs")
    def get_prefs(user=Depends(require_user), conn=Depends(get_conn)):
        return out(conn, user)

    @app.put("/api/me/prefs")
    def put_prefs(body: Prefs, user=Depends(require_user), conn=Depends(get_conn)):
        try:
            prefs.save(conn, user["id"], body.model_dump(exclude_unset=True))
        except prefs.Off:
            raise HTTPException(409, "Administrator wyłączył tę możliwość. Odśwież stronę")
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return out(conn, user)

    @app.delete("/api/me/prefs")
    def reset_prefs(user=Depends(require_user), conn=Depends(get_conn)):
        prefs.reset(conn, user["id"])
        return out(conn, user)

    @app.post("/api/me/prefs/hint", status_code=204)
    def close_hint(user=Depends(require_user), conn=Depends(get_conn)):
        prefs.close_hint(conn, user["id"])
        return Response(status_code=204)

    @app.get("/api/me/genres/new")
    def my_genres(limit: Annotated[int, Query(ge=1, le=100)] = prefs.SHELF, user=Depends(require_user), conn=Depends(get_conn)):
        return JSONResponse({"items": tracks_out(app, conn, prefs.newest(conn, user["id"], limit))})

    @app.get("/api/settings/personal", dependencies=[Depends(require_admin)])
    def get_switches(conn=Depends(get_conn)):
        return prefs.settings(conn)

    @app.put("/api/settings/personal", dependencies=[Depends(require_admin)])
    def put_switches(body: Switches, conn=Depends(get_conn)):
        return prefs.save_settings(conn, body.model_dump(exclude_unset=True))
