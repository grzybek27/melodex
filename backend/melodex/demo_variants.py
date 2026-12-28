"""Inne wersje dema dla zwykłych kont: instrumental i wokal z separacji, uprawnienia oraz limity dzienne.

Separujemy tylko fragment dema z małym zapasem: to minuta lub dwie zamiast kilkunastu. Gdy cały utwór jest już rozdzielony,
wystarczy wyciąć z niego ten sam fragment. Cała ścieżka trafia wtedy na chwilę do pliku tymczasowego, którego nie oddaje żaden endpoint;
słuchacz dostaje zawsze plik zrobiony przez DemoService.render, czyli najwyżej długość dema.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import db, demo, pitch, processing, stems

log = logging.getLogger(__name__)

SETTING = "demo_variants"
LEVELS = ("off", "full", "all")   # nikt | konta z pełnym dostępem | wszystkie zalogowane konta
DEFAULTS = {"keys": "all", "instrumental": "all", "vocals": False, "daily_keys": 100, "daily_instrumental": 10}  # limit None = bez limitu
MAX_DAILY = 1000
MARGIN = 3.0                  # zapas po obu stronach fragmentu: model gorzej słyszy brzegi nagrania
MAX_PER_USER = 2
POLL = 2.0
FULL_QUEUE_WAIT = 20.0        # kolejka kontenera separacji jest pełna: tyle czekamy z ponowieniem
OFFLINE_LIMIT = 10 * 60       # np. aktualizacja kontenera; potem zlecenie kończy się błędem
MAX_SENT = 3                  # restart kontenera gubi zadania, więc wysyłamy ponownie, ale nie bez końca
ONLINE_TTL = 10.0
FAILED = "Nie udało się przygotować tej wersji"
OFFLINE = "Ta wersja jest chwilowo niedostępna. Spróbuj później."


# --- uprawnienia i limity ---------------------------------------------------------------

def config(conn: sqlite3.Connection) -> dict:
    stored = db.get_setting(conn, SETTING, {})
    return {k: stored.get(k, v) for k, v in DEFAULTS.items()}


def rights(conn: sqlite3.Connection, *, full: bool, signed_in: bool) -> set[str]:
    """Co wolno temu kontu: demo-keys, demo-instrumental, demo-vocals. Globalne wyłączniki funkcji mają pierwszeństwo."""
    cfg, on = config(conn), processing.features(conn)
    allows = lambda level: level != "off" and (full or (signed_in and level == "all"))  # noqa: E731
    out = set()
    if on["demo"] and on["pitch"] and allows(cfg["keys"]):
        out.add("demo-keys")
    if on["demo"] and on["stems"] and allows(cfg["instrumental"]):
        out |= {"demo-instrumental", "demo-vocals"} if cfg["vocals"] else {"demo-instrumental"}
    return out


class LimitReached(Exception):
    pass


def _today() -> str:
    return date.today().isoformat()


def left(conn: sqlite3.Connection, user_id: int, kind: str) -> int | None:
    """Ile nowych wersji konto może dziś jeszcze zlecić; None = bez limitu."""
    limit = config(conn)[f"daily_{kind}"]
    if limit is None:
        return None
    used = conn.execute("SELECT COUNT(*) FROM demo_orders WHERE user_id = ? AND day = ? AND kind = ?", (user_id, _today(), kind)).fetchone()[0]
    return max(0, limit - used)


def charge(conn: sqlite3.Connection, user_id: int, kind: str, track_id: int, semitones: int) -> bool:
    """Zapisuje zlecenie na dziś. False, gdy to samo konto już je dziś ma (np. ponowienie po błędzie). LimitReached po limicie."""
    with db.transaction(conn):
        conn.execute("DELETE FROM demo_orders WHERE day < ?", (_today(),))
        row = (user_id, _today(), kind, track_id, semitones)
        if conn.execute("SELECT 1 FROM demo_orders WHERE user_id=? AND day=? AND kind=? AND track_id=? AND semitones=?", row).fetchone():
            return False
        if left(conn, user_id, kind) == 0:
            raise LimitReached()
        conn.execute("INSERT INTO demo_orders(user_id, day, kind, track_id, semitones) VALUES(?, ?, ?, ?, ?)", row)
        return True


def refund(conn: sqlite3.Connection, user_id: int, kind: str, track_id: int, semitones: int) -> None:
    """Zlecenie nie zostało przyjęte, więc nie zużywa limitu."""
    conn.execute("DELETE FROM demo_orders WHERE user_id=? AND day=? AND kind=? AND track_id=? AND semitones=?",
                 (user_id, _today(), kind, track_id, semitones))


# --- wersje z separacji -------------------------------------------------------------------

@dataclass
class Job:
    track_id: int
    semitones: int
    variant: str
    users: set[int] = field(default_factory=set)
    status: str = "queued"          # queued | processing | error
    error: str | None = None
    failed_at: float = 0.0
    fails: int = 0
    fragment: str | None = None     # klucz fragmentu, na który czeka w kontenerze separacji
    sent: int = 0
    missing: int = 0                # ile razy gotowa ścieżka zniknęła, zanim ją pobraliśmy
    retry_at: float = 0.0
    alive: float = field(default_factory=time.monotonic)   # kiedy kontener ostatnio odpowiadał


class StemDemos:
    """Jeden wątek prowadzi wszystkie zlecenia: niczego nie blokuje, tylko co chwilę sprawdza, czy ścieżka jest gotowa.
    W kontenerze separacji czeka najwyżej jeden fragment naraz, więc jego kolejka zostaje dla całych utworów."""

    def __init__(self, demos: demo.DemoService, client: stems.StemsClient):
        self.demos, self.client = demos, client
        self._jobs: dict[tuple[int, int, str], Job] = {}
        self._cond = threading.Condition()
        self._thread: threading.Thread | None = None
        self._stopped = False
        self._online: tuple[float, bool] | None = None

    def available(self) -> bool:
        cached = self._online
        if cached is None or time.monotonic() - cached[0] > ONLINE_TTL:
            try:
                ok = bool(((self.client.status() or {}).get("model") or {"ready": True}).get("ready"))
            except (stems.Offline, stems.WorkerError):
                ok = False
            cached = self._online = (time.monotonic(), ok)
        return cached[1]

    def job(self, track_id: int, semitones: int, variant: str) -> Job | None:
        with self._cond:
            job = self._jobs.get((track_id, semitones, variant))
            if job and job.status == "error" and time.monotonic() - job.failed_at > demo.RETRY_AFTER:
                del self._jobs[track_id, semitones, variant]
                return None
            return job

    def request(self, track_id: int, semitones: int, variant: str, user: int, *, limited: bool = True) -> Job:
        """Wspólne zadanie dla wszystkich, którzy chcą tej samej wersji. TooBusy i UserBusy jak w DemoService.request."""
        old = self.job(track_id, semitones, variant)
        with self._cond:
            if old and (old.status != "error" or old.fails >= demo.MAX_FAILS):
                old.users.add(user)
                return old
            active = [j for j in self._jobs.values() if j.status != "error"]
            if len(active) >= demo.MAX_PENDING:
                raise pitch.TooBusy()
            if limited and sum(user in j.users for j in active) >= MAX_PER_USER:
                raise demo.UserBusy()
            job = self._jobs[track_id, semitones, variant] = Job(track_id, semitones, variant, {user}, fails=old.fails if old else 0)
            if self._thread is None and not self._stopped:
                self._thread = threading.Thread(target=self._loop, name="melodex-demo-stems", daemon=True)
                self._thread.start()
            self._cond.notify_all()
            return job

    def failed(self) -> set[int]:
        """Utwory, których instrumental albo wokal dema się nie udał."""
        with self._cond:
            return {j.track_id for j in self._jobs.values() if j.status == "error"}

    def retry(self, track_id: int) -> bool:
        """Administrator ponawia nieudane wersje dla tych samych osób, bez czekania i bez limitu prób."""
        with self._cond:
            again = [j for j in self._jobs.values() if j.track_id == track_id and j.status == "error"]
            for j in again:
                j.status, j.error, j.fails, j.sent, j.missing, j.retry_at, j.alive = "queued", None, 0, 0, 0, 0.0, time.monotonic()
            self._cond.notify_all()
            return bool(again)

    def discard(self, track_id: int) -> bool:
        """Utwór ma nowe ścieżki: usuwa dema zrobione z poprzednich. False, gdy któreś jeszcze powstaje.
        Na podkład i wokal ktoś już czekał, więc od razu robimy je z nowych; dema z wyciszeniami powstają przy odsłuchu."""
        if any(j.track_id == track_id and j.status == "processing" for j in self._active()):
            return False
        for semitones, variant in self.demos.discard_variants(track_id):
            if variant in demo.VARIANTS:
                with suppress(pitch.TooBusy):
                    self.request(track_id, semitones, variant, 0, limited=False)
        return True

    def stop(self) -> None:
        with self._cond:
            self._stopped = True
            self._cond.notify_all()

    # --- wątek ----------------------------------------------------------------------------

    def _active(self) -> list[Job]:
        with self._cond:
            return [j for j in self._jobs.values() if j.status != "error"]

    def _loop(self) -> None:
        while True:
            with self._cond:
                while not self._stopped and not any(j.status != "error" for j in self._jobs.values()):
                    self._cond.wait()
            for job in self._active():
                if self._stopped:
                    return
                self._step(job)
            with self._cond:
                if self._stopped:
                    return
                if any(j.status != "error" for j in self._jobs.values()):
                    self._cond.wait(POLL)

    def _step(self, job: Job) -> None:
        try:
            done = self._advance(job)
            job.alive = time.monotonic()
            if done:
                with self._cond:
                    self._jobs.pop((job.track_id, job.semitones, job.variant), None)
        except stems.Offline:
            job.status = "queued"
            if time.monotonic() - job.alive > OFFLINE_LIMIT:
                self._fail(job, OFFLINE)
        except Exception as exc:
            if not self._stopped:
                log.warning("Demo %s utworu %s nieudane: %s", job.variant, job.track_id, exc)
            self._fail(job, FAILED)

    def _fail(self, job: Job, message: str) -> None:
        with self._cond:
            job.status, job.error, job.fragment = "error", message, None
            job.failed_at, job.fails = time.monotonic(), job.fails + 1

    def _advance(self, job: Job) -> bool:
        """Następny krok zlecenia; True, gdy plik jest gotowy."""
        found = self.demos.current(job.track_id)
        if found is None:
            raise RuntimeError("utwór usunięto")
        track, plan = found
        if self.demos.ready(track, plan, job.semitones, job.variant):
            return True
        source = self._source(job, track, plan)
        if source is None:
            return False
        key, start = source
        job.status = "processing"
        try:
            with self.demos.temp(track) as tmp:
                self.client.save(key, job.variant, tmp)
                self.demos.render(track, plan, job.semitones, job.variant, source=tmp, start=start)
        except stems.WorkerError as exc:
            job.missing += 1
            if exc.status != 404 or job.missing > MAX_SENT:  # 404: ścieżkę właśnie usunięto z pamięci kontenera
                raise
            return False
        return True

    def _source(self, job: Job, track: dict, plan: demo.Plan) -> tuple[str, float] | None:
        """(klucz gotowej ścieżki, gdzie w niej zaczyna się demo) albo None, gdy trzeba poczekać."""
        whole = self.client.job(track)
        if stems.usable(whole):
            return self.client.key(track), plan.start
        if whole and whole["status"] in ("queued", "processing"):  # cały utwór i tak zaraz będzie rozdzielony
            job.status, job.fragment = whole["status"], None
            return None
        start = max(0.0, plan.start - MARGIN)
        end = plan.start + plan.duration + MARGIN
        seconds = (min(end, track["duration"]) if track["duration"] else end) - start
        key = self.client.fragment_key(track, start, seconds)
        if job.fragment != key:  # nowe zlecenie albo demo przeniosło się w międzyczasie na inny refren
            job.fragment = None
        state = self.client.job_by_key(key)
        if state and state["status"] == "ready":
            return key, plan.start - start
        if state and state["status"] in ("queued", "processing"):
            job.status, job.fragment = state["status"], key
            return None
        if state and job.fragment == key:
            raise RuntimeError(state.get("error") or "separacja nieudana")
        if job.sent >= MAX_SENT:
            raise RuntimeError("kontener separacji gubi zadanie")
        if time.monotonic() < job.retry_at or any(j.fragment not in (None, key) for j in self._active() if j is not job):
            job.status = "queued"
            return None
        self._send(job, track, key, start, seconds)
        return None

    def _send(self, job: Job, track: dict, key: str, start: float, seconds: float) -> None:
        try:
            with self.demos.temp(track) as tmp:
                self.demos._call(cut_command(track["path"], start, seconds, tmp), demo.RENDER_TIMEOUT)
                state = self.client.order_file(key, tmp, track, seconds)
        except stems.WorkerError as exc:
            if exc.status != 429:
                raise
            job.status, job.retry_at = "queued", time.monotonic() + FULL_QUEUE_WAIT
            return
        job.fragment, job.sent, job.status = key, job.sent + 1, "processing" if state["status"] == "processing" else "queued"


def cut_command(path: str, start: float, seconds: float, out: Path) -> list[str]:
    """Bezstratny wycinek dla kontenera separacji; bez metadanych i okładki."""
    return ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", "-threads", "1", "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}",
            "-i", path, "-map", "0:a:0", "-vn", "-sn", "-dn", "-ac", "2", "-ar", "44100", "-c:a", "flac",
            "-map_metadata", "-1", "-map_chapters", "-1", "-f", "flac", str(out)]
