"""Ustawienia → „Duplikaty i jakość” (/api/settings/quality). Tylko odczyt: żaden endpoint nie zmienia plików muzyki."""
from __future__ import annotations

import csv
import io
import re
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from pydantic import BaseModel

from . import filewrites, merges, quality, search
from .config import Settings

Below = Query(quality.BELOW, ge=32, le=512)
Limit, Offset = Query(20, ge=1, le=100), Query(0, ge=0, le=2**31)
FILENAMES = {"duplicates": "melodex-duplikaty.csv", "damaged": "melodex-uszkodzone.csv", "low": "melodex-niski-bitrate.csv"}
PROBLEM_NAMES = {"unreadable": "Nie odtwarza się", "truncated": "Ucięty", "errors": "Błędy w nagraniu", "header": "Nieczytelny nagłówek"}

_FORMULA = re.compile(r"^\s*[=+\-@\uff1d\uff0b\uff0d\uff20]|^[\t\r\n]")


class CheckRequest(BaseModel):
    full: bool = False


def cell(value) -> str:
    """Tytuł „=HYPERLINK(…)” ma zostać tekstem: arkusz nie wykona komórki, która zaczyna się apostrofem."""
    s = "" if value is None else str(value)
    return f"'{s}" if _FORMULA.match(s) else s


def table(filename: str, columns: list[str], rows: list[tuple[list, object]]) -> Response:
    """Cała lista do arkusza: średniki i BOM, bo tak otwiera ją polski Excel. `rows`: [(wartości kolumn, wiersz utworu)]."""
    from .main import content_disposition

    out = io.StringIO()
    write = csv.writer(out, delimiter=";", quoting=csv.QUOTE_ALL)
    write.writerow([*columns, "Wykonawca", "Tytuł", "Format", "Bitrate (kb/s)", "Rozmiar (bajty)", "Długość (s)", "Ścieżka"])
    write.writerows([cell(v) for v in (*first, r["artist"], r["title"], r["format"], r["bitrate"], r["size"], None if r["duration"] is None else round(r["duration"]), r["path"])] for first, r in rows)
    return Response(("\ufeff" + out.getvalue()).encode("utf-8", "replace"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": content_disposition(filename), "Cache-Control": "no-store"})


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin, tracks_out  # main importuje ten moduł

    S: Settings = app.state.settings
    Q = app.state.quality = quality.QualityService(S.db_path, S.data_dir / "sprawdzone-pliki.json")
    admin = [Depends(require_admin)]

    def count(conn) -> int:
        return conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]

    def files(conn, ids: list[int]) -> dict[int, dict]:
        rows = search.load_rows(conn, ids)
        return {r["id"]: {"track": t, "path": r["path"]} for r, t in zip(rows, tracks_out(app, conn, rows))}

    def compared(conn) -> tuple[list[dict], int]:
        return quality.undecided(conn, quality.duplicates(conn, {i for i, _, _ in Q.problems(conn)[0]}))

    def groups(conn) -> list[dict]:
        return compared(conn)[0]

    def check_state(conn) -> dict:
        found, checked = Q.problems(conn)
        return {**Q.state(count(conn), checked), "damaged": len(found)}

    @app.get("/api/settings/quality", dependencies=admin)
    def summary(below: int = Below, conn=Depends(get_conn)):
        dup, kept = compared(conn)
        return {"writes": filewrites.load(conn)["on"], "duplicates": {"kept": kept, "groups": len(dup), "files": sum(len(g["files"]) for g in dup), "bytes": sum(g["bytes"] for g in dup),
                               "identical": sum(g["match"] == "content" for g in dup)},
                "merged": merges.total(conn), "low": quality.low_count(conn, below), "check": check_state(conn)}

    @app.get("/api/settings/quality/duplicates", dependencies=admin)
    def duplicates(limit: int = Limit, offset: int = Offset, conn=Depends(get_conn)):
        dup = groups(conn)
        page = dup[offset:offset + limit]
        full = files(conn, [r["id"] for g in page for r in g["files"]])
        items = [{"match": g["match"], "bytes": g["bytes"],
                  "files": [{**full[r["id"]], "best": r["id"] in g["best"]} for r in g["files"] if r["id"] in full]} for g in page]
        return {"total": len(dup), "items": items}

    @app.get("/api/settings/quality/damaged", dependencies=admin)
    def damaged(limit: int = Limit, offset: int = Offset, conn=Depends(get_conn)):
        found, _ = Q.problems(conn)
        page = found[offset:offset + limit]
        full = files(conn, [i for i, _, _ in page])
        return {"total": len(found), "items": [{**full[i], "problem": code, "detail": detail} for i, code, detail in page if i in full]}

    @app.get("/api/settings/quality/low", dependencies=admin)
    def low(below: int = Below, limit: int = Limit, offset: int = Offset, conn=Depends(get_conn)):
        rows = quality.low(conn, below, limit, offset)
        return {"total": quality.low_count(conn, below), "below": below,
                "items": [{"track": t, "path": r["path"]} for r, t in zip(rows, tracks_out(app, conn, rows))]}

    @app.get("/api/settings/quality/csv", dependencies=admin)
    def export(kind: Literal["duplicates", "damaged", "low"], below: int = Below, conn=Depends(get_conn)):
        if kind == "duplicates":
            return table(FILENAMES[kind], ["Grupa", "Najlepsza jakość"], [([n, "tak" if r["id"] in g["best"] else ""], r) for n, g in enumerate(groups(conn), 1) for r in g["files"]])
        if kind == "damaged":
            rows = {r["id"]: r for r in conn.execute(f"SELECT {quality.FIELDS} FROM tracks")}
            return table(FILENAMES[kind], ["Problem", "Opis"], [([PROBLEM_NAMES[code], detail], rows[i]) for i, code, detail in Q.problems(conn)[0] if i in rows])
        return table(FILENAMES[kind], [], [([], r) for r in quality.low(conn, below, -1, 0)])

    @app.get("/api/settings/quality/check", dependencies=admin)
    def get_check(conn=Depends(get_conn)):
        return check_state(conn)

    @app.post("/api/settings/quality/check", status_code=202, dependencies=admin)
    def start_check(body: CheckRequest, conn=Depends(get_conn)):
        if app.state.sound.running():
            raise HTTPException(409, "Trwa porównywanie dźwięku. Poczekaj, aż się skończy, albo je zatrzymaj")
        if not Q.start(conn, full=body.full):
            raise HTTPException(409, "Sprawdzanie plików już trwa")
        return check_state(conn)

    @app.delete("/api/settings/quality/check", status_code=204, dependencies=admin)
    def stop_check():
        Q.stop()
        return Response(status_code=204)
