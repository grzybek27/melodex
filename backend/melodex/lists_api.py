"""Endpointy ulubionych i list: /api/me/*, /api/lists, /api/shared, /api/invites. Kontrakt: docs/KONTA.md."""
from __future__ import annotations

import sqlite3
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import accounts, list_trash, lists, matching, panel, paste, processing, search, smart_order, stage, voice, watches

RowId = Annotated[int, Path(ge=1, le=2**53)]
Ids = Annotated[list[Annotated[int, Field(ge=1, le=2**53)]], Field(min_length=1, max_length=500)]
CHUNK = 500
NO_LIST, OWNER_ONLY = "Nie znaleziono listy", "Tylko właściciel listy może to zrobić"
NO_INVITE = "Zaproszenie jest nieprawidłowe albo wyłączone"
# Odpowiedzi zależne od linku: po jego unieważnieniu żadna kopia nie może już odpowiadać.
NO_STORE = {"Cache-Control": "no-store"}


class ListUpdate(BaseModel):
    """Pola pominięte zostają bez zmian."""
    name: str = Field("", max_length=1000)
    description: str = Field("", max_length=5000)


class SmartOrder(BaseModel):
    pace: Literal["even", "rising", "falling"] = "even"
    keep_first: bool = False


class ItemStage(stage.Values):
    track_id: Annotated[int, Field(ge=1, le=2**53)]


class ItemsAdd(BaseModel):
    track_ids: Ids
    stage: list[ItemStage] = Field(default_factory=list, max_length=500)  # notatki i tonacje nowych pozycji


class ItemsRemove(BaseModel):
    item_ids: Ids


class ItemsOrder(BaseModel):
    item_ids: list[Annotated[int, Field(ge=1, le=2**53)]] = Field(max_length=lists.MAX_ITEMS)


class ShareUpdate(BaseModel):
    visibility: Literal["private", "link", "public"]


class MatchEntry(BaseModel):
    path: str | None = None
    artist: str | None = None
    title: str | None = None


class MatchRequest(BaseModel):
    entries: list[MatchEntry] = Field(min_length=1, max_length=500)


class Pasted(BaseModel):
    lines: list[Annotated[str, Field(max_length=20_000)]] = Field(min_length=1, max_length=paste.MAX_LINES)


def values(body: ListUpdate, sent: set[str]) -> dict:
    out = {}
    if "name" in sent:
        out["name"] = accounts.clean(body.name) or ""
        if not 1 <= len(out["name"]) <= lists.NAME_MAX:
            raise HTTPException(422, f"Nazwa listy musi mieć od 1 do {lists.NAME_MAX} znaków")
    if "description" in sent:
        out["description"] = body.description.strip()
        if len(out["description"]) > lists.DESCRIPTION_MAX:
            raise HTTPException(422, f"Opis może mieć najwyżej {lists.DESCRIPTION_MAX} znaków")
    return out


def register(app: FastAPI) -> None:
    from .main import current_user, get_conn, is_admin, require_user, tracks_out  # main importuje ten moduł

    @app.exception_handler(lists.Full)
    def full(_request, exc: lists.Full):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(lists.Changed)
    def changed(_request, exc: lists.Changed):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    def my_list(list_id: RowId, user=Depends(require_user), conn=Depends(get_conn)) -> int:
        """Własna albo współtworzona."""
        if lists.role(conn, user["id"], list_id) is None:  # także cudza: 404 nie zdradza, że istnieje
            raise HTTPException(404, NO_LIST)
        return list_id

    def own_list(list_id: int = Depends(my_list), user=Depends(require_user), conn=Depends(get_conn)) -> int:
        if lists.role(conn, user["id"], list_id) != "owner":  # współtwórca i tak wie, że lista istnieje
            raise HTTPException(403, OWNER_ONLY)
        return list_id

    def items_out(conn, rows: list[sqlite3.Row]) -> list[dict]:
        ids = [r["track_id"] for r in rows]
        found = [t for at in range(0, len(ids), CHUNK) for t in tracks_out(app, conn, search.load_rows(conn, ids[at:at + CHUNK]))]
        tracks = {t["id"]: t for t in found}
        return [{"item_id": r["item_id"], "track": tracks.get(r["track_id"]), "title": r["title"], "artist": r["artist"],
                 "added_by": {"id": r["author_id"], "name": r["author_name"]} if r["author_id"] else None,
                 "added_at": r["added_at"]} for r in rows]

    def mine(conn, user) -> list[dict]:
        return lists.summaries(conn, user["id"], lists.of_user(conn, user["id"]))

    def summary(conn, user, list_id: int) -> dict:
        found = lists.summaries(conn, user["id"], [list_id])
        if not found:  # usunięta w innej karcie w tej samej chwili
            raise HTTPException(404, NO_LIST)
        return found[0]

    # --- ulubione ---------------------------------------------------------------------

    @app.get("/api/me/library")
    def library(user=Depends(require_user), conn=Depends(get_conn)):
        return {"favorites": lists.favorite_ids(conn, user["id"]), "lists": mine(conn, user), **panel.library(conn, user["id"]), "watches": watches.mine(conn, user["id"]), "voice": voice.mine(conn, user["id"])}

    @app.get("/api/me/favorites")
    def favorites(user=Depends(require_user), conn=Depends(get_conn)):
        return JSONResponse({"items": items_out(conn, lists.favorites(conn, user["id"])), "unavailable": lists.unavailable(conn, "favorites", user["id"])})

    @app.put("/api/me/favorites/{track_id}", status_code=204)
    def add_favorite(track_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        if not lists.set_favorite(conn, user["id"], track_id, True):
            raise HTTPException(404, "Nie znaleziono utworu")
        return Response(status_code=204)

    @app.delete("/api/me/favorites/{track_id}", status_code=204)
    def remove_favorite(track_id: RowId, user=Depends(require_user), conn=Depends(get_conn)):
        lists.set_favorite(conn, user["id"], track_id, False)
        return Response(status_code=204)

    # --- listy ------------------------------------------------------------------------

    @app.get("/api/lists")
    def my_lists(user=Depends(require_user), conn=Depends(get_conn)):
        return {"items": mine(conn, user)}

    @app.post("/api/lists", status_code=201)
    def create_list(body: ListUpdate, user=Depends(require_user), conn=Depends(get_conn)):
        new = values(body, {"name", "description"})
        list_id = lists.create(conn, user["id"], new["name"], new["description"])
        return summary(conn, user, list_id)

    @app.get("/api/lists/{list_id}")
    def get_list(list_id: int = Depends(my_list), user=Depends(require_user), conn=Depends(get_conn)):
        token = lists.share_tokens(conn, [list_id]).get(list_id)  # pod nim są komentarze listy publicznej
        rows = lists.items(conn, list_id)
        # Notatki tylko tutaj, nigdy w /api/shared. Także przy wyłączonym trybie występu, żeby cofnięcie usunięcia niczego nie zgubiło.
        items = [{**i, "note": r["note"], "semitones": r["semitones"]} for i, r in zip(items_out(conn, rows), rows)]
        return JSONResponse({**summary(conn, user, list_id), "share_token": token, "items": items, "unavailable": lists.unavailable(conn, "list_items", list_id)},
                            headers=NO_STORE)

    @app.patch("/api/lists/{list_id}")
    def update_list(body: ListUpdate, list_id: int = Depends(own_list), user=Depends(require_user), conn=Depends(get_conn)):
        lists.update(conn, list_id, values(body, body.model_fields_set))
        return summary(conn, user, list_id)

    @app.delete("/api/lists/{list_id}")
    def delete_list(promised: bool = False, list_id: int = Depends(own_list), conn=Depends(get_conn)):
        """`trash_id`: pod nim lista czeka w koszu; null = zniknęła na stałe. `promised`: strona obiecała, że da się ją przywrócić."""
        return {"trash_id": list_trash.delete(conn, list_id, promised)}

    @app.post("/api/lists/{list_id}/items")
    def add_items(body: ItemsAdd, list_id: int = Depends(my_list), user=Depends(require_user), conn=Depends(get_conn)):
        added = lists.add_items(conn, list_id, user["id"], body.track_ids, {s.track_id: (s.note, s.semitones) for s in body.stage})
        return {"added": added, "skipped": len(body.track_ids) - added}

    @app.delete("/api/lists/{list_id}/items", status_code=204)
    def remove_items(body: ItemsRemove, list_id: int = Depends(my_list), conn=Depends(get_conn)):
        lists.remove_items(conn, list_id, body.item_ids)
        return Response(status_code=204)

    @app.put("/api/lists/{list_id}/order", status_code=204)
    def reorder(body: ItemsOrder, list_id: int = Depends(my_list), conn=Depends(get_conn)):
        lists.reorder(conn, list_id, body.item_ids)
        return Response(status_code=204)

    @app.post("/api/lists/{list_id}/smart-order")
    def best_order(body: SmartOrder, request: Request, list_id: int = Depends(my_list), conn=Depends(get_conn)):
        """Propozycja kolejności. Niczego nie zapisuje: robi to PUT …/order, gdy ktoś ją przyjmie."""
        on = processing.features(conn)
        if not on["smart_order"] and not is_admin(request, conn):
            raise HTTPException(404, "Układanie kolejności listy jest wyłączone")
        if not on["pitch"] and not on["bpm"]:
            raise HTTPException(409, "Zmiana tonacji i tempo utworów są wyłączone, więc nie ma po czym ułożyć listy")
        if body.pace != "even" and not on["bpm"]:
            raise HTTPException(409, "Tempo utworów jest wyłączone, więc listy nie da się ułożyć według tempa")
        rows = lists.items(conn, list_id)
        if len(rows) > smart_order.MAX_ITEMS:
            raise HTTPException(422, f"Tak można ułożyć listę do {smart_order.MAX_ITEMS} utworów")
        songs = smart_order.load(conn, rows, on["pitch"], on["bpm"])
        waiting = sum(app.state.keys.request(dict(t)) == "processing" for t in smart_order.without_key(conn, rows)) if on["pitch"] else 0
        found, by_id = smart_order.arrange(songs, body.pace, body.keep_first), {s.id: s for s in songs}
        order = found.pop("order")
        return JSONResponse({"items": [smart_order.describe(by_id[i]) for i in order], **found, "waiting": waiting, "changed": order != [s.id for s in songs]}, headers=NO_STORE)

    @app.delete("/api/lists/{list_id}/membership", status_code=204)
    def leave(list_id: int = Depends(my_list), user=Depends(require_user), conn=Depends(get_conn)):
        if lists.role(conn, user["id"], list_id) == "owner":
            raise HTTPException(409, "Właściciel nie może opuścić swojej listy")
        lists.remove_member(conn, list_id, user["id"])
        return Response(status_code=204)

    @app.post("/api/lists/match")
    def match(body: MatchRequest, _user=Depends(require_user), conn=Depends(get_conn)):
        """Import listy z pliku: opisy utworów -> id z biblioteki."""
        # Obcięte, a nie odrzucone: jeden dziwny wiersz pliku nie może zatrzymać całego importu.
        text = lambda value: " ".join((value or "")[:2000].split())[:300]  # noqa: E731
        entries = [((e.path or "")[:4096], text(e.artist), text(e.title)) for e in body.entries]
        return {"track_ids": matching.match_entries(conn, entries)}

    @app.post("/api/lists/paste")
    def pasted(body: Pasted, request: Request, _user=Depends(require_user), conn=Depends(get_conn)):
        """Wklejony spis tytułów -> utwory z katalogu i propozycje do wyboru. Niczego nie zapisuje."""
        if not processing.features(conn)["paste"] and not is_admin(request, conn):
            raise HTTPException(404, "Układanie listy ze spisu jest wyłączone")
        out = lambda r: {"id": r["id"], "title": r["title"], "artist": r["artist"], "duration": r["duration"]}  # noqa: E731
        return JSONResponse({"items": paste.read(conn, [line[:paste.LINE_MAX] for line in body.lines], out)}, headers=NO_STORE)

    # --- udostępnianie (właściciel) -----------------------------------------------------

    def share_out(conn, list_id: int) -> JSONResponse:
        found = lists.share(conn, list_id)
        if found is None:
            raise HTTPException(404, NO_LIST)
        return JSONResponse(found, headers=NO_STORE)

    @app.get("/api/lists/{list_id}/share")
    def get_share(list_id: int = Depends(own_list), conn=Depends(get_conn)):
        return share_out(conn, list_id)

    @app.patch("/api/lists/{list_id}/share")
    def set_visibility(body: ShareUpdate, list_id: int = Depends(own_list), conn=Depends(get_conn)):
        lists.set_visibility(conn, list_id, body.visibility)
        return share_out(conn, list_id)

    @app.post("/api/lists/{list_id}/share/link")
    def new_link(list_id: int = Depends(own_list), conn=Depends(get_conn)):
        lists.set_link(conn, list_id, "share", lists.new_token())
        return share_out(conn, list_id)

    @app.post("/api/lists/{list_id}/share/invite")
    def new_invite(list_id: int = Depends(own_list), conn=Depends(get_conn)):
        lists.set_link(conn, list_id, "invite", lists.new_token())
        return share_out(conn, list_id)

    @app.delete("/api/lists/{list_id}/share/invite")
    def close_invite(list_id: int = Depends(own_list), conn=Depends(get_conn)):
        lists.set_link(conn, list_id, "invite", None)
        return share_out(conn, list_id)

    @app.delete("/api/lists/{list_id}/share/members/{user_id}")
    def remove_member(user_id: RowId, list_id: int = Depends(own_list), conn=Depends(get_conn)):
        lists.remove_member(conn, list_id, user_id)
        return share_out(conn, list_id)

    # --- listy udostępnione (także dla gościa) ------------------------------------------

    def viewer(request: Request, conn=Depends(get_conn)) -> int | None:
        user = current_user(request, conn)
        return user and user["id"]

    @app.get("/api/shared")
    def public_lists(q: str = Query("", max_length=200), limit: int = Query(24, ge=1, le=100), offset: int = Query(0, ge=0, le=2**53),
                     me=Depends(viewer), conn=Depends(get_conn)):
        found = lists.public(conn, q)
        page = found[offset:offset + limit]
        tokens = lists.share_tokens(conn, page)
        return {"total": len(found), "items": [{**s, "share_token": tokens[s["id"]]}
                                               for s in lists.summaries(conn, me, page, shared=True) if s["id"] in tokens]}

    @app.get("/api/shared/{token}")
    def shared_list(token: str, me=Depends(viewer), conn=Depends(get_conn)):
        list_id = lists.by_link(conn, "share", token)
        found = lists.summaries(conn, me, [list_id], shared=True) if list_id else []
        if not found:
            raise HTTPException(404, NO_LIST)
        # Bez pozycji, których plik zniknął, i bez dodających: gość widzi tylko to, co jest w sklepie.
        rows = [{**i, "added_by": None} for i in items_out(conn, lists.items(conn, list_id)) if i["track"]]
        return JSONResponse({**found[0], "items": rows}, headers=NO_STORE)

    @app.get("/api/invites/{token}")
    def get_invite(token: str, conn=Depends(get_conn)):
        list_id = lists.by_link(conn, "invite", token)
        found = lists.summaries(conn, None, [list_id]) if list_id else []
        if not found:
            raise HTTPException(404, NO_INVITE)
        return JSONResponse({"list": {"name": found[0]["name"], "owner": found[0]["owner"]}}, headers=NO_STORE)

    @app.post("/api/invites/{token}")
    def accept_invite(token: str, user=Depends(require_user), conn=Depends(get_conn)):
        list_id = lists.join(conn, token, user["id"])
        if list_id is None:
            raise HTTPException(404, NO_INVITE)
        return summary(conn, user, list_id)
