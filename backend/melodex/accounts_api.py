"""Endpointy kont: /api/auth/*, /api/users, /api/settings/accounts. Kontrakt: docs/KONTA.md."""
from __future__ import annotations

import sqlite3
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import accounts, auth, db, demo_variants, mail, panel, processing, requests, social, sonic
from .text import fold

NO_USER = "Nie znaleziono konta"
LAST_ADMIN = "Musi zostać co najmniej jeden aktywny administrator"
# UI pokazuje tylko to, co serwer tu zgłosi.
FEATURES = ["list-order", "list-share", "list-import", "navidrome", "history", "profile", "follow", "recommend", "track-key", "ratings", "mail"]
RowId = Annotated[int, Path(ge=1, le=2**53)]


class Login(BaseModel):
    email: str = Field("", max_length=1000)
    password: str = Field("", max_length=auth.PASSWORD_MAX)


class Profile(BaseModel):
    email: str = Field("", max_length=1000)
    name: str = Field("", max_length=1000)
    password: str = ""


class PasswordUpdate(BaseModel):
    current_password: str = Field("", max_length=auth.PASSWORD_MAX)
    new_password: str = ""


class PasswordReset(BaseModel):
    token: str = Field("", max_length=200)
    new_password: str = ""


class UserUpdate(BaseModel):
    """Pola pominięte zostają bez zmian; innych pól konta ta droga nie zmienia."""
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "admin"] = "user"
    blocked: StrictBool = False
    can_download: StrictBool = False


class AccountSettings(BaseModel):
    """Pola pominięte zostają bez zmian."""
    registration: StrictBool = True
    comments: StrictBool = True
    requests: StrictBool = True


def user_out(u: sqlite3.Row) -> dict:
    return {"id": u["id"], "name": u["name"], "email": u["email"], "role": u["role"],
            "can_download": u["role"] == "admin" or bool(u["can_download"]), "avatar_url": accounts.avatar_url(u["id"], u["avatar"]),
            "created_at": u["created_at"]}


def register(app: FastAPI) -> None:
    from .main import (  # main importuje ten moduł
        check_new_password, client_info, client_ip, confirm_password, current_user, get_conn, has_full_access, require_admin, require_user, take_attempt)

    # Osobne liczniki: zakładanie kont i linki nie blokują logowania.
    register_limiter = app.state.register_limiter = auth.LoginLimiter(limit=10, window=600)
    reset_limiter = app.state.reset_limiter = auth.LoginLimiter(limit=10, window=60)

    def profile(body: Profile) -> tuple[str, str]:
        email, name = accounts.normalize_email(body.email), accounts.clean(body.name) or ""
        if error := accounts.profile_error(email, name):
            raise HTTPException(422, error)
        return email, name

    def with_session(request: Request, resp: Response, token: str) -> Response:
        resp.set_cookie(accounts.COOKIE, token, max_age=accounts.SESSION_TTL, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https", path="/")
        resp.delete_cookie(auth.COOKIE, path="/")
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def signed_in(request: Request, conn, user: sqlite3.Row | None, status: int) -> Response:
        token = user and accounts.open_session(conn, user, request.cookies.get(accounts.COOKIE), client_info(request))
        if not token:
            raise HTTPException(401, "Konto właśnie się zmieniło. Zaloguj się ponownie.")
        return with_session(request, JSONResponse(user_out(user), status_code=status), token)

    # Wszystkie endpointy to zwykłe `def`: PBKDF2 jest celowo wolne, więc liczy się w puli wątków, nie w pętli.

    @app.get("/api/auth/me")
    def me(request: Request, conn=Depends(get_conn)):
        user, setup, switches = current_user(request, conn), accounts.setup_state(conn), processing.features(conn)
        full = has_full_access(request, conn)
        # Inne wersje dema są tylko dla kont; bez kontenera separacji instrumentalu nie ma jak zrobić.
        versions = sorted(demo_variants.rights(conn, full=full, signed_in=True)) if user else []
        versions = [f for f in versions if f == "demo-keys" or app.state.stems.installed]
        return JSONResponse({
            "user": user_out(user) if user else None, "setup": setup,
            **({"news": {"followed": panel.unseen_count(conn, user["id"]), "requests": requests.news_count(conn, user["id"])}} if user else {}),
            "registration": setup is None and accounts.registration(conn), "mail": mail.enabled(conn),
            "features": FEATURES + (["comments"] if social.comments_on(conn) else []) + (["requests"] if requests.enabled(conn) else []) + (["similar"] if sonic.available(conn) else [])
            + [f for f in ("demo", "pitch") if switches[f]] + versions,
            "access": "full" if full else "demo"}, headers={"Cache-Control": "no-store"})

    @app.post("/api/auth/setup")
    def setup(request: Request, body: Profile, conn=Depends(get_conn)):
        taken = HTTPException(409, "Administrator ma już konto. Zaloguj się.")
        state = accounts.setup_state(conn)
        if state is None:
            raise taken
        email, name = profile(body)
        if state == "claim":
            hashed = confirm_password(request, conn, body.password, "Nieprawidłowe obecne hasło")
        else:
            check_new_password(body.password)
            hashed = auth.hash_password(body.password)
        user_id = accounts.create_admin(conn, email, name, hashed, claimed=state == "claim")
        if user_id is None:  # ktoś zdążył w trakcie liczenia skrótu
            raise taken
        return signed_in(request, conn, accounts.get(conn, user_id), 201)

    @app.post("/api/auth/register")
    def sign_up(request: Request, body: Profile, conn=Depends(get_conn)):
        # Przed kontem administratora nie ma komu nimi zarządzać, więc rejestracja jeszcze nie działa.
        if accounts.setup_state(conn) or not accounts.registration(conn):
            raise HTTPException(403, "Zakładanie kont jest wyłączone")
        email, name = profile(body)
        check_new_password(body.password)
        if not register_limiter.take(client_ip(request)):  # liczy się każda próba, także udana
            raise HTTPException(429, "Za dużo prób założenia konta. Spróbuj za kilka minut.")
        user_id = accounts.create(conn, email, name, body.password)
        if user_id is None:
            raise HTTPException(409, "Ten adres ma już konto")
        return signed_in(request, conn, accounts.get(conn, user_id), 201)

    @app.post("/api/auth/login")
    def login(request: Request, body: Login, conn=Depends(get_conn)):
        take_attempt(request)
        user = accounts.by_email(conn, body.email)
        if not accounts.verify(body.password, user):
            raise HTTPException(401, "Nieprawidłowy e-mail lub hasło")
        # Tylko cofamy tę próbę. Wyzerowanie licznika pozwalałoby zgadywać cudze hasło, logując się co chwilę na swoje.
        app.state.limiter.release(client_ip(request))
        if user["blocked"]:
            raise HTTPException(403, "To konto jest zablokowane")
        return signed_in(request, conn, user, 200)

    @app.post("/api/auth/logout", status_code=204)
    def logout(request: Request, conn=Depends(get_conn)):
        accounts.close_session(conn, request.cookies.get(accounts.COOKIE))
        resp = Response(status_code=204)
        resp.delete_cookie(accounts.COOKIE, path="/")
        resp.delete_cookie(auth.COOKIE, path="/")
        return resp

    @app.put("/api/auth/password", status_code=204)
    def change_password(request: Request, body: PasswordUpdate, user=Depends(require_user), conn=Depends(get_conn)):
        check_new_password(body.new_password)
        take_attempt(request)
        if not accounts.verify(body.current_password, user):
            raise HTTPException(403, "Nieprawidłowe obecne hasło")
        app.state.limiter.release(client_ip(request))
        token = accounts.change_password(conn, user, body.new_password, client_info(request))
        if token is None:
            raise HTTPException(403, "Hasło zostało właśnie zmienione w innym miejscu")
        return with_session(request, Response(status_code=204), token)

    @app.post("/api/auth/reset", status_code=204)
    def reset(request: Request, body: PasswordReset, conn=Depends(get_conn)):
        check_new_password(body.new_password)
        if not reset_limiter.take(client_ip(request)):
            raise HTTPException(429, "Za dużo nieudanych prób. Spróbuj za minutę.")
        if not accounts.use_reset(conn, body.token, body.new_password):
            raise HTTPException(404, "Link jest nieprawidłowy albo wygasł")
        reset_limiter.release(client_ip(request))
        return Response(status_code=204)

    # --- administrator ----------------------------------------------------------------

    def admin_out(u: sqlite3.Row) -> dict:
        return {**user_out(u), "blocked": bool(u["blocked"])}

    @app.get("/api/users", dependencies=[Depends(require_admin)])
    def users(q: str = Query("", max_length=200), limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
              conn=Depends(get_conn)):
        found = conn.execute("SELECT * FROM users ORDER BY id").fetchall()
        if words := fold(q).split():  # jak w katalogu: bez polskich znaków i wielkości liter
            found = [u for u in found if all(w in f"{fold(u['name'])} {u['email']}" for w in words)]
        return {"total": len(found), "items": [admin_out(u) for u in found[offset:offset + limit]]}

    @app.patch("/api/users/{user_id}", dependencies=[Depends(require_admin)])
    def update_user(user_id: RowId, body: UserUpdate, conn=Depends(get_conn)):
        try:
            user = accounts.update(conn, user_id, body.model_dump(exclude_unset=True))
        except accounts.LastAdmin:
            raise HTTPException(409, LAST_ADMIN)
        if user is None:
            raise HTTPException(404, NO_USER)
        return admin_out(user)

    @app.delete("/api/users/{user_id}", status_code=204, dependencies=[Depends(require_admin)])
    def delete_user(user_id: RowId, conn=Depends(get_conn)):
        try:
            if not accounts.delete(conn, user_id):
                raise HTTPException(404, NO_USER)
        except accounts.LastAdmin:
            raise HTTPException(409, LAST_ADMIN)
        return Response(status_code=204)

    @app.post("/api/users/{user_id}/reset-link", dependencies=[Depends(require_admin)])
    def reset_link(user_id: RowId, conn=Depends(get_conn)):
        if accounts.get(conn, user_id) is None:
            raise HTTPException(404, NO_USER)
        token, expires_at = accounts.make_reset(conn, user_id)
        return JSONResponse({"token": token, "path": f"#/reset/{token}", "expires_at": accounts.iso(expires_at)},
                            headers={"Cache-Control": "no-store"})

    def account_settings(conn) -> dict:
        return {"registration": accounts.registration(conn), "comments": social.comments_on(conn), "requests": requests.enabled(conn)}

    @app.get("/api/settings/accounts", dependencies=[Depends(require_admin)])
    def get_account_settings(conn=Depends(get_conn)):
        return account_settings(conn)

    @app.put("/api/settings/accounts", dependencies=[Depends(require_admin)])
    def put_account_settings(body: AccountSettings, conn=Depends(get_conn)):
        with db.transaction(conn):
            db.set_setting(conn, "accounts", {**account_settings(conn), **body.model_dump(exclude_unset=True)})
        return account_settings(conn)
