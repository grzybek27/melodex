"""E-mail do administratora o poważnym problemie z serwerem albo nieudanej aktualizacji (Ustawienia → System). Domyślnie wyłączony.

Co kilka minut jeden wątek pyta StatusService.serious(). Wiadomość wychodzi raz, gdy problem trwa co najmniej SETTLE, i raz, gdy nie ma go
od CLEAR. Problem, który wraca, przypomni o sobie najwcześniej AGAIN po poprzedniej wiadomości o nim. O czym już wysłano, pamięta baza,
więc restart usługi niczego nie powtarza.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path

from . import db, mail, status

log = logging.getLogger(__name__)

SETTING, STATE = "notices", "notices_state"
DEFAULTS = {"enabled": False, "recipients": []}   # bez adresów: do wszystkich administratorów
CHECK = 5 * 60
SETTLE, CLEAR, AGAIN = 10 * 60, 30 * 60, 6 * 3600
RETRY = 30 * 60        # po nieudanej wysyłce
MAX_RECIPIENTS = 10


def config(conn: sqlite3.Connection) -> dict:
    return {**DEFAULTS, **db.get_setting(conn, SETTING, {})}


def admins(conn: sqlite3.Connection) -> list[str]:
    return [r["email"] for r in conn.execute("SELECT email FROM users WHERE role = 'admin' AND blocked = 0 ORDER BY id LIMIT ?", (MAX_RECIPIENTS,))]


def recipients(conn: sqlite3.Connection) -> list[str]:
    return config(conn)["recipients"] or admins(conn)


def send(cfg: dict, to: list[str], subject: str, text: str) -> dict[str, str]:
    """Każdemu osobno, żeby jeden zły adres nie zatrzymał reszty. Zwraca {adres: powód} dla nieudanych."""
    failed = {}
    for address in to:
        try:
            mail.send(cfg, address, subject, text)
        except mail.MailError as exc:
            failed[address] = str(exc)
    return failed


def message(new: list[dict], solved: list[str], site: str) -> tuple[str, str]:
    line = lambda text: " ".join(text.split())  # noqa: E731
    parts = []
    if new:
        parts.append("Melodex wykrył problem:\n\n" + "\n\n".join(f"- {line(p['title'])}\n  {line(p['hint'])}" for p in new))
    if solved:
        parts.append("Już w porządku:\n\n" + "\n".join(f"- {line(t)}" for t in solved))
    parts.append(f"Stan serwera: {site}/#/settings/system\nTe wiadomości wyłączysz w Ustawieniach, w kategorii System.")
    return "Melodex: problem z serwerem" if new else "Melodex: problem rozwiązany", "\n\n".join(parts) + "\n"


class NoticeService:
    def __init__(self, db_path: Path, server: status.StatusService):
        self.db_path, self.server = db_path, server
        self._stop = threading.Event()
        self._bad: dict[str, float] = {}     # od kiedy problem trwa bez przerwy (monotonic)
        self._good: dict[str, float] = {}    # od kiedy nie ma problemu, o którym wysłano wiadomość
        self._state: dict[str, dict] | None = None   # klucz -> {title, on, at}: ostatnia wiadomość o tym problemie
        self._saved: dict[str, dict] = {}
        self._retry = 0.0

    def start(self) -> None:
        threading.Thread(target=self._run, name="melodex-notices", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(CHECK):
            try:
                self.check()
            except Exception:
                log.exception("Nie udało się sprawdzić, czy wysłać powiadomienie")

    def check(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with db.closing(db.connect(self.db_path)) as conn:
            if self._state is None:
                self._state = self._saved = db.get_setting(conn, STATE, {})
            on, cfg = config(conn)["enabled"], mail.config(conn)
            if not on or not cfg["enabled"]:
                self._bad.clear(), self._good.clear()
                if not on:   # włączenie od nowa zaczyna od początku
                    self._state = {}
                    self._save(conn)
                return
            found, unknown = self.server.serious(conn)
            new, solved = self._changes(found, unknown, now)
            to = recipients(conn)
        if (new or solved) and to and now >= self._retry:
            # Bez otwartego połączenia z bazą: serwer poczty może odpowiadać długo.
            failed = send(cfg, to, *message([found[k] for k in new], [self._state[k]["title"] for k in solved], cfg["site_url"]))
            for reason in failed.values():
                log.warning("Nie wysłano powiadomienia o stanie serwera: %s", reason)
            if len(failed) == len(to):
                self._retry = now + RETRY
                return
            at = time.time()
            sent = {k: {"title": found[k]["title"], "on": True, "at": at} for k in new} | {k: {**self._state[k], "on": False, "at": at} for k in solved}
            self._state = {k: v for k, v in {**self._state, **sent}.items() if v["on"] or self._recent(v)}
        if self._state != self._saved:   # także po nieudanym zapisie: na pełnym dysku baza może odmówić
            with db.closing(db.connect(self.db_path)) as conn:
                self._save(conn)

    @staticmethod
    def _recent(entry: dict) -> bool:
        return 0 <= time.time() - entry["at"] < AGAIN

    def _changes(self, found: dict, unknown: set, now: float) -> tuple[list[str], list[str]]:
        """Klucze problemów do zgłoszenia i do odwołania."""
        self._bad = {k: self._bad.get(k, now) for k in found} | {k: t for k, t in self._bad.items() if k in unknown}
        active = [k for k, v in self._state.items() if v["on"]]
        self._good = {k: self._good.get(k, now) for k in active if k not in found and k not in unknown}
        new = [k for k in found if now - self._bad[k] >= SETTLE and k not in active and not (k in self._state and self._recent(self._state[k]))]
        return new, [k for k, since in self._good.items() if now - since >= CLEAR]

    def _save(self, conn: sqlite3.Connection) -> None:
        if self._state != self._saved:
            db.set_setting(conn, STATE, self._state)
            self._saved = self._state
