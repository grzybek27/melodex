"""Strona główna i ogłoszenie (/api/home, /api/settings/home). Kontrakt: docs/API.md, „Strona główna i ogłoszenie”."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import home, lists, packs, prefs, search


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(max_length=20)
    on: StrictBool


class Layout(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sections: list[Section] = Field(max_length=50)
    list_id: Annotated[int, Field(ge=1, le=2**53)] | None = None
    title: str = Field("", max_length=1000)


class TrackPage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sections: list[Section] = Field(max_length=50)


class Notice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=5000)
    kind: Literal["info", "important"] = "info"
    audience: Literal["all", "guests", "users", "limited", "group"] = "all"
    group_id: Annotated[int, Field(ge=1, le=2**53)] | None = None
    link: str = Field("", max_length=2000)
    label: str = Field("", max_length=1000)
    until: str | None = Field(None, max_length=10)


def register(app: FastAPI) -> None:
    from .main import current_user, get_conn, has_full_access, require_admin, tracks_out  # main importuje ten moduł

    admin = [Depends(require_admin)]

    def user_id(request: Request, conn) -> int:
        user = current_user(request, conn)
        return user["id"] if user is not None else 0   # samo hasło administratora, jeszcze bez konta: bez własnych list

    def settings_out(request: Request, conn) -> dict:
        saved, me = home.load(conn), user_id(request, conn)
        mine = [s for s in lists.summaries(conn, me, lists.of_user(conn, me)) if s["role"] == "owner"]
        found = [{"id": s["id"], "name": s["name"], "count": s["track_count"]} for s in mine]
        chosen = saved["list_id"]
        if chosen is not None and chosen not in {s["id"] for s in found}:   # lista innego administratora albo już usunięta
            other = lists.summaries(conn, None, [chosen])
            if other:
                found.insert(0, {"id": chosen, "name": other[0]["name"], "count": other[0]["track_count"]})
            else:
                saved["list_id"] = None
        return {**saved, "lists": found, "notice_active": home.active(saved["notice"])}

    @app.get("/api/home")
    def get_home(request: Request, conn=Depends(get_conn)):
        saved, user = home.load(conn), current_user(request, conn)
        layout = prefs.layout(conn, user["id"], saved["sections"]) if user is not None else saved["sections"]
        sections, shelf = [s["id"] for s in layout if s["on"]], None
        sets = packs.summaries(conn, packs.shop_ids(conn, packs.SHELF), app.state.settings.cover_edits) if "packs" in sections else []
        if not sets:   # dopóki nie ma widocznej paczki, strona główna wygląda jak przed nimi
            sections = [s for s in sections if s != "packs"]
        if "picked" in sections and saved["list_id"] is not None:
            ids, href = home.picked(conn, saved["list_id"])
            if ids:
                shelf = {"title": saved["title"], "href": href, "items": tracks_out(app, conn, search.load_rows(conn, ids))}
        notice = home.notice_for(saved["notice"], signed_in=user is not None, full=has_full_access(request, conn),
                                 group_id=user["group_id"] if user is not None else None)
        return JSONResponse({"sections": sections, "picked": shelf, "packs": sets or None, "notice": notice, "hint": user is not None and prefs.hint(conn, user["id"])}, headers={"Cache-Control": "no-store"})

    @app.get("/api/settings/home", dependencies=admin)
    def get_settings(request: Request, conn=Depends(get_conn)):
        return settings_out(request, conn)

    @app.put("/api/settings/home", dependencies=admin)
    def put_layout(body: Layout, request: Request, conn=Depends(get_conn)):
        try:
            home.save_sections(conn, user_id(request, conn), [s.model_dump() for s in body.sections], body.list_id, body.title)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return settings_out(request, conn)

    def track_page_out(conn) -> dict:
        return {"sections": home.track_layout(conn), "default": [{"id": key, "on": True} for key in home.TRACK_SECTIONS]}

    @app.get("/api/settings/track-page", dependencies=admin)
    def get_track_page(conn=Depends(get_conn)):
        return track_page_out(conn)

    @app.put("/api/settings/track-page", dependencies=admin)
    def put_track_page(body: TrackPage, conn=Depends(get_conn)):
        try:
            home.save_track_layout(conn, [s.model_dump() for s in body.sections])
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return track_page_out(conn)

    @app.put("/api/settings/notice", dependencies=admin)
    def put_notice(body: Notice, request: Request, conn=Depends(get_conn)):
        try:
            home.save_notice(conn, body.model_dump())
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return settings_out(request, conn)

    @app.delete("/api/settings/notice", dependencies=admin)
    def delete_notice(request: Request, conn=Depends(get_conn)):
        home.save_notice(conn, None)
        return settings_out(request, conn)
