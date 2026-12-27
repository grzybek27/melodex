"""Wygląd sklepu (/api/brand, /api/settings/brand). Kontrakt: docs/API.md, „Wygląd sklepu”."""
from __future__ import annotations

import base64
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import brand, db

Version = Query("", max_length=40)


class BrandUpdate(BaseModel):
    """Pola pominięte zostają bez zmian; `color: null` przywraca kolor domyślny."""
    model_config = ConfigDict(extra="forbid")
    name: str = Field("", max_length=1000)
    color: str | None = Field(None, max_length=20)
    welcome_title: str = Field("", max_length=1000)
    welcome_text: str = Field("", max_length=5000)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    data_dir = app.state.settings.data_dir

    def out(conn) -> dict:
        return brand.public(brand.load(conn, data_dir))

    def fixed(data: bytes | str, media_type: str, current: bool) -> Response:
        """Adres z aktualną wersją można trzymać w pamięci bez końca, każdy inny trzeba sprawdzać."""
        cache = "public, max-age=31536000, immutable" if current else "no-cache"
        return Response(data, media_type=media_type, headers={"Cache-Control": cache, "X-Content-Type-Options": "nosniff"})

    def checked(changes: dict) -> dict:
        try:
            return brand.checked(changes)
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    async def body(request: Request) -> bytes:
        raw = bytearray()
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > brand.LOGO_BYTES:
                raise HTTPException(413, f"Logo może mieć najwyżej {brand.LOGO_BYTES // 1024 ** 2} MB")
        return bytes(raw)

    def prepared(raw: bytes) -> tuple[bytes, dict]:
        try:
            return brand.make_logo(raw)
        except brand.BadLogo as exc:
            raise HTTPException(422, str(exc))

    # --- odczyt dla każdego -------------------------------------------------------

    @app.get("/api/brand")
    def get_brand(conn=Depends(get_conn)):
        return out(conn)

    def saved_logo(conn) -> dict:
        logo = brand.load(conn, data_dir)["logo"]
        if logo is None:
            raise HTTPException(404, "Sklep nie ma własnego logo")
        return logo

    @app.get("/api/brand/logo")
    def get_logo(v: str = Version, conn=Depends(get_conn)):
        logo = saved_logo(conn)
        try:
            data = brand.logo_path(data_dir, logo["version"]).read_bytes()
        except OSError:  # zmienione w tej samej chwili
            raise HTTPException(404, "Sklep nie ma własnego logo")
        return fixed(data, "image/png", v == logo["version"])

    @app.get("/api/brand/icon/{kind}")
    def get_icon(kind: Literal["tab", "192", "512", "apple", "maskable"], v: str = Version, conn=Depends(get_conn)):
        logo = saved_logo(conn)
        try:
            data = brand.icon(brand.logo_path(data_dir, logo["version"]), kind, logo["plate"])
        except OSError:
            raise HTTPException(404, "Sklep nie ma własnego logo")
        return fixed(data, "image/png", v == logo["version"])

    @app.get("/api/brand/style.css")
    def get_style(v: str = Version, conn=Depends(get_conn)):
        color = brand.load(conn, data_dir)["color"]
        css = brand.stylesheet(color) if color else ""
        return fixed(css, "text/css", bool(color) and v == brand.style_version(color))

    # --- zmiany administratora ----------------------------------------------------

    @app.put("/api/settings/brand", dependencies=[Depends(require_admin)])
    def put_brand(body: BrandUpdate, conn=Depends(get_conn)):
        brand.update(conn, checked(body.model_dump(exclude_unset=True)))
        return out(conn)

    @app.delete("/api/settings/brand", dependencies=[Depends(require_admin)])
    def delete_brand(conn=Depends(get_conn)):
        brand.reset(conn, data_dir)
        return out(conn)

    @app.get("/api/settings/brand/palette", dependencies=[Depends(require_admin)])
    def get_palette(color: str | None = Query(None, max_length=20)):
        return brand.preview(checked({"color": color or None})["color"])

    @app.post("/api/settings/brand/logo", dependencies=[Depends(require_admin)])
    async def check_logo(request: Request):
        """Tylko podgląd: to samo sprawdzenie i przeróbka co przy zapisie."""
        data, info = await run_in_threadpool(prepared, await body(request))
        return brand.logo_out(info, "data:image/png;base64," + base64.b64encode(data).decode())

    @app.put("/api/settings/brand/logo", dependencies=[Depends(require_admin)])
    async def put_logo(request: Request):
        return await run_in_threadpool(store_logo, await body(request))

    def store_logo(raw: bytes) -> dict:
        data, info = prepared(raw)
        with db.closing(db.connect(app.state.settings.db_path)) as conn:
            brand.save_logo(conn, data_dir, data, info)
            return out(conn)

    @app.delete("/api/settings/brand/logo", dependencies=[Depends(require_admin)])
    def delete_logo(conn=Depends(get_conn)):
        brand.delete_logo(conn, data_dir)
        return out(conn)
