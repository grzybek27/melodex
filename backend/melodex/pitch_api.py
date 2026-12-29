"""Ustawienia plików zmienionych tonacji: limit miejsca i folder zapisu (/api/settings/pitch)."""
from __future__ import annotations

import errno
import logging
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import db, pitch
from .config import Settings, is_within

log = logging.getLogger(__name__)

SETTING = "pitch_cache"  # {"limit_mb": int, "kept_limit_mb": int, "location": str | None, "previous": str | None}
MIN_LIMIT_MB, MAX_LIMIT_MB = 100, 1024 * 1024


class PitchSettingsUpdate(BaseModel):
    """Pola pominięte zostają bez zmian; `location: null` = folder domyślny w kontenerze."""
    limit_mb: int | None = Field(None, ge=MIN_LIMIT_MB, le=MAX_LIMIT_MB)
    kept_limit_mb: int | None = Field(None, ge=MIN_LIMIT_MB, le=MAX_LIMIT_MB)       # wersje bez niepożądanych treści
    location: str | None = Field(None, max_length=4096)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    S: Settings = app.state.settings
    P: pitch.PitchService = app.state.pitch
    default_dir = P.cache_dir
    default_mb = P.cache_limit // (1024 * 1024)
    warning: dict[str, str | None] = {"text": None}

    def folder(location: str | None) -> Path:
        """Zawsze własny podfolder, żeby nasze pliki nie mieszały się z plikami użytkownika."""
        if location is None:
            return default_dir
        p = Path(location)
        return p if p.name == pitch.CACHE_DIRNAME else p / pitch.CACHE_DIRNAME

    def stored(conn) -> dict:
        return {"limit_mb": default_mb, "kept_limit_mb": pitch.KEPT_LIMIT_MB, "location": None, "previous": None, **db.get_setting(conn, SETTING, {})}

    def out(conn) -> dict:
        cfg = stored(conn)
        return {"limit_mb": cfg["limit_mb"], "location": cfg["location"], "path": str(P.cache_dir),
                "default_path": str(default_dir), "min_limit_mb": MIN_LIMIT_MB, "max_limit_mb": MAX_LIMIT_MB,
                "warning": warning["text"], **P.usage(), **P.kept_usage()}

    def validated(location: str) -> str:
        p = Path(location)
        if not p.is_absolute() or not is_within(p, S.allowed_roots):
            raise HTTPException(422, f"Folder poza dozwolonymi lokalizacjami: {location}")
        p = p.resolve()
        if not p.is_dir():
            raise HTTPException(422, f"Folder nie istnieje: {location}")
        if not is_within(folder(str(p)), S.allowed_roots):  # podfolder bywa dowiązaniem na zewnątrz
            raise HTTPException(422, f"Folder poza dozwolonymi lokalizacjami: {folder(str(p))}")
        return str(p)

    # Start usługi: zapisany folder bywa niedostępny (odmontowany dysk) — wtedy działamy na domyślnym.
    with db.closing(db.connect(S.db_path)) as conn:
        cfg = stored(conn)
    target = folder(cfg["location"])
    if target != default_dir:
        try:
            if not is_within(target, S.allowed_roots):
                raise OSError("poza dozwolonymi lokalizacjami")
            P.use_dir(target)
        except OSError as exc:
            log.warning("Folder tonacji %s niedostępny: %s", target, exc)
            warning["text"] = f"Folder {target} jest niedostępny. Pliki trafiają tymczasowo do folderu domyślnego."
    # Z folderu domyślnego przeniosło już use_dir; tu tylko wcześniejszy wybrany folder.
    if warning["text"] is None and cfg["previous"] and Path(cfg["previous"]) != default_dir:
        P.adopt(Path(cfg["previous"]))  # dokończenie przenosin przerwanych restartem
    P.set_limit(cfg["limit_mb"], cfg["kept_limit_mb"])

    @app.get("/api/settings/pitch", dependencies=[Depends(require_admin)])
    def get_pitch_settings(conn=Depends(get_conn)):
        return out(conn)

    @app.put("/api/settings/pitch", dependencies=[Depends(require_admin)])
    def put_pitch_settings(body: PitchSettingsUpdate, conn=Depends(get_conn)):
        cfg = stored(conn)
        if "location" in body.model_fields_set:
            location = validated(body.location) if body.location else None
            before, target = P.cache_dir, folder(location)
            try:
                P.use_dir(target)
            except pitch.Busy:
                raise HTTPException(409, "Trwa przygotowywanie lub przenoszenie plików. Zmień folder, gdy się skończy.")
            except OSError as exc:
                reason = {errno.EROFS: "jest zamontowany tylko do odczytu", errno.ENOSPC: "jest pełny"}.get(
                    exc.errno, "nie pozwala Melodexowi na zapis")
                raise HTTPException(422, f"Folder {location or default_dir} {reason}")
            if target != before:
                cfg["previous"] = str(before)
            cfg["location"] = location
            warning["text"] = None
        if body.limit_mb is not None:
            cfg["limit_mb"] = body.limit_mb
        if body.kept_limit_mb is not None:
            cfg["kept_limit_mb"] = body.kept_limit_mb
        db.set_setting(conn, SETTING, cfg)  # najpierw zapis: sprzątanie może chwilę potrwać
        P.set_limit(cfg["limit_mb"], cfg["kept_limit_mb"])
        return out(conn)
