"""Poprawianie opisów: /api/tracks/{id}/edits, /api/tracks/{id}/cover (PUT, DELETE) i /api/settings/edits. Tylko administrator."""
from __future__ import annotations

import logging
import sqlite3
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, Field, StrictInt
from starlette.concurrency import run_in_threadpool

from . import db, edits, media, search

log = logging.getLogger(__name__)

RowId = Annotated[int, Path(ge=1, le=2**53)]
Text = Annotated[str | None, Field(max_length=2000)]
NO_TRACK = "Nie znaleziono utworu"


class EditsUpdate(BaseModel):
    title: Text = None
    artist: Text = None
    album: Text = None
    genre: Text = None
    year: StrictInt | None = None
    reset: list[Literal["title", "artist", "album", "genre", "year", "cover"]] = Field([], max_length=20)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, tracks_out  # main importuje ten moduł

    S = app.state.settings
    admin = [Depends(require_admin)]

    def described(conn, track_id: int) -> dict:
        out = edits.describe(conn, track_id)
        if out is None:
            raise HTTPException(404, NO_TRACK)
        return out

    def save(conn, track_id: int, changes: dict, reset: set[str]) -> dict:
        try:
            old = edits.save(conn, track_id, changes, reset)
        except KeyError:
            raise HTTPException(404, NO_TRACK)
        edits.drop_cover(S.cover_edits, S.cover_cache, old)
        return described(conn, track_id)

    @app.get("/api/tracks/{track_id}/edits", dependencies=admin)
    def get_edits(track_id: RowId, conn=Depends(get_conn)):
        return described(conn, track_id)

    @app.patch("/api/tracks/{track_id}/edits", dependencies=admin)
    def patch_edits(track_id: RowId, body: EditsUpdate, conn=Depends(get_conn)):
        reset, changes = set(body.reset), {}
        for field in body.model_fields_set - {"reset"} - reset:
            changes[field], error = edits.normalize(field, getattr(body, field))
            if error:
                raise HTTPException(422, error)
        return save(conn, track_id, changes, reset)

    @app.delete("/api/tracks/{track_id}/edits", dependencies=admin)
    def delete_edits(track_id: RowId, conn=Depends(get_conn)):
        return save(conn, track_id, {}, {*edits.FIELDS, edits.COVER})

    # --- okładka --------------------------------------------------------------------

    @app.get("/api/tracks/{track_id}/edits/cover", dependencies=admin)
    def file_cover(track_id: RowId, size: int = Query(300, ge=64, le=1000), conn=Depends(get_conn)):
        """Okładka z pliku, także gdy zastępuje ją przesłana."""
        r = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
        data = media.cover_jpeg({**dict(r), "cover_edit": None}, size, S.cover_cache) if r else None
        if data is None:
            raise HTTPException(404, "Brak okładki")
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    @app.put("/api/tracks/{track_id}/cover", dependencies=admin)
    async def put_cover(track_id: RowId, request: Request):
        raw = bytearray()
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > edits.COVER_BYTES:
                raise HTTPException(413, f"Obraz może mieć najwyżej {edits.COVER_BYTES // 1024 // 1024} MB")
        return await run_in_threadpool(store, track_id, bytes(raw))

    def store(track_id: int, raw: bytes) -> dict:
        with db.closing(db.connect(S.db_path)) as conn:
            described(conn, track_id)  # 404, zanim cokolwiek zapiszemy
            data = edits.make_cover(raw)
            if data is None:
                raise HTTPException(422, f"Wybierz obraz JPG, PNG albo WebP, najwyżej {edits.COVER_PIXELS // 1_000_000} megapikseli")
            name = edits.store_cover(S.cover_edits, track_id, data)
            try:
                old = edits.save(conn, track_id, {edits.COVER: name})
            except BaseException as exc:
                edits.drop_cover(S.cover_edits, S.cover_cache, name)
                if isinstance(exc, KeyError):  # skan usunął utwór w tej chwili
                    raise HTTPException(404, NO_TRACK)
                raise
            edits.drop_cover(S.cover_edits, S.cover_cache, old)
            return described(conn, track_id)

    @app.delete("/api/tracks/{track_id}/cover", dependencies=admin)
    def delete_cover(track_id: RowId, conn=Depends(get_conn)):
        return save(conn, track_id, {}, {edits.COVER})

    # --- lista w Ustawieniach -------------------------------------------------------------

    @app.get("/api/settings/edits", dependencies=admin)
    def list_edits(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0, le=2**53), conn=Depends(get_conn)):
        total, found = edits.edited(conn, limit, offset)
        tracks = {t["id"]: t for t in tracks_out(app, conn, search.load_rows(conn, [i for i, _, _ in found]))}
        return {"total": total, "items": [{"track": tracks[i], "at": at, "fields": fields} for i, at, fields in found if i in tracks]}

    def sweep() -> None:
        try:
            with db.closing(db.connect(S.db_path)) as conn:
                edits.sweep(conn, S.cover_edits, S.cover_cache)
        except (OSError, sqlite3.Error) as exc:  # to tylko porządki: spróbuje następny skan
            log.warning("Sprzątanie okładek: %s", exc)

    app.state.sweep_covers = sweep
