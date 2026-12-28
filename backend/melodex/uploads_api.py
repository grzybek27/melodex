"""Wgrywanie utworów: przesyłanie i lista wgranych (/api/uploads), włącznik i folder (/api/settings/uploads). Tylko administrator.

Kontrakt: docs/API.md, „Wgrywanie utworów”.
"""
from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from . import uploads
from .config import AUDIO_EXTENSIONS

URL, SETTINGS = "/api/uploads", "/api/settings/uploads"
NO_STORE = {"Cache-Control": "no-store"}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Switch(Strict):
    """Bez `folder` obowiązuje ostatnio wybrany."""
    on: StrictBool
    folder: str | None = Field(None, max_length=4096)


class Folder(Strict):
    folder: str = Field(max_length=4096)


class NewUpload(Strict):
    name: str = Field(max_length=4096)
    size: StrictInt = Field(le=2**53)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, tracks_out  # main importuje ten moduł

    U: uploads.UploadService = app.state.uploads
    admin = [Depends(require_admin)]

    @app.exception_handler(uploads.Refused)
    def _refused(request: Request, exc: uploads.Refused) -> JSONResponse:
        return JSONResponse(exc.body, exc.status, headers=NO_STORE)

    def settings_out(conn) -> JSONResponse:
        folder, own = uploads.load(conn)["folder"], U.settings.uploads_dir
        on = uploads.active(conn) is not None
        problem = U.problem(conn, Path(folder)) if on else None
        return JSONResponse({
            "on": on, "folder": folder, "problem": problem, "room_bytes": U.room(Path(folder)) if on and not problem else None,
            "own_folder": str(own), "own_room_bytes": U.room(own),
            "reserve_bytes": uploads.RESERVE, "max_bytes": uploads.MAX_FILE, "part_bytes": uploads.PART, "formats": sorted(AUDIO_EXTENSIONS)}, headers=NO_STORE)

    def tracks(conn, ids: list[int]) -> list[dict]:
        rows = {r["id"]: r for r in conn.execute(f"SELECT * FROM tracks WHERE id IN ({', '.join('?' * len(ids))})", ids)}
        return tracks_out(app, conn, [rows[i] for i in ids if i in rows])

    # --- ustawienia ------------------------------------------------------------------------

    @app.get(SETTINGS, dependencies=admin)
    def get_settings(conn=Depends(get_conn)):
        return settings_out(conn)

    @app.put(SETTINGS, dependencies=admin)
    def put_settings(body: Switch, conn=Depends(get_conn)):
        U.save(conn, body.on, body.folder)
        return settings_out(conn)

    @app.post(f"{SETTINGS}/check", dependencies=admin)
    def check_folder(body: Folder, conn=Depends(get_conn)):
        """Sprawdza folder, zanim ktoś go wybierze; niczego nie zapisuje w ustawieniach."""
        folder = U.validated(conn, body.folder)
        return JSONResponse({"folder": str(folder), "room_bytes": U.room(folder), "has_audio": uploads.has_audio(folder)}, headers=NO_STORE)

    # --- przesyłanie -----------------------------------------------------------------------

    @app.post(URL, dependencies=admin, status_code=201)
    def begin(body: NewUpload, conn=Depends(get_conn)):
        return {"id": U.begin(conn, body.name, body.size).id, "received": 0}

    @app.get(f"{URL}/{{upload_id}}", dependencies=admin)
    def progress(upload_id: str, conn=Depends(get_conn)):
        upload = U.find(U.folder(conn), upload_id)
        return JSONResponse({"id": upload.id, "name": upload.name, "size": upload.size, "received": upload.received}, headers=NO_STORE)

    @app.put(f"{URL}/{{upload_id}}", dependencies=admin)
    async def put_part(upload_id: str, request: Request, offset: Annotated[int, Query(ge=0)]):
        """Surowa treść kolejnej części. Zapisujemy na bieżąco, więc po zerwanym połączeniu przepada najwyżej jej końcówka."""
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > uploads.PART_MAX:
            raise HTTPException(413, "Ta część jest za duża")
        part, body = None, request.stream()
        try:
            try:
                part = await run_in_threadpool(U.part, upload_id, offset)
                async for chunk in body:
                    await run_in_threadpool(part.write, chunk)
            except uploads.Refused:
                if length.isdigit():   # odpowiedź wysłaną przed końcem części przeglądarka bierze za zerwane połączenie
                    async for _ in body:
                        pass
                raise
        except ClientDisconnect:   # nikt nie czeka na odpowiedź, a przeglądarka zapyta, ile dotarło
            return Response(status_code=400)
        finally:
            if part:
                await run_in_threadpool(part.close)
        return {"received": part.received}

    @app.post(f"{URL}/{{upload_id}}/finish", dependencies=admin)
    def finish(upload_id: str, conn=Depends(get_conn)):
        """`track` to nowy utwór albo ten, który już ma dokładnie taki plik; null, gdy od tego czasu zniknął. `file`: nazwa na dysku."""
        done = U.finish(conn, upload_id)
        versions = uploads.other_versions(conn, done["id"]) if done["status"] == "added" else []
        return JSONResponse({"status": done["status"], "track": next(iter(tracks(conn, [done["id"]])), None), "file": done["file"], "versions": tracks(conn, versions)}, headers=NO_STORE)

    @app.delete(f"{URL}/{{upload_id}}", dependencies=admin, status_code=204)
    def cancel(upload_id: str, conn=Depends(get_conn)):
        U.cancel(conn, upload_id)
        return Response(status_code=204)

    # --- wgrane utwory ---------------------------------------------------------------------

    @app.get(URL, dependencies=admin)
    def recent(limit: int = Query(10, ge=1, le=100), offset: Annotated[int, Query(ge=0, le=2**53)] = 0, conn=Depends(get_conn)):
        total, rows = U.recent(conn, limit, offset)
        return JSONResponse({"total": total, "items": [{"track": t, "file": Path(r["path"]).name, "at": r["uploaded_at"]}
                                                       for t, r in zip(tracks_out(app, conn, rows), rows)]}, headers=NO_STORE)

    @app.delete(f"{URL}/tracks/{{track_id}}", dependencies=admin, status_code=204)
    def delete(track_id: int, conn=Depends(get_conn)):
        U.delete(conn, track_id)
        return Response(status_code=204)
