"""Endpointy kont: /api/auth/*, /api/settings/accounts. Zarządzanie kontami: users_api.py. Kontrakt: docs/KONTA.md."""
from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import (access, accounts, auth, consents, content, data_export, db, demo_variants, digest, filewrites, first_steps, groups, helpers, home, inbox, joining, link_preview, list_trash, live_lists, mail, missing, pages,
               panel, prefs, preview, processing, reports, requests, social, sonic, support, uploads, watches)
from .consents_api import Accepted, pairs

# UI pokazuje tylko to, co serwer tu zgłosi.
FEATURES = ["list-order", "list-share", "list-import", "navidrome", "history", "profile", "follow", "recommend", "track-key", "ratings", "mail"]


class Login(BaseModel):
    email: str = Field("", max_length=1000)
    password: str = Field("", max_length=auth.PASSWORD_MAX)


class Profile(BaseModel):
    email: str = Field("", max_length=1000)
    name: str = Field("", max_length=1000)
    password: str = ""


class SignUp(Profile):
    """`accepted`: strony, na które trzeba się zgodzić, z numerem przeczytanej wersji (consents.py)."""
    accepted: list[Accepted] = Field([], max_length=pages.MAX_PAGES)


class PasswordUpdate(BaseModel):
    current_password: str = Field("", max_length=auth.PASSWORD_MAX)
    new_password: str = ""


class PasswordReset(BaseModel):
    token: str = Field("", max_length=200)
    new_password: str = ""


class DownloadLimit(BaseModel):
    """Ile plików konto może pobrać w dniu albo miesiącu kalendarzowym."""
    model_config = ConfigDict(extra="forbid")
    count: StrictInt = Field(ge=1, le=100_000)
    period: Literal["day", "month"]


class NewAccess(BaseModel):
    """Od czego zaczyna nowe konto. `days`: ile dni po dniu założenia trwa pełny dostęp, null = bez końca."""
    model_config = ConfigDict(extra="forbid")
    can_download: StrictBool = False
    days: StrictInt | None = Field(None, ge=1, le=3650)
    download_limit: DownloadLimit | None = None
    group_id: StrictInt | None = Field(None, ge=1, le=2**53)  # wtedy obowiązują zasady grupy, a reszta pól się nie liczy


class AccountSettings(BaseModel):
    """Pola pominięte zostają bez zmian."""
    registration: StrictBool = True
    comments: StrictBool = True
    requests: StrictBool = True
    request_links: StrictBool = True
    data_export: StrictBool = True
    new_access: NewAccess = NewAccess()


def user_out(u: sqlite3.Row) -> dict:
    """`can_download` mówi, jak jest teraz: po terminie jest false, a `access_until` zostaje i pokazuje, kiedy dostęp się skończył."""
    return {"id": u["id"], "name": u["name"], "email": u["email"], "role": u["role"],
            "can_download": access.full(u), "access_until": None if u["role"] == "admin" else u["access_until"],
            "download_limit": access.limit_of(u), "avatar_url": accounts.avatar_url(u["id"], u["avatar"]),
            "helper": helpers.is_helper(u), "created_at": u["created_at"], "clean": bool(u["clean"]), "clean_kinds": content.names(u["clean"]) or list(content.rules.KINDS)}


def register(app: FastAPI) -> None:
    from .main import (  # main importuje ten moduł
        check_new_password, client_info, client_ip, confirm_password, current_user, get_conn, has_full_access, is_admin, real_user, require_admin, require_user, take_attempt)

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
        # Gość włącza i wyłącza odsłuch bez niepożądanych treści tylko w sekcji na stronie utworu; gdy jest ukryta, dawny wybór nie może go już wiązać.
        listener = [f for f in processing.LISTENER if (f != "clean" or user or "clean" in home.track_sections(conn)) and (f != "voice" or switches["pitch"]) and (f != "loops" or user and (switches["tempo"] or user["role"] == "admin")) and (f != "retempo" or switches["tempo"] or user and user["role"] == "admin") and (f != "smart_order" or switches["pitch"] or switches["bpm"]) and (f not in ("tv", "duet") or switches["karaoke"] or user and user["role"] == "admin")]
        return JSONResponse({
            "user": user_out(user) if user else None, "setup": setup,
            **({"news": {"followed": panel.unseen_count(conn, user["id"]), "watched": watches.unseen_count(conn, user["id"]), "requests": requests.news_count(conn, user["id"]), "support": support.news_count(conn, user["id"])}, "prefs": prefs.look(conn, user["id"])} if user else {}),
            **({"inbox": bell} if (bell := inbox.badge(conn, user) if user else None) else {}),
            **({"quota": access.quota(conn, user), "group": groups.shown_name(conn, user), "access_request": joining.mine(conn, user)} if user else {}),
            **({"preview": shown} if (shown := preview.out(conn, real_user(request, conn))) else {}),
            **({"consents_due": waiting} if (waiting := consents.due(conn, user) if user else []) else {}),
            **({"desk": desk} if (desk := helpers.desk(conn, user)) else {}),
            **({"server_alert": request.app.state.status.alert(conn)} if user and user["role"] == "admin" else {}),
            "registration": setup is None and accounts.registration(conn), "mail": mail.enabled(conn),
            "features": FEATURES + (["prefs"] if any(prefs.options(conn).values()) else []) + (["inbox"] if inbox.offered(conn) else []) + (["digest"] if digest.offered(conn) else []) + (["live-lists"] if live_lists.settings(conn)["on"] else []) + ([list_trash.FEATURE] if list_trash.enabled(conn) else []) + (["watches"] if watches.settings(conn)["on"] else []) + (["comments"] if social.comments_on(conn) else []) + (["requests"] + (["request-links"] if requests.links_on(conn) else []) if requests.enabled(conn) else []) + (["similar"] if sonic.available(conn) else [])
            + link_preview.features(conn)
            + [f for f in ("demo", "pitch", "bpm") if switches[f]] + (["content"] if switches["content"] or is_admin(request, conn) else []) + [f for f in listener if (f in processing.EVERYONE or (user if f in processing.ANY_ACCOUNT else full)) and (switches[f] or is_admin(request, conn))] + (["instruments"] if full and switches["instruments"] else []) + versions + joining.features(conn, user) + support.features(conn, user) + data_export.features(conn, user) + reports.features(conn, user) + missing.features(conn, is_admin(request, conn)) + uploads.features(conn, is_admin(request, conn)) + filewrites.features(conn, is_admin(request, conn)),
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
        if state == "new":
            first_steps.start(conn)
        return signed_in(request, conn, accounts.get(conn, user_id), 201)

    @app.post("/api/auth/register")
    def sign_up(request: Request, body: SignUp, conn=Depends(get_conn)):
        # Przed kontem administratora nie ma komu nimi zarządzać, więc rejestracja jeszcze nie działa.
        if accounts.setup_state(conn) or not accounts.registration(conn):
            raise HTTPException(403, "Zakładanie kont jest wyłączone")
        email, name = profile(body)
        check_new_password(body.password)
        if not register_limiter.take(client_ip(request)):  # liczy się każda próba, także udana
            raise HTTPException(429, "Za dużo prób założenia konta. Spróbuj za kilka minut.")
        try:
            user_id = accounts.create(conn, email, name, body.password, access.new_account(conn), pairs(body.accepted))
        except consents.Missing:
            raise HTTPException(422, consents.CHANGED if body.accepted else "Aby założyć konto, zaakceptuj wymagane dokumenty")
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

    def account_settings(conn) -> dict:
        return {"registration": accounts.registration(conn), "comments": social.comments_on(conn), "requests": requests.enabled(conn), "request_links": requests.links_on(conn), "data_export": data_export.enabled(conn),
                "new_access": {**access.NEW_ACCOUNT, **db.get_setting(conn, "accounts", {}).get("new_access", {})}}

    @app.get("/api/settings/accounts", dependencies=[Depends(require_admin)])
    def get_account_settings(conn=Depends(get_conn)):
        return account_settings(conn)

    @app.put("/api/settings/accounts", dependencies=[Depends(require_admin)])
    def put_account_settings(body: AccountSettings, conn=Depends(get_conn)):
        with db.transaction(conn):
            if (group_id := body.new_access.group_id) and groups.get(conn, group_id) is None:
                raise HTTPException(422, groups.GONE)
            db.set_setting(conn, "accounts", {**account_settings(conn), **body.model_dump(exclude_unset=True)})
            if "new_access" in body.model_fields_set:
                first_steps.access_chosen(conn)
        return account_settings(conn)
