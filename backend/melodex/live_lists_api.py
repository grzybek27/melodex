"""Listy, które same się uzupełniają (/api/live-lists, /api/settings/live-lists). Kontrakt: docs/KONTA.md."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import live_lists, live_rules, lists, search
from .lists_api import NO_LIST, OWNER_ONLY, RowId, ListUpdate, values

SAMPLE = 5


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    q: str = Field("", max_length=500)
    category: str | None = Field(None, max_length=500)
    sort: Literal["new", "title", "artist", "popular"] = "new"
    limit: StrictInt = Field(100, ge=1, le=live_rules.LIMIT_MAX)


class LiveList(ListUpdate):
    rule: Rule


class Preview(BaseModel):
    """`list_id`: edytowana lista, jej dotychczasowa kategoria jest dozwolona także wtedy, gdy zniknęła z katalogu."""
    rule: Rule
    list_id: Annotated[int, Field(ge=1, le=2**53)] | None = None


class LiveSettings(BaseModel):
    """Pola pominięte zostają bez zmian."""
    model_config = ConfigDict(extra="forbid")
    on: StrictBool = True
    limit: StrictInt = Field(20, ge=1, le=lists.MAX_LISTS)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, require_user, tracks_out  # main importuje ten moduł

    @app.exception_handler(live_lists.Off)
    def off(_request, _exc: live_lists.Off):
        return JSONResponse({"detail": "Administrator wyłączył listy, które same się uzupełniają. Odśwież stronę"}, status_code=409)

    def own(list_id: RowId, user=Depends(require_user), conn=Depends(get_conn)) -> int:
        role = lists.role(conn, user["id"], list_id)
        if role != "owner":
            raise HTTPException(403, OWNER_ONLY) if role else HTTPException(404, NO_LIST)
        return list_id

    def summary(conn, user, list_id: int) -> dict:
        found = lists.summaries(conn, user["id"], [list_id])
        if not found:  # usunięta w innej karcie w tej samej chwili
            raise HTTPException(404, NO_LIST)
        return found[0]

    def checked(action, *args):
        try:
            return action(*args)
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    @app.post("/api/live-lists/preview")
    def preview(body: Preview, user=Depends(require_user), conn=Depends(get_conn)):
        mine = body.list_id is not None and lists.role(conn, user["id"], body.list_id) == "owner"
        total, ids, rule = checked(live_lists.preview, conn, body.rule.model_dump(), live_rules.of_list(conn, body.list_id) if mine else None)
        return JSONResponse({"total": total, **{k: v for k, v in live_rules.digest(conn, ids).items() if k != "cover_track_ids"},
                             "items": tracks_out(app, conn, search.load_rows(conn, ids[:SAMPLE])),
                             "notes": search.parse(rule["q"]).notes, "rule": live_rules.describe(conn, rule)})

    @app.post("/api/live-lists", status_code=201)
    def create(body: LiveList, user=Depends(require_user), conn=Depends(get_conn)):
        new = values(body, {"name", "description"})
        return summary(conn, user, checked(live_lists.create, conn, user["id"], new["name"], new["description"], body.rule.model_dump()))

    @app.put("/api/live-lists/{list_id}")
    def update(body: LiveList, list_id: int = Depends(own), user=Depends(require_user), conn=Depends(get_conn)):
        new = values(body, {"name", "description"})
        checked(live_lists.update, conn, list_id, new["name"], new["description"], body.rule.model_dump())
        return summary(conn, user, list_id)

    @app.post("/api/live-lists/{list_id}/freeze")
    def freeze(list_id: int = Depends(own), user=Depends(require_user), conn=Depends(get_conn)):
        live_lists.freeze(conn, list_id, user["id"])
        return summary(conn, user, list_id)

    @app.get("/api/settings/live-lists", dependencies=[Depends(require_admin)])
    def get_settings(conn=Depends(get_conn)):
        return live_lists.settings(conn)

    @app.put("/api/settings/live-lists", dependencies=[Depends(require_admin)])
    def put_settings(body: LiveSettings, conn=Depends(get_conn)):
        return live_lists.save_settings(conn, body.model_dump(exclude_unset=True))
