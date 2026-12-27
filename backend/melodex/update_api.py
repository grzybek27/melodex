"""Automatyczne aktualizacje obu kontenerów (/api/settings/update). Tylko administrator.

Usługa nie ma praw roota i niczego sama nie instaluje: zapisuje znaczniki w katalogu danych, a robi to
`update --auto` uruchamiane przez systemd (install/update.sh). O aktualizację Stems prosi jego usługę.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool

from . import stems
from .config import VERSION

APP = Path(__file__).resolve().parents[2]
UNIT = Path("/etc/systemd/system/melodex-update.path")
RUNNING_HOURS = 2  # po tym czasie „trwa” znaczy, że aktualizację coś przerwało, np. wyłączenie kontenera
LOG_BYTES = 64 * 1024
COLORS = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|[^\S\n]*\r(?=\n)|[\x00-\x08\x0b-\x1f\x7f]")
DEFAULT_TIME = "04:00"
TIME = r"^([01]\d|2[0-3]):[03]0$"  # tak samo w install/update.sh: due()
NO_STORE = {"Cache-Control": "no-store"}


class UpdateSettings(BaseModel):
    """Pola pominięte zostają bez zmian."""
    enabled: StrictBool | None = None
    time: str | None = Field(None, pattern=TIME)


def commit() -> str | None:
    try:
        return (APP / "backend" / "COMMIT").read_text("ascii").strip()[:7] or None
    except (OSError, ValueError):
        return None


def last() -> dict | None:
    """Wynik ostatniej aktualizacji zapisany przez `update --auto`."""
    try:
        data = json.loads((APP / "update-status.json").read_text("utf-8"))
        age = datetime.now(timezone.utc) - datetime.fromisoformat(data["at"].replace("Z", "+00:00"))
        if data["state"] == "running" and age.total_seconds() > RUNNING_HOURS * 3600:
            return {**data, "state": "error", "message": "Aktualizacja została przerwana"}
        return {k: data[k] for k in ("state", "at", "message")}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def log_tail() -> str:
    """Koniec dziennika z `update`, od pełnej linii i bez kolorów konsoli."""
    try:
        with open(APP / "update.log", "rb") as f:
            size = f.seek(0, 2)
            f.seek(max(0, size - LOG_BYTES))
            raw = f.read()
    except OSError:
        return ""
    if size > LOG_BYTES:
        raw = raw.partition(b"\n")[2]
    return COLORS.sub("", raw.decode("utf-8", "replace"))


def stems_part(W: stems.StemsClient) -> dict:
    """Wersja i ostatnia aktualizacja kontenera separacji."""
    try:
        s = W.status()
    except (stems.Offline, stems.WorkerError):
        return {"state": "offline" if W.installed else "not_installed", "version": None, "commit": None,
                "supported": False, "pending": False, "busy": False, "last": None}
    u = s.get("update") or {}
    return {"state": "online", "version": s.get("version"), "commit": u.get("commit"), "supported": bool(u),
            "pending": bool(u.get("pending")), "busy": bool(u.get("busy")), "last": u.get("last")}


def register(app: FastAPI) -> None:
    from .main import require_admin  # main importuje ten moduł

    W: stems.StemsClient = app.state.stems
    data: Path = app.state.settings.data_dir
    enabled, now, at = data / "auto-update", data / "update-now", data / "auto-update-time"

    def time() -> str:
        try:
            value = at.read_text("ascii").strip()
        except (OSError, ValueError):
            return DEFAULT_TIME
        return value if re.fullmatch(TIME, value) else DEFAULT_TIME

    def stems_log() -> str:
        try:
            text = (W.call("GET", "/update/log") or {}).get("text")
        except stems.Offline:
            raise HTTPException(503, "Kontener separacji nie odpowiada")
        except stems.WorkerError as exc:
            if exc.status == 404:
                raise HTTPException(409, "Kontener separacji ma starszą wersję, która nie zapisuje przebiegu. Zaktualizuj go raz")
            raise HTTPException(502, "Błąd usługi separacji")
        return text if isinstance(text, str) else ""

    def out() -> JSONResponse:
        return JSONResponse({
            "enabled": enabled.exists(), "time": time(), "server_time": datetime.now().strftime("%H:%M"),
            "melodex": {"state": "online", "version": VERSION, "commit": commit(), "supported": UNIT.exists(),
                        "pending": now.exists(), "busy": False, "last": last()},
            "stems": stems_part(W)}, headers=NO_STORE)

    @app.get("/api/settings/update", dependencies=[Depends(require_admin)])
    def get_update():
        return out()

    @app.get("/api/settings/update/log", dependencies=[Depends(require_admin)])
    def get_log(part: Literal["melodex", "stems"] = "melodex"):
        """Przebieg ostatnich aktualizacji wybranego kontenera, także tych z konsoli."""
        text = log_tail() if part == "melodex" else stems_log()
        return JSONResponse({"text": text}, headers=NO_STORE)

    @app.put("/api/settings/update", dependencies=[Depends(require_admin)])
    def put_update(body: UpdateSettings):
        if body.time is not None:  # najpierw godzina, żeby włączenie nie ruszyło o poprzedniej
            part = at.with_suffix(".part")
            part.write_text(body.time + "\n", "ascii")
            part.replace(at)
        if body.enabled:
            enabled.touch()
        elif body.enabled is False:
            enabled.unlink(missing_ok=True)
        return out()

    @app.post("/api/settings/update/run", dependencies=[Depends(require_admin)])
    def run_update():
        """Aktualizuje oba kontenery teraz, niezależnie od przełącznika."""
        if not UNIT.exists():
            raise HTTPException(409, "Wpisz raz „update” w konsoli kontenera Melodex, żeby włączyć aktualizacje z panelu")
        now.touch()
        return out()
