"""Statystyki w czasie dla administratora (/api/settings/trends). Kontrakt: docs/API.md, „Statystyki w czasie”."""
from __future__ import annotations

import csv
import io
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool

from . import db, trends
from .quality_api import cell

URL = "/api/settings/trends"
Period = Annotated[str, Query(pattern=r"^(7|30|90|12m|20\d\d-(0[1-9]|1[0-2]))$")]   # liczba dni, dwanaście miesięcy albo wybrany miesiąc


class TrendSettings(BaseModel):
    """Pola pominięte zostają bez zmian. `keep_months`: null = bez końca."""
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool = True
    keep_months: Literal[12, 24, 60] | None = None


def register(app: FastAPI) -> None:
    from .main import content_disposition, get_conn, require_admin  # main importuje ten moduł

    admin = [Depends(require_admin)]

    def private(content: dict) -> JSONResponse:
        return JSONResponse(content, headers={"Cache-Control": "no-store"})

    def started(period: Period = "30") -> str:
        if period not in trends.PERIODS and period > trends.today().isoformat()[:7]:
            raise HTTPException(422, "Ten miesiąc jeszcze się nie zaczął")
        return period

    @app.get(URL, dependencies=admin)
    def get_trends(period: str = Depends(started), conn=Depends(get_conn)):
        return private(trends.report(conn, period))

    @app.get(f"{URL}/csv", dependencies=admin)
    def export(kind: Literal["days", "tracks"], period: str = Depends(started), conn=Depends(get_conn)):
        if kind == "days":
            keys = trends.KINDS + trends.ACCOUNTS
            table = [["Dzień", "Odsłuchy", "W tym dema", "Pobrania", "Nowe konta", "Aktywne konta"]]
            table += [[day, *(values.get(k) for k in keys)] for day, values in trends.days(conn, period)]
        else:
            table = [["Wykonawca", "Tytuł", "Odsłuchy", "W tym dema", "Pobrania"]]
            table += [[t["artist"], t["title"], t["plays"], t["demos"], t["downloads"]] for t in trends.tracks(conn, period, "plays")]
        out = io.StringIO()
        csv.writer(out, delimiter=";", quoting=csv.QUOTE_ALL).writerows([cell(v) for v in row] for row in table)
        name = f"melodex-statystyki-{'dni' if kind == 'days' else 'utwory'}-{period}.csv"
        return Response(("\ufeff" + out.getvalue()).encode("utf-8", "replace"), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": content_disposition(name), "Cache-Control": "no-store"})

    @app.get(f"{URL}/settings", dependencies=admin)
    def get_settings(conn=Depends(get_conn)):
        return private(trends.settings(conn))

    @app.put(f"{URL}/settings", dependencies=admin)
    def put_settings(body: TrendSettings, conn=Depends(get_conn)):
        with db.transaction(conn):
            db.set_setting(conn, "trends", {**trends.settings(conn), **body.model_dump(exclude_unset=True)})
        trends.tick(conn)  # krótszy czas trzymania działa od razu
        return private(trends.settings(conn))
