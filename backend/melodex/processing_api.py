"""Ustawienia → „Funkcje” i „Przygotowywanie na zapas” (/api/settings/processing)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Response
from pydantic import BaseModel, Field, field_validator, model_validator

from . import db, instruments_api, pairing, processing, stems, voice
from .config import Settings

Task = Literal["lyrics", "key", "demo", "clean"]
CLOCK = r"^([01]\d|2[0-3]):[0-5]\d$"


class Features(BaseModel):
    demo: bool | None = None
    pitch: bool | None = None
    stems: bool | None = None
    lyrics: bool | None = None
    content: bool | None = None
    bpm: bool | None = None
    mixer: bool | None = None
    karaoke: bool | None = None
    mixdown: bool | None = None
    tempo: bool | None = None
    metronome: bool | None = None
    stage: bool | None = None
    stage_text: bool | None = None
    clean: bool | None = None
    cleanmix: bool | None = None
    clean_smooth: bool | None = None
    matching: bool | None = None
    voice: bool | None = None
    labels: bool | None = None
    tv: bool | None = None
    loops: bool | None = None
    paste: bool | None = None
    gapless: bool | None = None
    arrange: bool | None = None
    smart_order: bool | None = None
    retempo: bool | None = None
    duet: bool | None = None
    instruments: bool | None = None


class Schedule(BaseModel):
    when: Literal["off", "scan", "daily", "weekly", "once"]
    at: str = Field("01:00", pattern=CLOCK)
    day: int = Field(0, ge=0, le=6)                    # 0 = poniedziałek
    date: str | None = None
    until: str | None = Field(None, pattern=CLOCK)
    scope: Literal["new", "all"] = "new"
    tasks: list[Task] = Field(default_factory=lambda: list(processing.DEFAULT_TASKS), min_length=1, max_length=4)

    @field_validator("tasks")
    @classmethod
    def ordered(cls, v: list[str]) -> list[str]:
        return [t for t in processing.TASKS if t in v]

    @model_validator(mode="after")
    def valid_date(self) -> "Schedule":
        if self.when == "once":
            datetime.strptime(self.date or "", "%Y-%m-%d")
        return self


class ProcessingUpdate(BaseModel):
    """Pola pominięte zostają bez zmian."""
    features: Features | None = None
    schedule: Schedule | None = None


class RunRequest(BaseModel):
    tasks: list[Task] = Field(default_factory=lambda: list(processing.DEFAULT_TASKS), min_length=1, max_length=4)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    S: Settings = app.state.settings
    P = app.state.processing = processing.ProcessingService(S.db_path, app.state.scanner, app.state.asr, app.state.keys, app.state.demo, app.state.clean)
    admin = [Depends(require_admin)]

    def out(conn) -> dict:
        total = conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]
        lyrics, online = P.lyrics.summary(conn), P.lyrics.ready()
        missing = {"lyrics": lyrics["left"], "key": P.keys.left(conn), "demo": P.demos.left(conn), "clean": P.clean.left(conn)}
        return {
            "features": processing.features(conn), "schedule": processing.schedule(conn),
            "now": P.now().strftime(processing.MINUTE), "next": db.get_setting(conn, "processing_next"),
            "run": P.current(conn, online),
            "last": db.get_setting(conn, "processing_last"),
            "library": {"total": total, "lyrics_ready": online, "left": missing, "estimate": P.estimate(conn, missing),
                        "lyrics_seconds": lyrics["left_seconds"], "lyrics_pace": lyrics["pace"], "matchable": pairing.ready(conn), "voiced": voice.ready(conn),
                        "clean_ready": online and P.clean.ready(), "clean_space": P.clean.space(conn)},
        }

    @app.get("/api/settings/processing", dependencies=admin)
    def get_processing(conn=Depends(get_conn)):
        return out(conn)

    @app.put("/api/settings/processing", dependencies=admin)
    def put_processing(body: ProcessingUpdate, conn=Depends(get_conn)):
        if body.schedule:
            cfg = body.schedule.model_dump()
            if cfg["when"] == "once" and processing.next_start(cfg, P.now()) is None:
                raise HTTPException(422, "Podaj termin w przyszłości")
            P.save(conn, cfg)
        if body.features:
            processing.set_features(conn, body.features.model_dump(exclude_none=True))
            if body.features.instruments:
                try:            # model (40 MB) nie należy do podstawowej instalacji kontenera; gdy się nie uda, pobiera się go ze strony utworu
                    app.state.stems.call("POST", f"/models/{instruments_api.MODEL}")
                except (stems.Offline, stems.WorkerError):
                    pass
            P._poke()
            app.state.bpm.wake()
        return out(conn)

    @app.post("/api/settings/processing/run", status_code=202, dependencies=admin)
    def run_now(body: RunRequest, conn=Depends(get_conn)):
        """Cała biblioteka od razu; pomija to, co już jest gotowe."""
        if db.get_setting(conn, "processing_run"):
            raise HTTPException(409, "Przygotowywanie już trwa")
        tasks = [t for t in processing.TASKS if t in body.tasks]
        if set(tasks) <= {"lyrics", "clean"} and not any({"lyrics": P.lyrics, "clean": P.clean}[t].ready() for t in tasks):
            raise HTTPException(503, "Kontener separacji jest niedostępny albo wymaga aktualizacji")
        if not P.begin(conn, tasks, source="manual"):
            raise HTTPException(409, "Wybrane funkcje są wyłączone")
        return out(conn)

    @app.delete("/api/settings/processing/run", status_code=204, dependencies=admin)
    def stop_run(conn=Depends(get_conn)):
        P.end(conn, "stopped")
        return Response(status_code=204)
