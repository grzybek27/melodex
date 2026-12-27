"""Paczki utworów (/api/packs, /api/settings/packs). Kontrakt: docs/API.md, „Paczki utworów”."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from starlette.concurrency import run_in_threadpool

from . import accounts, db, edits, home, media, packs, search

RowId = Annotated[int, Path(ge=1, le=2**53)]
Ids = Annotated[list[Annotated[int, Field(ge=1, le=2**53)]], Field(max_length=500)]
NO_PACK = "Nie ma takiej paczki"


class PackCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=1000)
    description: str = Field("", max_length=5000)
    track_ids: Ids = []


class PackUpdate(BaseModel):
    """Pola pominięte zostają bez zmian."""
    model_config = ConfigDict(extra="forbid")
    name: str = Field("", max_length=1000)
    description: str = Field("", max_length=5000)
    visible: StrictBool = False


class Switch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: StrictBool


class Order(BaseModel):
    ids: Ids


class TracksAdd(BaseModel):
    track_ids: Ids


class ItemIds(BaseModel):
    item_ids: Ids


def register(app: FastAPI) -> None:
    from .main import get_conn, is_admin, require_admin, tracks_out  # main importuje ten moduł

    S = app.state.settings
    admin = [Depends(require_admin)]

    def known(pack_id: RowId, conn=Depends(get_conn)) -> int:
        if packs.get(conn, pack_id) is None:
            raise HTTPException(404, NO_PACK)
        return pack_id

    def seen(pack_id: RowId, request: Request, conn=Depends(get_conn)) -> int:
        """Szkic i paczki wyłączone w sklepie widzi tylko administrator; dla reszty nie istnieją."""
        row = packs.get(conn, pack_id)
        if row is None or not ((row["visible"] and packs.enabled(conn)) or is_admin(request, conn)):
            raise HTTPException(404, NO_PACK)
        return pack_id

    def values(body: BaseModel) -> dict:
        out = body.model_dump(exclude_unset=True)
        if "name" in out:
            out["name"] = accounts.clean(out["name"]) or ""
            if not 1 <= len(out["name"]) <= packs.NAME_MAX:
                raise HTTPException(422, f"Nazwa paczki musi mieć od 1 do {packs.NAME_MAX} znaków")
        if "description" in out:
            try:
                out["description"] = home.clean_text(out["description"], "Opis", packs.DESCRIPTION_MAX)
            except ValueError as exc:
                raise HTTPException(422, str(exc))
        return out

    def detail(conn, pack_id: int, whole: bool) -> dict:
        """`whole`: widok administratora, także z pozycjami bez pliku."""
        found = packs.summaries(conn, [pack_id], S.cover_edits)
        if not found:  # usunięta w tej samej chwili
            raise HTTPException(404, NO_PACK)
        rows = [r for r in packs.items(conn, pack_id) if whole or r["present"]]
        tracks = {t["id"]: t for t in tracks_out(app, conn, search.load_rows(conn, [r["track_id"] for r in rows]))}
        items = [{"item_id": r["item_id"], "track": tracks.get(r["track_id"]), "title": r["title"], "artist": r["artist"]} for r in rows]
        return {**found[0], "on": packs.enabled(conn), "items": items}

    def settings_out(conn) -> dict:
        return {"on": packs.enabled(conn), "max_tracks": packs.MAX_ITEMS, "items": packs.summaries(conn, packs.all_ids(conn), S.cover_edits)}

    # --- sklep -----------------------------------------------------------------------

    @app.get("/api/packs")
    def get_packs(conn=Depends(get_conn)):
        return {"items": packs.summaries(conn, packs.shop_ids(conn), S.cover_edits)}

    @app.get("/api/packs/{pack_id}")
    def get_pack(request: Request, pack_id: int = Depends(seen), conn=Depends(get_conn)):
        return detail(conn, pack_id, is_admin(request, conn))

    @app.get("/api/packs/{pack_id}/cover")
    def get_cover(pack_id: int = Depends(seen), size: int = Query(300, ge=64, le=1000), v: str = Query("", max_length=60), conn=Depends(get_conn)):
        row = packs.get(conn, pack_id)
        name = row and row["cover"]
        # Paczka nie ma pliku z muzyką, więc bez własnego obrazu nie ma też okładki.
        data = media.cover_jpeg({"id": pack_id, "cover_edit": name, "mtime": 0, "path": ""}, size, S.cover_cache, S.cover_edits) if name and edits.cover_path(S.cover_edits, name).is_file() else None
        if data is None:
            raise HTTPException(404, "Paczka nie ma własnej okładki")
        cache = "private, max-age=31536000, immutable" if v == name else "no-cache"
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": cache, "X-Content-Type-Options": "nosniff"})

    # --- administrator ------------------------------------------------------------------

    @app.get("/api/settings/packs", dependencies=admin)
    def get_settings(conn=Depends(get_conn)):
        return settings_out(conn)

    @app.put("/api/settings/packs", dependencies=admin)
    def put_settings(body: Switch, conn=Depends(get_conn)):
        packs.set_enabled(conn, body.on)
        return settings_out(conn)

    @app.put("/api/settings/packs/order", dependencies=admin)
    def put_order(body: Order, conn=Depends(get_conn)):
        packs.order(conn, body.ids)
        return settings_out(conn)

    @app.post("/api/packs", status_code=201, dependencies=admin)
    def create(body: PackCreate, conn=Depends(get_conn)):
        d = values(body)
        return detail(conn, packs.create(conn, d["name"], d.get("description", ""), body.track_ids), True)

    @app.patch("/api/packs/{pack_id}", dependencies=admin)
    def update(body: PackUpdate, pack_id: int = Depends(known), conn=Depends(get_conn)):
        try:
            packs.update(conn, pack_id, values(body))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return detail(conn, pack_id, True)

    @app.delete("/api/packs/{pack_id}", status_code=204, dependencies=admin)
    def delete(pack_id: int = Depends(known), conn=Depends(get_conn)):
        edits.drop_cover(conn, S.cover_edits, S.cover_cache, packs.delete(conn, pack_id))

    @app.post("/api/packs/{pack_id}/items", dependencies=admin)
    def add(body: TracksAdd, pack_id: int = Depends(known), conn=Depends(get_conn)):
        return {"added": packs.add_items(conn, pack_id, body.track_ids), "pack": detail(conn, pack_id, True)}

    @app.delete("/api/packs/{pack_id}/items", dependencies=admin)
    def remove(body: ItemIds, pack_id: int = Depends(known), conn=Depends(get_conn)):
        packs.remove_items(conn, pack_id, body.item_ids)
        return detail(conn, pack_id, True)

    @app.put("/api/packs/{pack_id}/order", dependencies=admin)
    def reorder(body: ItemIds, pack_id: int = Depends(known), conn=Depends(get_conn)):
        packs.reorder(conn, pack_id, body.item_ids)
        return detail(conn, pack_id, True)

    @app.put("/api/packs/{pack_id}/cover", dependencies=admin)
    async def put_cover(pack_id: RowId, request: Request):
        raw = bytearray()
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > edits.COVER_BYTES:
                raise HTTPException(413, f"Obraz może mieć najwyżej {edits.COVER_BYTES // 1024 // 1024} MB")
        return await run_in_threadpool(store_cover, pack_id, bytes(raw))

    def store_cover(pack_id: int, raw: bytes) -> dict:
        with db.closing(db.connect(S.db_path)) as conn:
            known(pack_id, conn)
            data = edits.make_cover(raw)
            if data is None:
                raise HTTPException(422, f"Wybierz obraz JPG, PNG albo WebP, najwyżej {edits.COVER_PIXELS // 1_000_000} megapikseli")
            name = edits.store_cover(S.cover_edits, pack_id, data)
            try:
                old = packs.set_cover(conn, pack_id, name)
            except BaseException as exc:
                edits.drop_cover(conn, S.cover_edits, S.cover_cache, name)
                if isinstance(exc, KeyError):
                    raise HTTPException(404, NO_PACK)
                raise
            edits.drop_cover(conn, S.cover_edits, S.cover_cache, old)
            return detail(conn, pack_id, True)

    @app.delete("/api/packs/{pack_id}/cover", dependencies=admin)
    def delete_cover(pack_id: int = Depends(known), conn=Depends(get_conn)):
        edits.drop_cover(conn, S.cover_edits, S.cover_cache, packs.set_cover(conn, pack_id, None))
        return detail(conn, pack_id, True)
