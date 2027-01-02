"""Podmiana pliku utworu na lepszy (/api/settings/files/replace) i decyzje z porównywania kopii (/api/settings/merges/decide). Tylko administrator.

Kontrakt: docs/API.md, „Podmiana pliku” i „Porównywanie kopii”.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import Field, StrictInt
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from . import filewrites, fileswap, merges, quality, uploads
from .files_api import NO_STORE, URL as FILES, Id, Strict
from .uploads import Refused

URL, DECIDE, KEPT = f"{FILES}/replace", "/api/settings/merges/decide", "/api/settings/quality/kept"


class New(Strict):
    track_id: Id
    name: str = Field(max_length=4096)
    size: StrictInt = Field(le=2**53)


class Approve(Strict):
    track_id: Id


class Decision(Strict):
    """`keep`: zostają w sklepie, pierwszy przejmuje rzeczy po `drop`. `drop`: do kosza."""
    keep: list[Id] = Field(min_length=1, max_length=merges.COPIES_MAX)
    drop: list[Id] = Field([], max_length=merges.COPIES_MAX)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    F: filewrites.FileService = app.state.files
    X = app.state.file_swap = fileswap.Swap(F, app.state.file_trash)
    W = app.state.file_waiting = fileswap.Waitings(F)
    admin = [Depends(require_admin)]

    def reply(body: dict, status: int = 200) -> JSONResponse:
        return JSONResponse(body, status, headers=NO_STORE)

    def needed(conn, tools: bool = True) -> None:
        cfg = filewrites.load(conn)
        if not cfg["on"]:
            raise Refused("Zapisywanie w plikach jest wyłączone.")
        if tools and not cfg["tools"]:
            raise Refused("Usuwanie i podmiana plików przy utworach są wyłączone.")

    # --- podmiana pliku ------------------------------------------------------------------------

    @app.post(URL, dependencies=admin, status_code=201)
    def begin(body: New, conn=Depends(get_conn)):
        needed(conn)
        row = conn.execute("SELECT * FROM main.tracks WHERE id = ?", (body.track_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Tego utworu nie ma już w bibliotece")
        try:       # lepiej teraz niż po wysłaniu dużego pliku
            F.examine(conn, row)
        except filewrites.Problem as exc:
            raise Refused(str(exc)) from exc
        return {"id": W.begin(body.track_id, body.name, body.size).id, "received": 0}

    @app.get(f"{URL}/{{key}}", dependencies=admin)
    def progress(key: str):
        w = W.find(key)
        return reply({"id": w.id, "name": w.name, "size": w.size, "received": w.received})

    @app.put(f"{URL}/{{key}}", dependencies=admin)
    async def put_part(key: str, request: Request, offset: Annotated[int, Query(ge=0)]):
        """Jak PUT /api/uploads/{id}: surowa treść kolejnej części, zapisywana na bieżąco."""
        length, part, body = request.headers.get("content-length", ""), None, request.stream()
        if length.isdigit() and int(length) > uploads.PART_MAX:
            raise HTTPException(413, "Ta część jest za duża")
        try:
            try:
                part = await run_in_threadpool(lambda: uploads.Part(W.find(key), offset))
                async for chunk in body:
                    await run_in_threadpool(part.write, chunk)
            except Refused:
                if length.isdigit():
                    async for _ in body:
                        pass
                raise
        except ClientDisconnect:
            return Response(status_code=400)
        finally:
            if part:
                await run_in_threadpool(part.close)
        return {"received": part.received}

    @app.post(f"{URL}/{{key}}/check", dependencies=admin)
    def check(key: str, conn=Depends(get_conn)):
        needed(conn)
        return reply(W.compare(conn, W.find(key)))

    @app.post(f"{URL}/{{key}}", dependencies=admin)
    def approve(key: str, body: Approve, conn=Depends(get_conn)):
        needed(conn)
        w = W.find(key)
        if not w.ready or w.track_id != body.track_id:
            raise Refused("Najpierw sprawdź ten plik.")
        row = conn.execute("SELECT title, artist FROM main.tracks WHERE id = ?", (w.track_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Tego utworu nie ma już w bibliotece")

        def act(c, track_id: int) -> int:
            entry = X.replace(c, track_id, w.path)
            W.drop(key)
            return entry
        F.start("swap", [(w.track_id, f"{row['artist']} – {row['title']}")], act)
        return reply({"job": F.job.out()}, 202)

    @app.delete(f"{URL}/{{key}}", dependencies=admin, status_code=204)
    def cancel(key: str):
        if F.running and F.job.kind == "swap":
            raise Refused("Podmiana właśnie trwa.")
        W.drop(key)
        return Response(status_code=204)

    # --- porównywanie kopii -----------------------------------------------------------------------

    @app.post(DECIDE, dependencies=admin)
    def decide(body: Decision, conn=Depends(get_conn)):
        """Zbędne kopie scala z pierwszym z `keep` i przenosi do kosza. Gdy zostaje kilka, Melodex nie pokazuje ich więcej jako powtórki."""
        keep, drop = list(dict.fromkeys(body.keep)), list(dict.fromkeys(body.drop))
        if set(keep) & set(drop):
            raise HTTPException(422, "Ten sam utwór nie może jednocześnie zostać i trafić do kosza")
        if drop:
            needed(conn, tools=False)
            if F.running:
                raise Refused("Poczekaj, aż skończy się poprzednie zadanie.")
        broken = {i for i, _, _ in app.state.quality.problems(conn)[0]}
        if drop and keep[0] in broken:
            raise Refused("Plik, który ma zostać, jest uszkodzony. Wybierz inny.")
        try:
            if drop:
                merges.merge(conn, keep[0], drop)
        except merges.Gone as exc:
            raise HTTPException(404, str(exc))
        except merges.Refused as exc:
            raise HTTPException(409, str(exc))
        if len(keep) > 1:
            quality.keep_all(conn, keep)
        if drop:
            rows = {r["id"]: r for r in conn.execute("SELECT id, title, artist FROM main.tracks")}
            F.start("trash", [(i, f"{rows[i]['artist']} – {rows[i]['title']}") for i in drop if i in rows], app.state.file_trash.move)
        return reply({"job": F.job.out() if drop else None})

    @app.delete(KEPT, dependencies=admin, status_code=204)
    def show_kept(conn=Depends(get_conn)):
        """Grupy, w których zostało kilka plików, wracają na listę powtórzonych."""
        quality.forget_kept(conn)
        return Response(status_code=204)
