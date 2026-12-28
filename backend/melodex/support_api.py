"""Rozmowy z obsługą: /api/me/support i /api/settings/support. Kontrakt: docs/API.md, „Wiadomości”."""
from __future__ import annotations

import logging
import sqlite3
from typing import Annotated, Literal

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import db, helpers, inbox, mail, support
from .users_api import RowId

log = logging.getLogger("melodex")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewThread(Strict):
    subject: str = Field(max_length=5000)
    text: str = Field(max_length=20_000)
    track_id: StrictInt | None = Field(None, ge=1, le=2**53)


class Message(Strict):
    text: str = Field(max_length=20_000)


class Reply(Message):
    close: StrictBool = False


class Closed(Strict):
    closed: StrictBool


class Switch(Strict):
    on: StrictBool


def register(app: FastAPI) -> None:
    from .main import current_user, get_conn, require_admin, require_staff, require_user  # main importuje ten moduł

    admin, staff_only = [Depends(require_admin)], [Depends(require_staff("support"))]

    def private(content: dict, status: int = 200) -> JSONResponse:
        return JSONResponse(content, status_code=status, headers={"Cache-Control": "no-store"})

    def allowed(call, *args):
        try:
            return call(*args)
        except support.Gone as e:
            raise HTTPException(404, e.args[0])
        except support.No as e:
            raise HTTPException(409, e.args[0])
        except ValueError as e:
            raise HTTPException(422, str(e))

    def thread_out(t: sqlite3.Row) -> dict:
        return {"id": t["id"], "subject": t["subject"], "track": {"id": t["track_now"], "name": t["track"]} if t["track"] else None, "closed": bool(t["closed"]),
                "waiting": bool(t["waiting"]), "created_at": t["created_at"], "updated_at": t["updated_at"], "last": {"staff": bool(t["last_staff"]), "text": t["last_text"]}}

    def message_out(m: sqlite3.Row) -> dict:
        return {"id": m["id"], "staff": bool(m["staff"]), "text": m["text"], "at": m["at"]}

    def mine_out(t: sqlite3.Row) -> dict:
        return {**thread_out(t), "news": bool(t["news"])}

    def whole(conn, thread_id: int, user_id: int) -> dict:
        """Rozmowa tak, jak widzi ją klient."""
        return {**mine_out(allowed(support.get, conn, thread_id, user_id)), "messages": [message_out(m) for m in support.messages(conn, thread_id)]}

    # --- klient ---

    @app.get("/api/me/support")
    def my_threads(user=Depends(require_user), conn=Depends(get_conn)):
        return private({"items": [mine_out(t) for t in support.mine(conn, user["id"])]})

    @app.post("/api/me/support", status_code=201)
    def new_thread(body: NewThread, user=Depends(require_user), conn=Depends(get_conn)):
        return private(whole(conn, allowed(support.start, conn, user["id"], body.subject, body.text, body.track_id), user["id"]), 201)

    @app.get("/api/me/support/{thread_id}")
    def my_thread(thread_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        return private(whole(conn, thread_id, user["id"]))

    @app.post("/api/me/support/{thread_id}")
    def write(thread_id: RowId, body: Message, user=Depends(require_user), conn=Depends(get_conn)):
        allowed(support.write, conn, user["id"], thread_id, body.text)
        return private(whole(conn, thread_id, user["id"]))

    @app.post("/api/me/support/{thread_id}/seen", status_code=204)
    def seen(thread_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        allowed(support.mark_seen, conn, user["id"], thread_id)
        return Response(status_code=204)

    # --- obsługa: administrator i pomocnicy z tym działem; ustawienia i kasowanie tylko administrator ---

    def staff_out(t: sqlite3.Row, viewer: sqlite3.Row | None, emails: bool) -> dict:
        out = thread_out(t)
        if out["last"]["staff"]:
            out["last"]["author"] = support.signed(t["last_author_id"], t["last_author"], viewer)
        return {**out, "user": {"id": t["user_id"], "name": t["name"], "email": t["email"] if emails else None, "blocked": bool(t["blocked"])}}

    def staff_whole(conn, thread_id: int, viewer: sqlite3.Row | None) -> dict:
        thread = allowed(support.get, conn, thread_id)
        return {**staff_out(thread, viewer, helpers.sees_emails(conn, viewer)), "messages": [
            {**message_out(m), **({"author": support.signed(m["author_id"], m["author"], viewer)} if m["staff"] else {})} for m in support.messages(conn, thread_id)]}

    def settings_out(conn) -> dict:
        return {"on": support.enabled(conn), "bell": inbox.rings(conn, "support_reply"), "mail": mail.enabled(conn), "waiting": support.waiting(conn)}

    @app.get("/api/settings/support", dependencies=staff_only)
    def get_switch(conn=Depends(get_conn)):
        return private(settings_out(conn))

    @app.put("/api/settings/support", dependencies=admin)
    def put_switch(body: Switch, conn=Depends(get_conn)):
        db.set_setting(conn, support.SETTING, {"on": body.on})
        return private(settings_out(conn))

    @app.get("/api/settings/support/threads", dependencies=staff_only)
    def threads(request: Request, state: Literal["open", "closed"] = "open", limit: Annotated[int, Query(ge=1, le=100)] = 20, offset: Annotated[int, Query(ge=0, le=2**53)] = 0, conn=Depends(get_conn)):
        total, rows = support.page(conn, state == "closed", limit, offset)
        viewer = current_user(request, conn)
        emails = helpers.sees_emails(conn, viewer)
        return private({"total": total, "waiting": support.waiting(conn), "items": [staff_out(t, viewer, emails) for t in rows]})

    @app.get("/api/settings/support/threads/{thread_id}", dependencies=staff_only)
    def thread(request: Request, thread_id: RowId, conn=Depends(get_conn)):
        return private(staff_whole(conn, thread_id, current_user(request, conn)))

    def tell(cfg: dict, shop: str, to: dict, text: str) -> None:
        link = f"\nCałą rozmowę zobaczysz tutaj:\n{cfg['site_url']}/#/me/wiadomosci/{to['id']}\n" if cfg["site_url"] else ""
        body = (f"Cześć {to['name']},\n\nmasz odpowiedź na swoją wiadomość „{to['subject']}” w serwisie {shop}:\n\n{text}\n{link}"
                "\nNie odpowiadaj na ten e-mail. Dopisz się do rozmowy po zalogowaniu: Moja muzyka, Wiadomości.\n")
        try:
            mail.send(cfg, to["email"], f"{shop}: odpowiedź na Twoją wiadomość", body, shop)
        except mail.MailError as exc:
            log.warning("Nie wysłano odpowiedzi na wiadomość klienta: %s", exc)

    @app.post("/api/settings/support/threads/{thread_id}", dependencies=staff_only)
    def reply(request: Request, thread_id: RowId, body: Reply, later: BackgroundTasks, conn=Depends(get_conn)):
        actor = current_user(request, conn)
        text = allowed(support.reply, conn, thread_id, body.text, body.close, actor)
        to = allowed(support.get, conn, thread_id)
        if mail.enabled(conn) and not to["blocked"]:
            later.add_task(tell, mail.config(conn), mail.shop_name(conn), {k: to[k] for k in ("id", "name", "email", "subject")}, text)
        return JSONResponse(staff_whole(conn, thread_id, actor), headers={"Cache-Control": "no-store"}, background=later)

    @app.patch("/api/settings/support/threads/{thread_id}", dependencies=staff_only)
    def set_closed(request: Request, thread_id: RowId, body: Closed, conn=Depends(get_conn)):
        allowed(support.set_closed, conn, thread_id, body.closed)
        return private(staff_whole(conn, thread_id, current_user(request, conn)))

    @app.delete("/api/settings/support/threads/{thread_id}", status_code=204, dependencies=admin)
    def delete(thread_id: RowId, conn=Depends(get_conn)):
        allowed(support.delete, conn, thread_id)
        return Response(status_code=204)
