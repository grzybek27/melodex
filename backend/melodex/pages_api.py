"""Własne podstrony (/api/pages, /api/settings/pages). Kontrakt: docs/API.md, „Własne podstrony”."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import consents, pages

RowId = Annotated[int, Path(ge=1, le=2**53)]
NO_PAGE = "Nie ma takiej strony"


class Page(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(max_length=1000)
    slug: str = Field(max_length=200)
    body: str = Field("", max_length=200_000)
    visible: StrictBool = False
    footer: StrictBool = True
    signup: StrictBool = False
    consent: StrictBool = False
    renew: StrictBool = True  # czy po zmianie treści zapytać o zgodę jeszcze raz


class Switch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: StrictBool


class Order(BaseModel):
    ids: list[Annotated[int, Field(ge=1, le=2**53)]] = Field(max_length=pages.MAX_PAGES)


def register(app: FastAPI) -> None:
    from .main import get_conn, is_admin, require_admin  # main importuje ten moduł

    admin = [Depends(require_admin)]

    def settings_out(conn) -> dict:
        done = consents.progress(conn)
        return {"on": pages.enabled(conn), "items": [{**p, "consents": done.get(p["id"]) if p["consent"] else None} for p in pages.everything(conn)]}

    def save(conn, page_id: int | None, body: Page) -> dict:
        try:
            saved = pages.save(conn, page_id, pages.checked(body.model_dump(exclude={"renew"})), body.renew)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        except pages.Taken:
            raise HTTPException(409, "Ten adres ma już inna strona")
        if saved is None:
            raise HTTPException(404, NO_PAGE)
        return {"page": pages.get(conn, saved), **settings_out(conn)}

    @app.get("/api/pages")
    def get_links(conn=Depends(get_conn)):
        return {"items": pages.links(conn), "consents": consents.wanted(conn)}

    @app.get("/api/pages/{slug}")
    def get_page(request: Request, slug: Annotated[str, Path(max_length=200)], conn=Depends(get_conn)):
        """Szkic i strony wyłączone w sklepie widzi tylko administrator."""
        page, on = pages.by_slug(conn, slug), pages.enabled(conn)
        if page is None or not ((page["visible"] and on) or is_admin(request, conn)):
            raise HTTPException(404, NO_PAGE)
        return {**{k: page[k] for k in ("slug", "title", "body", "updated_at", "visible")}, "on": on}

    @app.get("/api/settings/pages", dependencies=admin)
    def get_settings(conn=Depends(get_conn)):
        return settings_out(conn)

    @app.put("/api/settings/pages", dependencies=admin)
    def put_settings(body: Switch, conn=Depends(get_conn)):
        pages.set_enabled(conn, body.on)
        return settings_out(conn)

    @app.put("/api/settings/pages/order", dependencies=admin)
    def put_order(body: Order, conn=Depends(get_conn)):
        pages.order(conn, body.ids)
        return settings_out(conn)

    @app.post("/api/settings/pages", status_code=201, dependencies=admin)
    def create(body: Page, conn=Depends(get_conn)):
        return save(conn, None, body)

    @app.put("/api/settings/pages/{page_id}", dependencies=admin)
    def update(body: Page, page_id: RowId, conn=Depends(get_conn)):
        return save(conn, page_id, body)

    @app.delete("/api/settings/pages/{page_id}", dependencies=admin)
    def delete(page_id: RowId, conn=Depends(get_conn)):
        if not pages.delete(conn, page_id):
            raise HTTPException(404, NO_PAGE)
        return settings_out(conn)
