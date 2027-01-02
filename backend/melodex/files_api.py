"""Zapisywanie poprawek w plikach z muzyką i kosz na powtórki (/api/settings/files). Tylko administrator, domyślnie wyłączone.

Kontrakt: docs/API.md, „Zapisywanie w plikach”.
"""
from __future__ import annotations

import json
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import db, filetrash, filewrites, folderprobe
from .uploads import Refused

URL = "/api/settings/files"
NO_STORE = {"Cache-Control": "no-store"}
MANY = 1000
Id = Annotated[int, Field(ge=1, le=2**63 - 1, strict=True)]
Mark = Annotated[str, Field(min_length=1, max_length=64)]
CHANGED = "Lista zmieniła się w tej chwili. Sprawdź ją jeszcze raz."


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Switch(Strict):
    on: StrictBool
    asr: StrictBool
    tools: StrictBool | None = None      # bez zmian, gdy pominięte


class Approved(Strict):
    id: Id
    mark: Mark


class Write(Strict):
    """`items`: zaznaczone, każdy ze znakiem z listy. Bez nich `all`: znak całej listy, czyli zgoda na dokładnie to, co na niej było."""
    items: list[Approved] | None = Field(None, min_length=1, max_length=MANY)
    all: Mark | None = None


class Ids(Strict):
    ids: list[Id] = Field(min_length=1, max_length=MANY)


class Copies(Strict):
    ids: list[Id] | None = Field(None, min_length=1, max_length=MANY)
    all: Mark | None = None


class Tracks(Strict):
    """Utwory do kosza wprost ze sklepu, a nie scalone kopie."""
    tracks: list[Id] = Field(min_length=1, max_length=MANY)


class Place(Strict):
    folder: str | None = Field(min_length=1, max_length=4096)


class Forever(Ids):
    confirm: Literal["na zawsze"]


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, tracks_out  # main importuje ten moduł

    F: filewrites.FileService = app.state.files
    T = filetrash.Trash(F, lambda conn: {i for i, _, _ in app.state.quality.problems(conn)[0]})
    app.state.file_trash = T
    admin = [Depends(require_admin)]

    def reply(body: dict, status: int = 200) -> JSONResponse:
        return JSONResponse(body, status, headers=NO_STORE)

    def folders(conn, write: bool) -> list[dict]:
        found = []
        for d in db.get_setting(conn, "library_dirs", []):
            start = d.rstrip("/") + "/"
            row = conn.execute("SELECT folder FROM main.tracks WHERE substr(path, 1, ?) = ? ORDER BY RANDOM() LIMIT 1", (len(start), start)).fetchone()
            found.append((d, row["folder"] if row else None))
        return folderprobe.check(found, write=write)

    def state(conn, write: bool = False) -> JSONResponse:
        cfg = filewrites.load(conn)
        job = F.job.out() if F.job else None
        writes = conn.execute("SELECT COUNT(*), COALESCE(SUM(bytes), 0) FROM file_writes WHERE state = 'done'").fetchone()
        trash = conn.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM file_trash WHERE state = 'trashed'").fetchone()
        idle = cfg["on"] and not F.running          # w trakcie zadania strona pyta co chwilę, a te liczby i tak się zmieniają
        return reply({**cfg, "folders": folders(conn, write) if idle else None, "job": job,
                      "pending": len(waiting(conn)) if idle else None, "copies": len(filetrash.copies(conn)) if idle else None,
                      "history": {"total": writes[0], "bytes": writes[1]}, "trash": {"total": trash[0], "bytes": trash[1], **T.where(conn, idle)}})

    def waiting(conn) -> list[filewrites.Pending]:
        return filewrites.pending(conn, F.settings.cover_edits, filewrites.load(conn)["asr"])

    def needed(conn) -> None:
        if not filewrites.load(conn)["on"]:
            raise Refused("Zapisywanie w plikach jest wyłączone.")

    def label(r) -> str:
        return f"{r['artist']} – {r['title']}"

    def started() -> JSONResponse:
        return reply({"job": F.job.out()}, 202)

    # --- ustawienia ------------------------------------------------------------------------

    @app.get(URL, dependencies=admin)
    def get_files(conn=Depends(get_conn)):
        return state(conn)

    @app.put(URL, dependencies=admin)
    def put_files(body: Switch, conn=Depends(get_conn)):
        if F.running:
            raise Refused("Poczekaj, aż skończy się trwające zadanie, albo je zatrzymaj.")
        before = filewrites.load(conn)["on"]
        db.set_setting(conn, filewrites.SETTING, {**filewrites.load(conn), **body.model_dump(exclude_none=True)})
        return state(conn, write=body.on and not before)

    @app.post(f"{URL}/check", dependencies=admin)
    def check_files(conn=Depends(get_conn)):
        """Próbny zapis w każdym folderze biblioteki. Plik próbny od razu znika."""
        needed(conn)
        return reply({"folders": folders(conn, True)})

    @app.get(f"{URL}/job", dependencies=admin)
    def get_job():
        return reply({"job": F.job.out() if F.job else None})

    @app.delete(f"{URL}/job", dependencies=admin)
    def stop_job():
        """Zatrzymuje zadanie po bieżącym pliku. Skończone znika z ekranu."""
        if F.running:
            F.cancel()
        else:
            F.job = None
        return reply({"job": F.job.out() if F.job else None})

    # --- poprawki czekające na zapis ---------------------------------------------------------

    @app.get(f"{URL}/pending", dependencies=admin)
    def get_pending(limit: int = Query(20, ge=1, le=50), offset: int = Query(0, ge=0, le=2**31), conn=Depends(get_conn)):
        needed(conn)
        found = waiting(conn)
        page = found[offset:offset + limit]
        tracks = {t["id"]: t for t in tracks_out(app, conn, [p.row for p in page])}
        items = []
        for p in page:
            fields = filewrites.fields_out(p.fields)
            for f in fields:
                if f["field"] == "lyrics":
                    f["old"], f["new"] = filewrites.old_words(p.row["path"]), filewrites.new_words(conn, p.id)
            items.append({"track": tracks[p.id], "path": p.row["path"], "mark": p.mark, "fields": fields})
        return reply({"total": len(found), "mark": filewrites.whole(found), "items": items})

    @app.post(f"{URL}/write", dependencies=admin)
    def post_write(body: Write, conn=Depends(get_conn)):
        needed(conn)
        found = waiting(conn)
        if body.items is None:
            if not found or body.all != filewrites.whole(found):
                raise Refused(CHANGED)
            chosen = found
        else:
            known = {p.id: p for p in found}
            chosen = [known.get(i.id) for i in {i.id: i for i in body.items}.values()]
            if any(p is None or p.mark != i.mark for p, i in zip(chosen, {i.id: i for i in body.items}.values())):
                raise Refused(CHANGED)
        marks = {p.id: p.mark for p in chosen}
        F.start("write", [(p.id, label(p.row)) for p in chosen], lambda c, i: F.write(c, i, marks[i]))
        return started()

    # --- zapisane ------------------------------------------------------------------------------

    @app.get(f"{URL}/history", dependencies=admin)
    def get_history(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0, le=2**31), conn=Depends(get_conn)):
        return reply(F.history(conn, limit, offset))

    @app.post(f"{URL}/history/undo", dependencies=admin)
    def post_undo(body: Ids, conn=Depends(get_conn)):
        needed(conn)
        rows = {r["id"]: r for r in conn.execute("SELECT id, title, artist FROM file_writes WHERE state = 'done'")}
        ids = sorted({i for i in body.ids}, reverse=True)         # najnowsze pierwsze: starszy zapis tego samego utworu da się cofnąć dopiero po nowszym
        if any(i not in rows for i in ids):
            raise Refused(CHANGED)
        F.start("undo", [(i, label(rows[i])) for i in ids], F.undo)
        return started()

    @app.delete(f"{URL}/history", dependencies=admin)
    def delete_history(conn=Depends(get_conn)):
        if F.running:
            raise Refused("Poczekaj, aż skończy się trwające zadanie.")
        F.forget(conn)
        return state(conn)

    # --- powtórki i kosz --------------------------------------------------------------------------

    @app.get(f"{URL}/copies", dependencies=admin)
    def get_copies(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0, le=2**31), conn=Depends(get_conn)):
        needed(conn)
        found = filetrash.copies(conn)
        items = []
        for r in found[offset:offset + limit]:
            k = conn.execute("SELECT id, title, artist, path, format, bitrate, COALESCE(disk_size, size) AS size FROM main.tracks WHERE id = ?", (r["into_id"],)).fetchone()
            items.append({"id": r["id"], "title": r["title"], "artist": r["artist"], "path": r["path"], "format": r["format"], "bitrate": r["bitrate"],
                          "size": r["disk_size"] or r["size"], "kept": dict(k)})
        return reply({"total": len(found), "bytes": sum(r["disk_size"] or r["size"] for r in found), "mark": filetrash.whole(found), "items": items})

    @app.get(f"{URL}/trash", dependencies=admin)
    def get_trash(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0, le=2**31), conn=Depends(get_conn)):
        return reply(T.listed(conn, limit, offset))

    @app.post(f"{URL}/trash", dependencies=admin)
    def post_trash(body: Copies, conn=Depends(get_conn)):
        needed(conn)
        found = filetrash.copies(conn)
        known = {r["id"]: r for r in found}
        ids = list(known) if body.ids is None else list(dict.fromkeys(body.ids))
        if not ids or (body.ids is None and body.all != filetrash.whole(found)) or any(i not in known for i in ids):
            raise Refused(CHANGED)
        F.start("trash", [(i, label(known[i])) for i in ids], T.move)
        return started()

    @app.post(f"{URL}/trash/tracks", dependencies=admin)
    def post_discard(body: Tracks, conn=Depends(get_conn)):
        needed(conn)
        if not filewrites.load(conn)["tools"]:
            raise Refused("Usuwanie i podmiana plików przy utworach są wyłączone.")
        ids = list(dict.fromkeys(body.tracks))
        known = {r["id"]: r for r in conn.execute("SELECT id, title, artist FROM main.tracks WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(ids),))}
        if len(known) < len(ids):
            raise Refused("Części tych utworów nie ma już w bibliotece. Odśwież stronę i spróbuj ponownie.")
        F.start("trash", [(i, label(known[i])) for i in ids], T.discard)
        return started()

    @app.put(f"{URL}/trash", dependencies=admin)
    def put_trash(body: Place, conn=Depends(get_conn)):
        """Miejsce kosza. Plików, które już w nim są, nie przenosi."""
        needed(conn)
        if F.running:
            raise Refused("Poczekaj, aż skończy się trwające zadanie, albo je zatrzymaj.")
        T.choose(conn, body.folder)
        return state(conn)

    def from_trash(conn, ids: list[int], kind: str, act) -> JSONResponse:
        needed(conn)
        rows = {r["id"]: r for r in conn.execute("SELECT id, title, artist FROM file_trash WHERE state = 'trashed'")}
        ids = list(dict.fromkeys(ids))
        if any(i not in rows for i in ids):
            raise Refused(CHANGED)
        F.start(kind, [(i, label(rows[i])) for i in ids], act)
        return started()

    @app.post(f"{URL}/trash/restore", dependencies=admin)
    def post_restore(body: Ids, conn=Depends(get_conn)):
        return from_trash(conn, body.ids, "restore", T.restore)

    @app.post(f"{URL}/trash/delete", dependencies=admin)
    def post_delete(body: Forever, conn=Depends(get_conn)):
        """Jedyne miejsce, w którym Melodex usuwa plik z biblioteki na zawsze."""
        return from_trash(conn, body.ids, "delete", T.delete)
