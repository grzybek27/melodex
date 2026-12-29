"""Endpointy zgłoszeń brakujących utworów. Kontrakt: docs/API.md."""
from __future__ import annotations

import sqlite3
from typing import Annotated, Literal

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import accounts, auth, db, requests, social, spotify, users, visibility

RowId = Annotated[int, Path(ge=1, le=2**53)]
Limit, Offset = Annotated[int, Query(ge=1, le=100)], Annotated[int, Query(ge=0, le=2**53)]
Status = Literal["new", "talks", "added", "rejected"]
Text = Annotated[str, Query(max_length=1000)]
NOT_FOUND = "Nie znaleziono zgłoszenia"
LINKS_OFF = "Linki do Spotify są wyłączone"


class NewRequest(BaseModel):
    title: str = Field("", max_length=5000)
    artist: str = Field("", max_length=5000)
    note: str = Field("", max_length=5000)
    spotify: str = Field("", max_length=2000)


class Wanted(BaseModel):
    title: str = Field(max_length=5000)
    artist: str = Field("", max_length=5000)


class Batch(BaseModel):
    items: list[Wanted] = Field(min_length=1, max_length=50)


class Link(BaseModel):
    url: str = Field(min_length=1, max_length=2000)
    title: str = Field("", max_length=5000)


class RequestUpdate(BaseModel):
    """Pola pominięte zostają bez zmian."""
    model_config = ConfigDict(extra="forbid")
    title: str = Field("", max_length=5000)
    artist: str = Field("", max_length=5000)
    status: Status = "new"
    track_id: int | None = Field(None, ge=1, le=2**53)
    reply: str = Field("", max_length=5000)
    spotify: str = Field("", max_length=2000)  # pusty = usuń link


class Merge(BaseModel):
    into: int = Field(ge=1, le=2**53)


def register(app: FastAPI) -> None:
    from .main import current_user, get_conn, require_staff, require_user  # main importuje ten moduł

    staff = [Depends(require_staff("requests"))]

    limiter = app.state.request_limiter = auth.LoginLimiter(limit=10, window=60)  # na konto
    link_limiter = app.state.link_limiter = auth.LoginLimiter(limit=20, window=60)  # na konto: każde sprawdzenie to pytanie do Spotify

    def enabled(conn=Depends(get_conn)) -> None:
        if not requests.enabled(conn):
            raise HTTPException(403, "Zgłaszanie utworów jest wyłączone")

    def line(text: str, what: str, needed: bool) -> str:
        text = accounts.clean(text)
        if text is None or len(text) > requests.NAME_MAX or (needed and not text):
            raise HTTPException(422, f"{what} musi mieć {'od 1 ' if needed else ''}do {requests.NAME_MAX} znaków, bez znaków sterujących")
        return text

    def remark(text: str) -> str | None:
        if not text.strip():
            return None
        text = social.clean_text(text)
        if text is None or len(text) > requests.NOTE_MAX:
            raise HTTPException(422, f"Uwaga może mieć najwyżej {requests.NOTE_MAX} znaków, bez znaków sterujących")
        return text

    def link(user, text: str) -> tuple[str, str | None, str]:
        if not link_limiter.take(str(user["id"]) if user else "admin"):
            raise HTTPException(429, "Za dużo sprawdzanych linków naraz. Spróbuj za minutę.")
        try:
            return requests.look_up(text)
        except spotify.Bad as exc:
            raise HTTPException(422, str(exc)) from None

    def link_out(track: str | None, title: str | None, state: str | None, ours: str) -> dict | None:
        return {"url": spotify.url(track), "title": title, "state": state,
                "kind": "playlist" if spotify.is_playlist(track) else "track", "same": None if spotify.is_playlist(track) else spotify.same_song(ours, title)} if track else None

    def out(r: sqlite3.Row, staff: bool = False) -> dict:
        """Dopóki utwór ze zgłoszenia jest ukryty, klient widzi „w rozmowach”. Obsługa zna prawdziwy stan, bo odpowiada na pytania."""
        held = r["waits"] and not staff
        return {"id": r["id"], "title": r["title"], "artist": r["artist"], "status": "talks" if held else r["status"], "votes": r["votes"], "voted": bool(r["voted"]),
                "track": {"id": r["live_track"], "title": r["track_title"], "artist": r["track_artist"]} if r["live_track"] else None,
                "spotify": link_out(r["spotify_id"], r["spotify_title"], r["spotify_state"], r["title"]),
                "reply": None if held else r["reply"], "created_at": r["created_at"], "updated_at": r["updated_at"]}

    def private(content: dict, status: int = 200) -> JSONResponse:
        return JSONResponse(content, status_code=status, headers={"Cache-Control": "no-store"})

    def guarded(conn, user, fn):
        """Głos albo zgłoszenie z limitami konta."""
        if not limiter.take(str(user["id"])):
            raise HTTPException(429, "Za dużo zgłoszeń naraz. Spróbuj za minutę.")
        try:
            return fn()
        except requests.TooMany:
            raise HTTPException(422, f"Możesz mieć najwyżej {requests.MAX_VOTES} zgłoszeń. Wycofaj któreś ze starszych.") from None
        except requests.InCatalogue:
            raise HTTPException(409, "Ten utwór jest już w katalogu") from None

    @app.get("/api/requests/matches", dependencies=[Depends(enabled)])
    def matches(title: Text = "", artist: Text = "", user=Depends(require_user), conn=Depends(get_conn)):
        return private({"items": [out(r) for r in requests.matches(conn, user["id"], title, artist)]})

    @app.post("/api/requests/link", dependencies=[Depends(enabled)])
    def check_link(body: Link, user=Depends(require_user), conn=Depends(get_conn)):
        if not requests.links_on(conn):
            raise HTTPException(403, LINKS_OFF)
        return private(link_out(*link(user, body.url), body.title))

    @app.post("/api/requests", status_code=201, dependencies=[Depends(enabled)])
    def submit(body: NewRequest, user=Depends(require_user), conn=Depends(get_conn)):
        title, artist, note = line(body.title, "Tytuł", not body.spotify.strip()), line(body.artist, "Wykonawca", False), remark(body.note)
        found = playlist = None
        if body.spotify.strip():
            if not requests.links_on(conn):
                raise HTTPException(403, LINKS_OFF)
            found = link(user, body.spotify)
            if spotify.is_playlist(found[0]):       # nazwę daje Spotify, a wykonawców jest wielu
                playlist, title, artist = found[0], (found[1] or requests.PLAYLIST)[:requests.NAME_MAX], ""
            else:
                line(title, "Tytuł", True)
        request_id, created = guarded(conn, user, lambda: requests.submit(conn, user["id"], title, artist, note, playlist))
        if found:
            requests.set_link(conn, request_id, found)
        row = requests.get(conn, request_id, user["id"])
        if row is None:  # administrator usunął w tej samej chwili
            raise HTTPException(404, NOT_FOUND)
        return private({**out(row), "created": created}, 201 if created else 200)

    @app.post("/api/requests/batch", dependencies=[Depends(enabled)])
    def submit_many(body: Batch, user=Depends(require_user), conn=Depends(get_conn)):
        """Braki z wklejonego spisu. Całość liczy się do limitu na minutę jak jedno zgłoszenie, a do limitu na konto każda pozycja."""
        wanted = [(line(x.title, "Tytuł", True), line(x.artist, "Wykonawca", False)) for x in body.items]

        def send() -> dict:
            sent = known = 0
            for title, artist in wanted:
                try:
                    requests.submit(conn, user["id"], title, artist, None)
                    sent += 1
                except requests.InCatalogue:
                    known += 1
                except requests.TooMany:
                    if not sent:
                        raise
                    return {"sent": sent, "known": known, "left": len(wanted) - sent - known}
            return {"sent": sent, "known": known, "left": 0}
        return private(guarded(conn, user, send))

    @app.put("/api/requests/{request_id}/vote", status_code=204, dependencies=[Depends(enabled)])
    def vote(request_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        if not guarded(conn, user, lambda: requests.vote(conn, request_id, user["id"])):
            raise HTTPException(404, NOT_FOUND)
        return Response(status_code=204)

    @app.delete("/api/requests/{request_id}/vote", status_code=204)
    def unvote(request_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        requests.unvote(conn, request_id, user["id"])
        return Response(status_code=204)

    @app.get("/api/me/requests")
    def mine(user=Depends(require_user), conn=Depends(get_conn)):
        return private({"items": [{**out(r), "note": r["note"], "voted_at": r["voted_at"], "news": bool(r["news"] and not r["waits"])} for r in requests.mine(conn, user["id"])]})

    @app.post("/api/me/requests/seen", status_code=204)
    def seen(user=Depends(require_user), conn=Depends(get_conn)):
        requests.mark_seen(conn, user["id"])
        return Response(status_code=204)

    # --- administrator i pomocnicy z tym działem: działa także po wyłączeniu zgłoszeń ---------

    @app.get("/api/requests", dependencies=staff)
    def page(request: Request, tasks: BackgroundTasks, status: Status | None = None, q: Text = "", sort: Literal["votes", "newest"] = "votes",
             limit: Limit = 30, offset: Offset = 0, playable: bool = False, conn=Depends(get_conn)):
        user = current_user(request, conn)
        total, rows, counts = requests.page(conn, user and user["id"], status, q, sort, limit, offset, playable)
        items = []
        for r in rows:
            t = requests.candidate(conn, r)
            items.append({**out(r, staff=True), "candidate": t and {"id": t["id"], "title": t["title"], "artist": t["artist"]}, "waits": bool(r["waits"]),
                          "voters": [{"name": v["name"], "note": v["note"], "at": v["created_at"]} for v in requests.voters(conn, r["id"])]})
        ids = [t["id"] for x in items for t in (x["track"], x["candidate"]) if t]
        hidden, groups = visibility.of(conn, ids), visibility.groups_of(conn, ids)
        for x in items:
            for t in filter(None, (x["track"], x["candidate"])):
                t["hidden"] = hidden.get(t["id"])
                if t["id"] in groups:
                    t["groups"] = groups[t["id"]]
            x["waits"] = x["waits"] or bool(x["track"] and x["track"]["hidden"])  # pomocnik nie widzi ukrytego utworu, więc track jest u niego pusty
        if any(r["spotify_state"] == "unknown" for r in rows):
            tasks.add_task(requests.recheck, app.state.settings.db_path)
        return private({"total": total, "counts": counts, "items": items})

    @app.get("/api/requests/artists", dependencies=staff)
    def artists(limit: Limit = 10, conn=Depends(get_conn)):
        return private({"items": requests.wanted_artists(conn, limit)})

    @app.patch("/api/requests/{request_id}", status_code=204, dependencies=staff)
    def update(request: Request, request_id: RowId, body: RequestUpdate, conn=Depends(get_conn)):
        changes = body.model_dump(exclude_unset=True)
        if "title" in changes:
            changes["title"] = line(body.title, "Tytuł", True)
        if "artist" in changes:
            changes["artist"] = line(body.artist, "Wykonawca", False)
        if "reply" in changes:
            changes["reply"] = remark(body.reply)
        if body.track_id is not None and conn.execute("SELECT 1 FROM tracks WHERE id = ?", (body.track_id,)).fetchone() is None:
            raise HTTPException(404, "Nie znaleziono utworu")
        user = current_user(request, conn)
        new_link = changes.pop("spotify", None)
        found = link(user, new_link) if new_link and new_link.strip() else None
        try:
            if not requests.update(conn, request_id, changes, user and user["id"], requests.KEEP if new_link is None else found):
                raise HTTPException(404, NOT_FOUND)
        except requests.Taken:
            raise HTTPException(409, "Takie zgłoszenie już jest. Połącz oba zamiast zmieniać nazwę.") from None
        return Response(status_code=204)

    @app.post("/api/requests/{request_id}/merge", status_code=204, dependencies=staff)
    def merge(request_id: RowId, body: Merge, conn=Depends(get_conn)):
        if not requests.merge(conn, request_id, body.into):
            raise HTTPException(404, NOT_FOUND)
        return Response(status_code=204)

    @app.delete("/api/requests/{request_id}", status_code=204, dependencies=staff)
    def delete(request: Request, request_id: RowId, conn=Depends(get_conn)):
        user, row = current_user(request, conn), requests.get(conn, request_id, None)
        with db.transaction(conn):
            requests.delete(conn, request_id)
            if user and row:
                users.log(conn, user, "request_deleted", f"{row['artist']} – {row['title']}" if row["artist"] else row["title"])
        return Response(status_code=204)
