"""Odsłuch zgłoszeń przez nagłośnienie: połączenie z odtwarzaczem (administrator) i sterowanie (obsługa zgłoszeń). Kontrakt: docs/API.md."""
from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import Body, Depends, FastAPI, HTTPException, Response
from pydantic import BaseModel, Field

from . import accounts, db, navidrome, speaker

URL_MAX, USERNAME_MAX, PASSWORD_MAX = 500, 32, 200      # tyle przyjmuje panel odtwarzacza


class Control(BaseModel):
    """Pola pominięte zostają bez zmian."""
    on: bool | None = None
    id: Annotated[int, Field(ge=1, le=2**53)] | None = None
    status: Literal["new", "talks", "added", "rejected", ""] = ""
    q: str = Field("", max_length=1000)
    sort: Literal["votes", "newest"] = "votes"
    again: bool | None = None


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, require_staff  # main importuje ten moduł

    S = app.state.speaker = speaker.Speaker(app.state.settings.db_path)
    link = speaker.Link()
    staff = [Depends(require_staff("requests"))]

    def settings(conn) -> dict:
        cfg = db.get_setting(conn, speaker.SETTING) or {}
        return {"url": cfg.get("url"), "username": cfg.get("username"), "has_password": bool(cfg)}

    def text(body: dict, key: str, limit: int) -> str:
        value = body.get(key)
        return value if isinstance(value, str) and len(value) <= limit else ""

    def view(conn, response: Response) -> dict:
        response.headers["Cache-Control"] = "no-store"
        return {"configured": db.get_setting(conn, speaker.SETTING) is not None, **S.view(), **speaker.options(conn)}

    @app.get("/api/settings/speaker", dependencies=[Depends(require_admin)])
    def get_speaker(conn=Depends(get_conn)):
        return settings(conn)

    # Body sprawdzamy sami: automatyczny opis błędu odesłałby z powrotem hasło.
    @app.put("/api/settings/speaker", dependencies=[Depends(require_admin)])
    def put_speaker(body: Any = Body(None), conn=Depends(get_conn)):
        body = body if isinstance(body, dict) else {}
        url, username = navidrome.normalize_url(text(body, "url", URL_MAX)), accounts.clean(text(body, "username", USERNAME_MAX))
        if not url:
            raise HTTPException(422, "Podaj adres panelu zaczynający się od http:// lub https://, bez loginu i hasła w adresie")
        if not username:
            raise HTTPException(422, "Podaj login do panelu odtwarzacza")
        password = text(body, "password", PASSWORD_MAX)
        if body.get("password") in (None, ""):
            saved = db.get_setting(conn, speaker.SETTING)
            if not saved or (saved["url"], saved["username"]) != (url, username):
                raise HTTPException(422, "Podaj hasło: zapisane działa tylko z tym samym adresem i loginem")
            password = saved["password"]
        elif not password:
            raise HTTPException(422, "Nieprawidłowe hasło")
        p = speaker.Panel(url, username, password)
        try:
            p.now()     # najpierw sprawdzamy, że to panel, a dopiero potem wysyłamy hasło
            p.login()
        except (speaker.Unavailable, speaker.Refused) as exc:
            raise HTTPException(422, str(exc)) from None
        S.turn_off()
        db.set_setting(conn, speaker.SETTING, {"url": url, "username": username, "password": password})
        return settings(conn)

    @app.delete("/api/settings/speaker", dependencies=[Depends(require_admin)])
    def delete_speaker(conn=Depends(get_conn)):
        S.turn_off()
        with db.transaction(conn):
            conn.execute("DELETE FROM settings WHERE key = ?", (speaker.SETTING,))
        return settings(conn)

    @app.get("/api/requests/speaker", dependencies=staff)
    def state(response: Response, conn=Depends(get_conn)):
        return view(conn, response)

    @app.get("/api/requests/speaker/status", dependencies=staff)
    def status(response: Response, fresh: bool = False, conn=Depends(get_conn)):
        """Osobno od odsłuchu, bo odtwarzacz, który nie odpowiada, każe na siebie czekać."""
        response.headers["Cache-Control"] = "no-store"
        return {"link": link.check(conn, fresh)}

    @app.put("/api/requests/speaker", dependencies=staff)
    def control(body: Control, response: Response, conn=Depends(get_conn)):
        if body.again is not None:
            db.set_setting(conn, speaker.OPTIONS, {"again": body.again})
        if body.on is False:
            S.turn_off()
        elif body.on or body.id is not None:
            if db.get_setting(conn, speaker.SETTING) is None:
                raise HTTPException(409, "Nagłośnienie nie jest połączone")
            try:
                S.turn_on(conn, body.id, status=body.status or None, q=body.q, sort=body.sort)
            except speaker.NothingToPlay:
                raise HTTPException(404, "To zgłoszenie nie ma działającego linku do Spotify") from None
        return view(conn, response)

    @app.post("/api/requests/speaker/{action}", dependencies=staff)
    def act(action: Literal["next", "previous", "pause", "resume"], response: Response, conn=Depends(get_conn)):
        try:
            if action in ("next", "previous"):
                S.step(action)
            else:
                S.pause(action == "pause")
        except (speaker.Unavailable, speaker.Refused) as exc:
            raise HTTPException(503, str(exc)) from None
        return view(conn, response)
