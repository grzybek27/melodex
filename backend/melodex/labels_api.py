"""Etykiety: /api/settings/labels i nadawanie /api/labels/tracks. Tylko administrator; reszta widzi je w kategoriach i na stronie utworu."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Response
from pydantic import BaseModel, Field

from . import edits, labels

RowId = Annotated[int, Field(ge=1, le=2**53)]
LabelId = Annotated[int, Path(ge=1, le=2**53)]
GONE = "Tej etykiety już nie ma. Odśwież stronę"


class Name(BaseModel):
    name: str = Field(max_length=1000)


class Order(BaseModel):
    ids: list[RowId] = Field(max_length=labels.LABELS_MAX)


class Tracks(BaseModel):
    ids: list[RowId] = Field(min_length=1, max_length=edits.BULK_MAX)


class Change(BaseModel):
    label_id: RowId
    add: list[RowId] = Field([], max_length=edits.BULK_MAX)
    remove: list[RowId] = Field([], max_length=edits.BULK_MAX)


class Changes(BaseModel):
    changes: list[Change] = Field(min_length=1, max_length=labels.LABELS_MAX)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    admin = [Depends(require_admin)]

    def attempt(action, *args):
        try:
            return action(*args)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        except labels.Missing as exc:
            raise HTTPException(409 if exc.args or action is labels.order else 404, str(exc) or GONE)

    def out(conn) -> dict:
        return {"items": labels.every(conn), "max": labels.LABELS_MAX}

    @app.get("/api/settings/labels", dependencies=admin)
    def get_labels(conn=Depends(get_conn)):
        return out(conn)

    @app.post("/api/settings/labels", status_code=201, dependencies=admin)
    def add_label(body: Name, conn=Depends(get_conn)):
        return {"id": attempt(labels.add, conn, body.name), **out(conn)}

    @app.put("/api/settings/labels/order", dependencies=admin)
    def order_labels(body: Order, conn=Depends(get_conn)):
        attempt(labels.order, conn, body.ids)
        return out(conn)

    @app.patch("/api/settings/labels/{label_id}", dependencies=admin)
    def rename_label(label_id: LabelId, body: Name, conn=Depends(get_conn)):
        attempt(labels.rename, conn, label_id, body.name)
        return out(conn)

    @app.delete("/api/settings/labels/{label_id}", status_code=204, dependencies=admin)
    def remove_label(label_id: LabelId, conn=Depends(get_conn)):
        attempt(labels.remove, conn, label_id)
        return Response(status_code=204)

    @app.post("/api/labels/of", dependencies=admin)
    def labels_of(body: Tracks, conn=Depends(get_conn)):
        """Wszystkie etykiety i to, ile z podanych utworów każda ma. Niczego nie zapisuje."""
        ids = list(dict.fromkeys(body.ids))
        used = labels.used(conn, ids)
        return {"total": len(ids), "items": [{"id": x["id"], "name": x["name"], "used": used.get(x["id"], 0)} for x in labels.every(conn)]}

    @app.post("/api/labels/tracks", dependencies=admin)
    def assign(body: Changes, conn=Depends(get_conn)):
        return {"changes": attempt(labels.assign, conn, [c.model_dump() for c in body.changes])}
