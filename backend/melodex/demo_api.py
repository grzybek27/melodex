"""Demo utworu z refrenem: odsłuch, poprawka administratora i ustawienia (/api/tracks/{id}/demo, /api/settings/demo)."""
from __future__ import annotations

import logging
import os
import shutil
from typing import Annotated, Any, Literal

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool, StrictInt

from . import content, content_rules, db, demo, demo_variants, pitch, preview, processing
from .config import Settings
from .content_api import Kind

log = logging.getLogger(__name__)


VARIANT = f"^({'|'.join(demo.VARIANTS)})?$"


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) < 1e9


Level = Literal["off", "full", "all"]


class DemoOrder(BaseModel):
    semitones: StrictInt = Field(0, ge=pitch.MIN_SEMITONES, le=pitch.MAX_SEMITONES)
    variant: Literal["", "instrumental", "vocals"] = ""


class VariantSettings(BaseModel):
    """Pola pominięte zostają bez zmian; limit `null` = bez limitu."""
    keys: Level | None = None
    instrumental: Level | None = None
    vocals: StrictBool | None = None
    daily_keys: StrictInt | None = Field(None, ge=1, le=demo_variants.MAX_DAILY)
    daily_instrumental: StrictInt | None = Field(None, ge=1, le=demo_variants.MAX_DAILY)


def register(app: FastAPI) -> None:
    from .main import (  # main importuje ten moduł
        current_user, get_conn, has_full_access, is_admin, load_track, require_admin, require_user, serve_file)

    S: Settings = app.state.settings
    with db.closing(db.connect(S.db_path)) as conn:
        conn.executescript(demo.SCHEMA)
        saved = db.get_setting(conn, "demo", {})
    default_mb = int(os.environ.get("MELODEX_DEMO_CACHE_MB", "1024"))
    D = app.state.demo = demo.DemoService(S.data_dir / "cache" / "demo", lambda: db.connect(S.db_path), saved.get("limit_mb", default_mb))
    C = app.state.clean
    V = app.state.demo_variants = demo_variants.StemDemos(D, app.state.stems)
    C.on_redo = V.discard

    def check_semitones(n: int) -> None:
        if not pitch.MIN_SEMITONES <= n <= pitch.MAX_SEMITONES:
            raise HTTPException(422, f"Tonacja musi być w zakresie {pitch.MIN_SEMITONES}…+{pitch.MAX_SEMITONES} półtonów")

    def load(conn, track_id: int) -> tuple[dict, demo.Plan]:
        load_track(conn, track_id, S)  # 404: brak utworu, plik niedostępny lub poza biblioteką
        track = D.load(conn, track_id)
        if track is None:
            raise HTTPException(404, "Nie znaleziono utworu")
        return track, D.plan(track, D.settings(conn)["duration"])

    def rights(request: Request, conn) -> set[str]:
        return demo_variants.rights(conn, full=has_full_access(request, conn), signed_in=current_user(request, conn) is not None)

    def allowed(request: Request, conn, semitones: int, variant: str = "") -> None:
        on = processing.features(conn)
        if not on["demo"]:
            raise HTTPException(403, "Odsłuch dem jest wyłączony")
        if semitones and not on["pitch"]:
            raise HTTPException(404, "Zmiana tonacji jest wyłączona")
        if variant and not on["stems"]:
            raise HTTPException(404, "Separacja jest wyłączona")
        needed = ({"demo-keys"} if semitones else set()) | ({f"demo-{variant}"} if variant else set())
        if needed and needed - rights(request, conn):
            if current_user(request, conn) is None:
                raise HTTPException(401, "Zaloguj się, żeby posłuchać innej wersji dema")
            raise HTTPException(403, "Ta wersja dema jest niedostępna dla Twojego konta")

    def info(conn, track_id: int, semitones: int = 0, variant: str = "") -> dict:
        track, plan = load(conn, track_id)
        job = V.job(track_id, semitones, variant) if variant else D.job(track_id, semitones)
        if D.ready(track, plan, semitones, variant):
            status = "ready"
        elif variant and job:
            status = job.status
        elif job and job.status != "error":
            status = "processing"
        else:
            status = "error" if job or plan.error else "none"
        return {"status": status, "start": plan.start, "duration": plan.duration, "source": plan.source,
                "confidence": plan.confidence}

    def order(request: Request, conn, track_id: int, semitones: int, variant: str = "", retry: bool = False):
        """Zleca brakującą wersję. Limity konta obejmują tylko nowe zlecenia: trwające zadanie jest wspólne dla wszystkich."""
        if not semitones and not variant:
            return D.request(track_id, 0)
        user, kind = current_user(request, conn), "instrumental" if variant else "keys"
        old = V.job(track_id, semitones, variant) if variant else D.job(track_id, semitones)
        free = user is None or preview.fake(user) or is_admin(request, conn) or (not variant and has_full_access(request, conn))
        entry = None if free else (user["id"], kind, track_id, 0 if variant else semitones)
        paid = False
        try:
            paid = bool(entry) and (old is None or old.status == "error") and demo_variants.charge(conn, *entry)
            if variant:
                job = V.request(track_id, semitones, variant, user["id"], limited=not free)
            else:
                job = D.request(track_id, semitones, user=None if free else user["id"], retry=retry)
        except demo_variants.LimitReached:
            raise HTTPException(429, f"Dzienny limit nowych {'instrumentali' if variant else 'tonacji'} jest wykorzystany. Gotowe wersje nadal działają.")
        except (pitch.TooBusy, demo.UserBusy) as exc:
            if paid:
                demo_variants.refund(conn, *entry)
            if isinstance(exc, demo.UserBusy):
                raise HTTPException(429, "Poczekaj, aż będą gotowe Twoje poprzednie zlecenia.")
            raise
        if paid and job.status == "error":  # tej wersji ostatnio nie dało się zrobić i jeszcze jej nie ponawiamy
            demo_variants.refund(conn, *entry)
        return job

    def muted(request: Request, conn, track: dict, plan: demo.Plan, semitones: int, variant: str, mask: int, order: bool):
        """Wersja bez niepożądanych treści (`mask`): (status, plik, opis) z CleanService.demo; None, gdy zwykła jest w porządku."""
        if not (processing.features(conn)["clean"] or is_admin(request, conn)):
            raise HTTPException(403, "Odtwarzanie bez niepożądanych treści jest wyłączone")
        if variant == "instrumental":       # nie ma w nim słów
            return None
        if variant:
            return "refused", None, {"muted": 0, "unplaced": 0, "message": "Sam wokal nie ma wersji bez niepożądanych treści."}
        if plan.start is None:              # najpierw trzeba wiedzieć, który to fragment
            if order and D.request(track["id"], 0).status == "error":
                raise HTTPException(422, "Nie udało się przygotować dema tego utworu")
            return ("processing", None, {}) if order else None
        found = C.demo(conn, D, track, plan, semitones, mask, order=order and not semitones)
        if order and semitones and found[0] in ("none", "error"):
            user = current_user(request, conn)
            entry = (user["id"], "keys", track["id"], semitones) if user and not preview.fake(user) and not has_full_access(request, conn) else None
            try:                            # ten sam dzienny limit nowych tonacji co w zwykłym demie
                paid = bool(entry) and demo_variants.charge(conn, *entry)
            except demo_variants.LimitReached:
                raise HTTPException(429, "Dzienny limit nowych tonacji jest wykorzystany. Gotowe wersje nadal działają.")
            try:
                found = C.demo(conn, D, track, plan, semitones, mask, order=True)
            except pitch.TooBusy:
                if paid:
                    demo_variants.refund(conn, *entry)
                raise
        return None if found[0] == "plain" else found

    def serve_demo(request: Request, conn, track_id: int, semitones: int = 0, variant: str = "", clean: int = 0) -> Response:
        """`clean`: rodzaje treści do wyciszenia (bity); 0 = zwykłe demo."""
        allowed(request, conn, semitones, variant)
        track, plan = load(conn, track_id)
        if clean:
            app.state.processing.listened(conn, track_id, demo=True)    # bez tekstu nie wiadomo, co wyciszyć: rozpozna się w tle
            try:
                found = muted(request, conn, track, plan, semitones, variant, clean, True)
            except pitch.TooBusy:
                raise HTTPException(429, "Serwer przygotowuje już inne utwory. Spróbuj za chwilę.")
            if found:
                status, path, about = found
                if status == "ready":
                    try:
                        os.utime(path)
                        return serve_file(request, path, "audio/mpeg", None)
                    except FileNotFoundError:  # usunięty przez sprzątanie w tej samej chwili: następne żądanie zrobi go od nowa
                        pass
                if status in ("refused", "error"):
                    raise HTTPException(409, about["message"] or "Nie udało się przygotować wersji bez niepożądanych treści")
                return JSONResponse({"status": "processing"}, status_code=202, headers={"Cache-Control": "no-store"})
        if not variant and plan.source != "manual":  # refren z tekstu jest pewniejszy: brakujący tekst rozpozna się w tle, a demo poprawi samo
            app.state.processing.listened(conn, track_id, demo=True)
        if path := D.ready(track, plan, semitones, variant):
            try:
                os.utime(path)  # ostatnio używany: sprzątanie usunie go później
                return serve_file(request, path, "audio/mpeg", None)
            except FileNotFoundError:  # usunięty przez sprzątanie w tej samej chwili
                pass
        if variant:  # separacja jest droga, więc zleca ją tylko świadomy POST
            raise HTTPException(409, "Ta wersja nie jest jeszcze gotowa")
        try:
            job = order(request, conn, track_id, semitones)
        except pitch.TooBusy:
            raise HTTPException(429, "Serwer przygotowuje już inne dema. Spróbuj za chwilę.")
        if job.status == "error":
            raise HTTPException(422, "Nie udało się przygotować dema tego utworu")
        return JSONResponse({"status": "processing"}, status_code=202, headers={"Cache-Control": "no-store"})

    app.state.serve_demo = serve_demo  # to samo oddaje /stream osobom bez pełnego dostępu (main.py)

    @app.api_route("/api/tracks/{track_id}/demo", methods=["GET", "HEAD"])
    def get_demo(track_id: int, request: Request, semitones: int = Query(0), variant: str = Query("", pattern=VARIANT), clean: bool = False, kinds: Annotated[list[Kind], Query(max_length=20)] = [], conn=Depends(get_conn)):
        check_semitones(semitones)
        return serve_demo(request, conn, track_id, semitones, variant, content.mask(kinds or ["vulgar"]) if clean else 0)

    @app.post("/api/tracks/{track_id}/demo", dependencies=[Depends(require_user)])
    def order_demo(track_id: int, body: DemoOrder, request: Request, conn=Depends(get_conn)):
        """Inna tonacja, instrumental albo jedno i drugie; dźwięk oddaje potem GET."""
        if not body.semitones and not body.variant:
            raise HTTPException(422, "Wybierz inną tonację albo wersję")
        allowed(request, conn, body.semitones, body.variant)
        track, plan = load(conn, track_id)
        if not D.ready(track, plan, body.semitones, body.variant):
            if body.variant and not V.available():
                raise HTTPException(503, demo_variants.OFFLINE)
            try:
                job = order(request, conn, track_id, body.semitones, body.variant, retry=True)
            except pitch.TooBusy:
                raise HTTPException(429, "Serwer przygotowuje już inne dema. Spróbuj za chwilę.")
            if job.status == "error":
                raise HTTPException(422, "Nie udało się przygotować tej wersji. Spróbuj za kilkanaście minut.")
        out = info(conn, track_id, body.semitones, body.variant)
        return JSONResponse(out, status_code=200 if out["status"] == "ready" else 202)

    @app.get("/api/tracks/{track_id}/demo/variants")
    def demo_versions(track_id: int, request: Request, user=Depends(require_user), conn=Depends(get_conn)):
        """Co to konto może zrobić z demem tego utworu oraz gotowe i przygotowywane wersje; nieudane widzi ten, kto je zlecił."""
        can = rights(request, conn)
        track, plan = load(conn, track_id)
        variants = [v for v in demo.VARIANTS if f"demo-{v}" in can]
        items = []
        for variant in ("", *variants):
            for n in range(pitch.MAX_SEMITONES, pitch.MIN_SEMITONES - 1, -1) if "demo-keys" in can else (0,):
                if not n and not variant:
                    continue
                job = V.job(track_id, n, variant) if variant else D.job(track_id, n)  # przed ready(): inaczej właśnie skończone zadanie by zniknęło
                if D.ready(track, plan, n, variant):
                    status = "ready"
                else:
                    if job is None or (job.status == "error" and user["id"] not in (job.users if variant else (job.user,))):
                        continue
                    status = job.status
                items.append({"semitones": n, "variant": variant, "status": status, "error": job.error if status == "error" and variant else None})
        limit = lambda kind, free: None if free else demo_variants.left(conn, user["id"], kind)  # noqa: E731
        admin = is_admin(request, conn)
        return JSONResponse({"keys": "demo-keys" in can, "variants": variants, "available": bool(variants) and V.available(),
                             "left": {"keys": limit("keys", has_full_access(request, conn)), "instrumental": limit("instrumental", admin)},
                             "items": items}, headers={"Cache-Control": "no-store"})

    @app.get("/api/tracks/{track_id}/demo/info")
    def demo_info(track_id: int, request: Request, semitones: int = Query(0), variant: str = Query("", pattern=VARIANT), clean: bool = False, kinds: Annotated[list[Kind], Query(max_length=20)] = [], conn=Depends(get_conn)):
        """`clean`: wersja bez niepożądanych treści (`kinds`, domyślnie wulgaryzmy). `refused` = nie wiadomo, co wyciszyć; `muted` = 0 znaczy, że gra zwykłe demo.
        `present`: rodzaje treści w całym utworze, jak w /clean."""
        check_semitones(semitones)
        allowed(request, conn, semitones, variant)
        out = info(conn, track_id, semitones, variant)
        if clean:
            track, plan = load(conn, track_id)
            out |= {"muted": 0, "unplaced": 0, "message": None}
            if found := muted(request, conn, track, plan, semitones, variant, content.mask(kinds or ["vulgar"]), False):
                out |= {**found[2], "status": found[0]}
            if processing.features(conn)["content"] or is_admin(request, conn):
                out["present"] = C.analysis(conn, track).found(content_rules.ALL)
        return out

    def changed(conn, track_id: int) -> dict:
        """Nowe demo robi się od razu; pełna kolejka nie szkodzi, bo zrobi się przy pierwszym odsłuchu."""
        D.forget(track_id)
        track, plan = load(conn, track_id)
        if not D.ready(track, plan, 0):
            try:
                D.request(track_id, 0)
            except pitch.TooBusy:
                pass
        return info(conn, track_id)

    @app.put("/api/tracks/{track_id}/demo", dependencies=[Depends(require_admin)])
    def put_demo(track_id: int, body: Any = Body(None), conn=Depends(get_conn)):
        track, _ = load(conn, track_id)
        body = body if isinstance(body, dict) else {}
        start, length = body.get("start"), body.get("duration")
        total = track["duration"]
        if not _number(start) or start < 0:
            raise HTTPException(422, "Podaj początek dema w sekundach")
        shortest = min(demo.MIN_SECONDS, total) if total else demo.MIN_SECONDS
        if length is not None and (not _number(length) or not shortest <= length <= demo.MAX_SECONDS):
            raise HTTPException(422, f"Długość dema musi być w zakresie {demo.MIN_SECONDS}–{demo.MAX_SECONDS} s")
        if total:
            wanted = length if length is not None else min(D.settings(conn)["duration"], total * demo.MAX_SHARE)
            if start + wanted > total + 0.05:
                raise HTTPException(422, "Demo nie mieści się w utworze")
            if length is None:
                length = wanted if wanted < D.settings(conn)["duration"] else None  # krótki utwór: nie rośnie z ustawieniem
        conn.execute("INSERT INTO track_demos(track_id, manual_start, manual_duration) VALUES(?, ?, ?) ON CONFLICT(track_id) "
                     "DO UPDATE SET manual_start=excluded.manual_start, manual_duration=excluded.manual_duration",
                     (track_id, start, length))
        return changed(conn, track_id)

    @app.delete("/api/tracks/{track_id}/demo", dependencies=[Depends(require_admin)])
    def delete_demo(track_id: int, conn=Depends(get_conn)):
        load(conn, track_id)
        conn.execute("UPDATE track_demos SET manual_start = NULL, manual_duration = NULL WHERE track_id = ?", (track_id,))
        return changed(conn, track_id)

    def settings_out(conn) -> dict:
        cfg = D.settings(conn)
        state = D.progress()
        return {"duration": cfg["duration"], "min_duration": demo.MIN_SECONDS, "max_duration": demo.MAX_SECONDS,
                "state": {"running": D.filling, **state}, "limit_mb": D.cache_limit // (1024 * 1024), "min_limit_mb": demo.MIN_LIMIT_MB, "max_limit_mb": demo.MAX_LIMIT_MB,
                "free_bytes": shutil.disk_usage(D.cache_dir).free, **D.usage()}

    @app.get("/api/settings/demo", dependencies=[Depends(require_admin)])
    def get_demo_settings(conn=Depends(get_conn)):
        return settings_out(conn)

    @app.put("/api/settings/demo", dependencies=[Depends(require_admin)])
    def put_demo_settings(body: Any = Body(None), conn=Depends(get_conn)):
        body = body if isinstance(body, dict) else {}
        cfg = D.settings(conn)
        if "duration" in body:
            if not _number(body["duration"]) or not demo.MIN_SECONDS <= body["duration"] <= demo.MAX_SECONDS:
                raise HTTPException(422, f"Długość dema musi być w zakresie {demo.MIN_SECONDS}–{demo.MAX_SECONDS} s")
            cfg["duration"] = body["duration"]
        if "limit_mb" in body:
            if not isinstance(body["limit_mb"], int) or not _number(body["limit_mb"]) or not demo.MIN_LIMIT_MB <= body["limit_mb"] <= demo.MAX_LIMIT_MB:
                raise HTTPException(422, f"Limit miejsca musi być w zakresie {demo.MIN_LIMIT_MB}–{demo.MAX_LIMIT_MB} MB")
            cfg["limit_mb"] = body["limit_mb"]
        db.set_setting(conn, "demo", {k: cfg[k] for k in ("duration", "limit_mb") if k in cfg})
        if "limit_mb" in body:
            D.set_limit(body["limit_mb"])
        D.poke()
        return settings_out(conn)

    # --- inne wersje dema: kto i ile (administrator) ---------------------------------------

    def variants_out(conn) -> dict:
        on = processing.features(conn)
        return {**demo_variants.config(conn), "max_daily": demo_variants.MAX_DAILY,
                "features": {k: on[k] for k in ("demo", "pitch", "stems")}, "stems_online": V.available()}

    @app.get("/api/settings/demo/variants", dependencies=[Depends(require_admin)])
    def get_variant_settings(conn=Depends(get_conn)):
        return variants_out(conn)

    @app.put("/api/settings/demo/variants", dependencies=[Depends(require_admin)])
    def put_variant_settings(body: VariantSettings, conn=Depends(get_conn)):
        changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None or k.startswith("daily_")}
        with db.transaction(conn):
            db.set_setting(conn, demo_variants.SETTING, {**demo_variants.config(conn), **changes})
        return variants_out(conn)
