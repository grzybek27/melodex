"""Karaoke na telewizorze: które ekrany są połączone, z czyim kontem i co mają teraz grać. Kontrakt: docs/API.md, „Karaoke na telewizorze”.

Telewizor nie loguje się na konto. Dostaje losowy klucz w ciasteczku i pokazuje krótki kod, a kod wpisuje ktoś zalogowany na telefonie.
Od tej chwili ekran działa na prawach tego logowania: gdy wygaśnie, zostanie zakończone albo konto straci dostęp, ekran wraca do kodu.

Wszystko jest w pamięci. Po restarcie usługi trzeba połączyć ekran jeszcze raz, więc w bazie ani w kopii nie zostaje żaden ślad.
"""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field

CODE_TTL = 600        # s; po tym czasie ekran pokazuje nowy kod
ONLINE = 12           # s; ekran pyta co sekundę, więc po takiej ciszy telefon pisze, że nie odpowiada
FORGET = 120          # s; niepołączony ekran, który przestał pytać
KEEP = 1800           # s; połączony: krótki sen telewizora nie może wymagać nowego kodu
MOST = 200            # tyle ekranów naraz; dalej wypada najdawniej widziany z niepołączonych


@dataclass
class Screen:
    token: str
    code: str = ""
    code_at: float = 0
    seen: float = 0
    account: str | None = None      # sesja logowania, z której wpisano kod
    user_id: int | None = None
    # --- polecenia z telefonu ---
    rev: int = 0                    # rośnie przy każdym poleceniu; po nim ekran poznaje, że coś się zmieniło
    track_id: int | None = None
    semitones: int = 0
    want: int | None = None         # tonacja, której plik dopiero powstaje
    held: bool = False              # nowy utwór czeka na ten plik; gdy utwór już gra, gra dalej w dotychczasowej tonacji
    error: str | None = None
    vocals: int = 0                 # procent
    playing: bool = False
    seeks: int = 0
    seek_to: float = 0
    # --- co zgłasza ekran ---
    state: str = "idle"
    position: float = 0
    duration: float = 0
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    @property
    def online(self) -> bool:
        return time.monotonic() - self.seen < ONLINE

    def bump(self) -> None:
        self.rev += 1

    def load(self, track_id: int) -> None:
        """Nowy utwór od początku. Głośność wokalu zostaje, bo zależy od śpiewającego, a nie od utworu."""
        self.track_id, self.semitones, self.want, self.held, self.error = track_id, 0, None, False, None
        self.playing, self.state, self.duration = True, "loading", 0
        self.seek(0)

    def seek(self, to: float) -> None:
        self.seeks += 1
        self.seek_to = self.position = to
        self.bump()

    def stop(self) -> None:
        self.track_id, self.want, self.held, self.error, self.semitones = None, None, False, None, 0
        self.playing, self.state, self.position, self.duration = False, "idle", 0, 0
        self.bump()

    def report(self, rev: int, state: str, position: float, duration: float) -> None:
        """Raport sprzed ostatniego polecenia opisuje coś, czego już nie ma, więc się nie liczy."""
        if rev != self.rev or self.track_id is None:
            return
        self.state, self.position, self.duration = state, position, duration
        if state == "ended" and self.playing:
            self.playing = False        # bez bump(): ekran sam już skończył


class Screens:
    def __init__(self):
        self._all: dict[str, Screen] = {}
        self._lock = threading.Lock()

    def _sweep(self) -> None:
        now = time.monotonic()
        for s in list(self._all.values()):
            if now - s.seen > (KEEP if s.account else FORGET):
                del self._all[s.token]
        for s in sorted((s for s in self._all.values() if not s.account), key=lambda s: s.seen)[:max(0, len(self._all) - MOST + 1)]:
            del self._all[s.token]

    def _new_code(self, s: Screen) -> None:
        taken = {x.code for x in self._all.values()}
        while (code := f"{secrets.randbelow(10 ** 6):06d}") in taken:
            pass
        s.code, s.code_at = code, time.monotonic()

    def open(self) -> Screen:
        with self._lock:
            self._sweep()
            s = Screen(secrets.token_urlsafe(32), seen=time.monotonic())
            self._new_code(s)
            self._all[s.token] = s
            return s

    def get(self, token: str | None, touch: bool = False) -> Screen | None:
        with self._lock:
            s = self._all.get(token or "")
            if s and touch:
                s.seen = time.monotonic()
                if not s.account and s.seen - s.code_at > CODE_TTL:
                    self._new_code(s)
            return s

    def pair(self, code: str, account: str, user_id: int) -> Screen | None:
        """Kod działa raz. Konto steruje jednym ekranem, więc poprzedni się rozłącza."""
        with self._lock:
            now = time.monotonic()
            s = next((x for x in self._all.values() if not x.account and x.code == code and now - x.code_at <= CODE_TTL + ONLINE and x.online), None)
            if s is None:
                return None
            for old in self._all.values():
                if old.user_id == user_id:
                    self._free(old)
            s.account, s.user_id, s.code = account, user_id, ""
            s.vocals = 0
            s.stop()
            return s

    def of(self, user_id: int) -> Screen | None:
        with self._lock:
            return next((s for s in self._all.values() if s.account and s.user_id == user_id), None)

    def _free(self, s: Screen) -> None:
        s.account = s.user_id = None
        s.stop()
        self._new_code(s)

    def free(self, s: Screen) -> None:
        """Rozłącza ekran; od razu pokazuje nowy kod."""
        with self._lock:
            if s.account:
                self._free(s)

    def drop(self, s: Screen) -> None:
        with self._lock:
            self._all.pop(s.token, None)
