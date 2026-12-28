"""Endpointy ocen i komentarzy. Kontrakt: docs/KONTA.md."""
from __future__ import annotations

import sqlite3
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import accounts, auth, db, lists, social, users

RowId = Annotated[int, Path(ge=1, le=2**53)]
Limit, Offset = Annotated[int, Query(ge=1, le=100)], Annotated[int, Query(ge=0, le=2**53)]
NO_TRACK, NO_LIST, NO_COMMENT = "Nie znaleziono utworu", "Nie znaleziono listy", "Nie znaleziono komentarza"


class Rating(BaseModel):
    value: int = Field(ge=1, le=5)


class NewComment(BaseModel):
    text: str = Field("", max_length=20_000)


def register(app: FastAPI) -> None:
    from .main import current_user, get_conn, is_staff, require_staff, require_user  # main importuje ten moduł

    staff = [Depends(require_staff("comments"))]

    limiter = app.state.comment_limiter = auth.LoginLimiter(limit=5, window=60)  # na konto, nie na adres

    # --- oceny --------------------------------------------------------------------

    def rate(conn, user, track_id: int, value: int | None) -> dict:
        out = social.rate(conn, user["id"], track_id, value)
        if out is None:
            raise HTTPException(404, NO_TRACK)
        return out

    @app.put("/api/tracks/{track_id}/rating")
    def put_rating(track_id: RowId, body: Rating, user=Depends(require_user), conn=Depends(get_conn)):
        return rate(conn, user, track_id, body.value)

    @app.delete("/api/tracks/{track_id}/rating")
    def delete_rating(track_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        return rate(conn, user, track_id, None)

    # --- komentarze -----------------------------------------------------------------

    def enabled(conn=Depends(get_conn)) -> None:
        if not social.comments_on(conn):
            raise HTTPException(403, "Komentarze są wyłączone")

    def track_target(track_id: RowId, conn=Depends(get_conn)) -> tuple[str, int]:
        if conn.execute("SELECT 1 FROM tracks WHERE id = ?", (track_id,)).fetchone() is None:
            raise HTTPException(404, NO_TRACK)
        return "track_id", track_id

    def list_target(token: str, conn=Depends(get_conn)) -> tuple[str, int]:
        list_id = lists.by_link(conn, "share", token)
        if list_id is None or list_id not in lists.share_tokens(conn, [list_id]):  # lista tylko z linkiem nie ma komentarzy
            raise HTTPException(404, NO_LIST)
        return "list_id", list_id

    def comment_out(r: sqlite3.Row, viewer: int | None, moderator: bool) -> dict:
        return {"id": r["id"], "author": {"id": r["user_id"], "name": r["author_name"], "avatar_url": accounts.avatar_url(r["user_id"], r["avatar"])},
                "text": r["text"], "created_at": r["created_at"], "reported": bool(r["reported"]),
                "can_delete": moderator or (viewer is not None and viewer in (r["user_id"], r["list_owner"]))}

    def comments(request: Request, conn, target: tuple[str, int], limit: int, offset: int) -> JSONResponse:
        user, moderator = current_user(request, conn), is_staff(request, conn, "comments")
        viewer = user and user["id"]
        total, rows = social.page(conn, *target, viewer, limit, offset)
        return JSONResponse({"total": total, "items": [comment_out(r, viewer, moderator) for r in rows]}, headers={"Cache-Control": "no-store"})

    def add_comment(request: Request, conn, target: tuple[str, int], user, body: NewComment) -> JSONResponse:
        text = social.clean_text(body.text)
        if text is None:
            raise HTTPException(422, f"Komentarz musi mieć od 1 do {social.TEXT_MAX} znaków, bez znaków sterujących")
        if not limiter.take(str(user["id"])):
            raise HTTPException(429, "Za dużo komentarzy naraz. Spróbuj za minutę.")
        comment_id = social.add(conn, *target, user["id"], text)
        if comment_id is None:
            raise HTTPException(422, f"Możesz mieć najwyżej {social.MAX_COMMENTS} komentarzy")
        row = social.get(conn, comment_id, user["id"])
        if row is None:  # konto zablokowane w tej samej chwili
            raise HTTPException(404, NO_COMMENT)
        return JSONResponse(comment_out(row, user["id"], is_staff(request, conn, "comments")), status_code=201)

    @app.get("/api/tracks/{track_id}/comments", dependencies=[Depends(enabled)])
    def track_comments(request: Request, target=Depends(track_target), limit: Limit = 20, offset: Offset = 0, conn=Depends(get_conn)):
        return comments(request, conn, target, limit, offset)

    @app.post("/api/tracks/{track_id}/comments", status_code=201, dependencies=[Depends(enabled)])
    def comment_track(request: Request, body: NewComment, user=Depends(require_user), target=Depends(track_target), conn=Depends(get_conn)):
        return add_comment(request, conn, target, user, body)

    @app.get("/api/shared/{token}/comments", dependencies=[Depends(enabled)])
    def list_comments(request: Request, target=Depends(list_target), limit: Limit = 20, offset: Offset = 0, conn=Depends(get_conn)):
        return comments(request, conn, target, limit, offset)

    @app.post("/api/shared/{token}/comments", status_code=201, dependencies=[Depends(enabled)])
    def comment_list(request: Request, body: NewComment, user=Depends(require_user), target=Depends(list_target), conn=Depends(get_conn)):
        return add_comment(request, conn, target, user, body)

    # --- moderacja (administrator i pomocnicy z tym działem): działa także po wyłączeniu komentarzy ---

    @app.get("/api/comments/reported", dependencies=staff)
    def reported(request: Request, limit: Limit = 50, offset: Offset = 0, conn=Depends(get_conn)):
        user = current_user(request, conn)
        total, rows = social.reported(conn, user and user["id"], limit, offset)
        items = []
        for r in rows:
            if r["list_id"]:
                target = {"kind": "list", "id": r["list_id"], "name": r["list_name"]}
                if r["visibility"] == "public":
                    target["share_token"] = r["share_token"]
            else:
                target = {"kind": "track", "id": r["track_id"], "name": r["track_title"]}
            items.append({**comment_out(r, user and user["id"], True), "reports": r["reports"], "target": target})
        return JSONResponse({"total": total, "items": items}, headers={"Cache-Control": "no-store"})

    @app.post("/api/comments/{comment_id}/dismiss", status_code=204, dependencies=staff)
    def dismiss(comment_id: RowId, conn=Depends(get_conn)):
        social.dismiss(conn, comment_id)
        return Response(status_code=204)

    @app.delete("/api/comments/{comment_id}", status_code=204)
    def delete_comment(request: Request, comment_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        row = social.get(conn, comment_id, user["id"])
        if row is None:
            raise HTTPException(404, NO_COMMENT)
        if not comment_out(row, user["id"], is_staff(request, conn, "comments"))["can_delete"]:
            raise HTTPException(403, "Możesz usunąć tylko swój komentarz")
        with db.transaction(conn):
            social.delete(conn, comment_id)
            if user["id"] not in (row["user_id"], row["list_owner"]):
                users.log(conn, user, "comment_deleted", row["author_name"], f"„{social.excerpt(row['text'])}”")
        return Response(status_code=204)

    @app.post("/api/comments/{comment_id}/report", status_code=204, dependencies=[Depends(enabled)])
    def report(comment_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        row = social.get(conn, comment_id, user["id"])
        if row is None or (row["list_id"] and row["visibility"] != "public"):
            raise HTTPException(404, NO_COMMENT)
        social.report(conn, comment_id, user["id"])
        return Response(status_code=204)
