"""Poprawianie opisów: /api/tracks/{id}/edits, /api/tracks/{id}/cover (PUT, DELETE), /api/edits (wiele naraz) i /api/settings/edits. Tylko administrator."""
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
    track_no: StrictInt | None = None
    reset: list[Literal["title", "artist", "album", "genre", "year", "track_no", "cover"]] = Field([], max_length=20)


class BulkFields(BaseModel):
    """Zmieniają się tylko podane pola; null znaczy „brak”."""
    ids: list[Annotated[int, Field(ge=1, le=2**53)]] = Field(min_length=1, max_length=edits.BULK_MAX)
    artist: Text = None
    album: Text = None
    genre: Text = None
    year: StrictInt | None = None


class BulkPreview(BulkFields):
    cover: bool = False


class BulkUpdate(BulkFields):
    cover: str | None = Field(None, pattern=rf"^{edits.SHARED}-[0-9a-f]{{16}}$")   # nazwa z PUT /api/edits/cover


class BulkUndo(BaseModel):
    id: str = Field(max_length=100)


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
        edits.drop_cover(conn, S.cover_edits, S.cover_cache, old)
        return described(conn, track_id)

    def normalized(body: BaseModel, skip: set[str]) -> dict:
        changes = {}
        for field in body.model_fields_set - skip:
            changes[field], error = edits.normalize(field, getattr(body, field))
            if error:
                raise HTTPException(422, error)
        return changes

    async def read_image(request: Request) -> bytes:
        raw = bytearray()
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > edits.COVER_BYTES:
                raise HTTPException(413, f"Obraz może mieć najwyżej {edits.COVER_BYTES // 1024 // 1024} MB")
        return bytes(raw)

    def stored(raw: bytes, track_id: int | None) -> str:
        data = edits.make_cover(raw)
        if data is None:
            raise HTTPException(422, f"Wybierz obraz JPG, PNG albo WebP, najwyżej {edits.COVER_PIXELS // 1_000_000} megapikseli")
        return edits.store_cover(S.cover_edits, track_id, data)

    @app.get("/api/tracks/{track_id}/edits", dependencies=admin)
    def get_edits(track_id: RowId, conn=Depends(get_conn)):
        return described(conn, track_id)

    @app.patch("/api/tracks/{track_id}/edits", dependencies=admin)
    def patch_edits(track_id: RowId, body: EditsUpdate, conn=Depends(get_conn)):
        reset = set(body.reset)
        return save(conn, track_id, normalized(body, {"reset", *reset}), reset)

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
        return await run_in_threadpool(store, track_id, await read_image(request))

    def store(track_id: int, raw: bytes) -> dict:
        with db.closing(db.connect(S.db_path)) as conn:
            described(conn, track_id)  # 404, zanim cokolwiek zapiszemy
            name = stored(raw, track_id)
            try:
                old = edits.save(conn, track_id, {edits.COVER: name})
            except BaseException as exc:
                edits.drop_cover(conn, S.cover_edits, S.cover_cache, name)
                if isinstance(exc, KeyError):  # skan usunął utwór w tej chwili
                    raise HTTPException(404, NO_TRACK)
                raise
            edits.drop_cover(conn, S.cover_edits, S.cover_cache, old)
            return described(conn, track_id)

    @app.delete("/api/tracks/{track_id}/cover", dependencies=admin)
    def delete_cover(track_id: RowId, conn=Depends(get_conn)):
        return save(conn, track_id, {}, {edits.COVER})

    # --- wiele utworów naraz ----------------------------------------------------------------

    @app.post("/api/edits/preview", dependencies=admin)
    def preview_many(body: BulkPreview, conn=Depends(get_conn)):
        """Obecne wartości w zaznaczonych utworach i to, ile z nich zmieni zapis. Niczego nie zapisuje."""
        values = normalized(body, {"ids", "cover"}) | ({edits.COVER: ""} if body.cover else {})
        try:
            return edits.preview(edits.bulk_tracks(conn, body.ids), values)
        except edits.Gone as exc:
            raise HTTPException(409, str(exc))

    @app.put("/api/edits/cover", dependencies=admin)
    async def put_shared_cover(request: Request):
        """Jeden plik dla wszystkich utworów. Dopóki nie użyje go POST /api/edits, po godzinie może go usunąć sprzątanie."""
        return {"cover": await run_in_threadpool(stored, await read_image(request), None)}

    @app.post("/api/edits", dependencies=admin)
    def save_many(body: BulkUpdate, conn=Depends(get_conn)):
        values = normalized(body, {"ids", "cover"}) | ({edits.COVER: body.cover} if body.cover else {})
        if not values:
            raise HTTPException(422, "Wybierz przynajmniej jedno pole")
        try:
            changed, undo, unused = edits.save_many(conn, S.cover_edits, body.ids, values)
        except edits.Gone as exc:
            raise HTTPException(409, str(exc))
        edits.drop_cover(conn, S.cover_edits, S.cover_cache, *unused)
        return {"changed": changed, "undo": undo}

    @app.post("/api/edits/undo", dependencies=admin)
    def undo_many(body: BulkUndo, conn=Depends(get_conn)):
        try:
            restored, skipped, unused = edits.undo_many(conn, body.id)
        except KeyError:
            raise HTTPException(409, "Tej zmiany nie da się już cofnąć")
        edits.drop_cover(conn, S.cover_edits, S.cover_cache, *unused)
        return {"restored": restored, "skipped": skipped}

    # --- lista w Ustawieniach -------------------------------------------------------------

    @app.get("/api/settings/edits", dependencies=admin)
    def list_edits(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0, le=2**53), conn=Depends(get_conn)):
        total, found = edits.edited(conn, limit, offset)
        tracks = {t["id"]: t for t in tracks_out(app, conn, search.load_rows(conn, [i for i, _, _ in found]))}
        last = edits.last_bulk(conn)
        bulk = {"id": last["id"], "at": last["at"], "tracks": len(last["before"]), "fields": [f for f in edits.BULK_FIELDS if f in last["values"]]} if last else None
        return {"total": total, "last_bulk": bulk, "items": [{"track": tracks[i], "at": at, "fields": fields} for i, at, fields in found if i in tracks]}

    def sweep() -> None:
        try:
            with db.closing(db.connect(S.db_path)) as conn:
                edits.sweep(conn, S.cover_edits, S.cover_cache)
        except (OSError, sqlite3.Error) as exc:  # to tylko porządki: spróbuje następny skan
            log.warning("Sprzątanie okładek: %s", exc)

    app.state.sweep_covers = sweep
