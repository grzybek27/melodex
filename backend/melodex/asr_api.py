"""Rozpoznawanie tekstu: endpointy. Pełny tekst widzi tylko administrator (decyzja D31: na zewnątrz idzie krótki fragment)."""
from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from . import asr, db, lyrics
from .config import Settings


MAX_LINES, MAX_LINE = 2000, 500


class AsrSettingsUpdate(BaseModel):
    """Pola pominięte zostają bez zmian."""
    enabled: bool | None = None
    auto: Literal["off", "demo", "listen"] | None = None
    max_minutes: int | None = Field(None, ge=1, le=60)


class Line(BaseModel):
    start: float = Field(ge=0, le=86400)
    end: float = Field(ge=0, le=86400)
    text: str = Field(max_length=MAX_LINE)

    @field_validator("text")
    @classmethod
    def one_line(cls, v: str) -> str:
        return " ".join(unicodedata.normalize("NFC", v).split())

    @model_validator(mode="after")
    def order(self) -> "Line":
        if self.end < self.start:
            raise ValueError("koniec linijki jest przed początkiem")
        return self


class LyricsEdit(BaseModel):
    """Wersy z czasami albo cały wklejony tekst (zwykły lub LRC)."""
    lines: list[Line] | None = Field(None, min_length=1, max_length=MAX_LINES)
    text: str | None = Field(None, min_length=1, max_length=lyrics.MAX_CHARS)

    @model_validator(mode="after")
    def one(self) -> "LyricsEdit":
        if (self.lines is None) == (self.text is None):
            raise ValueError("podaj wersy albo cały tekst")
        return self


def register(app: FastAPI) -> None:
    from .main import get_conn, load_track, require_admin  # main importuje ten moduł

    S: Settings = app.state.settings
    service: asr.AsrService = app.state.asr
    admin = [Depends(require_admin)]

    def out(conn, track) -> dict:
        row = conn.execute("SELECT * FROM lyrics WHERE track_id=?", (track["id"],)).fetchone()
        text = None
        if row:
            text = {"source": row["source"], "text": row["text"], "lines": json.loads(row["lines"]) if row["lines"] else [],
                    "model": row["model"], "updated_at": row["updated_at"]}
        return {**service.state(conn, track), "lyrics": text}

    @app.get("/api/tracks/{track_id}/lyrics", dependencies=admin)
    def get_lyrics(track_id: int, conn=Depends(get_conn)):
        return out(conn, load_track(conn, track_id, S))

    @app.post("/api/tracks/{track_id}/lyrics", dependencies=admin)
    def order(track_id: int, model: str = asr.DEFAULT_MODEL, conn=Depends(get_conn)):
        track, cfg = load_track(conn, track_id, S), asr.config(conn)
        if not cfg["enabled"]:
            raise HTTPException(409, "Rozpoznawanie tekstu jest wyłączone")
        if not track["duration"] or track["duration"] > cfg["max_minutes"] * 60:
            raise HTTPException(422, f"Rozpoznawanie działa dla utworów do {cfg['max_minutes']} min")
        row = conn.execute("SELECT source FROM lyrics WHERE track_id=?", (track_id,)).fetchone()
        if row and row["source"] != "asr":
            raise HTTPException(409, "Ten utwór ma tekst z pliku, a on ma pierwszeństwo" if row["source"] == "file"
                                else "Ten tekst jest poprawiony ręcznie. Usuń poprawkę, żeby rozpoznać utwór ponownie.")
        models = {m["id"]: m for m in service.models()}
        if models and model not in models:
            raise HTTPException(422, "Kontener separacji nie zna tego modelu")
        if not models.get(model, {}).get("ready"):
            raise HTTPException(503, "Kontener separacji jest niedostępny albo wymaga aktualizacji")
        service.order(conn, track_id, model)
        app.state.clean.forgive(conn, track_id)
        return JSONResponse(out(conn, track), status_code=202)

    @app.put("/api/tracks/{track_id}/lyrics", dependencies=admin)
    def edit(track_id: int, body: LyricsEdit, conn=Depends(get_conn)):
        """Poprawiony tekst w całości. Linijki bez słów znikają."""
        track = load_track(conn, track_id, S)
        if body.text is not None:
            found = lyrics.typed(body.text)
            if not found:
                raise HTTPException(422, "To nie wygląda na tekst piosenki. Wklej co najmniej kilka różnych słów.")
            text, lines = found
            rows = text.split("\n")
            if len(rows) > MAX_LINES or max(map(len, rows)) > MAX_LINE:
                raise HTTPException(422, f"Tekst może mieć do {MAX_LINES} wersów, a wers do {MAX_LINE} znaków.")
        else:
            text, lines = None, sorted((x.model_dump() for x in body.lines if x.text), key=lambda x: x["start"])
            if not lines:
                raise HTTPException(422, "Tekst jest pusty")
        if service.state(conn, track)["status"] in ("queued", "processing"):
            raise HTTPException(409, "Trwa rozpoznawanie. Anuluj je albo poczekaj na wynik.")
        service.edit(conn, track_id, lines, text)
        return out(conn, track)

    @app.delete("/api/tracks/{track_id}/lyrics", status_code=204, dependencies=admin)
    def delete(track_id: int, only: Literal["job"] | None = None, conn=Depends(get_conn)):
        """`only=job` tylko przerywa zadanie; bez zadania nic nie robi i też zwraca 204."""
        track = load_track(conn, track_id, S)
        manual = conn.execute("SELECT 1 FROM lyrics WHERE track_id = ? AND source = 'manual'", (track_id,)).fetchone()
        if not service.cancel(conn, track, only == "job") and only is None:
            raise HTTPException(404, "Brak rozpoznanego tekstu")
        if manual and only is None and not conn.execute("SELECT 1 FROM lyrics WHERE track_id = ? AND source = 'manual'", (track_id,)).fetchone():
            lyrics.restore(conn, track, [Path(p) for p in db.get_setting(conn, "library_dirs", [])])
        return Response(status_code=204)

    def settings_out(conn) -> dict:
        models = [{k: m.get(k) for k in ("id", "name", "ready", "languages")} for m in service.models()]
        ready = any(m["id"] == asr.DEFAULT_MODEL and m["ready"] for m in models)
        return {**asr.config(conn), "ready": ready, "models": models, **service.summary(conn)}

    @app.get("/api/settings/lyrics", dependencies=admin)
    def get_settings(conn=Depends(get_conn)):
        return settings_out(conn)

    @app.put("/api/settings/lyrics", dependencies=admin)
    def put_settings(body: AsrSettingsUpdate, conn=Depends(get_conn)):
        changes = body.model_dump(exclude_none=True)
        if changes:
            db.set_setting(conn, "asr", {**asr.config(conn), **changes})
            service.wake()
        return settings_out(conn)
