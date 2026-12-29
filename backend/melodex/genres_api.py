"""Podpowiedzi gatunku: /api/settings/genres. Tylko administrator."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from . import edits, genres

TrackId = Annotated[int, Field(ge=1, le=2**53)]


class Switch(BaseModel):
    enabled: bool


class Choice(BaseModel):
    id: TrackId
    genre: str = Field(max_length=2000)


class Choices(BaseModel):
    items: list[Choice] = Field(min_length=1, max_length=edits.BULK_MAX)


class Tracks(BaseModel):
    ids: list[TrackId] = Field(min_length=1, max_length=edits.BULK_MAX)


class Undo(BaseModel):
    id: str = Field(max_length=100)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, track_out  # main importuje ten moduł

    admin, state = [Depends(require_admin)], app.state

    def busy() -> bool:
        """Wszystko, przed czym ustępuje tempo, i samo tempo."""
        return state.bpm._busy() or state.bpm._proc is not None

    G = state.genres = genres.GenreService(state.settings.db_path, state.settings.data_dir, busy)

    @app.get("/api/settings/genres", dependencies=admin)
    def genre_list(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0, le=2**53), conn=Depends(get_conn)):
        found, last = genres.pending(conn), genres.HISTORY.last(conn)
        return {**G.summary(conn), "total": len(found), "last": last and {"id": last["id"], "at": last["at"], "tracks": len(last["before"])},
                "items": [{**track_out(r), "genres": names} for r, names in found[offset:offset + limit]]}

    @app.get("/api/settings/genres/state", dependencies=admin)
    def genre_state(conn=Depends(get_conn)):
        """Sam postęp, bez układania propozycji: do częstego odpytywania."""
        return G.summary(conn)

    @app.put("/api/settings/genres", dependencies=admin)
    def genre_switch(body: Switch, conn=Depends(get_conn)):
        G.switch(conn, body.enabled)
        return G.summary(conn)

    @app.post("/api/settings/genres/run", dependencies=admin)
    def genre_run(conn=Depends(get_conn)):
        if not genres.config(conn)["enabled"]:
            raise HTTPException(409, "Najpierw włącz podpowiedzi gatunku")
        G.run_now(conn)
        return G.summary(conn)

    @app.delete("/api/settings/genres/run", dependencies=admin)
    def genre_wait(conn=Depends(get_conn)):
        G.run_now(conn, False)
        return G.summary(conn)

    @app.post("/api/settings/genres", dependencies=admin)
    def genre_approve(body: Choices, conn=Depends(get_conn)):
        wanted = {}
        for c in body.items:
            value, error = edits.normalize("genre", c.genre)
            if error or not value:
                raise HTTPException(422, error or "Wybierz gatunek")
            wanted[c.id] = value
        changed, stale, undo = genres.approve(conn, wanted)
        return {"changed": changed, "stale": stale, "undo": undo}

    @app.post("/api/settings/genres/undo", dependencies=admin)
    def genre_undo(body: Undo, conn=Depends(get_conn)):
        try:
            restored, skipped = genres.undo(conn, body.id)
        except KeyError:
            raise HTTPException(409, "Tej zmiany nie da się już cofnąć")
        return {"restored": restored, "skipped": skipped}

    @app.post("/api/settings/genres/skips", status_code=204, dependencies=admin)
    def genre_skip(body: Tracks, conn=Depends(get_conn)):
        genres.skip(conn, body.ids)

    @app.delete("/api/settings/genres/skips", status_code=204, dependencies=admin)
    def genre_unskip(conn=Depends(get_conn)):
        genres.unskip(conn)
