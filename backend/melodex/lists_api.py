"""Endpointy ulubionych i list: /api/me/*, /api/lists. Kontrakt: docs/KONTA.md."""
from __future__ import annotations

import sqlite3
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import accounts, lists, search

RowId = Annotated[int, Path(ge=1, le=2**53)]
Ids = Annotated[list[Annotated[int, Field(ge=1, le=2**53)]], Field(min_length=1, max_length=500)]
CHUNK = 500


class ListUpdate(BaseModel):
    """Pola pominięte zostają bez zmian."""
    name: str = Field("", max_length=1000)
    description: str = Field("", max_length=5000)


class ItemsAdd(BaseModel):
    track_ids: Ids


class ItemsRemove(BaseModel):
    item_ids: Ids


def register(app: FastAPI) -> None:
    from .main import get_conn, require_user, tracks_out  # main importuje ten moduł

    @app.exception_handler(lists.Full)
    def full(_request, exc: lists.Full):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    def my_list(list_id: RowId, user=Depends(require_user), conn=Depends(get_conn)) -> int:
        if lists.owned(conn, user["id"], list_id) is None:  # także cudza: 404 nie zdradza, że istnieje
            raise HTTPException(404, "Nie znaleziono listy")
        return list_id

    def values(body: ListUpdate, sent: set[str]) -> dict:
        out = {}
        if "name" in sent:
            out["name"] = accounts.clean(body.name) or ""
            if not 1 <= len(out["name"]) <= lists.NAME_MAX:
                raise HTTPException(422, f"Nazwa listy musi mieć od 1 do {lists.NAME_MAX} znaków")
        if "description" in sent:
            out["description"] = body.description.strip()
            if len(out["description"]) > lists.DESCRIPTION_MAX:
                raise HTTPException(422, f"Opis może mieć najwyżej {lists.DESCRIPTION_MAX} znaków")
        return out

    def items_out(conn, rows: list[sqlite3.Row]) -> list[dict]:
        ids = [r["track_id"] for r in rows]
        found = [t for at in range(0, len(ids), CHUNK) for t in tracks_out(app, conn, search.load_rows(conn, ids[at:at + CHUNK]))]
        tracks = {t["id"]: t for t in found}
        return [{"item_id": r["item_id"], "track": tracks.get(r["track_id"]), "title": r["title"], "artist": r["artist"],
                 "added_by": {"id": r["author_id"], "name": r["author_name"]} if r["author_id"] else None,
                 "added_at": r["added_at"]} for r in rows]

    # --- ulubione ---------------------------------------------------------------------

    @app.get("/api/me/library")
    def library(user=Depends(require_user), conn=Depends(get_conn)):
        return {"favorites": lists.favorite_ids(conn, user["id"]), "lists": lists.summaries(conn, user)}

    @app.get("/api/me/favorites")
    def favorites(user=Depends(require_user), conn=Depends(get_conn)):
        return JSONResponse({"items": items_out(conn, lists.favorites(conn, user["id"]))})

    @app.put("/api/me/favorites/{track_id}", status_code=204)
    def add_favorite(track_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        if not lists.set_favorite(conn, user["id"], track_id, True):
            raise HTTPException(404, "Nie znaleziono utworu")
        return Response(status_code=204)

    @app.delete("/api/me/favorites/{track_id}", status_code=204)
    def remove_favorite(track_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        lists.set_favorite(conn, user["id"], track_id, False)
        return Response(status_code=204)

    # --- listy ------------------------------------------------------------------------

    @app.get("/api/lists")
    def my_lists(user=Depends(require_user), conn=Depends(get_conn)):
        return {"items": lists.summaries(conn, user)}

    @app.post("/api/lists", status_code=201)
    def create_list(body: ListUpdate, user=Depends(require_user), conn=Depends(get_conn)):
        new = values(body, {"name", "description"})
        list_id = lists.create(conn, user["id"], new["name"], new["description"])
        return lists.summaries(conn, user, list_id)[0]

    def summary(conn, user, list_id: int) -> dict:
        found = lists.summaries(conn, user, list_id)
        if not found:  # usunięta w innej karcie w tej samej chwili
            raise HTTPException(404, "Nie znaleziono listy")
        return found[0]

    @app.get("/api/lists/{list_id}")
    def get_list(list_id: int = Depends(my_list), user=Depends(require_user), conn=Depends(get_conn)):
        return JSONResponse({**summary(conn, user, list_id), "items": items_out(conn, lists.items(conn, list_id))})

    @app.patch("/api/lists/{list_id}")
    def update_list(body: ListUpdate, list_id: int = Depends(my_list), user=Depends(require_user), conn=Depends(get_conn)):
        lists.update(conn, list_id, values(body, body.model_fields_set))
        return summary(conn, user, list_id)

    @app.delete("/api/lists/{list_id}", status_code=204)
    def delete_list(list_id: int = Depends(my_list), conn=Depends(get_conn)):
        lists.delete(conn, list_id)
        return Response(status_code=204)

    @app.post("/api/lists/{list_id}/items")
    def add_items(body: ItemsAdd, list_id: int = Depends(my_list), user=Depends(require_user), conn=Depends(get_conn)):
        added = lists.add_items(conn, list_id, user["id"], body.track_ids)
        return {"added": added, "skipped": len(body.track_ids) - added}

    @app.delete("/api/lists/{list_id}/items", status_code=204)
    def remove_items(body: ItemsRemove, list_id: int = Depends(my_list), conn=Depends(get_conn)):
        lists.remove_items(conn, list_id, body.item_ids)
        return Response(status_code=204)
