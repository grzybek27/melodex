"""Porządki w opisach: /api/settings/tidy. Tylko administrator."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from . import edits, tidy


class Names(BaseModel):
    artist: str = Field(max_length=2000)
    title: str = Field(max_length=2000)


class Proposal(BaseModel):
    id: Annotated[int, Field(ge=1, le=2**53)]
    old: Names
    new: Names


class Proposals(BaseModel):
    items: list[Proposal] = Field(min_length=1, max_length=edits.BULK_MAX)


class Undo(BaseModel):
    id: str = Field(max_length=100)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    admin = [Depends(require_admin)]

    def items(body: Proposals) -> list[tidy.Item]:
        out = {}
        for p in body.items:
            new = []
            for field in ("artist", "title"):
                value, error = edits.normalize(field, getattr(p.new, field))
                if error:
                    raise HTTPException(422, error)
                new.append(value)
            out[p.id] = tidy.Item(p.id, (p.old.artist, p.old.title), tuple(new))
        return list(out.values())

    @app.get("/api/settings/tidy", dependencies=admin)
    def tidy_list(kind: Literal["unknown", "swapped", "leftover"] | None = None, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0, le=2**53), conn=Depends(get_conn)):
        found, skipped = tidy.pending(conn)
        counts = {k: {"total": 0, "sure": 0} for k in tidy.KINDS}
        for s, _ in found:
            counts[s.kind]["total"] += 1
            counts[s.kind]["sure"] += s.sure
        shown = [x for x in found if kind in (None, x[0].kind)]
        last = tidy.HISTORY.last(conn)
        return {"counts": counts, "total": len(shown), "skipped": skipped,
                "last": {"id": last["id"], "at": last["at"], "tracks": len(last["before"])} if last else None,
                "items": [{"id": s.track_id, "kind": s.kind, "sure": s.sure, "old": {"artist": r["artist"], "title": r["title"]},
                           "new": {"artist": s.artist, "title": s.title}} for s, r in shown[offset:offset + limit]]}

    @app.post("/api/settings/tidy", dependencies=admin)
    def tidy_approve(body: Proposals, conn=Depends(get_conn)):
        changed, stale, undo = tidy.approve(conn, items(body))
        return {"changed": changed, "stale": stale, "undo": undo}

    @app.post("/api/settings/tidy/undo", dependencies=admin)
    def tidy_undo(body: Undo, conn=Depends(get_conn)):
        try:
            restored, skipped = tidy.undo(conn, body.id)
        except KeyError:
            raise HTTPException(409, "Tej zmiany nie da się już cofnąć")
        return {"restored": restored, "skipped": skipped}

    @app.post("/api/settings/tidy/skips", status_code=204, dependencies=admin)
    def tidy_skip(body: Proposals, conn=Depends(get_conn)):
        tidy.skip(conn, items(body))

    @app.delete("/api/settings/tidy/skips", status_code=204, dependencies=admin)
    def tidy_unskip(conn=Depends(get_conn)):
        tidy.unskip(conn)
