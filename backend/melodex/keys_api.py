"""Tonacja utworu: GET /api/tracks/{id}/key oraz ręczna poprawka administratora. Decyzja D32."""
from __future__ import annotations

import os
from typing import Literal

from fastapi import Depends, FastAPI
from pydantic import BaseModel, Field

from . import keys
from .config import Settings


class KeyValue(BaseModel):
    tonic: int = Field(ge=0, le=11, strict=True)
    mode: Literal["major", "minor"]


class KeyUpdate(BaseModel):
    """`key: null` przywraca wynik automatyczny. Pole jest wymagane, żeby pusty PUT niczego nie skasował."""
    key: KeyValue | None


def register(app: FastAPI) -> None:
    from .main import get_conn, load_track, require_admin  # main importuje ten moduł

    S: Settings = app.state.settings
    K = app.state.keys = keys.KeyService(S.db_path, busy=lambda: app.state.pitch._pending() > 0)
    if os.environ.get("MELODEX_KEY_BACKFILL") == "1":
        K.start_backfill()

    @app.get("/api/tracks/{track_id}/key")
    def get_key(track_id: int, conn=Depends(get_conn)):
        """Zapisany wynik od razu; brakujący jest liczony w tle, a odpowiedź to `processing`."""
        return K.describe(conn, dict(load_track(conn, track_id, S)))

    @app.put("/api/tracks/{track_id}/key", dependencies=[Depends(require_admin)])
    def put_key(track_id: int, body: KeyUpdate, conn=Depends(get_conn)):
        t = dict(load_track(conn, track_id, S))
        K.set_manual(conn, track_id, (body.key.tonic, body.key.mode) if body.key else None)
        return K.describe(conn, t)
