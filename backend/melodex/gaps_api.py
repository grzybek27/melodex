"""Lista braków: /api/settings/gaps. Tylko administrator. Same wartości zapisują trasy z edits_api.py i asr_api.py."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Path
from pydantic import BaseModel, Field

from . import albums, edits, gaps, media

Kind = Literal["cover", "album", "year", "genre", "lyrics"]
TrackId = Annotated[int, Field(ge=1, le=2**53)]
OFF = "Najpierw włącz listę braków"
NO_TRACK = "Nie znaleziono utworu"


class Switch(BaseModel):
    enabled: bool


class Skip(BaseModel):
    kind: Kind
    id: TrackId


class Cover(BaseModel):
    id: TrackId
    source: TrackId


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, tracks_out  # main importuje ten moduł
    from .search import load_rows

    S, admin = app.state.settings, [Depends(require_admin)]

    def on(conn=Depends(get_conn)):
        if not gaps.enabled(conn):
            raise HTTPException(409, OFF)
        return conn

    def summary(conn) -> dict:
        if not gaps.enabled(conn):
            return {"enabled": False}
        left, skipped = gaps.counts(conn)
        return {"enabled": True, "tracks": conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0], "counts": left, "skipped": skipped}

    @app.get("/api/settings/gaps", dependencies=admin)
    def gap_counts(conn=Depends(get_conn)):
        return summary(conn)

    @app.put("/api/settings/gaps", dependencies=admin)
    def gap_switch(body: Switch, conn=Depends(get_conn)):
        gaps.switch(conn, body.enabled)
        return summary(conn)

    @app.get("/api/settings/gaps/{kind}", dependencies=admin)
    def gap_queue(kind: Kind, conn=Depends(on)):
        return {"ids": gaps.queue(conn, kind)}

    @app.get("/api/settings/gaps/{kind}/{track_id}", dependencies=admin)
    def gap_one(kind: Kind, track_id: Annotated[int, Path(ge=1, le=2**53)], conn=Depends(on)):
        rows = load_rows(conn, [track_id])
        if not rows:
            raise HTTPException(404, NO_TRACK)
        out = gaps.hints(conn, kind, rows[0])
        for x in out.get("from", []):
            if (r := x.pop("row", None)) is not None:
                x["cover_url"] = f"/api/tracks/{r['id']}/cover?v={media.cover_version(r)}"
        return {"track": tracks_out(app, conn, rows)[0], "missing": gaps.lacks(conn, kind, track_id), "hints": [], "from": [], "known": [], **out}

    @app.post("/api/settings/gaps/cover", dependencies=admin)
    def gap_cover(body: Cover, conn=Depends(on)):
        """Ta sama okładka, co w utworze `source`. Dalej to zwykła okładka od administratora."""
        try:
            name = albums.copy_cover(conn, S.cover_edits, body.source)
        except albums.NoCover:
            raise HTTPException(409, "Nie udało się odczytać tej okładki. Wybierz inną")
        try:
            old = edits.save(conn, body.id, {edits.COVER: name})
        except KeyError:
            edits.drop_cover(conn, S.cover_edits, S.cover_cache, name)
            raise HTTPException(404, NO_TRACK)
        edits.drop_cover(conn, S.cover_edits, S.cover_cache, old)
        return edits.describe(conn, body.id)

    @app.post("/api/settings/gaps/skips", status_code=204, dependencies=admin)
    def gap_skip(body: Skip, conn=Depends(on)):
        gaps.skip(conn, body.kind, body.id)

    @app.delete("/api/settings/gaps/skips/{kind}", status_code=204, dependencies=admin)
    def gap_unskip(kind: Kind, conn=Depends(on)):
        gaps.unskip(conn, kind)
