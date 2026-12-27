"""Ustawienia → Użytkownicy → „Kończące się dostępy” (/api/settings/ending). Kontrakt: docs/API.md, „Kończące się dostępy”."""
from __future__ import annotations

import sqlite3
from datetime import date
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import access, ending, groups

URL = "/api/settings/ending"
Day = Annotated[str, Field(pattern=r"^\d{4}-\d\d-\d\d$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Reminder(Strict):
    reminder: StrictBool


class Person(Strict):
    """`access_until`: termin z listy, na którą patrzy administrator. Gdy jest już inny, osoba zostaje pominięta."""
    id: StrictInt = Field(ge=1, le=2**53)
    access_until: Day


class Extension(Strict):
    people: list[Person] = Field(min_length=1, max_length=ending.MAX)
    by: Literal["30d", "3m", "1y", "date", "forever"]
    until: Day | None = None
    leave_group: StrictBool = False
    check: StrictBool = False


def register(app: FastAPI) -> None:
    from .main import current_user, get_conn, require_admin  # main importuje ten moduł

    admin = [Depends(require_admin)]

    def private(content: dict) -> JSONResponse:
        return JSONResponse(content, headers={"Cache-Control": "no-store"})

    @app.get(URL, dependencies=admin)
    def get_ending(days: Annotated[int, Query(ge=1, le=90)] = 14, conn=Depends(get_conn)):
        names, today = groups.names(conn), date.fromisoformat(access.today())

        def part(total: int, rows: list[sqlite3.Row]) -> dict:
            return {"total": total, "items": [{"id": u["id"], "name": u["name"], "email": u["email"], "access_until": u["access_until"],
                                               "days": (date.fromisoformat(u["access_until"]) - today).days, "group": names.get(u["group_id"])} for u in rows]}

        return private({"reminder": ending.reminder(conn), "days": days, **{k: part(*v) for k, v in ending.people(conn, days).items()}})

    @app.put(URL, dependencies=admin)
    def put_ending(body: Reminder, conn=Depends(get_conn)):
        ending.set_reminder(conn, body.reminder)
        return private({"reminder": body.reminder})

    @app.post(f"{URL}/extend", dependencies=admin)
    def extend(request: Request, body: Extension, conn=Depends(get_conn)):
        actor = current_user(request, conn)
        if actor is None:
            raise HTTPException(409, "Najpierw załóż konto administratora")
        if (body.by == "date") != (body.until is not None):
            raise HTTPException(422, "Podaj dzień, do którego ma trwać dostęp" if body.by == "date" else "Dzień podaj tylko przy wyborze „do dnia”")
        if body.until:
            try:
                if date.fromisoformat(body.until).isoformat() < access.today():
                    raise HTTPException(422, "Ten dzień już minął")
            except ValueError:
                raise HTTPException(422, "Nie ma takiego dnia")
        people = ending.extend(conn, {p.id: p.access_until for p in body.people}, body.by, body.until, body.leave_group, actor, check=body.check)
        return private({"changed": sum(p["reason"] is None for p in people), "people": people})
