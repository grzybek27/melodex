"""Przygotowywanie na zapas: teksty, tonacje, dema i wersje bez niepożądanych treści całej biblioteki, na polecenie albo według harmonogramu.

Domyślnie nic nie liczy się z góry: demo, tonacja i tekst powstają, gdy ktoś po nie sięgnie. Tutaj jest tylko decyzja,
czy i dla których utworów wolno pracować na zapas; samą pracę wykonują AsrService, KeyService, DemoService i CleanService (`run`).
Stan przebiegu leży w ustawieniach, więc restart usługi go nie gubi.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from . import asr, db, pitch, stems
from .scanner import utcnow

log = logging.getLogger(__name__)

TASKS = ("lyrics", "key", "demo", "clean")
DEFAULT_TASKS = TASKS[:3]     # clean: kilka minut pracy kontenera separacji i kilka MB na utwór, więc tylko na wyraźne życzenie
NEEDS = {"lyrics": ("lyrics",), "key": ("pitch",), "demo": ("demo",), "clean": ("stems", "lyrics")}      # praca -> funkcje, które muszą być włączone
FEATURES = ("demo", "pitch", "stems", "lyrics", "content", "bpm", "mixer", "karaoke", "tempo", "metronome", "mixdown", "stage", "stage_text", "clean", "cleanmix", "matching", "voice", "labels", "tv", "loops", "paste", "gapless", "arrange", "smart_order", "retempo", "duet", "instruments")
LISTENER = {"mixer": True, "karaoke": False, "tempo": True, "metronome": True, "mixdown": True,    # dla użytkowników; administrator ma je zawsze. Karaoke pokazuje cały tekst
            "stage": True, "stage_text": False,
            "clean": True, "cleanmix": True,      # clean: odtwarzanie bez niepożądanych treści, cleanmix: pobieranie bez niepożądanych treści
            "matching": True,                     # „Co pasuje do tego utworu”
            "voice": True,                        # Tonacja do mojego głosu; bez zmiany tonacji nie ma czego dopasować
            "loops": True,                        # zapisane fragmenty; bez pętli i tempa nie ma czego zapisać
            "tv": True,                           # karaoke na telewizorze z telefonem jako pilotem; działa tylko razem z karaoke
            "paste": True,                        # lista z wklejonego spisu tytułów
            "gapless": True,                      # granie listy bez przerw, na stronie listy
            "arrange": True,                      # własny układ utworu do odsłuchu i pobrania
            "smart_order": True,                  # najlepsza kolejność listy według tonacji i tempa; bez jednego i drugiego nie ma po czym układać
            "retempo": True,                      # cały utwór w innym tempie do pobrania; działa razem z „Pętla i tempo”
            "duet": True,                         # podział wersów na dwie osoby w karaoke; działa tylko razem z karaoke
            "labels": True}                       # własne etykiety; bez nich słuchacz nie zobaczy ich nigdzie (labels.hide_all)
ANY_ACCOUNT = {"stage", "paste", "smart_order"}       # z LISTENER: nie oddaje utworów ani tekstów, więc wystarczy konto bez pełnego dostępu
EVERYONE = {"gapless", "clean", "matching", "voice", "labels"}     # z LISTENER: także bez konta. clean dotyczy też dema, matching to tylko lista utworów, a voice dwie liczby
SCHEDULE = {"when": "off", "at": "01:00", "day": 0, "date": None, "until": None, "scope": "new", "tasks": list(DEFAULT_TASKS)}
TICK = 15.0
SAMPLES = 40                  # z tylu ostatnich utworów liczymy średni czas
OFFLINE_LIMIT = 30 * 60       # tyle czekamy na kontener separacji (np. aktualizacja), potem kończymy bez tekstów
MINUTE = "%Y-%m-%dT%H:%M"


@dataclass(frozen=True)
class Scope:
    """Zakres pracy na zapas: `id` odróżnia przebiegi, `skip` to utwory, na które jeszcze za wcześnie."""
    id: str
    since: str = ""
    skip: set[int] = field(default_factory=set)


def features(conn) -> dict[str, bool]:
    own = db.get_setting(conn, "features", {})
    return {"demo": own.get("demo", True), "pitch": own.get("pitch", True), "content": own.get("content", True), "bpm": own.get("bpm", True),
            "clean_smooth": own.get("clean_smooth", False),      # łagodne brzegi wyciszeń (clean.fit); dotyczy wszystkich, więc nie ma go w `features` kont
            "instruments": own.get("instruments", False),        # wersje bez perkusji i bez basu; dodatek, który administrator sam włącza
            "stems": {**stems.DEFAULTS, **db.get_setting(conn, "stems", {})}["enabled"], "lyrics": asr.config(conn)["enabled"],
            **{name: own.get(name, on) for name, on in LISTENER.items()}}


def able(on: dict[str, bool], task: str) -> bool:
    return all(on[f] for f in NEEDS[task]) and (task != "clean" or on["clean"] or on["cleanmix"])


def heavy(conn) -> bool:
    """Czy trwa przygotowywanie, które potrzebuje procesora tego kontenera. Wersje bez niepożądanych treści liczy głównie kontener separacji i zajmują wiele nocy, więc nic na nie nie czeka."""
    run = db.get_setting(conn, "processing_run")
    return bool(run and set(run["tasks"]) - {"clean"})


def set_features(conn, changes: dict[str, bool]) -> None:
    for name in ("stems", "lyrics"):
        if name in changes:
            key = {"stems": "stems", "lyrics": "asr"}[name]
            db.set_setting(conn, key, {**db.get_setting(conn, key, {}), "enabled": changes[name]})
    own = {k: v for k, v in changes.items() if k in ("demo", "pitch", "content", "bpm", "clean_smooth", "instruments", *LISTENER)}
    if own:
        db.set_setting(conn, "features", {**db.get_setting(conn, "features", {}), **own})


def schedule(conn) -> dict:
    stored = db.get_setting(conn, "processing", {})
    return {k: stored.get(k, v) for k, v in SCHEDULE.items()}


def next_start(cfg: dict, now: datetime) -> datetime | None:
    if cfg["when"] in ("off", "scan"):
        return None
    hour, minute = map(int, cfg["at"].split(":"))
    if cfg["when"] == "once":
        at = datetime.strptime(cfg["date"], "%Y-%m-%d").replace(hour=hour, minute=minute)
        return at if at > now else None
    at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if cfg["when"] == "weekly":
        at += timedelta(days=(cfg["day"] - now.weekday()) % 7)
    return at if at > now else at + timedelta(days=7 if cfg["when"] == "weekly" else 1)


def window_end(start: datetime, until: str | None) -> datetime | None:
    if not until:
        return None
    hour, minute = map(int, until.split(":"))
    end = start.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return end if end > start else end + timedelta(days=1)


class ProcessingService:
    def __init__(self, db_path: Path, scanner, lyrics, keys, demos, clean, now: Callable[[], datetime] = datetime.now):
        self.db_path, self.scanner, self.now = db_path, scanner, now
        self.lyrics, self.keys, self.demos, self.clean = lyrics, keys, demos, clean
        self._lock = threading.RLock()
        self._wake, self._stop = threading.Event(), threading.Event()
        self._offline: float | None = None      # od kiedy kontener separacji nie odpowiada
        lyrics.run = lambda conn: self.scope(conn, "lyrics")
        keys.run = lambda conn: self.scope(conn, "key")
        demos.run = lambda conn: self.scope(conn, "demo")
        clean.run = lambda conn: self.scope(conn, "clean")
        lyrics.on_text = self._text_arrived
        for task, service in (("lyrics", lyrics), ("key", keys), ("demo", demos), ("clean", clean)):
            service.on_done = lambda track, seconds, ok, task=task: self._finished(task, track, seconds, ok)
        with db.closing(db.connect(db_path)) as conn:
            old = db.get_setting(conn, "asr", {})
            if "library" in old:  # dawny przełącznik „cała biblioteka w tle”: wybór administratora zostaje
                if old.pop("library") and db.get_setting(conn, "processing") is None:
                    db.set_setting(conn, "processing", {**SCHEDULE, "when": "scan", "scope": "all", "tasks": ["lyrics"]})
                db.set_setting(conn, "asr", old)

    # --- zakres pracy dla usług -----------------------------------------------------------

    def tasks(self, conn, run: dict | None) -> list[str]:
        on = features(conn)
        return [t for t in (run or {}).get("tasks", []) if able(on, t)]

    def scope(self, conn, task: str) -> Scope | None:
        run = db.get_setting(conn, "processing_run")
        tasks = self.tasks(conn, run)
        if task not in tasks:
            return None
        # Demo robimy po tekście tego samego utworu, żeby nie szukać refrenu dwa razy.
        skip = self.lyrics.pending(conn, run["since"]) if task == "demo" and "lyrics" in tasks and self._offline is None else set()
        return Scope(run["started"], run["since"], skip)

    # --- na żądanie ------------------------------------------------------------------------

    def listened(self, conn, track_id: int, *, demo: bool) -> None:
        """Ktoś słucha utworu: brakujący tekst rozpozna się w tle, poza kolejnością biblioteki."""
        auto = asr.config(conn)["auto"]
        if auto == "listen" or (auto == "demo" and demo):
            self.lyrics.demand(conn, track_id)

    def _text_arrived(self, track_id: int) -> None:
        """Tekst zlecony odsłuchem jest gotowy: demo od razu przenosi się na refren z tekstu."""
        with db.closing(db.connect(self.db_path)) as conn:
            if not features(conn)["demo"]:
                return
        try:
            self.demos.request(track_id, 0)
        except pitch.TooBusy:
            pass  # powstanie przy następnym odsłuchu

    # --- postęp i czas ------------------------------------------------------------------------

    def _finished(self, task: str, track, seconds: float | None, ok: bool) -> None:
        """Licznik przebiegu i czasy ostatnich utworów. Błąd zapisu nie może zatrzymać samej pracy."""
        try:
            with self._lock, db.closing(db.connect(self.db_path)) as conn:
                if ok and seconds is not None:
                    speed = db.get_setting(conn, "processing_speed", {})
                    speed[task] = [*speed.get(task, []), [round(seconds, 2), round(track["duration"] or 0, 1)]][-SAMPLES:]
                    db.set_setting(conn, "processing_speed", speed)
                run = db.get_setting(conn, "processing_run")
                if run and task in run["tasks"]:
                    counts = run.setdefault("done" if ok else "failed", {})
                    counts[task] = counts.get(task, 0) + 1
                    db.set_setting(conn, "processing_run", run)
        except sqlite3.Error as exc:
            log.warning("Postęp przygotowywania nie zapisał się: %s", exc)

    def lyrics_pace(self, conn) -> float | None:
        """Ile sekund trwa rozpoznanie sekundy nagrania na tym komputerze; None, gdy jeszcze nie wiadomo."""
        samples = db.get_setting(conn, "processing_speed", {}).get("lyrics", [])
        recorded = sum(d for _, d in samples)
        return sum(s for s, _ in samples) / recorded if recorded else db.get_setting(conn, "asr_pace")

    def estimate(self, conn, left: dict[str, int], since: str = "") -> dict[str, dict]:
        """{praca: {average: średnio na utwór, seconds: do końca}} w sekundach; None, gdy jeszcze nie wiadomo."""
        speed, out = db.get_setting(conn, "processing_speed", {}), {}
        for task, n in left.items():
            samples = speed.get(task, [])
            average = sum(s for s, _ in samples) / len(samples) if samples else None
            seconds = average * n if average is not None else None
            if task == "lyrics":  # czas rośnie z długością nagrania, więc liczymy długość tego, co naprawdę zostało
                length, pace = self.lyrics.left_seconds(conn, since), self.lyrics_pace(conn)
                if pace is not None:
                    seconds = pace * length
                    average = average if average is not None else (seconds / n if n else None)
                    if n:
                        seconds -= min(self.lyrics.working(), seconds / n)
                else:
                    seconds = None
            out[task] = {"average": None if average is None else round(average, 1),
                         "seconds": 0 if n == 0 else None if seconds is None else round(seconds)}
        return out

    def progress(self, conn, run: dict, left: dict[str, int], online: bool) -> dict:
        """Stan przebiegu: liczby i czas dla każdej pracy oraz przewidywany koniec całości (czas serwera)."""
        items = {t: {"done": run.get("done", {}).get(t, 0), "failed": run.get("failed", {}).get(t, 0), "left": left[t], **e}
                 for t, e in self.estimate(conn, left, run["since"]).items()}
        text, demo = items.get("lyrics"), items.get("demo")
        if text and text["left"]:
            if not online:
                text["seconds"] = None
            elif demo and demo["left"]:  # dema powstają po tekstach tych samych utworów
                demo["seconds"] = None if None in (text["seconds"], demo["seconds"]) else max(text["seconds"], demo["seconds"])
        if (clean := items.get("clean")) and clean["left"]:         # ten sam kontener, po jednym utworze naraz
            clean["seconds"] = None if not online or clean["seconds"] is None or text and text["seconds"] is None else clean["seconds"] + (text["seconds"] if text else 0)
        times = [x["seconds"] for x in items.values()]          # prace idą równolegle, więc decyduje najdłuższa
        seconds = None if None in times else max(times, default=0)
        return {"progress": items, "seconds": seconds,
                "finish": None if seconds is None else (self.now() + timedelta(seconds=seconds)).strftime(MINUTE)}

    def current(self, conn, online: bool) -> dict | None:
        """Trwający przebieg dla panelu administratora. `online`: czy kontener separacji może rozpoznawać teksty."""
        run = db.get_setting(conn, "processing_run")
        if not run:
            return None
        left = self.left(conn, run["tasks"], run["since"])
        return {"source": run["source"], "started": run["started"], "until": run["until"], "scanning": self.scanner.state.running,
                "scope": "new" if run["since"] else "all", "left": left, **self.progress(conn, run, left, online)}

    # --- przebieg ----------------------------------------------------------------------------

    def begin(self, conn, tasks: list[str], *, source: str, since: str = "", until: datetime | None = None, scan: bool = False) -> bool:
        with self._lock:
            if db.get_setting(conn, "processing_run") or not self.tasks(conn, {"tasks": tasks}):
                return False
            self._offline = None
            if "clean" in tasks:
                self.clean.again(conn, every=source == "manual")
            if "lyrics" in tasks and not self.lyrics.ready():
                self._offline = time.monotonic()
            db.set_setting(conn, "processing_run", {"tasks": tasks, "source": source, "since": since, "started": utcnow(),
                                                    "until": until.strftime(MINUTE) if until else None, "done": {}, "failed": {}})
        if scan:
            self.scanner.start_async()
        self._poke()
        return True

    def end(self, conn, reason: str) -> bool:
        with self._lock:
            run = db.get_setting(conn, "processing_run")
            if not run:
                return False
            db.set_setting(conn, "processing_run", None)
            db.set_setting(conn, "processing_last", {"started": run["started"], "finished": utcnow(), "source": run["source"], "reason": reason,
                                                     "done": run.get("done", {}), "failed": run.get("failed", {})})
            if reason == "done" and run["source"] == "schedule":  # następnym razem tylko to, co przybyło od początku tego przebiegu
                db.set_setting(conn, "processing", {**db.get_setting(conn, "processing", {}), "since": run["started"]})
        self._poke()
        return True

    def drop_task(self, conn, task: str) -> None:
        """Wyjmuje jedną pracę z trwającego przebiegu; reszta idzie dalej."""
        with self._lock:
            run = db.get_setting(conn, "processing_run")
            if not run or task not in run["tasks"]:
                return
            rest = [t for t in run["tasks"] if t != task]
            if not self.tasks(conn, {"tasks": rest}):
                self.end(conn, "stopped")
                return
            db.set_setting(conn, "processing_run", {**run, "tasks": rest})
        self._poke()

    def save(self, conn, cfg: dict) -> None:
        with self._lock:
            stored = db.get_setting(conn, "processing", {})
            since = stored.get("since") if stored.get("when", "off") != "off" else None
            db.set_setting(conn, "processing", {**cfg, "since": since or utcnow()})
            self._plan(conn, cfg)
        self._wake.set()

    def _plan(self, conn, cfg: dict) -> None:
        at = next_start(cfg, self.now())
        db.set_setting(conn, "processing_next", at.strftime(MINUTE) if at else None)

    def _scheduled(self, conn, start: datetime | None = None) -> None:
        cfg = schedule(conn)
        since = db.get_setting(conn, "processing", {}).get("since", "") if cfg["scope"] == "new" else ""
        self.begin(conn, cfg["tasks"], source="schedule", since=since, scan=start is not None,
                   until=window_end(start, cfg["until"]) if start else None)

    def after_scan(self) -> None:
        with db.closing(db.connect(self.db_path)) as conn:
            cfg = schedule(conn)
            if cfg["when"] != "scan" or db.get_setting(conn, "processing_run"):
                return
            since = db.get_setting(conn, "processing", {}).get("since", "") if cfg["scope"] == "new" else ""
            if any(self.left(conn, cfg["tasks"], since).values()):
                self._scheduled(conn)

    def left(self, conn, tasks: list[str], since: str = "") -> dict[str, int]:
        count = {"lyrics": self.lyrics.left, "key": self.keys.left, "demo": self.demos.left, "clean": self.clean.left}
        return {t: count[t](conn, since) for t in self.tasks(conn, {"tasks": tasks})}

    def tick(self, conn) -> None:
        now = self.now()
        run = db.get_setting(conn, "processing_run")
        if run:
            if run["until"] and now >= datetime.strptime(run["until"], MINUTE):
                self.end(conn, "time")
            elif not self.scanner.state.running:
                self._check(conn, run)
            return
        at = db.get_setting(conn, "processing_next")
        if not at or now < (start := datetime.strptime(at, MINUTE)):
            return
        cfg = schedule(conn)
        if cfg["when"] == "once":
            db.set_setting(conn, "processing", {**db.get_setting(conn, "processing", {}), "when": "off"})
        self._plan(conn, cfg)
        end = window_end(start, cfg["until"])
        if end is None or now < end:  # serwer mógł być wyłączony przez całe zaplanowane okno
            self._scheduled(conn, start)

    def _check(self, conn, run: dict) -> None:
        left = self.left(conn, run["tasks"], run["since"])
        full = bool(left.get("clean")) and not self.clean.room()
        if full:
            left["clean"] = 0
        blocked = {t for t, service in (("lyrics", self.lyrics), ("clean", self.clean)) if left.get(t) and not service.ready()}
        if not blocked:
            self._offline = None
        elif self._offline is None:
            self._offline = time.monotonic()
        if blocked and time.monotonic() - self._offline > OFFLINE_LIMIT and not any(v for t, v in left.items() if t not in blocked):
            self.end(conn, "offline")
        elif not any(left.values()):
            self.end(conn, "space" if full else "done")

    # --- wątek ----------------------------------------------------------------------------------

    def start(self) -> None:
        threading.Thread(target=self._loop, name="melodex-processing", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _poke(self) -> None:
        self.lyrics.wake()
        self.keys.wake()
        self.demos.poke()
        self.clean.wake()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                with db.closing(db.connect(self.db_path)) as conn:
                    self.tick(conn)
            except Exception:  # np. zajęta baza; harmonogram ma przeżyć pojedynczy błąd
                log.exception("Przygotowywanie na zapas: błąd obiegu")
            self._wake.wait(TICK)
            self._wake.clear()
