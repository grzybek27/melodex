"""Ustawienia → „Duplikaty i jakość” → „Podobne nagrania” i „Fałszywa jakość” (/api/settings/sound). Żaden endpoint nie zmienia plików muzyki."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from . import quality, search, sound
from .config import Settings
from .quality_api import CheckRequest, Limit, Offset, table

URL = "/api/settings/sound"
Kind = Literal["similar", "fake"]
TrackId = Annotated[int, Field(ge=1, le=2**53)]
FILENAMES = {"similar": "melodex-podobne-nagrania.csv", "fake": "melodex-falszywa-jakosc.csv"}
MATCHES = {"same": "Prawdopodobnie to samo", "version": "Może być inna wersja", "part": "Wspólny fragment"}


class Switch(BaseModel):
    """Pola pominięte zostają bez zmian."""
    model_config = ConfigDict(extra="forbid")
    similar: StrictBool = True
    fake: StrictBool = True


class Skip(BaseModel):
    kind: Kind
    ids: list[TrackId] = Field(max_length=2)

    @model_validator(mode="after")
    def fits(self):
        if len(set(self.ids)) != (2 if self.kind == "similar" else 1):
            raise ValueError("Podobne nagrania to dwa różne utwory, a fałszywa jakość jeden")
        return self


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, tracks_out  # main importuje ten moduł

    S: Settings = app.state.settings
    X = app.state.sound = sound.SoundService(S.db_path, S.data_dir / "brzmienie.db")
    admin = [Depends(require_admin)]

    def similar(conn) -> list[dict]:
        return X.similar(conn, {i for i, _, _ in app.state.quality.problems(conn)[0]}) if sound.config(conn)["similar"] else []

    def fake(conn) -> list[dict]:
        return X.fake(conn) if sound.config(conn)["fake"] else []

    def check_state(conn) -> dict:
        rows = conn.execute("SELECT id, mtime, size FROM tracks").fetchall()
        return X.state(len(rows), len(X.fresh(rows)))

    def summary(conn) -> dict:
        on, lists = sound.config(conn), {"similar": similar, "fake": fake}
        return {**{k: {"on": on[k], "total": len(lists[k](conn)), "skipped": len(sound.skips(conn, k))} for k in sound.KINDS}, "check": check_state(conn)}

    def files(conn, ids: list[int]) -> dict[int, dict]:
        rows = search.load_rows(conn, ids)
        return {r["id"]: {"track": t, "path": r["path"]} for r, t in zip(rows, tracks_out(app, conn, rows))}

    @app.get(URL, dependencies=admin)
    def get_sound(conn=Depends(get_conn)):
        return summary(conn)

    @app.put(URL, dependencies=admin)
    def put_sound(body: Switch, conn=Depends(get_conn)):
        sound.switch(conn, body.model_dump(exclude_unset=True))
        if not any(sound.config(conn).values()):
            X.stop()
        return summary(conn)

    @app.get(URL + "/similar", dependencies=admin)
    def get_similar(limit: int = Limit, offset: int = Offset, conn=Depends(get_conn)):
        found = similar(conn)
        page = found[offset:offset + limit]
        full = files(conn, [i for g in page for i in g["ids"]])
        return {"total": len(found), "items": [{"match": g["match"], "share": g["share"], "files": [full[i] for i in g["ids"]]} for g in page]}

    @app.get(URL + "/fake", dependencies=admin)
    def get_fake(limit: int = Limit, offset: int = Offset, conn=Depends(get_conn)):
        found = fake(conn)
        page = found[offset:offset + limit]
        full = files(conn, [x["id"] for x in page])
        return {"total": len(found), "items": [{**full[x["id"]], "hz": round(x["hz"]), "source": x["source"]} for x in page]}

    @app.get(URL + "/csv", dependencies=admin)
    def export(kind: Kind, conn=Depends(get_conn)):
        rows = {r["id"]: r for r in conn.execute(f"SELECT {quality.FIELDS} FROM tracks")}
        if kind == "similar":
            return table(FILENAMES[kind], ["Para", "Ocena", "Zgodny dźwięk (%)"],
                         [([n, MATCHES[g["match"]], round(g["share"] * 100)], rows[i]) for n, g in enumerate(similar(conn), 1) for i in g["ids"]])
        return table(FILENAMES[kind], ["Dźwięk kończy się przy (Hz)", "Jak w pliku"], [([round(x["hz"]), x["source"]], rows[x["id"]]) for x in fake(conn)])

    @app.get(URL + "/check", dependencies=admin)
    def get_check(conn=Depends(get_conn)):
        return check_state(conn)

    @app.post(URL + "/check", status_code=202, dependencies=admin)
    def start_check(body: CheckRequest, conn=Depends(get_conn)):
        if not any(sound.config(conn).values()):
            raise HTTPException(409, "Najpierw włącz podobne nagrania albo fałszywą jakość")
        if app.state.quality.running():
            raise HTTPException(409, "Trwa sprawdzanie uszkodzeń. Poczekaj, aż się skończy, albo je zatrzymaj")
        if not X.start(conn, full=body.full):
            raise HTTPException(409, "Porównywanie dźwięku już trwa")
        return check_state(conn)

    @app.delete(URL + "/check", status_code=204, dependencies=admin)
    def stop_check():
        X.stop()
        return Response(status_code=204)

    @app.post(URL + "/skips", status_code=204, dependencies=admin)
    def add_skip(body: Skip, conn=Depends(get_conn)):
        sound.skip(conn, body.kind, body.ids)
        return Response(status_code=204)

    @app.delete(URL + "/skips", status_code=204, dependencies=admin)
    def remove_skip(kind: Kind, ids: list[TrackId] = Query([], max_length=2), conn=Depends(get_conn)):
        """Bez `ids` wracają wszystkie odrzucone tego rodzaju."""
        sound.unskip(conn, kind, ids)
        return Response(status_code=204)
