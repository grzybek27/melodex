"""Tonacja do mojego głosu: skala melodii utworu (GET /api/tracks/{id}/voice) i zapisany głos użytkownika (/api/me/voice).

Skala to dwie liczby, bez dźwięku i tekstu, więc widzi ją każdy, także gość. Głos gościa zostaje w jego przeglądarce.
"""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import processing, voice

Note = Field(ge=voice.LOWEST, le=voice.HIGHEST)


class Voice(BaseModel):
    """Najniższy i najwyższy dźwięk, które ktoś śpiewa wygodnie, jako numery MIDI: 60 = C4."""
    low: int = Note
    high: int = Note


def register(app: FastAPI) -> None:
    from .main import get_conn, is_admin, load_track, require_user  # main importuje ten moduł

    state, S = app.state, app.state.settings
    V = state.voice = voice.VoiceService(S.db_path, state.stems, S.data_dir / "cache" / "voice",
                                         busy=lambda: state.bpm._busy() or state.bpm._proc is not None)

    def enabled(request: Request, conn=Depends(get_conn)):
        on = processing.features(conn)
        if not (on["pitch"] and (on["voice"] or is_admin(request, conn))):
            raise HTTPException(404, "Dopasowanie tonacji do głosu jest wyłączone")
        return conn

    @app.get("/api/tracks/{track_id}/voice")
    def track_voice(track_id: int, conn=Depends(enabled)):
        """Skrajne dźwięki melodii. Brakujące liczą się w tle z gotowego wokalu, a odpowiedź to `processing`."""
        return JSONResponse(V.describe(conn, load_track(conn, track_id, S)), headers={"Cache-Control": "no-store"})

    @app.get("/api/me/voice")
    def my_voice(user=Depends(require_user), conn=Depends(get_conn)):
        return {"voice": voice.mine(conn, user["id"])}

    @app.put("/api/me/voice", dependencies=[Depends(enabled)])
    def save_voice(body: Voice, user=Depends(require_user), conn=Depends(get_conn)):
        if body.high - body.low < voice.NARROWEST:
            raise HTTPException(422, f"Najwyższy dźwięk musi być co najmniej o {voice.NARROWEST} półtonów wyższy od najniższego")
        voice.save(conn, user["id"], body.low, body.high)
        return {"voice": voice.mine(conn, user["id"])}

    @app.delete("/api/me/voice", status_code=204)
    def forget_voice(user=Depends(require_user), conn=Depends(get_conn)):
        """Działa także po wyłączeniu funkcji: swoje dane można usunąć zawsze."""
        voice.forget(conn, user["id"])
        return Response(status_code=204)
