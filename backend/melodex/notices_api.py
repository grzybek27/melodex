"""Powiadomienia o problemach z serwerem (/api/settings/notices). Tylko administrator. Kontrakt: docs/API.md."""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool

from . import accounts, db, mail, notices

NO_MAIL = "Najpierw włącz pocztę w Ustawieniach, w kategorii Konto"


class NoticeSettings(BaseModel):
    """Pola pominięte zostają bez zmian; pusta lista adresów = wszyscy administratorzy."""
    enabled: StrictBool = False
    recipients: list[str] = Field([], max_length=notices.MAX_RECIPIENTS)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    app.state.notices = notices.NoticeService(app.state.settings.db_path, app.state.status)

    def out(conn) -> JSONResponse:
        return JSONResponse({**notices.config(conn), "admins": notices.admins(conn), "mail": mail.enabled(conn)}, headers={"Cache-Control": "no-store"})

    @app.get("/api/settings/notices", dependencies=[Depends(require_admin)])
    def get_notices(conn=Depends(get_conn)):
        return out(conn)

    @app.put("/api/settings/notices", dependencies=[Depends(require_admin)])
    def put_notices(body: NoticeSettings, conn=Depends(get_conn)):
        changes = body.model_dump(exclude_unset=True)
        if "recipients" in changes:
            changes["recipients"] = list(dict.fromkeys(accounts.normalize_email(a) for a in body.recipients))
            for address in changes["recipients"]:
                if error := accounts.profile_error(address, "x"):
                    raise HTTPException(422, f"{error}: {address[:80]}")
        if changes.get("enabled") and not mail.enabled(conn):
            raise HTTPException(409, NO_MAIL)
        with db.transaction(conn):
            db.set_setting(conn, notices.SETTING, {**notices.config(conn), **changes})
        return out(conn)

    # Zwykłe `def`: połączenie z serwerem poczty czeka w puli wątków.
    @app.post("/api/settings/notices/test", dependencies=[Depends(require_admin)])
    def test_notices(conn=Depends(get_conn)):
        cfg, to = mail.config(conn), notices.recipients(conn)
        if not cfg["enabled"]:
            raise HTTPException(409, NO_MAIL)
        failed = notices.send(cfg, to, "Próbne powiadomienie z Melodex",
                              f"Tak przyjdzie wiadomość o problemie z serwerem. Teraz to tylko próba.\n\nStan serwera: {cfg['site_url']}/#/settings/system\n")
        if failed:
            raise HTTPException(422, "Nie wysłano. " + " ".join(f"{address}: {reason}." for address, reason in failed.items()).replace("..", "."))
        return {"to": to}
