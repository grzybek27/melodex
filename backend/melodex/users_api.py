"""Zarządzanie kontami przez administratora: /api/users. Kontrakt: docs/API.md, „Zarządzanie kontami”."""
from __future__ import annotations

import sqlite3
from datetime import date
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import access, accounts, consents, groups, users
from .accounts_api import DownloadLimit, user_out

RowId = Annotated[int, Path(ge=1, le=2**53)]
Offset = Annotated[int, Query(ge=0, le=2**53)]
Role = Literal["user", "admin"]


class Access(BaseModel):
    """`access_until` tylko razem z can_download: true, bo to jedna zmiana; bez daty dostęp nie ma końca."""
    model_config = ConfigDict(extra="forbid")
    can_download: StrictBool = False
    access_until: str | None = Field(None, pattern=r"^\d{4}-\d\d-\d\d$")
    download_limit: DownloadLimit | None = None
    group_id: StrictInt | None = Field(None, ge=1, le=2**53)  # grupa zamiast własnych zasad; null wypisuje


class UserUpdate(Access):
    """Pola pominięte zostają bez zmian; innych pól konta ta droga nie zmienia."""
    role: Role = "user"
    helper: StrictBool = False
    blocked: StrictBool = False


class NewUser(Access):
    """Bez hasła: ustawia je sobie właściciel konta. Pominięty dostęp i limit są takie jak przy samodzielnym zakładaniu konta."""
    email: str = Field("", max_length=1000)
    name: str = Field("", max_length=1000)
    role: Role = "user"
    helper: StrictBool = False


class BulkUpdate(Access):
    """Jedna zmiana dla wielu kont. Rola i usuwanie tylko pojedynczo."""
    ids: list[Annotated[StrictInt, Field(ge=1, le=2**53)]] = Field(min_length=1, max_length=users.BULK_MAX)
    blocked: StrictBool = False


class ImportRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field("", max_length=1000)
    email: str = Field("", max_length=1000)
    group: str = Field("", max_length=1000)


class Import(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[ImportRow] = Field(min_length=1, max_length=users.BULK_MAX)


def columns(body: Access) -> dict:
    """Podane pola jako kolumny `users`. Dostęp i jego termin zawsze razem."""
    changes = body.model_dump(exclude_unset=True, exclude={"ids", "email", "name"})
    if changes.get("group_id") and changes.keys() & {"can_download", "access_until", "download_limit"}:
        raise HTTPException(422, "Podaj grupę albo własne zasady dostępu, nie jedno i drugie")
    if "access_until" in changes and not changes.get("can_download"):
        raise HTTPException(422, "Datę końca podaj razem z can_download: true")
    if "can_download" in changes:
        until = changes.setdefault("access_until", None)
        try:
            if until and date.fromisoformat(until).isoformat() < access.today():
                raise HTTPException(422, "Ten dzień już minął")
        except ValueError:
            raise HTTPException(422, "Nie ma takiego dnia")
    if "download_limit" in changes:
        changes.update(access.limit_columns(changes.pop("download_limit")))
    return changes


def register(app: FastAPI) -> None:
    from .main import current_user, get_conn, require_admin  # main importuje ten moduł

    def acting(request: Request, checked: None = Depends(require_admin), conn=Depends(get_conn)) -> sqlite3.Row:
        """Administrator, który robi zmianę. Przed założeniem jego konta (samo dawne hasło) nie ma czym zarządzać."""
        user = current_user(request, conn)
        if user is None:
            raise HTTPException(409, "Najpierw załóż konto administratora")
        return user

    def private(content: dict, status: int = 200) -> JSONResponse:
        return JSONResponse(content, status_code=status, headers={"Cache-Control": "no-store"})

    def out(u: sqlite3.Row, names: dict[int, str]) -> dict:
        return {**user_out(u), "blocked": bool(u["blocked"]), "last_active": u["last_active"],
                "group": {"id": u["group_id"], "name": names[u["group_id"]]} if u["group_id"] else None}

    def link(token: str, expires_at: int) -> dict:
        return {"token": token, "path": f"#/reset/{token}", "expires_at": accounts.iso(expires_at)}

    def allowed(change, *args):
        """Wynik zmiany; odmowa daje 409 z powodem, a brak konta 404."""
        try:
            result = change(*args)
        except users.Refused as e:
            raise HTTPException(409, e.args[0])
        except accounts.LastAdmin:
            raise HTTPException(409, accounts.LAST_ADMIN)
        if not result:
            raise HTTPException(404, users.NO_USER)
        return result

    @app.get("/api/users", dependencies=[Depends(require_admin)])
    def list_users(q: str = Query("", max_length=200), role: Literal["user", "helper", "admin"] | None = None, access: Literal["full", "demo"] | None = None,
                   blocked: bool | None = None, activity: Literal["active", "inactive", "never"] | None = None,
                   group: Annotated[int | None, Query(ge=0, le=2**53)] = None,
                   sort: Literal["oldest", "newest", "name", "active"] = "oldest",
                   limit: int = Query(50, ge=1, le=1000), offset: Offset = 0, conn=Depends(get_conn)):
        filters = {"role": role, "access": access, "blocked": blocked, "activity": activity, "group": group}
        total, rows = users.page(conn, q, filters, sort, limit, offset)
        names = groups.names(conn)
        return private({"total": total, "items": [out(u, names) for u in rows]})

    @app.post("/api/users")
    def create_user(body: NewUser, actor=Depends(acting), conn=Depends(get_conn)):
        email, name = accounts.normalize_email(body.email), accounts.clean(body.name) or ""
        if error := accounts.profile_error(email, name):
            raise HTTPException(422, error)
        grant = {k: v for k, v in columns(body).items() if k not in ("role", "helper")}
        if body.role == "admin" and body.helper:
            raise HTTPException(422, users.NO_HELPER)
        if body.role == "user":
            if body.group_id:
                grant = groups.join(conn, body.group_id)
                if grant is None:
                    raise HTTPException(409, groups.GONE)
            elif not grant:
                grant = access.new_account(conn)
            elif not grant.keys() >= {"can_download", "dl_limit"}:  # reszta jak przy samodzielnym zakładaniu konta, ale bez grupy
                grant = {**{k: v for k, v in access.new_account(conn).items() if k in groups.ACCESS}, **grant}
        elif body.group_id:
            raise HTTPException(422, users.NO_GROUP)
        elif body.access_until or body.download_limit:
            raise HTTPException(422, users.ALWAYS_FULL if body.access_until else users.NO_LIMIT)
        made = users.create(conn, email, name, body.role, {**grant, "helper": body.helper}, actor)
        if made is None:
            raise HTTPException(409, "Ten adres ma już konto")
        user, token, expires_at = made
        return private({"user": out(user, groups.names(conn)), "link": link(token, expires_at)}, 201)

    # Stałe ścieżki przed /{user_id}, bo pierwsza pasująca trasa wygrywa.

    @app.get("/api/users/summary", dependencies=[Depends(require_admin)])
    def users_summary(conn=Depends(get_conn)):
        return private(users.summary(conn))

    @app.get("/api/users/log", dependencies=[Depends(require_admin)])
    def users_log(limit: int = Query(20, ge=1, le=200), offset: Offset = 0, conn=Depends(get_conn)):
        total, rows = users.log_page(conn, limit, offset)
        return private({"total": total, "items": [dict(r) for r in rows]})

    @app.post("/api/users/bulk")
    def update_users(body: BulkUpdate, actor=Depends(acting), conn=Depends(get_conn)):
        if len(body.model_fields_set - {"ids", "access_until"}) != 1:
            raise HTTPException(422, "Podaj jedną zmianę: blocked, group_id, can_download albo download_limit")
        return private(users.update_many(conn, body.ids, columns(body), actor))

    @app.post("/api/users/import/check", dependencies=[Depends(require_admin)])
    def check_import(body: Import, conn=Depends(get_conn)):
        """Podgląd pliku: co da się dodać, a co nie i dlaczego. Niczego nie zapisuje."""
        rows = users.check_import(conn, body.model_dump()["rows"])
        return private({"items": [{k: r[k] for k in ("name", "email", "group", "error")} for r in rows]})

    @app.post("/api/users/import")
    def import_users(body: Import, actor=Depends(acting), conn=Depends(get_conn)):
        made = users.create_many(conn, body.model_dump()["rows"], actor)
        if made is None:
            raise HTTPException(409, "Coś zmieniło się od podglądu. Wybierz plik jeszcze raz.")
        return private({"items": [{**{k: r[k] for k in ("id", "name", "email", "group")}, "path": f"#/reset/{r['token']}", "expires_at": accounts.iso(r["expires_at"])} for r in made]}, 201)

    @app.get("/api/users/{user_id}", dependencies=[Depends(require_admin)])
    def get_user(request: Request, user_id: RowId, conn=Depends(get_conn)):
        user = accounts.get(conn, user_id)
        if user is None:
            raise HTTPException(404, users.NO_USER)
        return private({**out(user, groups.names(conn)), "quota": access.quota(conn, user), "counts": users.counts(conn, user_id), "consents": consents.of_user(conn, user_id),
                        "sessions": accounts.sessions(conn, user_id, request.cookies.get(accounts.COOKIE))})

    @app.patch("/api/users/{user_id}")
    def update_user(user_id: RowId, body: UserUpdate, actor=Depends(acting), conn=Depends(get_conn)):
        return private(out(allowed(users.update, conn, user_id, columns(body), actor), groups.names(conn)))

    @app.delete("/api/users/{user_id}", status_code=204)
    def delete_user(user_id: RowId, actor=Depends(acting), conn=Depends(get_conn)):
        allowed(users.delete, conn, user_id, actor)
        return Response(status_code=204)

    @app.delete("/api/users/{user_id}/sessions", status_code=204)
    def end_sessions(request: Request, user_id: RowId, actor=Depends(acting), conn=Depends(get_conn)):
        allowed(users.end_sessions, conn, user_id, request.cookies.get(accounts.COOKIE), actor)
        return Response(status_code=204)

    @app.post("/api/users/{user_id}/reset-link")
    def reset_link(user_id: RowId, actor=Depends(acting), conn=Depends(get_conn)):
        return private(link(*allowed(users.reset_link, conn, user_id, actor)))
