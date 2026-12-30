"""Zarządzanie kontenerem separacji w Ustawieniach (/api/settings/stems/…): modele, gotowe ścieżki, dziennik i restart.

Stan kontenera z listą modeli podaje GET /api/settings/stems, a kolejkę stems_queue_api.py i stems_queue_view.py.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Path, Query
from pydantic import BaseModel, Field

from . import edits, instruments_api, media, stems, stems_queue_view as view
from .text import fold

PAGE_MAX = 100
BATCH_MAX = 200
OLD = "Zaktualizuj kontener separacji, żeby korzystać z tej funkcji"
ModelId = Path(pattern=r"^[a-z0-9_-]{1,40}$")


class ResultsBatch(BaseModel):
    action: Literal["remove", "again"]
    keys: list[str] = Field(min_length=1, max_length=BATCH_MAX)
    model: str | None = Field(None, pattern=r"^[a-z0-9_-]{1,40}$")      # tylko dla `again`; brak = model z ustawień


def when(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    W: stems.StemsClient = app.state.stems
    ADMIN = [Depends(require_admin)]

    def ask(method: str, url: str, missing: str = OLD, **kw):
        """Kontener sprzed tej funkcji nie zna adresu, a nowszy odpowiada 404 na nieznany model."""
        try:
            return W.call(method, url, **kw)
        except stems.WorkerError as exc:
            if exc.status in (404, 405):
                raise HTTPException(409, missing if exc.detail != "Nie ma takiego modelu" else exc.detail)
            raise

    @app.post("/api/settings/stems/models/{model_id}", dependencies=ADMIN, status_code=202)
    def download_model(model_id: str = ModelId):
        return ask("POST", f"/models/{model_id}")

    @app.delete("/api/settings/stems/models/{model_id}", dependencies=ADMIN)
    def delete_model(model_id: str = ModelId):
        """Przerywa pobieranie albo usuwa pobrany model."""
        return ask("DELETE", f"/models/{model_id}")

    @app.get("/api/settings/stems/service/log", dependencies=ADMIN)
    def service_log():
        return ask("GET", "/service/log", timeout=5)

    @app.post("/api/settings/stems/service/restart", dependencies=ADMIN, status_code=202)
    def service_restart():
        return ask("POST", "/service/restart", timeout=5)

    def tracks_of(conn, items: list[dict]) -> dict:
        return {r["id"]: r for r in conn.execute("SELECT * FROM tracks WHERE id IN (SELECT value FROM json_each(?))",
                                                 (json.dumps(list({view.id_of(x["key"]) for x in items})),))}

    @app.get("/api/settings/stems/results", dependencies=ADMIN)
    def results(q: str = Query("", max_length=200), limit: int = Query(25, ge=1, le=PAGE_MAX), offset: int = Query(0, ge=0, le=10 ** 6), conn=Depends(get_conn)):
        """Gotowe ścieżki od ostatnio używanych. Bez działającego kontenera też 200, z innym `state`."""
        empty = {"total": 0, "matched": 0, "size": 0, "offset": 0, "items": []}
        try:
            items = W.call("GET", "/results", timeout=10)["items"]
        except stems.Offline:
            return {"state": "offline" if W.installed else "not_installed", **empty}
        except stems.WorkerError as exc:
            if exc.status == 404:
                return {"state": "outdated", **empty}
            raise
        tracks, words, out = tracks_of(conn, items), fold(q).split(), []
        for x in items:
            r = tracks.get(view.id_of(x["key"]))
            title, artist = (r["title"], r["artist"]) if r is not None else (x["title"], x["artist"])
            if not all(w in fold(f"{title} {artist}") for w in words):
                continue
            part = view.is_fragment(x["key"])
            current = r is not None and W.key(r) == x["key"]
            out.append({"key": x["key"], "track_id": r["id"] if r is not None else None, "title": title, "artist": artist,
                        "cover_url": f"/api/tracks/{r['id']}/cover?v={media.cover_version(r)}" if r is not None and r["has_cover"] else None,
                        "part": part, "current": current,       # current false: fragment dema albo plik zmieniony od rozdzielenia
                        "duration": x["duration"] or (r["duration"] if r is not None else 0), "size": x["size"], "model": x["model"], "model_id": x["model_id"],
                        "level": x["level"], "instruments": x.get("instruments", False), "created": when(x["created"]), "used": when(x["used"])})
        return {"state": "online", "total": len(items), "matched": len(out), "size": sum(x["size"] for x in items), "offset": offset, "items": out[offset:offset + limit]}

    @app.post("/api/settings/stems/results/batch", dependencies=ADMIN)
    def batch(body: ResultsBatch, conn=Depends(get_conn)):
        """→ {done, skipped, message}. `again` zleca rozdzielenie od nowa; dotychczasowe ścieżki zostają do końca pracy."""
        known = {x["key"]: x for x in ask("GET", "/results", timeout=10)["items"]}
        keys = [k for k in dict.fromkeys(body.keys) if k in known]
        done, message = 0, "Części ścieżek już nie ma"
        tracks = tracks_of(conn, [known[k] for k in keys])
        for key in keys:
            try:
                if body.action == "remove":
                    W.call("DELETE", f"/jobs/{key}")
                else:
                    r = tracks.get(view.id_of(key))
                    if r is None or W.key(r) != key:
                        message = "Od nowa można rozdzielić tylko całe utwory, które nadal są w bibliotece."
                        continue
                    if known[key]["model_id"] == instruments_api.MODEL:      # nie ma tu wokalu ani podkładu, które można by odświeżyć
                        message = "Wersje bez perkusji i basu usuń, a potem zamów ponownie na stronie utworu."
                        continue
                    app.state.clean.redo(conn, r["id"], W.order(edits.in_file(conn, r), body.model, again=True))
                done += 1
            except stems.WorkerError as exc:
                if exc.status == 404:
                    continue
                message = f"Kolejka kontenera jest pełna. Zlecono {done} z {len(keys)}, resztę zleć później." if exc.status == 429 else exc.detail
                if exc.status in (429, 503, 507):       # następne też by się nie zmieściły
                    break
            except OSError:
                message = view.REASONS["unreadable"]
        return {"done": done, "skipped": len(body.keys) - done, "message": message if done < len(body.keys) else None}
