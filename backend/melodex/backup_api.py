"""Kopia zapasowa w Ustawieniach (/api/settings/backup). Tylko administrator; pobranie, przywrócenie i usunięcie także z hasłem."""
from __future__ import annotations

import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, StrictBool, StrictInt, field_validator
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from . import auth, backup, db, processing

URL = "/api/settings/backup"
NO_STORE = {"Cache-Control": "no-store"}
TOKEN_SECONDS = 60
RESULT_DAYS = 7   # tak długo karta przypomina wynik ostatniego przywracania


class BackupSettings(BaseModel):
    enabled: StrictBool
    at: str
    keep: StrictInt = Field(ge=1, le=backup.KEEP_MAX)

    @field_validator("at")
    @classmethod
    def _at(cls, value: str) -> str:
        if not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", value):
            raise ValueError("Godzina musi mieć postać GG:MM")
        return value


class Password(BaseModel):
    password: str = Field(max_length=auth.PASSWORD_MAX)


def register(app: FastAPI) -> None:
    from .main import confirm_password, current_user, get_conn, require_admin  # main importuje ten moduł

    S = app.state.settings
    B: backup.BackupService = app.state.backup
    tokens: dict[str, tuple[str, int, float]] = {}   # żeton -> (kopia, konto, ważny do)
    lock = threading.Lock()

    def out(conn, status: int = 200) -> JSONResponse:
        cfg, state = backup.config(conn), db.get_setting(conn, backup.STATE, {})
        at = processing.next_start({"when": "daily", "at": cfg["at"]}, B.now()) if cfg["enabled"] else None
        restore = state.get("restore")
        if restore and datetime.now(timezone.utc) - datetime.fromisoformat(restore["at"].replace("Z", "+00:00")) > timedelta(days=RESULT_DAYS):
            restore = None
        return JSONResponse({
            **cfg, "max_keep": backup.KEEP_MAX, "max_manual": backup.MANUAL_MAX, "next": at and at.strftime(processing.MINUTE),
            "busy": B.busy, "restoring": B.pending, "items": backup.items(S.data_dir), **backup.status(conn, S.data_dir),
            "restore": restore and {k: restore[k] for k in ("at", "ok", "error", "created_at")}}, status, headers=NO_STORE)

    def failure(exc: backup.BackupError) -> HTTPException:
        return HTTPException(409 if isinstance(exc, (backup.Busy, backup.Full)) else 422, str(exc))

    def confirmed(request: Request, conn, body: Password) -> None:
        confirm_password(request, conn, body.password, "Nieprawidłowe hasło")

    def existing(name: str):
        if (path := B.find(name)) is None:
            raise HTTPException(404, "Nie ma już tej kopii")
        return path

    def who(request: Request, conn) -> int:
        user = current_user(request, conn)
        return user["id"] if user else 0

    @app.get(URL, dependencies=[Depends(require_admin)])
    def get_backup(conn=Depends(get_conn)):
        return out(conn)

    @app.put(URL, dependencies=[Depends(require_admin)])
    def put_backup(body: BackupSettings, conn=Depends(get_conn)):
        B.save(conn, body.model_dump())
        return out(conn)

    @app.post(URL, dependencies=[Depends(require_admin)])
    def create_backup(conn=Depends(get_conn)):
        try:
            B.create()
        except (backup.Busy, backup.Full) as exc:
            raise failure(exc)
        except backup.BackupError as exc:
            raise HTTPException(500, str(exc))
        return out(conn, 201)

    @app.post(f"{URL}/upload", dependencies=[Depends(require_admin)])
    async def upload_backup(request: Request):
        """Surowa treść pliku. Tylko sprawdza archiwum i je odkłada; przywraca dopiero POST …/upload/restore z hasłem."""
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > backup.MAX_ARCHIVE:
            raise HTTPException(413, "Plik jest za duży")
        try:
            file, limit = await run_in_threadpool(B.upload_begin)
        except backup.BackupError as exc:
            raise failure(exc)
        except OSError as exc:
            raise HTTPException(500, backup.explain(exc))
        size, complete = 0, False
        try:
            try:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(413, "Plik jest za duży albo brakuje na niego miejsca na dysku")
                    await run_in_threadpool(file.write, chunk)
                complete = True
            finally:   # także po zerwanym połączeniu
                if not complete:
                    B.upload_end(file, False)
            manifest = await run_in_threadpool(B.upload_end, file, True)
        except backup.BackupError as exc:
            raise failure(exc)
        except OSError as exc:
            raise HTTPException(500, backup.explain(exc))
        return JSONResponse({"created_at": manifest["created_at"], "version": str(manifest.get("version"))[:20], "size": size}, headers=NO_STORE)

    @app.post(f"{URL}/{{name}}/link", dependencies=[Depends(require_admin)])
    def backup_link(name: str, request: Request, body: Password, conn=Depends(get_conn)):
        """Adres do jednego pobrania. Hasło zostaje w treści żądania, nigdy w adresie."""
        confirmed(request, conn, body)
        existing(name)
        token, now = secrets.token_urlsafe(32), time.monotonic()
        with lock:
            for old in [k for k, v in tokens.items() if v[2] < now]:
                del tokens[old]
            tokens[token] = (name, who(request, conn), now + TOKEN_SECONDS)
        return JSONResponse({"url": f"{URL}/download/{token}"}, headers=NO_STORE)

    @app.get(f"{URL}/download/{{token}}", dependencies=[Depends(require_admin)])
    def download_backup(token: str, request: Request, conn=Depends(get_conn)):
        with lock:
            name, owner, until = tokens.pop(token, ("", -1, 0.0))
        if until < time.monotonic() or owner != who(request, conn):
            raise HTTPException(404, "Ten link do pobrania już nie działa. Kliknij „Pobierz” jeszcze raz.")
        return FileResponse(existing(name), media_type="application/zip", filename=name, headers=NO_STORE)

    @app.post(f"{URL}/{{name}}/delete", dependencies=[Depends(require_admin)])
    def delete_backup(name: str, request: Request, body: Password, conn=Depends(get_conn)):
        confirmed(request, conn, body)
        try:
            if not B.delete(name):
                raise HTTPException(404, "Nie ma już tej kopii")
        except backup.BackupError as exc:
            raise failure(exc)
        return out(conn)

    @app.post(f"{URL}/{{name}}/restore", dependencies=[Depends(require_admin)])
    def restore_backup(name: str, request: Request, body: Password, conn=Depends(get_conn)):
        """202: kopia jest sprawdzona, a usługa zaraz wystartuje z nią od nowa. Potem stare sesje dają 401;
        jeśli sesja nadal działa, wrócił poprzedni stan, a powód jest w `restore`."""
        confirmed(request, conn, body)
        try:
            manifest = B.request(name)
        except FileNotFoundError:
            raise HTTPException(404, "Nie ma już tej kopii")
        except backup.BackupError as exc:
            raise failure(exc)
        except OSError as exc:
            raise HTTPException(500, backup.explain(exc))
        return JSONResponse({"created_at": manifest["created_at"]}, 202, headers=NO_STORE, background=BackgroundTask(B.restart_soon))
