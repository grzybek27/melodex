"""Połączenie z Navidrome, z którego pochodzą gatunki (/api/settings/navidrome). Tylko administrator."""
from __future__ import annotations

from typing import Any

from fastapi import Body, Depends, FastAPI, HTTPException

from . import accounts, db, navidrome

URL_MAX, USERNAME_MAX, PASSWORD_MAX = 500, 200, 512


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    N: navidrome.NavidromeService = app.state.navidrome

    def out(conn) -> dict:
        cfg = db.get_setting(conn, navidrome.SETTING) or {}
        return {"url": cfg.get("url"), "username": cfg.get("username"), "has_password": bool(cfg), "state": N.state(conn)}

    def text(body: dict, key: str, limit: int) -> str:
        value = body.get(key)
        return value if isinstance(value, str) and len(value) <= limit else ""

    @app.get("/api/settings/navidrome", dependencies=[Depends(require_admin)])
    def get_navidrome(conn=Depends(get_conn)):
        return out(conn)

    # Body sprawdzamy sami: automatyczny opis błędu odesłałby z powrotem hasło.
    @app.put("/api/settings/navidrome", dependencies=[Depends(require_admin)])
    def put_navidrome(body: Any = Body(None), conn=Depends(get_conn)):
        body = body if isinstance(body, dict) else {}
        url = navidrome.normalize_url(text(body, "url", URL_MAX))
        username = accounts.clean(text(body, "username", USERNAME_MAX))
        if not url:
            raise HTTPException(422, "Podaj adres serwera zaczynający się od http:// lub https://, bez loginu i hasła w adresie")
        if not username:
            raise HTTPException(422, "Podaj nazwę użytkownika Navidrome")
        saved = None
        if body.get("password") in (None, ""):
            saved = db.get_setting(conn, navidrome.SETTING)
            if not saved or (saved["url"], saved["username"]) != (url, username):
                raise HTTPException(422, "Podaj hasło: zapisane działa tylko z tym samym adresem i użytkownikiem")
            server = navidrome.Server(url, username, saved["salt"], saved["token"])
        elif password := text(body, "password", PASSWORD_MAX):
            server = navidrome.Server.with_password(url, username, password)
        else:
            raise HTTPException(422, "Nieprawidłowe hasło")
        try:
            navidrome.call(server, "ping")
        except navidrome.NavidromeError as exc:
            raise HTTPException(422, str(exc))
        if not N.save(conn, server, unless_changed_from=saved):
            raise HTTPException(409, "Połączenie zmieniono właśnie w innym miejscu. Podaj hasło jeszcze raz.")
        return out(conn)

    @app.delete("/api/settings/navidrome", dependencies=[Depends(require_admin)])
    def delete_navidrome(conn=Depends(get_conn)):
        N.disconnect(conn)
        return out(conn)

    @app.post("/api/settings/navidrome/sync", dependencies=[Depends(require_admin)])
    def sync_navidrome(conn=Depends(get_conn)):
        if db.get_setting(conn, navidrome.SETTING) is None:
            raise HTTPException(409, "Navidrome nie jest połączony")
        N.start(again=False)
        return out(conn)
