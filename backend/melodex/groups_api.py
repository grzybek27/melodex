"""Grupy kont: /api/settings/groups. Kontrakt: docs/API.md, „Grupy kont”."""
from __future__ import annotations

import sqlite3
from datetime import date

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import access, accounts, groups
from .accounts_api import DownloadLimit
from .users_api import RowId


class Group(BaseModel):
    """Całość zasad naraz. Bez `can_download` nie ma terminu ani limitu, a termin to albo dzień, albo liczba dni od przypisania."""
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=1000)
    note: str = Field("", max_length=1000)
    can_download: StrictBool = False
    access_until: str | None = Field(None, pattern=r"^\d{4}-\d\d-\d\d$")
    days: StrictInt | None = Field(None, ge=1, le=3650)
    download_limit: DownloadLimit | None = None
    visible: StrictBool = False


def out(g: sqlite3.Row) -> dict:
    return {"id": g["id"], "name": g["name"], "note": g["note"], "can_download": bool(g["can_download"]), "access_until": g["access_until"], "days": g["days"],
            "download_limit": {"count": g["dl_limit"], "period": g["dl_period"]} if g["dl_limit"] else None, "visible": bool(g["visible"]), "members": g["members"]}


def columns(body: Group, old: sqlite3.Row | None) -> dict:
    name, note = accounts.clean(body.name), accounts.clean(body.note)
    if not name or len(name) > groups.NAME_MAX:
        raise HTTPException(422, f"Nazwa grupy musi mieć od 1 do {groups.NAME_MAX} znaków")
    if note is None or len(note) > groups.NOTE_MAX:
        raise HTTPException(422, f"Notatka może mieć najwyżej {groups.NOTE_MAX} znaków")
    if body.access_until and body.days:
        raise HTTPException(422, "Podaj dzień albo liczbę dni, nie jedno i drugie")
    if not body.can_download and (body.access_until or body.days or body.download_limit):
        raise HTTPException(422, "Termin i limit mają sens tylko przy pełnym dostępie")
    if body.access_until and (old is None or old["access_until"] != body.access_until):  # po terminie nadal da się zmienić samą nazwę
        try:
            past = date.fromisoformat(body.access_until).isoformat() < access.today()
        except ValueError:
            raise HTTPException(422, "Nie ma takiego dnia")
        if past:
            raise HTTPException(422, "Ten dzień już minął")
    return {"name": name, "note": note, "can_download": body.can_download, "access_until": body.access_until, "days": body.days, "visible": body.visible,
            **access.limit_columns(body.download_limit.model_dump() if body.download_limit else None)}


def register(app: FastAPI) -> None:
    from .main import current_user, get_conn, require_admin  # main importuje ten moduł

    admin = [Depends(require_admin)]

    def acting(request: Request, checked: None = Depends(require_admin), conn=Depends(get_conn)) -> sqlite3.Row:
        user = current_user(request, conn)
        if user is None:
            raise HTTPException(409, "Najpierw załóż konto administratora")
        return user

    def every(conn) -> dict:
        return {"items": [out(g) for g in groups.every(conn)]}

    def allowed(change, *args):
        try:
            result = change(*args)
        except groups.Taken:
            raise HTTPException(409, "Jest już grupa o tej nazwie")
        except groups.InUse:
            raise HTTPException(409, "Do tej grupy kierujesz ogłoszenie. Najpierw zmień je albo usuń w „Wyglądzie sklepu”.")
        if not result:
            raise HTTPException(404, groups.GONE)
        return result

    @app.get("/api/settings/groups", dependencies=admin)
    def get_groups(conn=Depends(get_conn)):
        return every(conn)

    @app.post("/api/settings/groups", status_code=201)
    def create_group(body: Group, actor=Depends(acting), conn=Depends(get_conn)):
        if len(groups.names(conn)) >= groups.MAX:
            raise HTTPException(409, f"Można mieć najwyżej {groups.MAX} grup")
        allowed(groups.create, conn, columns(body, None), actor)
        return every(conn)

    @app.put("/api/settings/groups/{group_id}")
    def update_group(group_id: RowId, body: Group, actor=Depends(acting), conn=Depends(get_conn)):
        allowed(groups.update, conn, group_id, columns(body, groups.get(conn, group_id)), actor)
        return every(conn)

    @app.delete("/api/settings/groups/{group_id}", status_code=204)
    def delete_group(group_id: RowId, actor=Depends(acting), conn=Depends(get_conn)):
        allowed(groups.delete, conn, group_id, actor)
        return Response(status_code=204)
