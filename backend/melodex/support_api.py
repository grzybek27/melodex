"""Rozmowy z obsługą: /api/me/support i /api/settings/support. Kontrakt: docs/API.md, „Wiadomości”."""
from __future__ import annotations

import logging
import sqlite3
from typing import Annotated, Literal

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import db, inbox, mail, support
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
    from .main import get_conn, require_admin, require_user  # main importuje ten moduł

    admin = [Depends(require_admin)]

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

    def thread_out(t: sqlite3.Row, *, staff: bool) -> dict:
        out = {"id": t["id"], "subject": t["subject"], "track": {"id": t["track_now"], "name": t["track"]} if t["track"] else None, "closed": bool(t["closed"]),
               "waiting": bool(t["waiting"]), "created_at": t["created_at"], "updated_at": t["updated_at"], "last": {"staff": bool(t["last_staff"]), "text": t["last_text"]}}
        if staff:
            return {**out, "user": {"id": t["user_id"], "name": t["name"], "email": t["email"], "blocked": bool(t["blocked"])}}
        return {**out, "news": bool(t["news"])}

    def whole(conn, thread_id: int, user_id: int | None = None) -> dict:
        thread = allowed(support.get, conn, thread_id, user_id)
        return {**thread_out(thread, staff=user_id is None), "messages": [{**dict(m), "staff": bool(m["staff"])} for m in support.messages(conn, thread_id)]}

    # --- klient ---

    @app.get("/api/me/support")
    def my_threads(user=Depends(require_user), conn=Depends(get_conn)):
        return private({"items": [thread_out(t, staff=False) for t in support.mine(conn, user["id"])]})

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

    # --- administrator ---

    def settings_out(conn) -> dict:
        return {"on": support.enabled(conn), "bell": inbox.rings(conn, "support_reply"), "mail": mail.enabled(conn), "waiting": support.waiting(conn)}

    @app.get("/api/settings/support", dependencies=admin)
    def get_switch(conn=Depends(get_conn)):
        return private(settings_out(conn))

    @app.put("/api/settings/support", dependencies=admin)
    def put_switch(body: Switch, conn=Depends(get_conn)):
        db.set_setting(conn, support.SETTING, {"on": body.on})
        return private(settings_out(conn))

    @app.get("/api/settings/support/threads", dependencies=admin)
    def threads(state: Literal["open", "closed"] = "open", limit: Annotated[int, Query(ge=1, le=100)] = 20, offset: Annotated[int, Query(ge=0, le=2**53)] = 0, conn=Depends(get_conn)):
        total, rows = support.page(conn, state == "closed", limit, offset)
        return private({"total": total, "waiting": support.waiting(conn), "items": [thread_out(t, staff=True) for t in rows]})

    @app.get("/api/settings/support/threads/{thread_id}", dependencies=admin)
    def thread(thread_id: RowId, conn=Depends(get_conn)):
        return private(whole(conn, thread_id))

    def tell(cfg: dict, shop: str, to: dict, text: str) -> None:
        link = f"\nCałą rozmowę zobaczysz tutaj:\n{cfg['site_url']}/#/me/wiadomosci/{to['id']}\n" if cfg["site_url"] else ""
        body = (f"Cześć {to['name']},\n\nmasz odpowiedź na swoją wiadomość „{to['subject']}” w serwisie {shop}:\n\n{text}\n{link}"
                "\nNie odpowiadaj na ten e-mail. Dopisz się do rozmowy po zalogowaniu: Moja muzyka, Wiadomości.\n")
        try:
            mail.send(cfg, to["email"], f"{shop}: odpowiedź na Twoją wiadomość", body, shop)
        except mail.MailError as exc:
            log.warning("Nie wysłano odpowiedzi na wiadomość klienta: %s", exc)

    @app.post("/api/settings/support/threads/{thread_id}", dependencies=admin)
    def reply(thread_id: RowId, body: Reply, later: BackgroundTasks, conn=Depends(get_conn)):
        text = allowed(support.reply, conn, thread_id, body.text, body.close)
        out = whole(conn, thread_id)
        if mail.enabled(conn) and not out["user"]["blocked"]:
            later.add_task(tell, mail.config(conn), mail.shop_name(conn), {**out["user"], "id": thread_id, "subject": out["subject"]}, text)
        return JSONResponse(out, headers={"Cache-Control": "no-store"}, background=later)

    @app.patch("/api/settings/support/threads/{thread_id}", dependencies=admin)
    def set_closed(thread_id: RowId, body: Closed, conn=Depends(get_conn)):
        allowed(support.set_closed, conn, thread_id, body.closed)
        return private(whole(conn, thread_id))

    @app.delete("/api/settings/support/threads/{thread_id}", status_code=204, dependencies=admin)
    def delete(thread_id: RowId, conn=Depends(get_conn)):
        allowed(support.delete, conn, thread_id)
        return Response(status_code=204)
