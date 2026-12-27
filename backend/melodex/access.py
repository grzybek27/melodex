"""Które endpointy oddają pełne utwory. Reguła dostępu: docs/KONTA.md, decyzja D34.

Lista jest jedna i sprawdza ją zależność całej aplikacji (main.create_app), więc moduły z endpointami nie muszą o niej wiedzieć.
Nowy endpoint z dźwiękiem trzeba dopisać tutaj; pilnuje tego test_access.py, który zna każdą trasę aplikacji.
"""
from __future__ import annotations

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from . import db

# 403 bez pełnego dostępu. /api/tracks/{id}/stream nie jest tutaj, bo zamiast całości oddaje demo.
FULL_ONLY = frozenset({
    ("GET", "/api/tracks/{track_id}/download"),
    ("POST", "/api/download/zip"),
    ("POST", "/api/tracks/{track_id}/pitch"),
    ("GET", "/api/tracks/{track_id}/pitch/{semitones}/stream"),
    ("GET", "/api/tracks/{track_id}/pitch/{semitones}/download"),
    ("POST", "/api/tracks/{track_id}/stems"),
    ("GET", "/api/tracks/{track_id}/stems/{stem}/stream"),
    ("GET", "/api/tracks/{track_id}/stems/mix/stream"),
    ("GET", "/api/tracks/{track_id}/karaoke"),
    ("POST", "/api/tracks/{track_id}/mixes"),
    ("GET", "/api/tracks/{track_id}/mixes/{name}"),
    ("GET", "/api/tracks/{track_id}/mixes/{name}/file"),
    ("GET", "/api/tracks/{track_id}/stems/{stem}/download"),
})


async def guard(request: Request) -> None:
    method = "GET" if request.method == "HEAD" else request.method
    if (method, request.scope["route"].path) in FULL_ONLY and not await run_in_threadpool(_allowed, request):
        raise HTTPException(403, "Pełne utwory i pobieranie wymagają zgody administratora")


def _allowed(request: Request) -> bool:
    from .main import has_full_access  # main importuje ten moduł

    with db.closing(db.connect(request.app.state.settings.db_path)) as conn:
        return has_full_access(request, conn)
