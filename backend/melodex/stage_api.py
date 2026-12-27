"""Lista na występ: GET /api/lists/{id}/stage i PATCH /api/lists/{id}/items/{item_id}. Dla właściciela i współtwórców listy."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Request
from fastapi.responses import JSONResponse

from . import lists, processing, stage

RowId = Annotated[int, Path(ge=1, le=2**53)]


def register(app: FastAPI) -> None:
    from .main import get_conn, has_full_access, is_admin, load_track, require_user  # main importuje ten moduł

    def offered(request: Request, conn, name: str) -> bool:
        return is_admin(request, conn) or processing.features(conn)[name]

    def stage_list(list_id: RowId, request: Request, user=Depends(require_user), conn=Depends(get_conn)) -> int:
        """Własna albo współtworzona. Lista z publicznego linku nie ma trybu występu: notatki są dla grających."""
        if lists.role(conn, user["id"], list_id) is None:
            raise HTTPException(404, "Nie znaleziono listy")
        if not offered(request, conn, "stage"):
            raise HTTPException(403, "Lista na występ jest wyłączona")
        return list_id

    @app.get("/api/lists/{list_id}/stage")
    def get_stage(request: Request, text: bool = True, list_id: int = Depends(stage_list), user=Depends(require_user), conn=Depends(get_conn)):
        """Wszystko w jednej odpowiedzi, żeby w trakcie występu internet nie był już potrzebny."""
        allowed = has_full_access(request, conn) and offered(request, conn, "stage_text")
        on = processing.features(conn)

        def ask(track_id: int) -> str:
            if not on["pitch"]:
                return "error"
            try:
                return app.state.keys.request(dict(load_track(conn, track_id, app.state.settings)))
            except HTTPException:  # plik niedostępny
                return "error"

        name = conn.execute("SELECT name FROM lists WHERE id = ?", (list_id,)).fetchone()
        if name is None:  # usunięta w tej samej chwili
            raise HTTPException(404, "Nie znaleziono listy")
        found = stage.items(conn, user["id"], list_id, text=allowed and text, tempo=on["bpm"], ask=ask)
        return JSONResponse({"id": list_id, "name": name["name"], "text": allowed, "items": found}, headers={"Cache-Control": "no-store"})

    @app.patch("/api/lists/{list_id}/items/{item_id}")
    def update_item(item_id: RowId, body: stage.Values, list_id: int = Depends(stage_list), conn=Depends(get_conn)):
        """Pola pominięte zostają bez zmian."""
        item = stage.update(conn, list_id, item_id, body.model_dump(include=body.model_fields_set))
        if item is None:
            raise HTTPException(404, "Tego utworu nie ma już na liście")
        return item
