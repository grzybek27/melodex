"""Ustawienia → Kolejka: pełny widok pracy kontenera separacji (/api/settings/stems/queue/view) i zmiany wielu zadań naraz.

Kolejność wykonania: zlecenia w kontenerze, zlecenia czekające w Melodexie, a po nich praca na zapas: to, co już przyjął
kontener, i utwory, które trwający przebieg biblioteki dopiero zleci. Tych ostatnich bywają tysiące, więc lista jest
stronicowana, a dane utworów czytamy tylko dla widocznej strony.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Callable, Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field, model_validator

from . import asr, clean, db, media, processing, search, stems
from .text import fold

PAGE_MAX = 100
BATCH_MAX = 500
FAILED_SHOWN = 100
RECENT_SHOWN = 20
SAMPLES, FADE = 20, 0.7     # tempo: tyle ostatnich zadań tego samego rodzaju, każde starsze waży 0,7 nowszego
FRAGMENT = 10 ** 12         # druga liczba klucza fragmentu, zob. StemsClient.fragment_key
BASIC = "kim"               # podstawowy model separacji; pozostałe wybory mają własne tempo
MIN_PROGRESS = 0.1          # od tego miejsca własne tempo zadania jest pewniejsze niż średnia
STATUS_TTL = 10.0           # stan kontenera liczy też zajęte miejsce, więc nie pytamy o niego przy każdym odświeżeniu
REASONS = {
    "file": "Nie da się odczytać tego pliku. Sprawdź, czy utwór się odtwarza.",
    "unreadable": "Melodex nie mógł otworzyć pliku utworu. Sprawdź, czy plik nadal jest w bibliotece.",
    "memory": "Zabrakło pamięci w kontenerze separacji. Przydziel mu więcej RAM i spróbuj ponownie.",
    "space": "Zabrakło miejsca na dysku kontenera separacji. Usuń gotowe ścieżki albo powiększ dysk.",
    "timeout": "Praca trwała zbyt długo i została przerwana.",
}
FAILED = {"stems": "Nie udało się rozdzielić utworu.", "lyrics": "Nie udało się rozpoznać tekstu.", "instruments": "Nie udało się usunąć instrumentów."}


class Ref(BaseModel):
    kind: Literal["stems", "lyrics", "instruments"]
    key: str = Field(pattern=r"^\d{1,18}_\d{1,18}$")


class Batch(BaseModel):
    action: Literal["first", "remove", "retry"]
    items: list[Ref] = Field(default_factory=list, max_length=BATCH_MAX)
    failed: bool = False        # wszystkie nieudane zamiast `items`

    @model_validator(mode="after")
    def one_target(self) -> "Batch":
        if self.failed == bool(self.items) or (self.failed and self.action == "first"):
            raise ValueError("podaj items albo failed")
        return self


def id_of(key: str) -> int:
    return int(key.split("_")[0])


def is_fragment(key: str) -> bool:
    return int(key.split("_")[1]) >= FRAGMENT


def forget_orders(service: clean.CleanService, conn, kind: str, key: str) -> None:
    """Usunięte z kolejki rozdzielanie nie wróci do niej ze zlecenia wersji bez niepożądanych treści. Rozpoznawanie pilnuje tego w AsrService.cancel.
    Usunięcie starego błędu z listy nie dotyczy zlecenia, które właśnie czeka na nową próbę."""
    track = conn.execute("SELECT * FROM tracks WHERE id = ?", (id_of(key),)).fetchone() if kind == "stems" else None
    if track is None or service.worker.key(track) != key:       # fragment dema albo plik zmieniony od zlecenia
        return
    job = service.worker.job_by_key(key)
    if job and job["status"] in ("queued", "processing"):
        service.drop(conn, lambda track_id: track_id == track["id"], "stems")


def work(kind: str, key: str, model: str | None) -> str:
    """Rodzaj pracy o wspólnym tempie. Krótkie fragmenty osobno, bo przeważa w nich wczytywanie modelu."""
    return f"lyrics:{model or asr.DEFAULT_MODEL}" if kind == "lyrics" else kind if kind == "instruments" else "fragment" if is_fragment(key) else "stems" if model in (None, BASIC) else f"stems:{model}"


def paces(history: list[dict]) -> dict[str, float]:
    """{rodzaj: ile sekund trwa sekunda nagrania} z ukończonych zadań, najnowsze pierwsze. Zmiana modelu lub liczby
    rdzeni zmienia tempo, dlatego najnowsze ważą najwięcej."""
    sums: dict[str, list] = {}
    for e in history:
        if e["duration"] <= 0:
            continue
        s = sums.setdefault(work(e["kind"], e["key"], e["model"]), [0.0, 0.0, 0])
        if s[2] < SAMPLES:
            weight = FADE ** s[2]
            s[0] += weight * e["seconds"] / e["duration"]
            s[1] += weight
            s[2] += 1
    return {k: total / weight for k, (total, weight, _) in sums.items()}


def left_of(job: dict, cost: float | None) -> float | None:
    """Ile jeszcze potrwa bieżące zadanie; None = jeszcze nie wiadomo. Stary kontener nie podaje czasu od startu."""
    elapsed, p = job.get("elapsed"), job["progress"]
    if elapsed is None:
        return None if cost is None else cost * (1 - p)
    if p >= MIN_PROGRESS:
        return elapsed * (1 - p) / p
    return cost - elapsed if cost is not None and cost > elapsed else None


def register(app: FastAPI, worker_queue: Callable[[], dict], drop: Callable[[str, str], None]) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    W: stems.StemsClient = app.state.stems
    A: asr.AsrService = app.state.asr
    P: processing.ProcessingService = app.state.processing
    C: clean.CleanService = app.state.clean
    ADMIN = [Depends(require_admin)]
    cached: dict = {"at": 0.0, "info": None}

    def worker_info() -> dict | None:
        """Zasoby kontenera; tylko to, co sam podaje."""
        if cached["info"] is None or time.monotonic() - cached["at"] > STATUS_TTL:
            try:
                s = W.status() or {}
            except (stems.Offline, stems.WorkerError):
                return None
            system, jobs = s.get("system") or {}, s.get("jobs") or {}
            cached.update(at=time.monotonic(), info={
                "version": s.get("version"), "cpus": system.get("cpus"), "model": (s.get("config") or {}).get("separation_model"), "threads": (s.get("config") or {}).get("threads"),
                "cpu": system.get("cpu"), "memory": system.get("memory"), "disk": system.get("disk"),
                "active": jobs.get("active_kind") or ("stems" if jobs.get("active") else None), "queued": jobs.get("queued", 0)})
        return cached["info"]

    def rows(conn, ids) -> dict:
        return {r["id"]: r for r in conn.execute("SELECT * FROM tracks WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(list(ids)),))}

    def item(kind: str, key: str, r, job: dict | None = None, **more) -> dict:
        """`r`: utwór z biblioteki albo None; `job`: wpis z kontenera, jeśli jest."""
        known, job = r is not None, job or {}
        return {"kind": kind, "key": key, "track_id": r["id"] if known else None,
                "title": r["title"] if known else job.get("title") or "", "artist": r["artist"] if known else job.get("artist") or "",
                "cover_url": f"/api/tracks/{r['id']}/cover?v={media.cover_version(r)}" if known and r["has_cover"] else None,
                "part": kind == "stems" and is_fragment(key), "duration": job["duration"] if job else r["duration"], **more}

    # --- podgląd -----------------------------------------------------------------------

    def failed_items(conn, jobs: list[dict], limit: int | None = None) -> tuple[int, list[dict]]:
        """(ile wszystkich, najnowsze). Błędy separacji trzyma kontener, a błędy tekstów Melodex."""
        broken = [j for j in reversed(jobs) if j["status"] == "error"]
        tracks, demos, reasons = rows(conn, {id_of(j["key"]) for j in broken}), app.state.demo_variants.failed(), db.get_setting(conn, "asr_errors", {})

        def why(kind: str, reason, text) -> str:
            return REASONS.get(reason) or (f"{text.rstrip('.')}." if text else FAILED[kind])

        out = []
        for j in broken:
            r = tracks.get(id_of(j["key"]))
            fragment = j["kind"] == "stems" and is_fragment(j["key"])
            out.append(item(j["kind"], j["key"], r, j, error=why(j["kind"], j.get("reason"), j["error"]), retry=r is not None and (not fragment or r["id"] in demos)))
        where = "FROM asr_jobs j JOIN tracks t ON t.id = j.track_id WHERE j.state='error' AND t.id NOT IN (SELECT value FROM json_each(?))"
        listed = json.dumps([id_of(j["key"]) for j in broken if j["kind"] == "lyrics"])
        total = len(out) + conn.execute(f"SELECT COUNT(*) {where}", (listed,)).fetchone()[0]
        for r in conn.execute(f"SELECT t.* {where} ORDER BY j.rowid DESC LIMIT ?", (listed, -1 if limit is None else max(0, limit - len(out)))):
            saved = reasons.get(str(r["id"])) or {}
            out.append(item("lyrics", W.key(r), r, error=why("lyrics", saved.get("reason"), saved.get("text")), retry=True))
        return total, out[:limit]

    def matcher(conn, q: str, queued: list[dict]) -> Callable[[str, str | None, int], bool]:
        """Szukanie po tytule i wykonawcy: każde słowo jest początkiem któregoś słowa, bez polskich znaków i wielkości liter."""
        if not q.strip():
            return lambda kind, key, track_id: True
        words = search._WORD.findall(fold(q))[:search.MAX_TERMS]
        if not words:
            return lambda kind, key, track_id: False
        found = {r[0] for r in conn.execute("SELECT rowid FROM tracks_fts WHERE tracks_fts MATCH ?",
                                            (" AND ".join(f'{{title artist}} : "{w}"*' for w in words),))}
        gone = set()    # utworów usuniętych z biblioteki nie ma w indeksie
        for j in queued:
            names = search._WORD.findall(fold(f"{j['title']} {j['artist']}"))
            if all(any(n.startswith(w) for n in names) for w in words):
                gone.add((j["kind"], j["key"]))
        return lambda kind, key, track_id: track_id in found or (kind, key) in gone

    def view(conn, kind: str, q: str, limit: int, offset: int) -> dict:
        data = worker_queue()
        jobs, history, paused = data["jobs"], data.get("history"), data["paused"]
        pace, default = paces(history or []), f"lyrics:{asr.DEFAULT_MODEL}"
        if default not in pace and (measured := P.lyrics_pace(conn)) is not None:   # stary kontener nie mierzy, a Melodex tak
            pace[default] = measured

        def cost(job_kind: str, key: str, model, duration) -> float | None:
            speed = pace.get(work(job_kind, key, model))
            return None if speed is None or not duration else speed * duration

        tracks = rows(conn, {id_of(j["key"]) for j in jobs if j["status"] != "error"})
        now, ahead = [], 0.0
        for j in jobs:
            if j["status"] == "processing":
                left = left_of(j, cost(j["kind"], j["key"], j.get("model"), j["duration"]))
                ahead = None if ahead is None or left is None else ahead + left
                now.append(item(j["kind"], j["key"], tracks.get(id_of(j["key"])), j, background=j["background"], progress=j["progress"],
                                elapsed=j.get("elapsed"), left=None if left is None else round(left)))

        # Czekające: (rodzaj, klucz, id utworu, model, długość, na zapas). Klucz utworów z bazy liczymy dopiero dla widocznej strony.
        queued = [j for j in jobs if j["status"] == "queued"]
        here = {id_of(j["key"]) for j in jobs if j["kind"] == "lyrics" and (r := tracks.get(id_of(j["key"]))) is not None and W.key(r) == j["key"]}
        theirs = [(j["kind"], j["key"], id_of(j["key"]), j.get("model"), j["duration"], j["background"]) for j in queued]
        ours = [("lyrics", None, r["id"], r["model"], r["duration"], not (r["manual"] or r["demand"])) for r in conn.execute(
            "SELECT t.id, t.duration, j.model, j.manual, j.demand FROM asr_jobs j JOIN tracks t ON t.id = j.track_id "
            "WHERE j.state='waiting' ORDER BY j.manual DESC, j.demand DESC, j.rowid") if r["id"] not in here]
        scope = A.run(conn)
        library = [("lyrics", None, r["id"], asr.DEFAULT_MODEL, r["duration"], True)
                   for r in (A.candidates(conn, scope.since) if scope else []) if r["id"] not in here]
        waiting = [x for x in theirs + ours if not x[5]] + [x for x in theirs + ours if x[5]] + library

        until = (db.get_setting(conn, "processing_run") or {}).get("until") if scope else None
        window = (datetime.strptime(until, processing.MINUTE) - P.now()).total_seconds() if until else None
        matches = matcher(conn, q, queued)
        matched, page = 0, []
        for n, (job_kind, key, track_id, model, duration, background) in enumerate(waiting, 1):
            takes = cost(job_kind, key or "0_0", model, duration)
            if kind in ("all", job_kind) and matches(job_kind, key, track_id):
                if offset <= matched < offset + limit:
                    # Wstrzymana kolejka nie ma godziny startu, a praca na zapas nie zacznie się po końcu swojego okna.
                    late = background and window is not None and ahead is not None and ahead > window
                    page.append((n, job_kind, key, track_id, background, None if paused or late or ahead is None else round(ahead),
                                 None if takes is None else round(takes)))
                matched += 1
            ahead = None if ahead is None or takes is None else ahead + takes
        by_key = {(j["kind"], j["key"]): j for j in queued}
        shown, items = rows(conn, {x[3] for x in page}), []
        for n, job_kind, key, track_id, background, starts, takes in page:
            r = shown.get(track_id)
            if key is None and r is None:       # właśnie usunięty przez skan
                continue
            items.append(item(job_kind, key or W.key(r), r, by_key.get((job_kind, key)), background=background, position=n, starts_in=starts, takes=takes))

        worker = worker_info()
        failed_total, failed = failed_items(conn, jobs, FAILED_SHOWN)
        done = (history or [])[:RECENT_SHOWN]
        finished = rows(conn, {id_of(e["key"]) for e in done})
        recent = [item(e["kind"], e["key"], finished.get(id_of(e["key"])), e, seconds=round(e["seconds"]),
                       finished=datetime.fromtimestamp(e["finished"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")) for e in done]
        return {"state": "online", "paused": paused, "now": now, "waiting": {"total": len(waiting), "matched": matched, "offset": offset, "items": items},
                "failed": {"total": failed_total, "items": failed}, "recent": None if history is None else recent,
                "seconds": None if ahead is None else round(ahead), "pace": {"stems": pace.get(work("stems", "0_0", (worker or {}).get("model"))), "lyrics": pace.get(default)},
                "library": len(library), "until": until, "worker": worker}

    @app.get("/api/settings/stems/queue/view", dependencies=ADMIN)
    def get_view(kind: Literal["all", "stems", "lyrics"] = "all", q: str = Query("", max_length=200), limit: int = Query(25, ge=1, le=PAGE_MAX),
                 offset: int = Query(0, ge=0, le=10 ** 9), conn=Depends(get_conn)):
        """Brak kontenera albo stara wersja to zwykły stan strony, nie błąd."""
        worker = None
        try:
            return view(conn, kind, q, limit, offset)
        except stems.Offline:
            state = "offline" if W.installed else "not_installed"
        except HTTPException:
            state, worker = "outdated", worker_info()
        return {"state": state, "paused": False, "now": [], "waiting": {"total": 0, "matched": 0, "offset": 0, "items": []},
                "failed": {"total": 0, "items": []}, "recent": None, "seconds": None, "pace": {"stems": None, "lyrics": None},
                "library": 0, "until": None, "worker": worker}

    # --- zmiany ------------------------------------------------------------------------

    def lyrics_track(conn, ref: Ref):
        """Utwór pod tym kluczem; None także wtedy, gdy plik zmienił się od wczytania strony."""
        r = conn.execute("SELECT * FROM tracks WHERE id=?", (id_of(ref.key),)).fetchone() if ref.kind == "lyrics" else None
        return r if r is not None and W.key(r) == ref.key else None

    def asr_state(conn, track_id: int) -> str | None:
        r = conn.execute("SELECT state FROM asr_jobs WHERE track_id=?", (track_id,)).fetchone()
        return r["state"] if r else None

    def in_library_run(conn, track_id: int) -> bool:
        scope = A.run(conn)
        return scope is not None and A.is_candidate(conn, track_id, scope.since)

    def remove(conn, ref: Ref) -> bool:
        r = lyrics_track(conn, ref)
        state = asr_state(conn, r["id"]) if r is not None else None
        if state == "waiting":
            return A.cancel(conn, r, only_job=True)
        if state == "error":
            conn.execute("UPDATE asr_jobs SET state='done', manual=0, demand=0 WHERE track_id=? AND state='error'", (r["id"],))
        elif r is not None and in_library_run(conn, r["id"]):
            A.skip(conn, r["id"])
        forget_orders(C, conn, ref.kind, ref.key)
        drop(ref.kind, ref.key)
        return True

    def in_worker(key: str) -> bool:
        try:
            return W.call("GET", f"/lyrics/{key}")["status"] in ("queued", "processing")
        except stems.WorkerError as exc:
            if exc.status == 404:
                return False
            raise

    def move_first(conn, refs: list[Ref]) -> int:
        """Zaznaczone stają na początku w tej kolejności, w jakiej przyszły."""
        jobs = [j for j in worker_queue()["jobs"] if j["status"] == "queued"]
        held, ours = {(j["kind"], j["key"]) for j in jobs}, {}
        for ref in refs:
            if (r := lyrics_track(conn, ref)) is None:
                continue
            if asr_state(conn, r["id"]) != "waiting":
                if not in_library_run(conn, r["id"]):
                    continue
                A.order(conn, r["id"])
            ours[ref.key] = r
        A.prioritize(conn, [r["id"] for r in ours.values()])
        if any(("lyrics", key) not in held for key in ours):
            # Miejsce w kontenerze zwalniają teksty spoza zaznaczenia: Melodex pamięta je i zleci ponownie.
            for j in jobs:
                if j["kind"] == "lyrics" and not j["background"] and j["key"] not in ours:
                    r = lyrics_track(conn, Ref(kind="lyrics", key=j["key"]))
                    if r is not None and asr_state(conn, r["id"]) == "waiting":
                        drop("lyrics", j["key"])
        ready, full = [], False
        for ref in refs:
            if (ref.kind, ref.key) in held:
                ready.append(ref)
            elif ref.kind == "lyrics" and ref.key in ours and not full:
                A.push(conn, ours[ref.key])
                if in_worker(ref.key):
                    ready.append(ref)
                else:
                    full = True     # reszta wejdzie w tej kolejności, gdy zwolni się miejsce
        done = {("lyrics", key) for key in ours}
        for ref in reversed(ready):
            try:
                W.call("POST", f"/queue/{ref.kind}/{ref.key}/first")
                done.add((ref.kind, ref.key))
            except stems.WorkerError as exc:
                if exc.status != 404:       # ruszyło tuż przed kliknięciem
                    raise
        A.wake()
        return len(done)

    def retry(conn, ref: Ref) -> bool:
        r = conn.execute("SELECT * FROM tracks WHERE id=?", (id_of(ref.key),)).fetchone()
        if r is None:
            return False
        if ref.kind == "lyrics":
            row = conn.execute("SELECT model FROM asr_jobs WHERE track_id=? AND state IN ('error', 'waiting')", (r["id"],)).fetchone()
            if row is None:
                return False
            drop("lyrics", ref.key)     # błąd, którego Melodex jeszcze nie odebrał
            A.order(conn, r["id"], row["model"])
            C.resume(conn, r["id"])
            return True
        if ref.kind == "instruments":
            W.order_instruments(r)
            if W.key(r) != ref.key:
                drop("instruments", ref.key)
            return True
        if is_fragment(ref.key):
            return app.state.demo_variants.retry(r["id"])       # ponawia usługa, która czeka na wynik
        failed = next((j for j in worker_queue()["jobs"] if j["kind"] == "stems" and j["key"] == ref.key), {})
        C.redo(conn, r["id"], W.order(r, failed.get("model"), again=True))     # nieudane ponowne rozdzielanie zostawia poprzedni wynik
        if W.key(r) != ref.key:         # plik zmienił się od błędu
            drop("stems", ref.key)
        return True

    @app.post("/api/settings/stems/queue/batch", dependencies=ADMIN)
    def batch(body: Batch, conn=Depends(get_conn)):
        """→ {done, skipped, message}; `message` mówi, dlaczego coś zostało pominięte."""
        jobs = worker_queue()["jobs"]       # brak kontenera albo stara wersja: czytelny błąd, zanim cokolwiek się zmieni
        refs = list({(x.kind, x.key): x for x in body.items}.values())
        if body.failed:
            refs = [Ref(kind=x["kind"], key=x["key"]) for x in failed_items(conn, jobs)[1]]
        message = None
        if body.action == "first":
            done, message = move_first(conn, refs), "Część zadań już nie czeka"
        elif body.action == "remove":
            done, message = sum(remove(conn, ref) for ref in refs), "Część zadań już się skończyła"
        else:
            done, full = 0, False
            for ref in refs:
                if full and ref.kind != "lyrics":
                    continue
                try:
                    if retry(conn, ref):
                        done += 1
                    else:
                        message = message or "Tego nie da się już ponowić: utwór zniknął albo nikt nie czeka na wynik."
                except stems.WorkerError as exc:
                    full = exc.status in (429, 503, 507)    # następne też by się nie zmieściły; teksty czekają w Melodexie
                    message = "Kolejka kontenera jest pełna. Resztę ponów później." if exc.status == 429 else exc.detail
                except OSError:
                    message = message or REASONS["unreadable"]
        return {"done": done, "skipped": len(refs) - done, "message": message if done < len(refs) else None}
