"""Rozpoznawanie tekstu piosenek w kontenerze melodex-stems: zlecenia ręczne i cała biblioteka w tle.

Listę zadań trzyma tabela `asr_jobs`, więc restart którejkolwiek usługi niczego nie gubi. Kontener separacji dostaje
naraz najwyżej jedno zadanie w tle i sam przepuszcza przed nim zlecenia ręczne. Tekst zapisuje wyłącznie lyrics.save().
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
from pathlib import Path
from urllib.parse import urlencode

from . import db, lyrics, stems

log = logging.getLogger(__name__)

DEFAULTS = {"enabled": True, "library": False, "max_minutes": 15}
DEFAULT_MODEL = "cohere"     # pracuje w tle i wtedy, gdy administrator nie wybrał innego
BUSY_WAIT, IDLE_WAIT = 5.0, 60.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS asr_jobs (
    track_id  INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    mark      TEXT NOT NULL,                 -- nagranie, którego dotyczy wynik; po podmianie pliku zadanie wraca
    manual    INTEGER NOT NULL DEFAULT 0,
    state     TEXT NOT NULL,                 -- waiting | done | error
    result    TEXT,                          -- ostatnie rozpoznanie (JSON); wraca po usunięciu ręcznej poprawki
    model     TEXT NOT NULL DEFAULT 'cohere' -- identyfikator modelu w kontenerze separacji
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

    def init(self) -> None:
        with db.closing(db.connect(self.db_path)) as conn:
            conn.executescript(SCHEMA)
            if "model" not in {r["name"] for r in conn.execute("PRAGMA table_info(asr_jobs)")}:   # tabela sprzed wyboru modelu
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

    def cancel(self, conn: sqlite3.Connection, track, only_job: bool = False) -> bool:
        """Trwające zadanie tylko przerywa (wcześniejszy tekst zostaje), a bez zadania usuwa rozpoznany tekst.
        `only_job`: nigdy nie usuwa tekstu (zadanie mogło się skończyć tuż przed kliknięciem „Anuluj”).
        Tło nie zleci tego nagrania ponownie: decyduje administrator."""
        if only_job and conn.execute("SELECT 1 FROM asr_jobs WHERE track_id=? AND state='waiting'", (track["id"],)).fetchone() is None:
            return False
        changed = conn.execute("UPDATE asr_jobs SET state='done', manual=0 WHERE track_id=? AND state='waiting'", (track["id"],)).rowcount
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
        return lyrics.delete(conn, track["id"], source="asr")

    @staticmethod
    def _save(conn: sqlite3.Connection, track_id: int, res: dict) -> None:
        lyrics.save(conn, track_id, res["text"], source="asr", lines=res["lines"], model=res["model"], language=res["language"])

    @staticmethod
    def edit(conn: sqlite3.Connection, track_id: int, lines: list[dict]) -> bool:
        """Ręczna poprawka: ma pierwszeństwo przed plikiem i rozpoznaniem, nic jej nie nadpisuje."""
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

    def summary(self, conn: sqlite3.Connection) -> dict:
        n = dict(conn.execute("SELECT state, COUNT(*) FROM asr_jobs GROUP BY state").fetchall())
        left = conn.execute(f"SELECT COUNT(*), COALESCE(SUM(t.duration), 0) {self._CANDIDATES}", (config(conn)["max_minutes"] * 60,)).fetchone()
        recognized = conn.execute("SELECT COUNT(*) FROM lyrics WHERE source='asr'").fetchone()[0]
        return {"waiting": n.get("waiting", 0), "errors": n.get("error", 0), "recognized": recognized,
                "left": left[0], "left_seconds": round(left[1])}

    # --- pętla ------------------------------------------------------------------------

    # Bez tekstu z pliku i bez wyniku dla tego samego nagrania.
    _CANDIDATES = (f"FROM tracks t LEFT JOIN asr_jobs j ON j.track_id = t.id LEFT JOIN lyrics l ON l.track_id = t.id "
                   f"WHERE t.duration > 0 AND t.duration <= ? AND (l.source IS NULL OR l.source = 'asr') "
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
                wait = IDLE_WAIT
            except Exception:  # pętla ma przeżyć pojedynczy błąd
                log.exception("Rozpoznawanie tekstu: błąd pętli")
                wait = IDLE_WAIT

    def step(self, conn: sqlite3.Connection) -> bool:
        """Jeden obieg; True, gdy jest na co czekać."""
        cfg = config(conn)
        if not cfg["enabled"]:
            return False
        if not cfg["library"] and conn.execute("SELECT 1 FROM asr_jobs WHERE state='waiting'").fetchone() is None:
            return False
        if not self.ready():
            return False
        rows = conn.execute("SELECT t.*, j.manual, j.model FROM asr_jobs j JOIN tracks t ON t.id = j.track_id "
                            "WHERE j.state = 'waiting' ORDER BY j.manual DESC, j.rowid").fetchall()
        background = [r for r in rows if not r["manual"]]
        if not cfg["library"]:
            for r in background:  # wyłączone w trakcie: utwór wraca do puli
                self._drop(conn, r)
            background = []
        elif not background:
            nxt = conn.execute(f"SELECT t.*, 0 AS manual, '{DEFAULT_MODEL}' AS model, {_MARK} AS mark {self._CANDIDATES} ORDER BY t.plays DESC, t.id LIMIT 1",
                               (cfg["max_minutes"] * 60,)).fetchone()
            if nxt:
                conn.execute("INSERT INTO asr_jobs(track_id, mark, manual, state, model) VALUES(?,?,0,'waiting',?) "
                             "ON CONFLICT(track_id) DO UPDATE SET mark=excluded.mark, manual=0, state='waiting', model=excluded.model",
                             (nxt["id"], nxt["mark"], DEFAULT_MODEL))
                background = [nxt]
        todo = [r for r in rows if r["manual"]] + background
        finished = [self._advance(conn, r) for r in todo]
        if any(finished):
            self.wake()  # od razu następny utwór
        return bool(todo)

    def _advance(self, conn: sqlite3.Connection, r) -> bool:
        try:
            job = self.client.call("GET", self._url(r))
        except stems.WorkerError as exc:
            if exc.status != 404:
                raise
            return self._submit(conn, r)
        if job["status"] == "error":
            self._finish(conn, r, "error")
            return True
        if job["status"] != "ready":
            return False
        if conn.execute("SELECT 1 FROM asr_jobs WHERE track_id=? AND state='waiting' AND model=?", (r["id"], r["model"])).fetchone() is None:
            return True  # anulowane albo zlecone innym modelem w tej chwili
        res = job["result"]
        conn.execute("UPDATE asr_jobs SET result=? WHERE track_id=?", (json.dumps(res, ensure_ascii=False), r["id"]))
        self._save(conn, r["id"], res)
        self._finish(conn, r, "done")
        return True

    def _submit(self, conn: sqlite3.Connection, r) -> bool:
        path = Path(r["path"])
        query = urlencode({"duration": r["duration"], "background": "false" if r["manual"] else "true", "model": r["model"]})
        try:
            with path.open("rb") as f:
                self.client.call("POST", f"{self._url(r)}?{query}", f, timeout=120,
                                 headers={"Content-Length": str(path.stat().st_size), "Content-Type": "application/octet-stream"})
        except OSError as exc:
            log.warning("Rozpoznawanie tekstu: nie można odczytać %s: %s", path, exc)
            self._finish(conn, r, "error")
            return True
        except stems.WorkerError as exc:
            if exc.status not in (429, 503, 507):  # zajęty, bez modelu, bez miejsca: spróbujemy później
                self._finish(conn, r, "error")
                return True
        return False

    def _finish(self, conn: sqlite3.Connection, r, state: str) -> None:
        conn.execute("UPDATE asr_jobs SET state=?, manual=0 WHERE track_id=? AND state='waiting' AND model=?", (state, r["id"], r["model"]))
        self._forget(r)

    def _drop(self, conn: sqlite3.Connection, r) -> None:
        conn.execute("DELETE FROM asr_jobs WHERE track_id=? AND state='waiting' AND manual=0", (r["id"],))
        self._forget(r)

    def _forget(self, r) -> None:
        try:
            self.client.call("DELETE", self._url(r))
        except (stems.Offline, stems.WorkerError):
            pass

    def _url(self, track) -> str:
        return f"/lyrics/{self.client.key(track)}"
