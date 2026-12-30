"""Podgląd sklepu oczami klienta (tylko administrator). Kontrakt: docs/API.md, „Podgląd jako klient”.

Administrator wybiera rodzaj klienta, nie osobę: gościa, konto z samym demem, konto z pełnym dostępem albo członka grupy. Wybór zapisuje się
przy jego sesji, więc obejmuje też dźwięk, okładki i pobieranie. Od tej chwili main.current_user oddaje zmyślone konto, którego nie ma w bazie.
Nie ma ono list, historii ani ulubionych, a cudzych administrator tędy nie zobaczy.

W podglądzie nic się nie zapisuje: pilnuje tego access.guard, który woła `refuse` przed każdym żądaniem zmieniającym dane.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from . import accounts, db, groups

NOBODY = -1   # numer zmyślonego konta; żadne prawdziwe go nie ma
KINDS = ("guest", "demo", "full", "group")
READS = frozenset({"GET", "HEAD", "OPTIONS"})
# Zlecenia bez śladu na koncie (gotowy plik służy wszystkim) i wyjście z podglądu.
WORKS = frozenset({
    ("PUT", "/api/preview"), ("DELETE", "/api/preview"), ("POST", "/api/auth/logout"), ("POST", "/api/admin/logout"),
    ("POST", "/api/tracks/{track_id}/demo"), ("POST", "/api/tracks/{track_id}/pitch"), ("POST", "/api/tracks/{track_id}/stems"), ("POST", "/api/tracks/{track_id}/instruments"),
    ("POST", "/api/tracks/{track_id}/arranged"), ("POST", "/api/tracks/{track_id}/retimed"),
    ("POST", "/api/tracks/{track_id}/mixes"), ("POST", "/api/tracks/{track_id}/clean"), ("POST", "/api/download/zip"),
    ("POST", "/api/lists/match"), ("POST", "/api/lists/paste"), ("POST", "/api/lists/{list_id}/smart-order"), ("POST", "/api/live-lists/preview"),
})
# Strona wysyła to sama, bez kliknięcia, więc odmowa byłaby niezrozumiałym błędem. Odpowiedź jest zwykła, ale nic się nie liczy.
QUIET = frozenset({
    ("POST", "/api/tracks/{track_id}/play"), ("POST", "/api/me/listened"), ("POST", "/api/search/missing"),
    ("POST", "/api/me/following/seen"), ("POST", "/api/me/watches/seen"), ("POST", "/api/me/requests/seen"),
})
REFUSED = "To tylko podgląd, więc nic się nie zapisuje. Zakończ podgląd, żeby coś zmienić."


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["guest", "demo", "full", "group"]
    group_id: int | None = None


def chosen(user: sqlite3.Row | None) -> dict | None:
    """Wybór zapisany przy sesji `user` (wiersz z accounts.session_user). Odebranie roli administratora kończy podgląd."""
    return json.loads(user["preview"]) if user is not None and user["role"] == "admin" and user["preview"] else None


def account(conn: sqlite3.Connection, choice: dict) -> sqlite3.Row | None:
    """Zmyślone konto o kolumnach tabeli `users`; None = gość. Grupa, której już nie ma, zostawia konto bez grupy i z samym demem."""
    if choice["kind"] == "guest":
        return None
    values = {"id": NOBODY, "email": "klient@example.com", "name": "Przykładowy klient", "password_hash": "", "created_at": accounts.utcnow(), "history_on": 0,
              "can_download": int(choice["kind"] == "full"), **((groups.join(conn, choice["group_id"]) or {}) if choice["kind"] == "group" else {})}
    columns = conn.execute("PRAGMA main.table_info(users)").fetchall()
    # Pozostałe kolumny mają to, co na nowym koncie, więc przyszłych nie trzeba tu dopisywać.
    picked = ", ".join(f':{c["name"]} AS {c["name"]}' if c["name"] in values else f'{c["dflt_value"] or "NULL"} AS {c["name"]}' for c in columns)
    return conn.execute(f"SELECT {picked}", values).fetchone()


def shown(conn: sqlite3.Connection, user: sqlite3.Row | None) -> sqlite3.Row | None:
    """Konto, które widzi reszta aplikacji: prawdziwe albo zmyślone, gdy trwa podgląd."""
    choice = chosen(user)
    return account(conn, choice) if choice else user


def fake(user: sqlite3.Row | None) -> bool:
    return user is not None and user["id"] == NOBODY


def out(conn: sqlite3.Connection, user: sqlite3.Row | None) -> dict | None:
    choice = chosen(user)
    if choice is None:
        return None
    group = groups.get(conn, choice["group_id"]) if choice["kind"] == "group" else None
    return {"kind": choice["kind"], "group": {"id": group["id"], "name": group["name"]} if group else None}


def save(conn: sqlite3.Connection, token: str | None, choice: dict | None) -> None:
    accounts.mark_session(conn, token, choice and json.dumps(choice))


def refuse(request: Request) -> None:
    """Zatrzymuje zapis w podglądzie. 403, bo strona po nim sama sprawdza, czy zmienił się dostęp: tak dowiadują się inne otwarte karty."""
    route = (request.method, request.scope["route"].path)
    token = request.cookies.get(accounts.COOKIE)
    if request.method in READS or route in WORKS or not token:
        return
    with db.closing(db.connect(request.app.state.settings.db_path)) as conn:
        if chosen(accounts.session_user(conn, token)) is None:
            return
    raise HTTPException(204) if route in QUIET else HTTPException(403, REFUSED)


def register(app: FastAPI) -> None:
    from .groups_api import out as group_out  # ten moduł sięga do access, a access do nas
    from .main import get_conn, real_user  # main importuje ten moduł

    def admin(request: Request, conn=Depends(get_conn)) -> sqlite3.Row:
        """Prawdziwe konto: z podglądu trzeba umieć wyjść i zmienić rodzaj klienta."""
        user = real_user(request, conn)
        if user is None:
            raise HTTPException(401, "Wymagane logowanie administratora")
        if user["role"] != "admin":
            raise HTTPException(403, "Tylko administrator")
        return user

    @app.get("/api/preview", dependencies=[Depends(admin)])
    def current(request: Request, conn=Depends(get_conn)):
        """Także w trakcie podglądu, gdy zwykła lista grup jest już niedostępna."""
        return {"preview": out(conn, real_user(request, conn)), "groups": [group_out(g) for g in groups.every(conn)]}

    @app.put("/api/preview", status_code=204, dependencies=[Depends(admin)])
    def start(body: Choice, request: Request, conn=Depends(get_conn)):
        if (body.kind == "group") != (body.group_id is not None):
            raise HTTPException(422, "Wybierz grupę")
        if body.group_id is not None and groups.get(conn, body.group_id) is None:
            raise HTTPException(404, groups.GONE)
        save(conn, request.cookies.get(accounts.COOKIE), body.model_dump())

    @app.delete("/api/preview", status_code=204, dependencies=[Depends(admin)])
    def stop(request: Request, conn=Depends(get_conn)):
        save(conn, request.cookies.get(accounts.COOKIE), None)
