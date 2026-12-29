"""Rozpoznawanie tekstu piosenek w kontenerze melodex-stems: zlecenia ręczne i cała biblioteka w tle.

Listę zadań trzyma tabela `asr_jobs`, więc restart którejkolwiek usługi niczego nie gubi. Kontener separacji dostaje
naraz najwyżej jedno zadanie w tle i sam przepuszcza przed nim zlecenia ręczne. Tekst zapisuje wyłącznie lyrics.save().
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

from . import db, lyrics, stems
from .scanner import unmounted, utcnow

log = logging.getLogger(__name__)

DEFAULTS = {"enabled": True, "auto": "demo", "max_minutes": 15}
AUTO = ("off", "demo", "listen")   # kiedy rozpoznawać bez udziału administratora: nigdy, przy demie, przy każdym odsłuchu
DEMAND_LIMIT = 20                  # tyle utworów czeka po odsłuchach; kolejne zlecą się przy następnym
DEFAULT_MODEL = "cohere"     # pracuje w tle i wtedy, gdy administrator nie wybrał innego
BUSY_WAIT, IDLE_WAIT = 5.0, 60.0
MAX_REASONS = 200                  # tyle powodów błędów pamiętamy (w ustawieniach: „asr_errors”)

SCHEMA = """
CREATE TABLE IF NOT EXISTS asr_jobs (
    track_id  INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    mark      TEXT NOT NULL,                 -- nagranie, którego dotyczy wynik; po podmianie pliku zadanie wraca
    manual    INTEGER NOT NULL DEFAULT 0,    -- zlecenie administratora; większa liczba = bliżej początku kolejki
    state     TEXT NOT NULL,                 -- waiting | done | error
    result    TEXT,                          -- ostatnie rozpoznanie (JSON); wraca po usunięciu ręcznej poprawki
    model     TEXT NOT NULL DEFAULT 'cohere', -- identyfikator modelu w kontenerze separacji
    demand    INTEGER NOT NULL DEFAULT 0     -- zlecone odsłuchem: po zleceniach administratora, przed biblioteką
);
CREATE INDEX IF NOT EXISTS ix_asr_jobs_waiting ON asr_jobs(manual DESC) WHERE state = 'waiting';
"""
# Nagranie rozpoznajemy po odcisku treści, a gdy go nie ma, po rozmiarze (sama zmiana tagów nie zleca pracy od nowa).
_MARK = "COALESCE(t.fingerprint, 'size:' || t.size)"


def config(conn: sqlite3.Connection) -> dict:
    return {**DEFAULTS, **db.get_setting(conn, "asr", {})}


class AsrService:
    def __init__(self, db_path: Path, client: stems.StemsClient):
        self.db_path, self.client = db_path, client
        self._wake, self._stop = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None
        self._seen: dict[int, float] = {}                  # id -> od kiedy kontener liczy utwór (do pomiaru tempa)
        self.run = lambda conn: None                       # processing.Scope, gdy trwa przygotowywanie całej biblioteki
        self._sent: dict[int, float] = {}                  # id -> kiedy utwór z biblioteki trafił do kontenera
        self._held: set[int] = set()                       # utwory, które kontener ma u siebie
        self._full = False                                 # w tym obiegu kontener nie przyjął kolejnego zlecenia
        self._refused: tuple[int, str] | None = None       # czemu kontener nie przyjmuje teraz niczego: nie ma modelu albo miejsca
        self.on_cancel = lambda conn, track_id: None       # administrator zrezygnował z rozpoznawania tego utworu
        self.on_done = lambda track, seconds, ok: None     # koniec utworu poza zleceniami administratora; seconds = None, gdy nie zmierzono
        self.on_text = lambda track_id: None               # tekst zlecony odsłuchem jest gotowy

    def init(self) -> None:
        with db.closing(db.connect(self.db_path)) as conn:
            conn.executescript(SCHEMA)
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(asr_jobs)")}
            if "demand" not in columns:
                conn.execute("ALTER TABLE asr_jobs ADD COLUMN demand INTEGER NOT NULL DEFAULT 0")
            if "model" not in columns:   # tabela sprzed wyboru modelu
                conn.execute(f"ALTER TABLE asr_jobs ADD COLUMN model TEXT NOT NULL DEFAULT '{DEFAULT_MODEL}'")

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="asr", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def models(self) -> list[dict]:
        """Modele podłączonego kontenera: [{id, name, ready, …}]. Starsze wersje znają jeden albo żadnego."""
        try:
            status = self.client.status()
        except (stems.Offline, stems.WorkerError):
            return []
        old = status.get("lyrics_model")
        return status.get("lyrics_models") or ([{**old, "id": DEFAULT_MODEL}] if old else [])

    def ready(self, model: str = DEFAULT_MODEL) -> bool:
        return any(m["id"] == model and m.get("ready") for m in self.models())

    # --- zlecenia ---------------------------------------------------------------------

    def order(self, conn: sqlite3.Connection, track_id: int, model: str = DEFAULT_MODEL) -> None:
        old = conn.execute("SELECT t.*, j.model FROM asr_jobs j JOIN tracks t ON t.id = j.track_id WHERE j.track_id=? AND j.state='waiting'",
                           (track_id,)).fetchone()
        if old and old["model"] != model:  # trwa ten sam utwór innym modelem: jego wynik nie jest już potrzebny
            self._forget(old)
        conn.execute(f"INSERT INTO asr_jobs(track_id, mark, manual, state, model) SELECT t.id, {_MARK}, 1, 'waiting', ? FROM tracks t "
                     "WHERE t.id = ? ON CONFLICT(track_id) DO UPDATE SET mark=excluded.mark, manual=1, state='waiting', model=excluded.model",
                     (model, track_id))
        self.wake()

    def order_words(self, conn: sqlite3.Connection, track) -> None:
        """Rozpoznanie dla samych czasów słów. Tekst z pliku i ręczna poprawka zostają, bo lyrics.save() nie nadpisuje ich rozpoznaniem.
        Rozpoznany wcześniej tekst liczymy tym samym modelem, żeby nie zmienić go przy okazji."""
        old = conn.execute("SELECT COALESCE(json_extract(j.result, '$.model_id'), ?) AS model FROM asr_jobs j JOIN lyrics l ON l.track_id = j.track_id "
                           "WHERE j.track_id = ? AND l.source = 'asr'", (DEFAULT_MODEL, track["id"])).fetchone()     # j.model bywa z próby, która się nie udała
        self._forget(track)      # kontener oddałby zapamiętany wynik, a w starszych nie ma czasów słów
        self.order(conn, track["id"], old["model"] if old and self.ready(old["model"]) else DEFAULT_MODEL)

    def demand(self, conn: sqlite3.Connection, track_id: int) -> bool:
        """Zlecenie po odsłuchu: tylko utwór bez tekstu i bez wcześniejszej próby. Kontrola jest tania, bo pyta o nią każdy odsłuch."""
        cfg = config(conn)
        if not cfg["enabled"] or not self.client.installed:
            return False
        if conn.execute(f"SELECT 1 {self._CANDIDATES} AND t.id = ?", (cfg["max_minutes"] * 60, "", track_id)).fetchone() is None:
            # Czeka już jako utwór z biblioteki: tylko przeskakuje w kolejce.
            if conn.execute("SELECT 1 FROM asr_jobs WHERE track_id=? AND state='waiting' AND manual=0 AND demand=0", (track_id,)).fetchone() is None:
                return False
        elif conn.execute("SELECT COUNT(*) FROM asr_jobs WHERE state='waiting' AND demand=1").fetchone()[0] >= DEMAND_LIMIT:
            return False
        conn.execute(f"INSERT INTO asr_jobs(track_id, mark, demand, state, model) SELECT t.id, {_MARK}, 1, 'waiting', '{DEFAULT_MODEL}' FROM tracks t "
                     "WHERE t.id = ? ON CONFLICT(track_id) DO UPDATE SET mark=excluded.mark, demand=1, state='waiting', model=excluded.model", (track_id,))
        self.wake()
        return True

    def push(self, conn: sqlite3.Connection, track) -> None:
        """Utwór z kolejki ma być następny: staje się zleceniem administratora i od razu trafia do kontenera."""
        conn.execute("UPDATE asr_jobs SET manual=MAX(manual, 1) WHERE track_id=? AND state='waiting'", (track["id"],))
        r = conn.execute("SELECT t.*, j.manual, j.demand, j.model FROM asr_jobs j JOIN tracks t ON t.id = j.track_id "
                         "WHERE j.track_id=? AND j.state='waiting'", (track["id"],)).fetchone()
        if r is not None:
            self._full = False      # kliknięcie zawsze próbuje, nawet gdy ostatni obieg zastał pełny kontener
            self._advance(conn, r)

    @staticmethod
    def prioritize(conn: sqlite3.Connection, ids: list[int]) -> None:
        """Czekające utwory przeskakują na początek listy, w podanej kolejności."""
        top = conn.execute("SELECT COALESCE(MAX(manual), 0) FROM asr_jobs WHERE state='waiting'").fetchone()[0]
        with db.transaction(conn):
            conn.executemany("UPDATE asr_jobs SET manual=? WHERE track_id=? AND state='waiting'",
                             [(top + n, track_id) for n, track_id in enumerate(reversed(ids), 1)])

    def candidates(self, conn: sqlite3.Connection, since: str) -> list[sqlite3.Row]:
        """Utwory, które trwające przygotowywanie biblioteki dopiero zleci, w kolejności z pętli."""
        return conn.execute(f"SELECT t.id, t.duration {self._CANDIDATES} ORDER BY t.plays DESC, t.id", (config(conn)["max_minutes"] * 60, since)).fetchall()

    def is_candidate(self, conn: sqlite3.Connection, track_id: int, since: str) -> bool:
        return conn.execute(f"SELECT 1 {self._CANDIDATES} AND t.id = ?", (config(conn)["max_minutes"] * 60, since, track_id)).fetchone() is not None

    @staticmethod
    def skip(conn: sqlite3.Connection, track_id: int) -> None:
        """Biblioteka pominie to nagranie, jak po anulowaniu. Zlecić je nadal można ręcznie."""
        conn.execute(f"INSERT INTO asr_jobs(track_id, mark, state) SELECT t.id, {_MARK}, 'done' FROM tracks t WHERE t.id = ? "
                     "ON CONFLICT(track_id) DO UPDATE SET mark=excluded.mark, state='done', manual=0, demand=0", (track_id,))

    def cancel(self, conn: sqlite3.Connection, track, only_job: bool = False) -> bool:
        """Trwające zadanie tylko przerywa (wcześniejszy tekst zostaje), a bez zadania usuwa rozpoznany tekst.
        `only_job`: nigdy nie usuwa tekstu (zadanie mogło się skończyć tuż przed kliknięciem „Anuluj”).
        Tło nie zleci tego nagrania ponownie: decyduje administrator."""
        if only_job and conn.execute("SELECT 1 FROM asr_jobs WHERE track_id=? AND state='waiting'", (track["id"],)).fetchone() is None:
            return False
        changed = conn.execute("UPDATE asr_jobs SET state='done', manual=0, demand=0 WHERE track_id=? AND state='waiting'", (track["id"],)).rowcount
        if changed:
            self.on_cancel(conn, track["id"])
        try:
            self.client.call("DELETE", self._url(track))
        except (stems.Offline, stems.WorkerError):
            pass
        if changed or only_job:
            return bool(changed)
        if lyrics.delete(conn, track["id"], source="manual"):
            row = conn.execute("SELECT result FROM asr_jobs WHERE track_id=?", (track["id"],)).fetchone()
            if row and row["result"]:
                self._save(conn, track["id"], json.loads(row["result"]))
            return True
        conn.execute("UPDATE asr_jobs SET result=NULL WHERE track_id=?", (track["id"],))
        conn.execute("DELETE FROM track_words WHERE track_id = (SELECT track_id FROM lyrics WHERE track_id = ? AND source = 'asr')", (track["id"],))
        return lyrics.delete(conn, track["id"], source="asr")

    @staticmethod
    def _keep_words(conn: sqlite3.Connection, r, res: dict) -> None:
        """Czasy słów do osobnej tabeli, także gdy utwór ma tekst z pliku. Starszy kontener ich nie podaje: wtedy zostają poprzednie."""
        words = [line.pop("words", None) for line in res["lines"]]
        if None not in words:
            conn.execute(f"INSERT OR REPLACE INTO track_words(track_id, mark, lines, at) SELECT t.id, {_MARK}, ?, ? FROM tracks t WHERE t.id = ?",
                         (json.dumps(words, ensure_ascii=False, separators=(",", ":")), utcnow(), r["id"]))

    @staticmethod
    def _save(conn: sqlite3.Connection, track_id: int, res: dict) -> None:
        lyrics.save(conn, track_id, res["text"], source="asr", lines=res["lines"], model=res["model"], language=res["language"])

    @staticmethod
    def edit(conn: sqlite3.Connection, track_id: int, lines: list[dict] | None, text: str | None = None) -> bool:
        """Ręczna poprawka: ma pierwszeństwo przed plikiem i rozpoznaniem, nic jej nie nadpisuje. `text`: wklejony w całości, więc może być w innym języku."""
        if text is not None:
            return lyrics.save(conn, track_id, text, source="manual", lines=lines)
        old = conn.execute("SELECT language FROM lyrics WHERE track_id=?", (track_id,)).fetchone()
        return lyrics.save(conn, track_id, "\n".join(x["text"] for x in lines), source="manual", lines=lines,
                           language=old["language"] if old else None)

    def state(self, conn: sqlite3.Connection, track) -> dict:
        row = conn.execute("SELECT state FROM asr_jobs WHERE track_id=?", (track["id"],)).fetchone()
        out = {"status": "none", "progress": 0.0, "queue_position": 0}
        if row is None or row["state"] == "done":
            return out
        if row["state"] == "error":
            return {**out, "status": "error"}
        try:
            job = self.client.call("GET", self._url(track))
        except (stems.Offline, stems.WorkerError):
            job = None
        if job is None or job["status"] in ("ready", "error"):  # wynik za chwilę odbierze pętla
            return {**out, "status": "queued" if job is None else "processing", "progress": 0.0 if job is None else 1.0}
        return {"status": job["status"], "progress": job["progress"], "queue_position": job["queue_position"]}

    def refusal(self, track_id: int) -> stems.WorkerError | None:
        """Czemu ten utwór czeka, choć kolejka nie jest pełna. None, gdy kontener ma go już u siebie."""
        return stems.WorkerError(*self._refused) if self._refused and track_id not in self._held else None

    def summary(self, conn: sqlite3.Connection) -> dict:
        n = dict(conn.execute("SELECT state, COUNT(*) FROM asr_jobs GROUP BY state").fetchall())
        left = conn.execute(f"SELECT COUNT(*), COALESCE(SUM(t.duration), 0) {self._CANDIDATES}", (config(conn)["max_minutes"] * 60, "")).fetchone()
        recognized = conn.execute("SELECT COUNT(*) FROM lyrics WHERE source='asr'").fetchone()[0]
        return {"waiting": n.get("waiting", 0), "errors": n.get("error", 0), "recognized": recognized,
                "left": left[0], "left_seconds": round(left[1]), "pace": db.get_setting(conn, "asr_pace")}

    def left_seconds(self, conn: sqlite3.Connection, since: str = "") -> float:
        """Łączna długość nagrań z pending()."""
        return conn.execute("SELECT TOTAL(duration) FROM tracks WHERE id IN (SELECT value FROM json_each(?))",
                            (json.dumps(list(self.pending(conn, since))),)).fetchone()[0]

    def left(self, conn: sqlite3.Connection, since: str = "") -> int:
        return len(self.pending(conn, since))

    def pending(self, conn: sqlite3.Connection, since: str = "") -> set[int]:
        """Utwory, które przygotowywanie biblioteki ma jeszcze przed sobą, razem z rozpoznawanymi teraz."""
        found = {r[0] for r in conn.execute(f"SELECT t.id {self._CANDIDATES}", (config(conn)["max_minutes"] * 60, since))}
        return found | {r[0] for r in conn.execute("SELECT track_id FROM asr_jobs WHERE state='waiting'")}

    # --- pętla ------------------------------------------------------------------------

    # Bez tekstu z pliku i bez wyniku dla tego samego nagrania.
    _CANDIDATES = (f"FROM tracks t LEFT JOIN asr_jobs j ON j.track_id = t.id LEFT JOIN lyrics l ON l.track_id = t.id "
                   f"WHERE t.duration > 0 AND t.duration <= ? AND t.added_at >= ? AND (l.source IS NULL OR l.source = 'asr') "
                   f"AND (j.track_id IS NULL OR (j.state != 'waiting' AND j.mark NOT IN (COALESCE(t.fingerprint, ''), 'size:' || t.size)))")

    def _loop(self) -> None:
        wait = 2.0
        while not self._stop.is_set():
            self._wake.wait(wait)
            self._wake.clear()
            if self._stop.is_set():
                return
            try:
                with db.closing(db.connect(self.db_path)) as conn:
                    wait = BUSY_WAIT if self.step(conn) else IDLE_WAIT
            except stems.Offline:
                self._sent.clear()  # przerwa w działaniu kontenera to nie czas pracy
                wait = IDLE_WAIT
            except Exception:  # pętla ma przeżyć pojedynczy błąd
                log.exception("Rozpoznawanie tekstu: błąd pętli")
                wait = IDLE_WAIT

    def step(self, conn: sqlite3.Connection) -> bool:
        """Jeden obieg; True, gdy jest na co czekać."""
        cfg = config(conn)
        if not cfg["enabled"]:
            return False
        scope = self.run(conn)
        if scope is None and conn.execute("SELECT 1 FROM asr_jobs WHERE state='waiting'").fetchone() is None:
            return False
        if not self.ready():
            self._sent.clear()
            self._refused = 503, "Rozpoznawanie tekstu jest niedostępne"
            return False
        self._full = False
        rows = conn.execute("SELECT t.*, j.manual, j.demand, j.model FROM asr_jobs j JOIN tracks t ON t.id = j.track_id "
                            "WHERE j.state = 'waiting' ORDER BY j.manual DESC, j.rowid").fetchall()
        wanted = [r for r in rows if r["demand"] and not r["manual"]][:1]   # po jednym, żeby nie zająć kolejki administratorowi
        background = [r for r in rows if not r["manual"] and not r["demand"]]
        if scope is None:
            for r in background:  # wyłączone w trakcie: utwór wraca do puli
                self._drop(conn, r)
            background = []
        elif not background:
            nxt = conn.execute(f"SELECT t.*, 0 AS manual, 0 AS demand, '{DEFAULT_MODEL}' AS model, {_MARK} AS mark {self._CANDIDATES} ORDER BY t.plays DESC, t.id LIMIT 1",
                               (cfg["max_minutes"] * 60, scope.since)).fetchone()
            if nxt:
                conn.execute("INSERT INTO asr_jobs(track_id, mark, manual, state, model) VALUES(?,?,0,'waiting',?) "
                             "ON CONFLICT(track_id) DO UPDATE SET mark=excluded.mark, manual=0, state='waiting', model=excluded.model",
                             (nxt["id"], nxt["mark"], DEFAULT_MODEL))
                background = [nxt]
        todo = [r for r in rows if r["manual"]] + wanted + background
        finished = [self._advance(conn, r) for r in todo]
        if any(finished):
            self.wake()  # od razu następny utwór
        return bool(todo)

    def _advance(self, conn: sqlite3.Connection, r) -> bool:
        ordered = bool(r["manual"] or r["demand"])      # utwory z biblioteki mają w kontenerze osobny limit
        if ordered and self._full and r["id"] not in self._held:
            return False        # długa lista nie pyta w każdym obiegu o każdy utwór
        try:
            job = self.client.call("GET", self._url(r))
        except stems.WorkerError as exc:
            if exc.status != 404:
                raise
            self._held.discard(r["id"])
            return False if ordered and self._full else self._submit(conn, r)
        self._held.add(r["id"])
        if job["status"] == "error":
            self._finish(conn, r, "error", {"reason": job.get("reason"), "text": job.get("error")})
            return True
        if job["status"] != "ready":
            if ordered and self._sent.pop(r["id"], None) is not None:
                return self._submit(conn, r)    # wysłany wcześniej na zapas: ponowne zlecenie daje mu w kontenerze pierwszeństwo
            if job["status"] == "processing":
                self._seen.setdefault(r["id"], time.monotonic())
            return False
        self._measure(conn, r)
        if conn.execute("SELECT 1 FROM asr_jobs WHERE track_id=? AND state='waiting' AND model=?", (r["id"], r["model"])).fetchone() is None:
            return True  # anulowane albo zlecone innym modelem w tej chwili
        res = job["result"]
        self._keep_words(conn, r, res)
        conn.execute("UPDATE asr_jobs SET result=? WHERE track_id=?", (json.dumps(res, ensure_ascii=False), r["id"]))
        self._save(conn, r["id"], res)
        self._finish(conn, r, "done")
        if r["demand"] and res["text"]:
            self.on_text(r["id"])
        return True

    def _measure(self, conn: sqlite3.Connection, r) -> None:
        """Tempo na tym komputerze (czas pracy / długość nagrania), do szacowania całej biblioteki."""
        begun = self._seen.pop(r["id"], None)
        if begun is None or r["model"] != DEFAULT_MODEL or r["duration"] < 60:
            return
        pace, old = (time.monotonic() - begun) / r["duration"], db.get_setting(conn, "asr_pace")
        db.set_setting(conn, "asr_pace", round(pace if old is None else 0.8 * old + 0.2 * pace, 3))

    def _submit(self, conn: sqlite3.Connection, r) -> bool:
        path = Path(r["path"])
        query = urlencode({"duration": r["duration"], "background": "false" if r["manual"] or r["demand"] else "true", "model": r["model"]})
        try:
            with path.open("rb") as f:
                self.client.call("POST", f"{self._url(r)}?{query}", f, timeout=120,
                                 headers={"Content-Length": str(path.stat().st_size), "Content-Type": "application/octet-stream"})
        except OSError as exc:
            if unmounted(conn, r["path"]):      # wróci razem z folderem, a do tego czasu nie psujemy listy całej biblioteki
                self._full = self._full or bool(r["manual"] or r["demand"])
                self._refused = 503, "Folder z muzyką jest niedostępny"
                return False
            log.warning("Rozpoznawanie tekstu: nie można odczytać %s: %s", path, exc)
            self._finish(conn, r, "error", {"reason": "unreadable", "text": None})
            return True
        except stems.WorkerError as exc:
            # Zajęty, bez modelu, bez miejsca: spróbujemy później. Usunięty model dodatkowy sam nie wróci, a wstrzymałby resztę listy.
            if exc.status not in (429, 503, 507) or (exc.status == 503 and r["model"] != DEFAULT_MODEL):
                self._finish(conn, r, "error", {"reason": None, "text": exc.detail})
                return True
            self._full = self._full or bool(r["manual"] or r["demand"])
            self._refused = None if exc.status == 429 else (exc.status, exc.detail)
            return False
        self._refused = None
        self._held.add(r["id"])
        if not r["manual"] and not r["demand"]:
            self._sent[r["id"]] = time.monotonic()
        return False

    def working(self) -> float:
        """Ile sekund trwa już bieżący utwór z biblioteki."""
        return max((time.monotonic() - at for at in list(self._sent.values())), default=0.0)

    def _finish(self, conn: sqlite3.Connection, r, state: str, why: dict | None = None) -> None:
        if why:     # osobno od asr_jobs, bo to tylko podpowiedź dla administratora
            reasons = db.get_setting(conn, "asr_errors", {})
            reasons.pop(str(r["id"]), None)
            db.set_setting(conn, "asr_errors", dict([*reasons.items(), (str(r["id"]), why)][-MAX_REASONS:]))
        conn.execute("UPDATE asr_jobs SET state=?, manual=0, demand=0 WHERE track_id=? AND state='waiting' AND model=?", (state, r["id"], r["model"]))
        begun = self._sent.get(r["id"])
        self._forget(r)
        if not r["manual"]:
            self.on_done(r, None if begun is None else time.monotonic() - begun, state == "done")

    def _drop(self, conn: sqlite3.Connection, r) -> None:
        conn.execute("DELETE FROM asr_jobs WHERE track_id=? AND state='waiting' AND manual=0 AND demand=0", (r["id"],))
        self._forget(r)

    def _forget(self, r) -> None:
        self._seen.pop(r["id"], None)
        self._sent.pop(r["id"], None)
        self._held.discard(r["id"])
        try:
            self.client.call("DELETE", self._url(r))
        except (stems.Offline, stems.WorkerError):
            pass

    def _url(self, track) -> str:
        return f"/lyrics/{self.client.key(track)}"
