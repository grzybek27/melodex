"""Porządek w albumach: /api/settings/albums. Tylko administrator."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from . import albums, edits

TRACKS_MAX = 500          # tyle utworów jednego albumu pokazuje lista
OFF = "Najpierw włącz porządek w albumach"

Mark = Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
TrackId = Annotated[int, Field(ge=1, le=2**53)]


class Switch(BaseModel):
    enabled: bool


class Fix(BaseModel):
    """Poza `id` dokładnie jedno pole, zależnie od rodzaju: nazwa albumu, utwór z dobrą okładką albo numery."""
    model_config = ConfigDict(extra="forbid")
    id: Mark
    name: str | None = Field(None, max_length=2000)
    track_id: TrackId | None = None
    numbers: dict[TrackId, StrictInt | None] | None = Field(None, max_length=edits.BULK_MAX)


class Fixes(BaseModel):
    items: list[Fix] = Field(min_length=1, max_length=100)


class Marks(BaseModel):
    ids: list[Mark] = Field(min_length=1, max_length=100)


class Undo(BaseModel):
    id: str = Field(max_length=100)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, track_out  # main importuje ten moduł
    from .search import load_rows

    S, admin = app.state.settings, [Depends(require_admin)]
    service = app.state.albums = albums.CoverService(S)

    def on(conn=Depends(get_conn)):
        if not albums.config(conn)["enabled"]:
            raise HTTPException(409, OFF)
        return conn

    def choice(f: Fix) -> albums.Choice:
        if sum(x is not None for x in (f.name, f.track_id, f.numbers)) != 1:
            raise HTTPException(422, "Wybierz jedną poprawkę")
        name = f.name
        if name is not None:
            name, error = edits.normalize("album", name)
            if error or not name:
                raise HTTPException(422, error or "Wpisz nazwę albumu")
        for n in (f.numbers or {}).values():
            if error := edits.normalize("track_no", n)[1]:
                raise HTTPException(422, error)
        return albums.Choice(f.id, name, f.track_id, f.numbers)

    def out(issue: dict, rows: dict) -> dict:
        kind, shown = issue["kind"], [r for r in issue["tracks"][:TRACKS_MAX] if r["id"] in rows]
        more = {"names": issue["names"]} if kind == albums.SPELLING else {}
        if kind == albums.COVERS:
            more = {"covers": [{"track_id": c["track_id"], "count": len(c["ids"])} for c in issue["covers"]], "bare": issue["bare"]}
        elif kind == albums.NUMBERS:
            more = {"repeated": issue["repeated"], "missing": issue["missing"], "suggested": issue["suggested"]}
        return {**{k: issue[k] for k in ("id", "kind", "sure", "album")}, "artists": issue["artists"][:3], "artist_count": len(issue["artists"]), "total": len(issue["tracks"]),
                "tracks": [track_out(rows[r["id"]]) for r in shown], **more}

    @app.get("/api/settings/albums", dependencies=admin)
    def album_list(kind: Literal["spelling", "covers", "numbers"] | None = None, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0, le=2**53), conn=Depends(get_conn)):
        if not albums.config(conn)["enabled"]:
            return {"enabled": False}
        found, skipped = albums.issues(conn)
        shown = [i for i in found if kind in (None, i["kind"])]
        page, last = shown[offset:offset + limit], albums.HISTORY.last(conn)
        ids = list({r["id"] for i in page for r in i["tracks"][:TRACKS_MAX]})
        rows = {r["id"]: r for at in range(0, len(ids), 500) for r in load_rows(conn, ids[at:at + 500])}
        return {"enabled": True, "counts": {k: {"total": sum(i["kind"] == k for i in found), "sure": sum(i["kind"] == k and i["sure"] for i in found)} for k in albums.KINDS},
                "total": len(shown), "skipped": skipped, "last": last and {"id": last["id"], "at": last["at"], "tracks": len(last["before"])},
                "compare": service.state(conn), "items": [out(i, rows) for i in page]}

    @app.put("/api/settings/albums", dependencies=admin)
    def album_switch(body: Switch, conn=Depends(get_conn)):
        service.switch(conn, body.enabled)
        return {"enabled": body.enabled}

    @app.post("/api/settings/albums", dependencies=admin)
    def album_approve(body: Fixes, conn=Depends(on)):
        try:
            changed, stale, undo = albums.approve(conn, S, [choice(f) for f in body.items])
        except albums.NoCover:
            raise HTTPException(409, "Nie udało się odczytać tej okładki. Wybierz inną")
        return {"changed": changed, "stale": stale, "undo": undo}

    @app.post("/api/settings/albums/undo", dependencies=admin)
    def album_undo(body: Undo, conn=Depends(get_conn)):
        try:
            restored, skipped = albums.undo(conn, S, body.id)
        except KeyError:
            raise HTTPException(409, "Tej zmiany nie da się już cofnąć")
        return {"restored": restored, "skipped": skipped}

    @app.post("/api/settings/albums/skips", status_code=204, dependencies=admin)
    def album_skip(body: Marks, conn=Depends(get_conn)):
        albums.skip(conn, body.ids)

    @app.delete("/api/settings/albums/skips", status_code=204, dependencies=admin)
    def album_unskip(conn=Depends(get_conn)):
        albums.unskip(conn)

    @app.get("/api/settings/albums/compare", dependencies=admin)
    def compare_state(conn=Depends(get_conn)):
        """Sam postęp porównywania okładek, do częstego odpytywania."""
        return service.state(conn)

    @app.post("/api/settings/albums/compare", status_code=202, dependencies=admin)
    def compare_start(conn=Depends(on)):
        service.compare(conn)
        return service.state(conn)

    @app.delete("/api/settings/albums/compare", dependencies=admin)
    def compare_stop(conn=Depends(get_conn)):
        service.compare(conn, False)
        return service.state(conn)
