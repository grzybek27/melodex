"""Nazwy plików z opisu (/api/settings/filenames). Tylko administrator, domyślnie wyłączone. Kontrakt: docs/API.md, „Nazwy plików”."""
from __future__ import annotations

from fastapi import Depends, FastAPI, Query
from fastapi.responses import JSONResponse
from pydantic import StrictBool

from . import filenames, filewrites
from .files_api import CHANGED, NO_STORE, Ids, Strict, Write
from .uploads import Refused

URL = "/api/settings/filenames"
KINDS = ("rename", "unrename")


class Switch(Strict):
    on: StrictBool


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, tracks_out  # main importuje ten moduł

    F: filewrites.FileService = app.state.files
    R = app.state.file_names = filenames.Renamer(F)
    admin = [Depends(require_admin)]

    def reply(body: dict, status: int = 200) -> JSONResponse:
        return JSONResponse(body, status, headers=NO_STORE)

    def needed(conn) -> None:
        if not filewrites.load(conn)["on"]:
            raise Refused("Zapisywanie w plikach jest wyłączone.")
        if not filenames.enabled(conn):
            raise Refused("Zmienianie nazw plików jest wyłączone.")

    def state(conn) -> JSONResponse:
        files, on = filewrites.load(conn)["on"], filenames.enabled(conn)
        return reply({"on": on, "files": files, "job": F.job.out() if F.job and F.job.kind in KINDS else None, "busy": F.running,
                      "pending": len(filenames.proposals(conn)) if on and files and not F.running else None,
                      "history": conn.execute("SELECT COUNT(*) FROM file_renames WHERE state = 'done'").fetchone()[0]})

    def started() -> JSONResponse:
        return reply({"job": F.job.out()}, 202)

    def label(r) -> str:
        return f"{r['artist']} – {r['title']}"

    @app.get(URL, dependencies=admin)
    def get_filenames(conn=Depends(get_conn)):
        return state(conn)

    @app.put(URL, dependencies=admin)
    def put_filenames(body: Switch, conn=Depends(get_conn)):
        if F.running:
            raise Refused("Poczekaj, aż skończy się trwające zadanie, albo je zatrzymaj.")
        if body.on and not filewrites.load(conn)["on"]:
            raise Refused("Najpierw włącz „Zapisywanie w plikach”.")
        filenames.switch(conn, body.on)
        return state(conn)

    @app.get(f"{URL}/pending", dependencies=admin)
    def get_names(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0, le=2**31), conn=Depends(get_conn)):
        needed(conn)
        found = filenames.proposals(conn)
        page = filenames.name_page(conn, found[:offset + limit])[offset:]     # numery w nawiasach zależą od wcześniejszych na liście
        tracks = {t["id"]: t for t in tracks_out(app, conn, [p.row for p in page])}
        return reply({"total": len(found), "mark": filenames.whole(found), "items": [
            {"track": tracks[p.row["id"]], "folder": p.row["folder"], "old": p.row["path"].rsplit("/", 1)[-1], "new": p.name, "mark": p.mark} for p in page]})

    @app.post(f"{URL}/rename", dependencies=admin)
    def post_rename(body: Write, conn=Depends(get_conn)):
        needed(conn)
        found = filenames.proposals(conn)
        if body.items is None:
            if not found or body.all != filenames.whole(found):
                raise Refused(CHANGED)
            chosen = found
        else:
            known, asked = {p.row["id"]: p for p in found}, {i.id: i.mark for i in body.items}
            if any(i not in known or known[i].mark != mark for i, mark in asked.items()):
                raise Refused(CHANGED)
            chosen = [known[i] for i in asked]
        marks = {p.row["id"]: p.mark for p in chosen}
        F.start("rename", [(p.row["id"], label(p.row)) for p in chosen], lambda c, i: R.rename(c, i, marks[i]))
        return started()

    @app.get(f"{URL}/history", dependencies=admin)
    def get_renamed(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0, le=2**31), conn=Depends(get_conn)):
        return reply(R.history(conn, limit, offset))

    @app.post(f"{URL}/history/undo", dependencies=admin)
    def undo_rename(body: Ids, conn=Depends(get_conn)):
        needed(conn)
        rows = {r["id"]: r for r in conn.execute("SELECT id, title, artist FROM file_renames WHERE state = 'done'")}
        ids = sorted(set(body.ids), reverse=True)        # najnowsze pierwsze, jak przy cofaniu zapisów
        if any(i not in rows for i in ids):
            raise Refused(CHANGED)
        F.start("unrename", [(i, label(rows[i])) for i in ids], R.undo)
        return started()

    @app.delete(f"{URL}/history", dependencies=admin)
    def delete_renamed(conn=Depends(get_conn)):
        if F.running:
            raise Refused("Poczekaj, aż skończy się trwające zadanie.")
        R.forget(conn)
        return state(conn)
