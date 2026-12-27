"""Ustawienia poczty i „Nie pamiętam hasła” (/api/settings/mail, /api/auth/forgot). Kontrakt: docs/KONTA.md."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import accounts, auth, db, mail

_HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?|[0-9A-Fa-f:]*:[0-9A-Fa-f:.]*")


class Forgot(BaseModel):
    email: str = Field("", max_length=1000)


def site_url(value: str) -> str | None:
    """Adres strony bez końcowego ukośnika; None, gdy nie nadaje się do linku w wiadomości."""
    value = value.strip()
    try:
        parts = urlsplit(value)
        ok = parts.scheme in ("http", "https") and parts.hostname and parts.username is None and (parts.port or 1) > 0
    except ValueError:
        return None
    if not ok or "?" in value or "#" in value or accounts.clean(value) != value or " " in value or len(value) > 300:
        return None
    return value.rstrip("/")


def register(app: FastAPI) -> None:
    from .main import client_ip, get_conn, require_admin, require_user  # main importuje ten moduł

    limiter = app.state.forgot_limiter = auth.LoginLimiter(limit=5, window=600)

    def out(conn) -> dict:
        cfg = mail.config(conn)
        password = cfg.pop("password")
        return {**{k: cfg[k] for k in mail.DEFAULTS if k != "password"}, "has_password": bool(password)}

    # Body sprawdzamy sami: automatyczny opis błędu odesłałby z powrotem hasło.
    def parse(body: Any) -> dict:
        body = body if isinstance(body, dict) else {}

        def text(key: str, limit: int = 254) -> str:
            value = body.get(key)
            if value is None:
                return ""
            if not isinstance(value, str) or len(value) > limit:
                raise HTTPException(422, "Nieprawidłowe dane")
            return value

        cfg = {"enabled": body.get("enabled", False), "host": text("host").strip(), "port": body.get("port", mail.DEFAULTS["port"]),
               "security": body.get("security", mail.DEFAULTS["security"]), "username": text("username").strip(), "password": text("password", 512),
               "from_address": text("from_address").strip(), "site_url": text("site_url", 1000)}
        if not isinstance(cfg["enabled"], bool) or cfg["security"] not in ("starttls", "tls", "none"):
            raise HTTPException(422, "Nieprawidłowe dane")
        if not _HOST.fullmatch(cfg["host"]):
            raise HTTPException(422, "Podaj adres serwera poczty, np. smtp.example.com")
        if type(cfg["port"]) is not int or not 1 <= cfg["port"] <= 65535:
            raise HTTPException(422, "Port musi być liczbą od 1 do 65535")
        if cfg["username"] and accounts.clean(cfg["username"]) != cfg["username"]:
            raise HTTPException(422, "Nieprawidłowa nazwa użytkownika")
        if accounts.profile_error(cfg["from_address"], "x"):
            raise HTTPException(422, "Podaj adres nadawcy, np. melodex@example.com")
        cfg["site_url"] = site_url(cfg["site_url"])
        if cfg["site_url"] is None:
            raise HTTPException(422, "Podaj adres strony zaczynający się od http:// lub https://, np. https://muzyka.example.com")
        return cfg

    @app.get("/api/settings/mail", dependencies=[Depends(require_admin)])
    def get_mail(conn=Depends(get_conn)):
        return out(conn)

    @app.put("/api/settings/mail", dependencies=[Depends(require_admin)])
    def put_mail(body: Any = Body(None), conn=Depends(get_conn)):
        cfg = parse(body)
        with db.transaction(conn):
            if not cfg["username"]:
                cfg["password"] = ""
            elif not cfg["password"]:
                # Zapisane hasło nie może trafić do innego serwera, niż ten, dla którego je podano.
                saved = mail.config(conn)
                if not saved["password"] or any(saved[k] != cfg[k] for k in ("host", "port", "username")):
                    raise HTTPException(422, "Podaj hasło: zapisane działa tylko z tym samym serwerem, portem i użytkownikiem")
                cfg["password"] = saved["password"]
            db.set_setting(conn, mail.SETTING, cfg)
        return out(conn)

    @app.delete("/api/settings/mail", dependencies=[Depends(require_admin)])
    def delete_mail(conn=Depends(get_conn)):
        conn.execute("DELETE FROM settings WHERE key = ?", (mail.SETTING,))
        return out(conn)

    # Zwykłe `def`: połączenie z serwerem poczty czeka w puli wątków.
    @app.post("/api/settings/mail/test", dependencies=[Depends(require_admin)])
    def test_mail(user=Depends(require_user), conn=Depends(get_conn)):
        cfg = mail.config(conn)
        if not cfg["host"]:
            raise HTTPException(422, "Najpierw zapisz ustawienia poczty")
        try:
            shop = mail.shop_name(conn)
            mail.send(cfg, user["email"], f"{shop}: próbna wiadomość",
                      f"Poczta działa. Linki w wiadomościach będą prowadzić do: {cfg['site_url']}\n", shop)
        except mail.MailError as exc:
            raise HTTPException(422, str(exc))
        return {"to": user["email"]}

    @app.post("/api/auth/forgot", status_code=202)
    def forgot(request: Request, body: Forgot, conn=Depends(get_conn)):
        if not mail.enabled(conn):
            raise HTTPException(409, "Poczta jest wyłączona. O nowe hasło poproś administratora.")
        if not limiter.take(client_ip(request)):
            raise HTTPException(429, "Za dużo próśb. Spróbuj za kilka minut.")
        app.state.mail.request_reset(body.email)
        return Response(status_code=202)
