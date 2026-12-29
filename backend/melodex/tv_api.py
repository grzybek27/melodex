"""Karaoke na telewizorze: ekran (/api/tv, bez konta) i pilot w telefonie (/api/me/tv). Stan trzyma tv.py.

/api/tv/audio oddaje cały utwór komuś bez konta, dlatego przy każdym żądaniu sprawdzamy konto, z którym połączono ekran:
czy nadal jest zalogowane, ma pełny dostęp i włączone karaoke oraz czy widzi ten utwór. Wydajemy tylko utwór, który pilot teraz wybrał.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import access, accounts, auth, db, edits, mixes, pitch, processing, search, stems, tv, visibility
from .config import MIME_TYPES, Settings

COOKIE, COOKIE_PATH = "melodex_tv", "/api/tv"
OFF = "Karaoke na telewizorze jest wyłączone"
NOT_PAIRED = "Telewizor nie jest połączony. Wpisz kod, który widać na ekranie."
GONE = "Ten ekran nie jest już połączony"
LINES = "json_valid(l.lines) AND json_array_length(l.lines) > 0"


class Report(BaseModel):
    """Co dzieje się na ekranie; `rev` to numer polecenia, które ekran już wykonał."""
    model_config = ConfigDict(extra="forbid")
    rev: int = Field(0, ge=0)
    state: Literal["idle", "loading", "playing", "paused", "ended", "blocked", "error"] = "idle"
    position: float = Field(0, ge=0, le=10 ** 6, allow_inf_nan=False)
    duration: float = Field(0, ge=0, le=10 ** 6, allow_inf_nan=False)


class Pair(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=20)


class Command(BaseModel):
    """Pola pominięte zostają bez zmian. Z `track_id` pozostałe dotyczą już nowego utworu."""
    model_config = ConfigDict(extra="forbid")
    track_id: StrictInt | None = Field(None, ge=1, le=2 ** 53)
    semitones: StrictInt | None = Field(None, ge=pitch.MIN_SEMITONES, le=pitch.MAX_SEMITONES)
    vocals: StrictInt | None = Field(None, ge=0, le=100)
    playing: StrictBool | None = None
    seek: float | None = Field(None, ge=0, le=10 ** 6, allow_inf_nan=False)


def register(app: FastAPI) -> None:
    from .main import client_ip, get_conn, is_admin, has_full_access, load_track, require_user, serve_file, tracks_out  # main importuje ten moduł

    S: Settings = app.state.settings
    P: pitch.PitchService = app.state.pitch
    W: stems.StemsClient = app.state.stems
    screens = app.state.screens = tv.Screens()
    openings = auth.LoginLimiter(limit=30, window=600)      # na adres
    guesses = auth.LoginLimiter(limit=10, window=600)       # na konto; dobry kod się nie liczy

    def private(content: dict) -> JSONResponse:
        return JSONResponse(content, headers={"Cache-Control": "no-store"})

    def offered(conn, admin: bool) -> bool:
        on = processing.features(conn)
        return admin or on["karaoke"] and on["tv"]

    def separated(conn) -> bool:
        return {**stems.DEFAULTS, **db.get_setting(conn, "stems", {})}["enabled"]

    # --- utwór i jego plik -----------------------------------------------------------

    def ready(conn, track_id: int) -> tuple[dict, dict]:
        """Utwór, który da się zaśpiewać: rozdzielony i z tekstem, który zna czas."""
        r = dict(load_track(conn, track_id, S))
        if not conn.execute(f"SELECT 1 FROM lyrics l WHERE l.track_id = ? AND {LINES}", (track_id,)).fetchone():
            raise HTTPException(409, "Ten utwór nie ma tekstu z czasami, więc nie nadaje się do karaoke")
        job = W.job(r) if separated(conn) else None
        if not stems.usable(job) or not W.status().get("mix"):
            raise HTTPException(409, "Najpierw rozdziel ten utwór na wokal i podkład")
        return r, job

    def file_of(conn, track_id: int, semitones: int) -> tuple[dict, mixes.Spec, pitch.Job | None]:
        r, spec = dict(load_track(conn, track_id, S)), mixes.Spec(semitones)
        return r, spec, mixes.status(P, r, spec, W.job(r))

    def change_key(conn, s: tv.Screen, semitones: int, held: bool) -> None:
        """Gotowy plik gra od razu, a innego trzeba chwilę poczekać."""
        s.error = None
        if semitones == s.semitones or not semitones:
            s.want, s.held, s.semitones = None, False, semitones
            s.bump()
            return
        if not processing.features(conn)["pitch"]:
            raise HTTPException(409, "Zmiana tonacji jest wyłączona")
        r, job = ready(conn, s.track_id)
        try:
            made = mixes.request(P, W, edits.in_file(conn, r), mixes.Spec(semitones), job)
        except pitch.TooBusy:
            raise HTTPException(429, "Serwer przetwarza już inne utwory. Spróbuj za chwilę.")
        s.want, s.held = semitones, held
        settle(s, made)
        s.bump()

    def settle(s: tv.Screen, job: pitch.Job | None) -> float:
        """Przechodzi na zamówioną tonację, gdy jej plik jest gotowy. Zwraca postęp."""
        if job is not None and job.status == "ready":
            s.semitones, s.want, s.held = s.want, None, False
            s.bump()
        elif job is None or job.status == "error":
            s.error = (job and job.error) or "Nie udało się przygotować tej tonacji. Utwór gra w oryginalnej."
            s.want, s.held = None, False
            s.bump()
        return job.progress if job else 0

    def progress(conn, s: tv.Screen) -> float | None:
        if s.want is None:
            return None
        try:
            done = settle(s, file_of(conn, s.track_id, s.want)[2])
        except (stems.Offline, stems.WorkerError):
            done = settle(s, None)
        return round(done, 3) if s.want is not None else None

    def shown(conn, s: tv.Screen) -> dict | None:
        """Wybrany utwór. Usunięty albo ukryty w trakcie grania znika też z ekranu."""
        if s.track_id is None:
            return None
        try:
            r = load_track(conn, s.track_id, S)
        except HTTPException:
            s.stop()
            return None
        return {"id": r["id"], "title": r["title"], "artist": r["artist"], "duration": r["duration"]}

    # --- telewizor -------------------------------------------------------------------

    @contextmanager
    def owner(s: tv.Screen):
        """Połączenie z bazą oczami konta, z którym połączono ekran; None, gdy to konto nie ma już do tego prawa."""
        with db.closing(db.connect(S.db_path)) as conn:
            user = accounts.session_user(conn, s.account)
            if user is None or not access.full(user) or not offered(conn, user["role"] == "admin"):
                yield None, None
                return
            if visibility.narrows(conn):
                visibility.only_visible(conn, user)
            yield conn, user

    def screen(request: Request, touch: bool = False) -> tv.Screen:
        s = screens.get(request.cookies.get(COOKIE), touch)
        if s is None:
            raise HTTPException(401, GONE)
        return s

    def waiting(s: tv.Screen) -> dict:
        return {"paired": False, "code": s.code}

    @app.get("/tv")
    def short_address():
        """Adres, który da się wpisać pilotem od telewizora."""
        return RedirectResponse("/#/tv", status_code=307)

    @app.post("/api/tv")
    def open_screen(request: Request):
        """Nowy ekran z kodem albo dalszy ciąg tego samego, np. po odświeżeniu strony."""
        s = screens.get(request.cookies.get(COOKIE), touch=True)
        if s is None:
            if not openings.take(client_ip(request)):
                raise HTTPException(429, "Za dużo nowych ekranów. Spróbuj za kilka minut.")
            s = screens.open()
        resp = private({"paired": True} if s.account else waiting(s))
        resp.set_cookie(COOKIE, s.token, max_age=12 * 3600, httponly=True, samesite="strict", secure=request.url.scheme == "https", path=COOKIE_PATH)
        return resp

    @app.post("/api/tv/sync")
    def sync(body: Report, request: Request):
        """Ekran mówi, co gra, i dowiaduje się, co ma grać."""
        s = screen(request, touch=True)
        if not s.account:
            return private(waiting(s))
        with owner(s) as (conn, user), s.lock:
            if conn is None:
                screens.free(s)
                return private(waiting(s))
            s.report(body.rev, body.state, body.position, body.duration)
            track = shown(conn, s)
            making = progress(conn, s) if track else None
            url = f"{COOKIE_PATH}/audio/{s.track_id}/{s.semitones}" if track and not s.held else None
            return private({"paired": True, "who": user["name"], "rev": s.rev, "track": track, "url": url, "semitones": s.semitones, "want": s.want, "progress": making,
                            "vocals": s.vocals, "playing": s.playing, "seek": {"n": s.seeks, "to": s.seek_to}, "position": s.position})

    def current(s: tv.Screen, track_id: int) -> None:
        if not s.account or s.track_id != track_id:
            raise HTTPException(409, "Ten utwór nie jest teraz wybrany")

    @app.get("/api/tv/lines")
    def lines(request: Request, track_id: int = Query(1, ge=1, le=2 ** 53)):
        s = screen(request)
        current(s, track_id)
        with owner(s) as (conn, _user):
            if conn is None:
                raise HTTPException(401, GONE)
            load_track(conn, track_id, S)
            row = conn.execute("SELECT lines FROM lyrics WHERE track_id = ?", (track_id,)).fetchone()
        found = json.loads(row["lines"]) if row and row["lines"] else []
        return private({"lines": [{k: x[k] for k in ("start", "end", "text")} for x in found]})

    @app.api_route("/api/tv/audio/{track_id}/{semitones}", methods=["GET", "HEAD"])
    def audio(track_id: int, semitones: int, request: Request):
        """Plik miksera (4 kanały) wybranego utworu."""
        s = screen(request)
        current(s, track_id)
        with owner(s) as (conn, _user):
            if conn is None:
                raise HTTPException(401, GONE)
            if not semitones:
                code, headers, chunks = W.open_file(load_track(conn, track_id, S), "mix", request.method, request.headers)
                headers["Cache-Control"] = "no-store"
                return StreamingResponse(chunks, status_code=code, headers=headers)
            if mixes.Spec(semitones).problem:
                raise HTTPException(404, "Nie ma takiej tonacji")
            r, spec, job = file_of(conn, track_id, semitones)
        if job is None or job.status != "ready":
            raise HTTPException(409, "Ta tonacja nie jest jeszcze gotowa")
        P.touch(job)
        return serve_file(request, job.out_path, MIME_TYPES[mixes.extension(spec, r)], None)

    @app.delete("/api/tv", status_code=204)
    def close_screen(request: Request):
        if s := screens.get(request.cookies.get(COOKIE)):
            screens.drop(s)
        resp = Response(status_code=204)
        resp.delete_cookie(COOKIE, path=COOKIE_PATH)
        return resp

    # --- telefon ---------------------------------------------------------------------

    def singer(request: Request, user=Depends(require_user), conn=Depends(get_conn)) -> sqlite3.Row:
        if not has_full_access(request, conn):
            raise HTTPException(403, access.NO_ACCESS)
        if not offered(conn, is_admin(request, conn)):
            raise HTTPException(403, OFF)
        return user

    def remote(conn, s: tv.Screen | None) -> dict:
        if s is None:
            return {"paired": False}
        with s.lock:
            track = shown(conn, s)
            making = progress(conn, s) if track else None
            return {"paired": True, "online": s.online, "track": track, "semitones": s.semitones, "want": s.want, "progress": making, "error": s.error,
                    "vocals": s.vocals, "playing": s.playing, "state": s.state, "position": s.position, "duration": s.duration or (track or {}).get("duration") or 0}

    @app.get("/api/me/tv")
    def state(user=Depends(singer), conn=Depends(get_conn)):
        return private(remote(conn, screens.of(user["id"])))

    @app.post("/api/me/tv")
    def pair(body: Pair, request: Request, user=Depends(singer), conn=Depends(get_conn)):
        who = str(user["id"])
        if not guesses.take(who):
            raise HTTPException(429, "Za dużo prób. Spróbuj za kilka minut.")
        code = "".join(c for c in body.code if c in "0123456789")
        s = screens.pair(code, request.cookies.get(accounts.COOKIE), user["id"]) if len(code) == 6 else None
        if s is None:
            raise HTTPException(404, "Nie ma ekranu z takim kodem. Sprawdź, czy telewizor nadal go pokazuje.")
        guesses.release(who)
        return private(remote(conn, s))

    @app.put("/api/me/tv")
    def command(body: Command, user=Depends(singer), conn=Depends(get_conn)):
        s = screens.of(user["id"])
        if s is None:
            raise HTTPException(409, NOT_PAIRED)
        with s.lock:
            if body.track_id is not None:
                ready(conn, body.track_id)
                s.load(body.track_id)
            elif s.track_id is None and (body.playing or body.semitones or body.seek is not None):
                raise HTTPException(409, "Najpierw wybierz utwór")
            if body.vocals is not None:
                s.vocals = body.vocals
                s.bump()
            if body.seek is not None:
                s.seek(body.seek)
            if body.playing is not None:
                if body.playing and s.state == "ended":
                    s.state = "loading"
                    if body.seek is None:
                        s.seek(0)
                s.playing = body.playing
                s.bump()
            if body.semitones is not None:
                change_key(conn, s, body.semitones, held=body.track_id is not None)
            return private(remote(conn, s))

    @app.delete("/api/me/tv", status_code=204)
    def unpair(user=Depends(singer)):
        if s := screens.of(user["id"]):
            screens.free(s)
        return Response(status_code=204)

    @app.get("/api/me/tv/tracks")
    def singable(q: str = Query("", max_length=200), limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0, le=10 ** 6), user=Depends(singer), conn=Depends(get_conn)):
        """Utwory gotowe do karaoke: rozdzielone i z tekstem z czasami."""
        out = {"state": "online", "total": 0, "offset": offset, "items": []}
        if not separated(conn):
            return private({**out, "state": "off"})
        where, params = [f"EXISTS (SELECT 1 FROM lyrics l WHERE l.track_id = t.id AND {LINES})"], []
        try:
            keys = {x["key"] for x in W.call("GET", "/results", timeout=10)["items"]}
        except stems.Offline:
            return private({**out, "state": "offline"})
        except stems.WorkerError as exc:
            if exc.status != 404:
                raise
            keys = None     # starszy kontener nie ma spisu: o brakujących ścieżkach powie dopiero wybór utworu
        if keys is not None:
            have = conn.execute("SELECT id, path, mtime, size FROM tracks WHERE id IN (SELECT value FROM json_each(?))",
                                (json.dumps([int(k.split("_")[0]) for k in keys if k.split("_")[0].isdigit()]),))
            where.append("t.id IN (SELECT value FROM json_each(?))")
            params.append(json.dumps([r["id"] for r in have if W.key(r) in keys]))
        query = search.parse(q, False, False) if q.strip() else search.Query(incomplete=True)
        if query.matches_nothing:
            return private(out)
        found = search.Search(query, where, params)
        out["total"] = total = found.total(conn)
        ids = found.by_relevance(conn, total, limit, offset) if found.ranked else found.by_column(conn, "t.sort_artist, t.sort_title, t.id", limit, offset)
        out["items"] = tracks_out(app, conn, search.load_rows(conn, ids))
        return private(out)
