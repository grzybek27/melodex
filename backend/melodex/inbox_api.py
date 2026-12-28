"""Powiadomienia pod dzwonkiem (/api/me/inbox, /api/settings/inbox). Kontrakt: docs/KONTA.md, „Powiadomienia”."""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool

from . import inbox


class Kinds(BaseModel):
    """Pola pominięte zostają bez zmian."""
    model_config = ConfigDict(extra="forbid")
    followed: StrictBool = True
    watched: StrictBool = True
    request: StrictBool = True
    access: StrictBool = True
    access_reply: StrictBool = True
    support_reply: StrictBool = True
    broadcast: StrictBool = True


class Switches(Kinds):
    on: StrictBool = True


class Read(BaseModel):
    """Bez `id`: wszystkie."""
    id: int | None = None


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, require_user  # main importuje ten moduł

    def guarded(call):
        try:
            return call()
        except inbox.Off:
            raise HTTPException(409, "Administrator wyłączył te powiadomienia. Odśwież stronę")

    def private(body) -> JSONResponse:
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @app.get("/api/me/inbox")
    def get_inbox(user=Depends(require_user), conn=Depends(get_conn)):
        return private(guarded(lambda: inbox.entries(conn, user)))

    @app.post("/api/me/inbox/read")
    def read_inbox(body: Read, user=Depends(require_user), conn=Depends(get_conn)):
        guarded(lambda: inbox.mark_read(conn, user["id"], body.id))
        return private(guarded(lambda: inbox.entries(conn, user)))

    @app.delete("/api/me/inbox", status_code=204)
    def clear_inbox(user=Depends(require_user), conn=Depends(get_conn)):
        guarded(lambda: inbox.remove(conn, user["id"]))
        return Response(status_code=204)

    @app.delete("/api/me/inbox/{entry_id}", status_code=204)
    def delete_entry(entry_id: int, user=Depends(require_user), conn=Depends(get_conn)):
        guarded(lambda: inbox.remove(conn, user["id"], entry_id))
        return Response(status_code=204)

    @app.get("/api/me/inbox/settings")
    def get_choices(user=Depends(require_user), conn=Depends(get_conn)):
        return private(inbox.choices(conn, user["id"]))

    @app.put("/api/me/inbox/settings")
    def put_choices(body: Kinds, user=Depends(require_user), conn=Depends(get_conn)):
        guarded(lambda: inbox.choose(conn, user["id"], body.model_dump(exclude_unset=True)))
        return private(inbox.choices(conn, user["id"]))

    @app.get("/api/settings/inbox", dependencies=[Depends(require_admin)])
    def get_switches(conn=Depends(get_conn)):
        return inbox.settings(conn)

    @app.put("/api/settings/inbox", dependencies=[Depends(require_admin)])
    def put_switches(body: Switches, conn=Depends(get_conn)):
        return inbox.save_settings(conn, body.model_dump(exclude_unset=True))
