"""Własne konto: nazwa, e-mail, avatar, urządzenia, usunięcie (/api/me, /api/users/{id}/avatar). Kontrakt: docs/KONTA.md."""
from __future__ import annotations

import io
import sqlite3
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response
from PIL import Image, ImageOps
from pydantic import BaseModel, Field, StrictBool
from starlette.concurrency import run_in_threadpool

from . import accounts, auth, content, data_export, db, mail
from .accounts_api import user_out
from .content_api import Kind

RowId = Annotated[int, Path(ge=1, le=2**53)]
AVATAR_BYTES, AVATAR_PIXELS, AVATAR_SIDE = 512 * 1024, 16_000_000, 256
# Składanie pliku czyta całe konto, więc nie może być sposobem na zajęcie serwera.
EXPORTS, EXPORT_WINDOW = 5, 600
CHANGED = "Konto właśnie się zmieniło. Zaloguj się ponownie."


class MeUpdate(BaseModel):
    """Pola pominięte zostają bez zmian. `clean`: odtwarzaj bez niepożądanych treści; `clean_kinds`: których, zawsze razem z `clean`."""
    name: str | None = Field(None, max_length=1000)
    clean: StrictBool | None = None
    clean_kinds: list[Kind] | None = Field(None, min_length=1, max_length=20)


class EmailUpdate(BaseModel):
    email: str = Field("", max_length=1000)
    password: str = Field("", max_length=auth.PASSWORD_MAX)


class Confirm(BaseModel):
    password: str = Field("", max_length=auth.PASSWORD_MAX)


def make_avatar(raw: bytes) -> bytes | None:
    """Kwadrat WebP zapisany od nowa: bez położenia GPS ze zdjęcia i bez niczego, co udaje obraz. None dla innego pliku."""
    try:
        with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as im:
            if im.width * im.height > AVATAR_PIXELS:  # mały plik może rozwinąć się w ogromny obraz
                return None
            im = ImageOps.exif_transpose(im).convert("RGBA")
        im = ImageOps.fit(im, (AVATAR_SIDE, AVATAR_SIDE), Image.LANCZOS)
        out = io.BytesIO()
        im.save(out, "WEBP", quality=85)
        return out.getvalue()
    except Exception:  # Pillow zgłasza przy uszkodzonych plikach bardzo różne wyjątki
        return None


def register(app: FastAPI) -> None:
    from .main import confirm_own_password, get_conn, require_user  # main importuje ten moduł

    export_limiter = app.state.export_limiter = auth.LoginLimiter(limit=EXPORTS, window=EXPORT_WINDOW)

    @app.patch("/api/me")
    def update_me(body: MeUpdate, user=Depends(require_user), conn=Depends(get_conn)):
        if body.clean_kinds and body.clean is None:         # wyłączone ustawienie nie pamięta rodzajów, a włączać go po cichu nie wolno
            raise HTTPException(422, "Podaj też, czy odtwarzać bez tych treści (`clean`)")
        name = user["name"] if body.name is None and body.clean is not None else accounts.clean(body.name or "") or ""
        if error := accounts.profile_error(user["email"], name):
            raise HTTPException(422, error)
        if body.clean is not None:      # w kolumnie są rodzaje (bity); 0 = wyłączone
            wanted = content.mask(body.clean_kinds) if body.clean_kinds else user["clean"] or content.rules.ALL
            conn.execute("UPDATE users SET clean = ? WHERE id = ?", (0 if body.clean is False else wanted, user["id"]))
        return saved(accounts.rename(conn, user["id"], name))

    def saved(user: sqlite3.Row | None) -> dict:
        if user is None:  # usunięte w tej samej chwili
            raise HTTPException(401, CHANGED)
        return user_out(user)

    @app.put("/api/me/email")
    def change_email(request: Request, body: EmailUpdate, user=Depends(require_user), conn=Depends(get_conn)):
        email = accounts.normalize_email(body.email)
        if error := accounts.profile_error(email, user["name"]):
            raise HTTPException(422, error)
        confirm_own_password(request, user, body.password)
        try:
            return saved(accounts.change_email(conn, user, email))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Ten adres ma już konto")

    @app.get("/api/me/export")
    def export_me(user=Depends(require_user), conn=Depends(get_conn)):
        """Wszystko, co sklep ma o tym koncie, w jednym pliku ZIP."""
        if not data_export.enabled(conn):
            raise HTTPException(403, "Pobieranie danych jest wyłączone. Napisz do obsługi sklepu.")
        if not export_limiter.take(str(user["id"])):
            raise HTTPException(429, "Ten plik został właśnie przygotowany kilka razy. Spróbuj za kilka minut.")
        return Response(data_export.build(conn, user, mail.shop_name(conn)), media_type="application/zip",
                        headers={"Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="{data_export.filename(user)}"'})

    @app.delete("/api/me", status_code=204)
    def delete_me(request: Request, body: Confirm, user=Depends(require_user), conn=Depends(get_conn)):
        confirm_own_password(request, user, body.password)
        try:
            if not accounts.delete(conn, user["id"], verified=user):
                raise HTTPException(401, CHANGED)
        except accounts.LastAdmin:
            raise HTTPException(409, accounts.LAST_ADMIN)
        resp = Response(status_code=204)
        resp.delete_cookie(accounts.COOKIE, path="/")
        return resp

    # --- avatar -------------------------------------------------------------------

    @app.put("/api/me/avatar")
    async def put_avatar(request: Request, user=Depends(require_user)):
        raw = bytearray()
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > AVATAR_BYTES:
                raise HTTPException(413, f"Obraz może mieć najwyżej {AVATAR_BYTES // 1024} KB")
        return await run_in_threadpool(store_avatar, user["id"], bytes(raw))

    def store_avatar(user_id: int, raw: bytes) -> dict:
        data = make_avatar(raw)
        if data is None:
            raise HTTPException(422, "Wybierz obraz JPEG, PNG albo WebP")
        with db.closing(db.connect(app.state.settings.db_path)) as conn:
            return saved(accounts.set_avatar(conn, user_id, data))

    @app.delete("/api/me/avatar")
    def delete_avatar(user=Depends(require_user), conn=Depends(get_conn)):
        return saved(accounts.set_avatar(conn, user["id"], None))

    @app.get("/api/users/{user_id}/avatar")
    def get_avatar(user_id: RowId, v: str = Query("", max_length=40), conn=Depends(get_conn)):
        row = conn.execute("SELECT a.data, u.avatar FROM avatars a JOIN users u ON u.id = a.user_id WHERE u.id = ?", (user_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Brak avatara")
        cache = "public, max-age=31536000, immutable" if v == row["avatar"] else "no-cache"
        return Response(row["data"], media_type="image/webp", headers={"Cache-Control": cache, "X-Content-Type-Options": "nosniff"})

    # --- urządzenia -----------------------------------------------------------------

    @app.get("/api/me/sessions")
    def get_sessions(request: Request, user=Depends(require_user), conn=Depends(get_conn)):
        return {"items": accounts.sessions(conn, user["id"], request.cookies.get(accounts.COOKIE))}

    @app.delete("/api/me/sessions/{session_id}", status_code=204)
    def close_session(session_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        accounts.close_own_session(conn, user["id"], session_id)
        return Response(status_code=204)

    @app.delete("/api/me/sessions", status_code=204)
    def close_others(request: Request, user=Depends(require_user), conn=Depends(get_conn)):
        accounts.close_other_sessions(conn, user["id"], request.cookies.get(accounts.COOKIE))
        return Response(status_code=204)
