"""„Co pasuje do tego utworu”: GET /api/tracks/{id}/matches. Dla każdego, także gościa, bo to tylko lista utworów ze sklepu."""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from . import bpm, pairing, processing, search
from .keys import Key


def register(app: FastAPI) -> None:
    from .main import get_conn, is_admin, load_track, tracks_out  # main importuje ten moduł

    def own_key(conn, track_id: int) -> tuple[Key | None, str]:
        found = pairing.key_of(conn, track_id)
        if found is None:       # policzy się w tle, jak po wejściu na panel zmiany tonacji
            try:
                app.state.keys.request(dict(load_track(conn, track_id, app.state.settings)))
            except HTTPException:  # plik niedostępny
                pass
            return None, "unknown"
        return (found[0], "used") if found[1] else (None, "unsure")

    def own_tempo(track) -> tuple[float | None, str]:
        found = bpm.public(track)
        return (None, "unknown") if found is None else (found["value"], "used") if found["sure"] else (None, "unsure")

    @app.get("/api/tracks/{track_id}/matches")
    def matches(request: Request, track_id: int, limit: int = Query(12, ge=1, le=50), conn=Depends(get_conn)):
        """Co zagrać następne. `key` i `tempo` mówią, po czym dobrano; pusto, gdy na pewno nie znamy żadnego z nich."""
        on = processing.features(conn)
        if not (on["matching"] or is_admin(request, conn)):
            raise HTTPException(404, "Podpowiedzi, co pasuje do utworu, są wyłączone")
        track = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
        if track is None:
            raise HTTPException(404, "Nie znaleziono utworu")
        key, by_key = own_key(conn, track_id) if on["pitch"] else (None, "off")
        tempo, by_tempo = own_tempo(track) if on["bpm"] else (None, "off")
        found = pairing.find(conn, track, key, tempo, limit)
        items = [{**t, "fit": found[t["id"]]} for t in tracks_out(app, conn, search.load_rows(conn, list(found)))]
        return JSONResponse({"key": by_key, "tempo": by_tempo, "items": items})
