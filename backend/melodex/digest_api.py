"""E-mail z nowościami (/api/me/digest, /api/digest/unsubscribe, /api/settings/digest). Kontrakt: docs/KONTA.md, „E-mail z nowościami”."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Path, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import access, accounts, db, digest, mail
from .notices_api import NO_MAIL

Token = Annotated[str, Path(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")]


class Subscription(BaseModel):
    model_config = ConfigDict(extra="forbid")
    every: Literal["week", "month"] | None


class DigestSettings(BaseModel):
    """Pola pominięte zostają bez zmian. `weekday`: 0 = poniedziałek."""
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool = False
    weekday: StrictInt = Field(4, ge=0, le=6)
    hour: StrictInt = Field(17, ge=0, le=23)
    count: StrictInt = Field(8, ge=digest.COUNT_MIN, le=digest.COUNT_MAX)
    intro: str = Field("", max_length=digest.INTRO_MAX * 2)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, require_user  # main importuje ten moduł

    app.state.digest = digest.DigestService(app.state.settings.db_path)

    def private(body) -> JSONResponse:
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    def mine(conn, user) -> JSONResponse:
        every, cfg = digest.every_of(conn, user["id"]), digest.config(conn)
        on = digest.offered(conn)
        return private({"offered": on, "every": every, "next": digest.next_slot(cfg, every, access.now()).isoformat(timespec="minutes") if on and every else None})

    @app.get("/api/me/digest")
    def get_mine(user=Depends(require_user), conn=Depends(get_conn)):
        return mine(conn, user)

    @app.put("/api/me/digest")
    def put_mine(body: Subscription, user=Depends(require_user), conn=Depends(get_conn)):
        try:
            digest.subscribe(conn, user["id"], body.every)
        except digest.Off:
            raise HTTPException(409, "Administrator wyłączył e-maile z nowościami. Odśwież stronę")
        return mine(conn, user)

    # Skanery poczty same otwierają linki, więc GET tylko pokazuje stronę z przyciskiem, a wypisuje dopiero POST (RFC 8058, bez logowania).
    @app.get("/api/digest/unsubscribe/{token}")
    def unsubscribe_page(token: Token):
        return RedirectResponse(f"../../../#/unsubscribe/{token}", 303, headers={"Cache-Control": "no-store"})

    @app.post("/api/digest/unsubscribe/{token}", status_code=204)
    def unsubscribe(token: Token, conn=Depends(get_conn)):
        if not digest.unsubscribe(conn, token):
            raise HTTPException(404, "Ten link już nie działa. Wypiszesz się po zalogowaniu: Moja muzyka, Konto, Powiadomienia.")
        return Response(status_code=204)

    def out(conn) -> JSONResponse:
        cfg, now = digest.config(conn), access.now()
        on = digest.offered(conn)
        return private({**{k: cfg[k] for k in digest.DEFAULTS if k != "since"}, "mail": mail.enabled(conn), "subscribers": digest.subscribers(conn), "state": digest.state(conn),
                        "next": {k: digest.next_slot(cfg, k, now).isoformat(timespec="minutes") for k in digest.EVERY} if on else None})

    @app.get("/api/settings/digest", dependencies=[Depends(require_admin)])
    def get_digest(conn=Depends(get_conn)):
        return out(conn)

    @app.put("/api/settings/digest", dependencies=[Depends(require_admin)])
    def put_digest(body: DigestSettings, conn=Depends(get_conn)):
        changes = body.model_dump(exclude_unset=True)
        if "intro" in changes:
            lines = [accounts.clean(line) for line in changes["intro"].strip().splitlines()]
            if None in lines:
                raise HTTPException(422, "Wstęp ma niedozwolone znaki")
            changes["intro"] = "\n".join(lines)
            if len(changes["intro"]) > digest.INTRO_MAX:
                raise HTTPException(422, f"Wstęp może mieć najwyżej {digest.INTRO_MAX} znaków")
        if changes.get("enabled") and not mail.enabled(conn):
            raise HTTPException(409, NO_MAIL)
        digest.save_config(conn, changes)
        return out(conn)

    @app.get("/api/settings/digest/preview", dependencies=[Depends(require_admin)])
    def preview(user=Depends(require_user), conn=Depends(get_conn)):
        got = digest.sample(conn, user)
        return private({k: got[k] for k in ("subject", "text", "html", "recent", "empty")})

    # Zwykłe `def`: połączenie z serwerem poczty czeka w puli wątków.
    @app.post("/api/settings/digest/test", dependencies=[Depends(require_admin)])
    def test_digest(user=Depends(require_user), conn=Depends(get_conn)):
        cfg = mail.config(conn)
        if not cfg["enabled"]:
            raise HTTPException(409, NO_MAIL)
        m = digest.sample(conn, user)
        if m["empty"]:
            raise HTTPException(409, "W bibliotece nie ma jeszcze utworów, więc nie ma czego wysłać")
        try:
            mail.send(cfg, user["email"], m["subject"], m["text"], mail.shop_name(conn), m["html"])  # bez nagłówków wypisania: to nie subskrypcja
        except mail.MailError as exc:
            raise HTTPException(422, str(exc))
        return {"to": user["email"]}
