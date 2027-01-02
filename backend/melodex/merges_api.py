"""Scalanie utworów i łączenie wykonawców (/api/settings/merges, /api/settings/artist-merges). Zmienia tylko bazę, nigdy pliki muzyki."""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from pydantic import BaseModel, Field

from . import artists, merges, quality, search

URL, ARTISTS = "/api/settings/merges", "/api/settings/artist-merges"
Id = Field(ge=1, le=2**63 - 1)


class MergeRequest(BaseModel):
    keep: int = Id
    copies: list[int] = Field(min_length=1, max_length=merges.COPIES_MAX)


class ArtistMerge(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    into: str = Field(min_length=1, max_length=300)


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, tracks_out  # main importuje ten moduł

    admin = [Depends(require_admin)]

    @app.get(URL, dependencies=admin)
    def get_merges(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0, le=2**31), conn=Depends(get_conn)):
        items = []
        for keep, copies in merges.listed(conn, limit, offset):
            rows = search.load_rows(conn, [keep])
            if rows:
                items.append({"track": tracks_out(app, conn, rows)[0], "path": rows[0]["path"],
                              "copies": [{"id": c["id"], "title": c["title"], "artist": c["artist"], "format": c["format"], "bitrate": c["bitrate"],
                                          "size": c["size"], "duration": c["duration"], "path": c["path"], "merged_at": c["merged_at"]} for c in copies]})
        return {"total": merges.total(conn), "items": items}

    @app.post(URL, dependencies=admin)
    def post_merge(body: MergeRequest, conn=Depends(get_conn)):
        try:
            return {"merged": merges.merge(conn, body.keep, body.copies)}
        except merges.Gone as exc:
            raise HTTPException(404, str(exc))
        except merges.Refused as exc:
            raise HTTPException(409, str(exc))

    @app.post(f"{URL}/identical", dependencies=admin)
    def post_identical(conn=Depends(get_conn)):
        """Wszystkie grupy plików o identycznej zawartości: tu nie ma czego wybierać."""
        broken = {i for i, _, _ in app.state.quality.problems(conn)[0]}
        groups = [[r["id"] for r in g["files"]] for g in quality.undecided(conn, quality.duplicates(conn, broken))[0] if g["match"] == "content"]
        try:
            return {"merged": merges.merge_groups(conn, groups)}
        except (merges.Gone, merges.Refused) as exc:      # biblioteka zmieniła się w tej chwili
            raise HTTPException(409, str(exc))

    @app.delete(f"{URL}/{{track_id}}", status_code=204, dependencies=admin)
    def delete_merge(track_id: int, conn=Depends(get_conn)):
        if not merges.split(conn, track_id):
            raise HTTPException(404, "Ten utwór nie jest już scalony")
        return Response(status_code=204)

    @app.get(ARTISTS, dependencies=admin)
    def get_artist_merges(conn=Depends(get_conn)):
        return {"items": artists.merges(conn)}

    @app.post(ARTISTS, dependencies=admin)
    def post_artist_merge(body: ArtistMerge, conn=Depends(get_conn)):
        try:
            changed = artists.merge(conn, body.name, body.into)
        except artists.Refused as exc:
            raise HTTPException(409, str(exc))
        return {"changed": changed, "items": artists.merges(conn)}

    @app.delete(ARTISTS, dependencies=admin)
    def delete_artist_merge(key: str = Query(min_length=1, max_length=300), conn=Depends(get_conn)):
        if artists.split(conn, key) is None:
            raise HTTPException(404, "Ci wykonawcy nie są już połączeni")
        return {"items": artists.merges(conn)}
