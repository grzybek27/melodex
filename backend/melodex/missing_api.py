"""Wyszukiwania bez wyników: zgłoszenie ze strony (/api/search/missing) i zestawienie dla administratora (/api/settings/missing).

Kontrakt: docs/API.md, „Czego szukają klienci”. Fraza jest zawsze w treści żądania, nigdy w adresie, żeby nie trafiła do dzienników serwera obok IP.
"""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import auth, missing

URL = "/api/settings/missing"
PER_HOUR = 40       # zgłoszeń z jednego adresu; licznik jest tylko w pamięci i nie zna fraz


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Searched(Strict):
    q: str = Field(max_length=500)


class Phrase(Strict):
    phrase: str = Field(min_length=1, max_length=500)


class Switch(Strict):
    enabled: StrictBool


def register(app: FastAPI) -> None:
    from .main import client_ip, get_conn, is_admin, require_admin  # main importuje ten moduł

    admin = [Depends(require_admin)]
    limiter = auth.LoginLimiter(PER_HOUR, 3600)

    @app.post("/api/search/missing", status_code=204)
    def searched(request: Request, body: Searched, conn=Depends(get_conn)):
        """Zawsze 204: strona nic z tym nie robi, a odpowiedź nie zdradza, co zapisano."""
        if limiter.take(client_ip(request)) and not is_admin(request, conn):
            missing.record(conn, body.q)
        return Response(status_code=204)

    @app.get(URL, dependencies=admin)
    def get_missing(period: Literal["7", "30", "90", "365"] = "30", limit: int = Query(25, ge=1, le=100),
                    offset: Annotated[int, Query(ge=0, le=missing.ROWS_MAX)] = 0, conn=Depends(get_conn)):
        total, items = missing.page(conn, period, limit, offset)
        return JSONResponse({"enabled": missing.enabled(conn), "period": period, "total": total, "items": items}, headers={"Cache-Control": "no-store"})

    @app.put(URL, dependencies=admin)
    def put_missing(body: Switch, conn=Depends(get_conn)):
        missing.set_enabled(conn, body.enabled)
        return JSONResponse({"enabled": body.enabled}, headers={"Cache-Control": "no-store"})

    @app.post(f"{URL}/delete", dependencies=admin, status_code=204)
    def delete_one(body: Phrase, conn=Depends(get_conn)):
        missing.delete(conn, body.phrase)
        return Response(status_code=204)

    @app.delete(URL, dependencies=admin, status_code=204)
    def delete_all(conn=Depends(get_conn)):
        missing.delete(conn, None)
        return Response(status_code=204)
