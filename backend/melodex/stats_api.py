"""Czyszczenie statystyk odsłuchów i pobrań z możliwością cofnięcia (/api/settings/stats)."""
from __future__ import annotations

from typing import Any

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError

from . import auth, db, trends
from .scanner import utcnow


class StatsReset(BaseModel):
    password: str = Field("", max_length=auth.PASSWORD_MAX)
    plays: bool = False
    downloads: bool = False


def register(app: FastAPI) -> None:
    from .main import admin_password_hash, confirm_password, get_conn, require_admin  # main importuje ten moduł

    def out(conn) -> dict:
        # Jedno zapytanie = jeden spójny odczyt, także gdy ktoś właśnie czyści albo pobiera.
        r = conn.execute(
            "SELECT t.*, b.* FROM (SELECT COALESCE(SUM(plays), 0) AS plays, COALESCE(SUM(downloads), 0) AS downloads FROM tracks) t, "
            "(SELECT MAX(at) AS at, SUM(plays) AS old_plays, SUM(downloads) AS old_downloads FROM stats_backup) b").fetchone()
        undo = {"at": r["at"], "plays": r["old_plays"], "downloads": r["old_downloads"]} if r["at"] else None
        return {"plays": r["plays"], "downloads": r["downloads"], "undo": undo}

    @app.get("/api/settings/stats", dependencies=[Depends(require_admin)])
    def get_stats_settings(conn=Depends(get_conn)):
        return out(conn)

    # Zwykłe `def`: PBKDF2 liczy się w puli wątków. Body sprawdzamy sami, żeby `detail` był tekstem.
    @app.post("/api/settings/stats/reset", dependencies=[Depends(require_admin)])
    def reset_stats(request: Request, body: Any = Body(None), conn=Depends(get_conn)):
        try:
            req = StatsReset.model_validate(body)
        except ValidationError:
            raise HTTPException(422, "Nieprawidłowe dane")
        if not (req.plays or req.downloads):
            raise HTTPException(422, "Wybierz, co wyczyścić: odsłuchy, pobrania albo jedno i drugie")
        stored = confirm_password(request, conn, req.password, "Nieprawidłowe hasło administratora")
        chosen = {"p": req.plays, "d": req.downloads}
        with db.transaction(conn):
            if admin_password_hash(request, conn) != stored:
                raise HTTPException(403, "Hasło zostało właśnie zmienione w innym miejscu")
            dirty = "(:p AND plays > 0 OR :d AND downloads > 0)"
            # Bez niczego do wyczyszczenia zostaje poprzednia kopia, inaczej zastąpiłaby ją pusta.
            if conn.execute(f"SELECT 1 FROM tracks WHERE {dirty} LIMIT 1", chosen).fetchone():
                conn.execute("DELETE FROM stats_backup")
                conn.execute("INSERT INTO stats_backup(track_id, plays, downloads, at) "
                             f"SELECT id, plays * :p, downloads * :d, :at FROM tracks WHERE {dirty}", {**chosen, "at": utcnow()})
                conn.execute("UPDATE main.tracks SET plays = CASE WHEN :p THEN 0 ELSE plays END, "
                             f"downloads = CASE WHEN :d THEN 0 ELSE downloads END WHERE {dirty}", chosen)
                trends.reset(conn, req.plays, req.downloads)
            return out(conn)

    @app.post("/api/settings/stats/undo", dependencies=[Depends(require_admin)])
    def undo_stats(conn=Depends(get_conn)):
        with db.transaction(conn):
            # Dodajemy, a nie przywracamy: odsłuchy i pobrania zebrane po czyszczeniu zostają.
            cur = conn.execute("UPDATE main.tracks SET plays = tracks.plays + b.plays, downloads = tracks.downloads + b.downloads "
                               "FROM stats_backup b WHERE b.track_id = tracks.id")
            if cur.rowcount == 0:
                raise HTTPException(409, "Nie ma czyszczenia, które można cofnąć")
            trends.undo_reset(conn)
            conn.execute("DELETE FROM stats_backup")
            return out(conn)
