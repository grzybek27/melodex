"""Pierwsze kroki: krótka lista rzeczy do ustawienia w nowym sklepie, na górze Pulpitu. Kontrakt: docs/API.md, „Pierwsze kroki”.

Co jest zrobione, wynika z prawdziwego stanu sklepu. W bazie (tabela `settings`, klucz „first_steps”) jest tylko to, czy lista jest włączona,
co pominięto i czy administrator zdecydował, kto może słuchać. Brak wpisu = sklep działał, zanim powstała ta funkcja, więc listy nie ma.
"""
from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import access, brand, db, mail

URL, KEY = "/api/settings/first-steps", "first_steps"
STEPS = ("music", "brand", "mail", "access")


class Change(BaseModel):
    """Pola pominięte zostają bez zmian. `access`: kto może słuchać, zostaje tak, jak jest."""
    model_config = ConfigDict(extra="forbid")
    on: StrictBool = False
    skipped: list[Literal["music", "brand", "mail", "access"]] = Field([], max_length=len(STEPS))
    access: StrictBool = False


def _saved(conn: sqlite3.Connection) -> dict:
    return {"on": False, "skipped": [], "access": False, **(db.get_setting(conn, KEY) or {})}


def start(conn: sqlite3.Connection) -> None:
    """Nowy sklep: lista włącza się razem z pierwszym kontem administratora."""
    db.set_setting(conn, KEY, {**_saved(conn), "on": True})


def access_chosen(conn: sqlite3.Connection) -> None:
    """Administrator zapisał, od czego zaczynają nowe konta."""
    db.set_setting(conn, KEY, {**_saved(conn), "access": True})


def look(conn: sqlite3.Connection, app: FastAPI) -> dict:
    """Stan listy. `on` jest prawdą, dopóki lista ma coś do pokazania."""
    saved, shop = _saved(conn), brand.load(conn, app.state.settings.data_dir)
    tracks, scanning = conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0], app.state.scanner.state.running
    done = {"music": tracks > 0 or scanning, "mail": mail.enabled(conn), "access": saved["access"],
            "brand": shop["name"] != brand.DEFAULTS["name"] or shop["logo"] is not None}
    steps = [{"id": s, "state": "done" if done[s] else "skipped" if s in saved["skipped"] else "todo"} for s in STEPS]
    left = any(x["state"] == "todo" for x in steps)
    if saved["on"] and not left and (tracks or not scanning):  # pierwszy skan może jeszcze niczego nie znaleźć
        # Koniec na dobre: wyłączenie poczty po roku nie może przywrócić listy dla nowych sklepów.
        db.set_setting(conn, KEY, {**saved, "on": False})
    return {"on": saved["on"] and left, "steps": steps, "tracks": tracks, "full": bool(access.new_account(conn)["can_download"])}


def update(conn: sqlite3.Connection, changes: dict) -> None:
    with db.transaction(conn):
        saved = _saved(conn)
        if changes.get("on") and not saved["on"]:
            saved["skipped"] = []  # przywrócona lista pokazuje też pominięte kroki
        db.set_setting(conn, KEY, {**saved, **changes})


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    def out(conn) -> JSONResponse:
        return JSONResponse(look(conn, app), headers={"Cache-Control": "no-store"})

    @app.get(URL, dependencies=[Depends(require_admin)])
    def get_first_steps(conn=Depends(get_conn)):
        return out(conn)

    @app.put(URL, dependencies=[Depends(require_admin)])
    def put_first_steps(body: Change, conn=Depends(get_conn)):
        update(conn, body.model_dump(exclude_unset=True))
        return out(conn)
