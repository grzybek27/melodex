"""Prośby o dostęp i kody: /api/me/access-request, /api/me/code, /api/settings/joining. Kontrakt: docs/API.md, „Prośby i kody”."""
from __future__ import annotations

import logging
import sqlite3
from datetime import date
from typing import Annotated, Literal

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import access, accounts, auth, db, groups, groups_api, helpers, joining, mail, users
from .accounts_api import DownloadLimit
from .users_api import Access, RowId, columns

log = logging.getLogger("melodex")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Ask(Strict):
    note: str = Field("", max_length=5000)


class Code(Strict):
    code: str = Field(min_length=1, max_length=100)
    check: StrictBool = False


class Options(Strict):
    """Pola pominięte zostają bez zmian."""
    requests: StrictBool = True
    codes: StrictBool = True


class Decision(Access):
    decision: Literal["grant", "decline"]
    answer: str = Field("", max_length=5000)


class NewCodes(Strict):
    """Grupa albo własne zasady: `days` null = bez końca. `code` tylko przy jednym kodzie."""
    note: str = Field("", max_length=1000)
    code: str = Field("", max_length=100)
    count: StrictInt = Field(1, ge=1, le=200)
    group_id: StrictInt | None = Field(None, ge=1, le=2**53)
    days: StrictInt | None = Field(None, ge=1, le=3650)
    download_limit: DownloadLimit | None = None
    max_uses: StrictInt | None = Field(1, ge=1, le=100_000)
    valid_until: str | None = Field(None, pattern=r"^\d{4}-\d\d-\d\d$")


class Active(Strict):
    active: StrictBool


def rules(body: NewCodes) -> dict:
    note = accounts.clean(body.note)
    if note is None or len(note) > 100:
        raise HTTPException(422, "Opis może mieć najwyżej 100 znaków")
    if body.group_id and (body.days or body.download_limit):
        raise HTTPException(422, "Wybierz grupę albo własne zasady, nie jedno i drugie")
    if body.code:
        if body.count != 1:
            raise HTTPException(422, "Własną treść może mieć tylko jeden kod")
        if accounts.clean(body.code) is None or not joining.CODE_MIN <= len(joining.key(body.code)) <= joining.CODE_MAX or not joining.key(body.code).isalnum():
            raise HTTPException(422, f"Kod musi mieć od {joining.CODE_MIN} do {joining.CODE_MAX} liter i cyfr")
    if body.valid_until:
        try:
            past = date.fromisoformat(body.valid_until).isoformat() < access.today()
        except ValueError:
            raise HTTPException(422, "Nie ma takiego dnia")
        if past:
            raise HTTPException(422, "Ten dzień już minął")
    return {"note": note, "group_id": body.group_id, "days": body.days, "max_uses": body.max_uses, "valid_until": body.valid_until,
            **access.limit_columns(body.download_limit.model_dump() if body.download_limit else None)}


def code_out(c: sqlite3.Row) -> dict:
    return {"id": c["id"], "code": c["code"], "note": c["note"], "state": joining.state(c), "group": {"id": c["group_id"], "name": c["group_name"]} if c["group_id"] else None,
            "days": c["days"], "download_limit": {"count": c["dl_limit"], "period": c["dl_period"]} if c["dl_limit"] else None,
            "max_uses": c["max_uses"], "used": c["used"], "valid_until": c["valid_until"], "active": bool(c["active"]), "created_at": c["created_at"]}


def register(app: FastAPI) -> None:
    from .main import current_user, get_conn, require_admin, require_staff, require_user  # main importuje ten moduł

    admin, staff_only = [Depends(require_admin)], Depends(require_staff("access"))
    limiter = app.state.code_limiter = auth.LoginLimiter(limit=10, window=600)  # na konto; dobry kod się nie liczy

    def signed_in(request: Request, conn) -> sqlite3.Row:
        user = current_user(request, conn)
        if user is None:
            raise HTTPException(409, "Najpierw załóż konto administratora")
        return user

    def acting(request: Request, checked: None = Depends(require_admin), conn=Depends(get_conn)) -> sqlite3.Row:
        return signed_in(request, conn)

    def staff(request: Request, checked: None = staff_only, conn=Depends(get_conn)) -> sqlite3.Row:
        return signed_in(request, conn)

    def private(content: dict, status: int = 200) -> JSONResponse:
        return JSONResponse(content, status_code=status, headers={"Cache-Control": "no-store"})

    def allowed(change, *args, **kw):
        try:
            return change(*args, **kw)
        except joining.NoCode as e:
            raise HTTPException(404, e.args[0])
        except (joining.No, users.Refused) as e:
            raise HTTPException(409, e.args[0])

    def need(conn, what: str) -> None:
        if not joining.options(conn)[what]:
            raise HTTPException(409, {"requests": "Prośby o dostęp są wyłączone", "codes": "Kody dostępu są wyłączone"}[what])

    # --- klient ---

    @app.post("/api/me/access-request")
    def ask(body: Ask, user=Depends(require_user), conn=Depends(get_conn)):
        need(conn, "requests")
        allowed(joining.ask, conn, user["id"], body.note)
        return private(joining.mine(conn, user))

    @app.delete("/api/me/access-request", status_code=204)
    def withdraw(user=Depends(require_user), conn=Depends(get_conn)):
        joining.withdraw(conn, user["id"])
        return Response(status_code=204)

    @app.post("/api/me/code")
    def use_code(body: Code, user=Depends(require_user), conn=Depends(get_conn)):
        need(conn, "codes")
        who = str(user["id"])
        if not limiter.take(who):
            raise HTTPException(429, "Za dużo prób. Spróbuj za kilka minut.")
        try:
            out = allowed(joining.redeem, conn, user["id"], body.code, check=body.check)
        except HTTPException as e:
            if e.status_code != 404:  # istniejącego kodu nikt nie zgaduje
                limiter.release(who)
            raise
        limiter.release(who)
        return private(out)

    # --- administrator; na prośby odpowiadają też pomocnicy z tym działem ---

    def settings_out(conn) -> dict:
        return {**joining.options(conn), "waiting": joining.waiting(conn)}

    @app.get("/api/settings/joining", dependencies=admin)
    def get_options(conn=Depends(get_conn)):
        return private(settings_out(conn))

    @app.put("/api/settings/joining", dependencies=admin)
    def put_options(body: Options, conn=Depends(get_conn)):
        with db.transaction(conn):
            db.set_setting(conn, joining.SETTING, {**joining.options(conn), **body.model_dump(exclude_unset=True)})
        return private(settings_out(conn))

    def requests_out(conn, viewer: sqlite3.Row | None) -> dict:
        """`groups`: do których można przypisać tę osobę. Pomocnik nie ma dostępu do grup, więc dostaje tu ich zasady, bez notatek administratora."""
        emails = helpers.sees_emails(conn, viewer)
        full = [{k: v for k, v in groups_api.out(g).items() if k not in ("note", "members", "visible")} for g in groups.every(conn) if g["can_download"]]
        return {"total": joining.waiting(conn), "groups": full, "items": [
            {"user": {"id": r["id"], "name": r["name"], "email": r["email"] if emails else None, "created_at": r["created_at"], "access_until": r["access_until"]},
             "note": r["note"], "created_at": r["asked_at"]} for r in joining.open_requests(conn)]}

    @app.get("/api/settings/joining/requests", dependencies=[staff_only])
    def get_requests(request: Request, conn=Depends(get_conn)):
        return private(requests_out(conn, current_user(request, conn)))

    def tell(cfg: dict, shop: str, user: dict, granted: bool, answer: str) -> None:
        text = (f"Cześć {user['name']},\n\n" + (f"masz już pełny dostęp do utworów w serwisie {shop}.\n" if granted else f"na razie nie możemy dać Ci pełnego dostępu w serwisie {shop}.\n")
                + (f"\n{answer}\n" if answer else "") + (f"\n{cfg['site_url']}\n" if cfg["site_url"] else ""))
        try:
            mail.send(cfg, user["email"], f"{shop}: {'pełny dostęp' if granted else 'odpowiedź na prośbę o dostęp'}", text, shop)
        except mail.MailError as exc:
            log.warning("Nie wysłano odpowiedzi na prośbę o dostęp: %s", exc)

    @app.post("/api/settings/joining/requests/{user_id}")
    def decide(user_id: RowId, body: Decision, later: BackgroundTasks, actor=Depends(staff), conn=Depends(get_conn)):
        if user_id == actor["id"]:
            raise HTTPException(409, helpers.OWN_REQUEST)
        given = columns(body)
        for name in ("decision", "answer"):
            given.pop(name, None)
        if body.decision == "decline":
            if given:
                raise HTTPException(422, "Odmowa nie ustawia dostępu")
            given = None
        elif not given.get("group_id"):
            if not given.get("can_download"):
                raise HTTPException(422, "Wybierz grupę albo pełny dostęp")
            given = {"dl_limit": None, "dl_period": None, **given}
        user = allowed(joining.decide, conn, user_id, given, body.answer, actor)
        if user is None:
            raise HTTPException(404, "Ta prośba już nie czeka. Odśwież listę.")
        if mail.enabled(conn) and not user["blocked"]:
            later.add_task(tell, mail.config(conn), mail.shop_name(conn), {"name": user["name"], "email": user["email"]}, given is not None, joining.note(body.answer))
        return JSONResponse(requests_out(conn, actor), headers={"Cache-Control": "no-store"}, background=later)

    @app.get("/api/settings/joining/codes", dependencies=admin)
    def get_codes(limit: Annotated[int, Query(ge=1, le=1000)] = 20, offset: Annotated[int, Query(ge=0, le=2**53)] = 0, conn=Depends(get_conn)):
        total, rows = joining.page(conn, limit, offset)
        return private({"total": total, "items": [code_out(c) for c in rows]})

    @app.post("/api/settings/joining/codes", status_code=201)
    def create_codes(body: NewCodes, actor=Depends(acting), conn=Depends(get_conn)):
        made = allowed(joining.create, conn, rules(body), accounts.clean(body.code) or "", body.count, actor)
        _, rows = joining.page(conn, len(made), 0)
        return private({"items": [code_out(c) for c in rows]}, 201)

    @app.get("/api/settings/joining/codes/{code_id}/uses", dependencies=admin)
    def code_uses(code_id: RowId, conn=Depends(get_conn)):
        return private({"items": [dict(r) for r in joining.users_of(conn, code_id)]})

    @app.patch("/api/settings/joining/codes/{code_id}", status_code=204, dependencies=admin)
    def switch_code(code_id: RowId, body: Active, conn=Depends(get_conn)):
        if not joining.set_active(conn, code_id, body.active):
            raise HTTPException(404, "Nie ma już tego kodu")
        return Response(status_code=204)

    @app.delete("/api/settings/joining/codes/{code_id}", status_code=204, dependencies=admin)
    def delete_code(code_id: RowId, conn=Depends(get_conn)):
        if not joining.delete(conn, code_id):
            raise HTTPException(404, "Nie ma już tego kodu")
        return Response(status_code=204)
