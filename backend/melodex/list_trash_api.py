"""Kosz na usunięte listy (/api/me/deleted-lists, /api/settings/list-trash). Kontrakt: docs/KONTA.md."""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool

from . import list_trash, lists
from .lists_api import NO_LIST, NO_STORE, RowId


class Restore(BaseModel):
    """`without_full`: bez współtwórców, którzy mają już komplet wspólnych list."""
    model_config = ConfigDict(extra="forbid")
    without_full: StrictBool = False


class TrashSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: StrictBool


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, require_user  # main importuje ten moduł

    @app.exception_handler(list_trash.Gone)
    def gone(_request, exc: list_trash.Gone):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.get("/api/me/deleted-lists")
    def get_trash(user=Depends(require_user), conn=Depends(get_conn)):
        return JSONResponse({"on": list_trash.enabled(conn), "days": list_trash.KEEP_DAYS, "items": list_trash.entries(conn, user["id"]),
                             "nearly_full": list_trash.nearly_full(conn, user["id"])}, headers=NO_STORE)

    @app.post("/api/me/deleted-lists/{entry_id}/restore")
    def restore(entry_id: RowId, body: Restore = Restore(), user=Depends(require_user), conn=Depends(get_conn)):
        found = lists.summaries(conn, user["id"], [list_trash.restore(conn, user["id"], entry_id, body.without_full)])
        if not found:  # usunięta w innej karcie w tej samej chwili
            raise HTTPException(404, NO_LIST)
        return found[0]

    @app.delete("/api/me/deleted-lists/{entry_id}", status_code=204)
    def purge_one(entry_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        list_trash.purge(conn, user["id"], entry_id)
        return Response(status_code=204)

    @app.delete("/api/me/deleted-lists", status_code=204)
    def purge_all(user=Depends(require_user), conn=Depends(get_conn)):
        list_trash.purge(conn, user["id"])
        return Response(status_code=204)

    @app.get("/api/settings/list-trash", dependencies=[Depends(require_admin)])
    def get_settings(conn=Depends(get_conn)):
        return {"on": list_trash.enabled(conn)}

    @app.put("/api/settings/list-trash", dependencies=[Depends(require_admin)])
    def put_settings(body: TrashSettings, conn=Depends(get_conn)):
        list_trash.set_enabled(conn, body.on)
        return {"on": body.on}
