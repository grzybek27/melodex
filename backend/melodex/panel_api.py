"""Endpointy panelu: historia, statystyki, obserwowani, polecane, tonacje (/api/me/*). Kontrakt: docs/KONTA.md."""
from __future__ import annotations

import math
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, BeforeValidator, Field, StrictBool

from . import panel, pitch, search

RowId = Annotated[int, Path(ge=1, le=2**53)]
Limit, Offset = Annotated[int, Query(ge=1, le=200)], Annotated[int, Query(ge=0, le=2**53)]
Artist = Annotated[str, Query(min_length=1, max_length=500)]
NO_TRACK = "Nie znaleziono utworu"


class Listened(BaseModel):
    track_id: int = Field(ge=1, le=2**53)
    # NaN zamieniony przed sprawdzeniem: opis błędu odsyła podaną wartość, a NaN nie da się zapisać w JSON.
    seconds: Annotated[float, BeforeValidator(lambda v: v if not isinstance(v, float) or math.isfinite(v) else -1)] = Field(ge=0, le=86400)


class HistorySettings(BaseModel):
    enabled: StrictBool


class TrackKey(BaseModel):
    semitones: int = Field(ge=pitch.MIN_SEMITONES, le=pitch.MAX_SEMITONES)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_user, tracks_out  # main importuje ten moduł

    def by_id(conn, ids: list[int]) -> dict[int, dict]:
        return {t["id"]: t for t in tracks_out(app, conn, search.load_rows(conn, list(dict.fromkeys(ids))))}

    # --- historia -----------------------------------------------------------------

    @app.post("/api/me/listened", status_code=204)
    def listened(body: Listened, user=Depends(require_user), conn=Depends(get_conn)):
        panel.listened(conn, user, body.track_id, body.seconds)
        return Response(status_code=204)

    @app.get("/api/me/history")
    def get_history(kind: Literal["play", "download"] | None = None, limit: Limit = 50, offset: Offset = 0,
                    user=Depends(require_user), conn=Depends(get_conn)):
        total, rows = panel.history(conn, user["id"], kind, limit, offset)
        tracks = by_id(conn, [r["track_id"] for r in rows])
        return JSONResponse({"enabled": bool(user["history_on"]), "total": total, "items": [
            {"id": r["id"], "kind": r["kind"], "at": r["at"], "track": tracks.get(r["track_id"]), "title": r["title"], "artist": r["artist"]}
            for r in rows]})

    @app.delete("/api/me/history", status_code=204)
    def clear_history(user=Depends(require_user), conn=Depends(get_conn)):
        panel.clear_history(conn, user["id"])
        return Response(status_code=204)

    @app.put("/api/me/history/settings")
    def history_settings(body: HistorySettings, user=Depends(require_user), conn=Depends(get_conn)):
        panel.set_history(conn, user["id"], body.enabled)
        return {"enabled": body.enabled}

    @app.delete("/api/me/history/{entry_id}", status_code=204)
    def delete_entry(entry_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        panel.clear_history(conn, user["id"], entry_id)
        return Response(status_code=204)

    @app.get("/api/me/stats")
    def my_stats(days: Literal["30", "365", "0"] = "30", user=Depends(require_user), conn=Depends(get_conn)):
        out = panel.stats(conn, user["id"], int(days))
        tracks = by_id(conn, [i for i, _ in out["tracks"]])
        out["tracks"] = [{"track": tracks[i], "plays": plays} for i, plays in out["tracks"] if i in tracks]
        return JSONResponse(out)

    # --- obserwowani ----------------------------------------------------------------

    @app.get("/api/me/following")
    def get_following(user=Depends(require_user), conn=Depends(get_conn)):
        return JSONResponse({"items": panel.following(conn, user["id"])})

    @app.put("/api/me/following", status_code=204)
    def follow(artist: Artist, user=Depends(require_user), conn=Depends(get_conn)):
        try:
            if not panel.follow(conn, user["id"], artist):
                raise HTTPException(404, "Nie znaleziono wykonawcy")
        except panel.TooMany:
            raise HTTPException(422, f"Możesz obserwować najwyżej {panel.MAX_FOLLOWS} wykonawców")
        return Response(status_code=204)

    @app.delete("/api/me/following", status_code=204)
    def unfollow(artist: Artist, user=Depends(require_user), conn=Depends(get_conn)):
        panel.unfollow(conn, user["id"], artist)
        return Response(status_code=204)

    @app.get("/api/me/following/new")
    def followed_new(limit: Limit = 50, offset: Offset = 0, user=Depends(require_user), conn=Depends(get_conn)):
        total, rows = panel.followed_new(conn, user["id"], limit, offset)
        return JSONResponse({"total": total, "items": tracks_out(app, conn, rows)})

    @app.post("/api/me/following/seen", status_code=204)
    def seen(user=Depends(require_user), conn=Depends(get_conn)):
        panel.mark_seen(conn, user["id"])
        return Response(status_code=204)

    # --- polecane i tonacje -----------------------------------------------------------

    @app.get("/api/me/recommended")
    def recommended(limit: Annotated[int, Query(ge=1, le=100)] = 24, user=Depends(require_user), conn=Depends(get_conn)):
        found, missing = panel.recommended(conn, user["id"], limit)
        app.state.sonic.warm(missing)  # następnym razem będą też na podstawie brzmienia
        tracks = by_id(conn, [i for i, _, _ in found])
        return JSONResponse({"items": [{"track": tracks[i], "reason": {"kind": kind, "name": name}} for i, kind, name in found if i in tracks]})

    @app.put("/api/me/keys/{track_id}", status_code=204)
    def set_key(track_id: RowId, body: TrackKey, user=Depends(require_user), conn=Depends(get_conn)):
        if not panel.set_key(conn, user["id"], track_id, body.semitones):
            raise HTTPException(404, NO_TRACK)
        return Response(status_code=204)

    @app.delete("/api/me/keys/{track_id}", status_code=204)
    def delete_key(track_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        panel.set_key(conn, user["id"], track_id, 0)
        return Response(status_code=204)
