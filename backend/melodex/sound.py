"""„Podobne nagrania” i „Fałszywa jakość”: powtórki poznane po dźwięku i pliki zrobione ze słabszych. Kontrakt: docs/API.md, „Podobne nagrania i fałszywa jakość”.

Każda z nich ma osobny przebieg, ruszający na polecenie. Działa jak sprawdzanie uszkodzeń (quality.py): po jednym utworze, z najniższym priorytetem,
a do tego na jednym rdzeniu; przerwany zaczyna tam, gdzie skończył. Naraz pracuje jedno sprawdzanie, pozostałe czekają. Plików muzyki nie zmienia i nic sam nie łączy.

Wyniki leżą w osobnych plikach obok bazy, bo odciski są duże i zawsze da się je policzyć od nowa. W głównej bazie zostają tylko decyzje administratora (`sound_skips`).
Odcisk dźwięku liczy ffmpeg (Chromaprint), czyli osobny program z systemu; Melodex go nie rozprowadza.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import threading
from collections import Counter
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Iterator, NamedTuple

from . import db, quality, text
from .config import is_within
from .scanner import utcnow

log = logging.getLogger(__name__)

SETTING = "sound"                # {"similar": bool, "fake": bool}
KINDS = ("similar", "fake")
PRINTS, FAKES = "brzmienie.db", "falszywa-jakosc.json"     # wyniki, w folderze danych
VERSION = 2                      # podbij przy zmianie liczenia: utwory policzą się od nowa

# --- odcisk ---
FRAME = 4096 / 3 / 11025         # sekundy między liczbami odcisku
LONGEST = 20 * 60                # dalsza część długich składanek się nie liczy
SHORTEST = 20.0                  # krótsze nagrania (dżingle, zapowiedzi) są do siebie podobne z natury
SAMPLED = 4                      # do indeksu trafia co czwarta wartość, wybrana po treści, więc ta sama w obu plikach
COMMON = 40                      # wartość obecna w tylu utworach (cisza, sam bas) niczego nie mówi
VOTES = 3                        # od tylu wspólnych wartości warto porównać oba odciski
BITS = 8.0                       # średnia liczba różnych bitów z 32; niezależne nagrania mają około 16
WINDOW = 25                      # liczb odcisku, czyli około 3 s
SAME, PART = 0.85, 0.5           # jaka część krótszego nagrania musi się zgadzać
LONGER = 20.0                    # o tyle sekund może się różnić długość „tego samego” nagrania


class Found(NamedTuple):
    share: float                 # zgodna część krótszego nagrania, 0–1
    straight: float              # to samo, ale bez wycięć i wstawek w środku


def compare(a, b) -> Found:
    """Ile dźwięku mają wspólnego dwa odciski, niezależnie od przesunięcia i wyciętych fragmentów."""
    import numpy as np

    short, long = (a, b) if len(a) <= len(b) else (b, a)
    order = np.argsort(long, kind="stable")
    ranked = long[order]
    first, last = np.searchsorted(ranked, short, "left"), np.searchsorted(ranked, short, "right")
    at = np.flatnonzero((last > first) & (last - first <= 4))      # wartość, która ciągle wraca, nie wskazuje miejsca
    if not len(at):
        return Found(0.0, 0.0)
    shifts = np.concatenate([order[first[i]:last[i]] - i for i in at]) + len(short)
    votes = np.bincount(shifts, minlength=len(short) + len(long) + 1)
    near = votes + (np.r_[votes[1:], 0] + np.r_[0, votes[:-1]]) / 2      # kopia rzadko zaczyna się równo z liczbą odcisku, więc trafienia dzielą się na dwa przesunięcia
    covered, straight = np.zeros(len(short), bool), 0.0
    for _ in range(6):
        best = int(near.argmax())
        if near[best] < VOTES:
            break
        mask = _agree(short, long, best - len(short), covered.size)
        # Ten sam takt powtórzony dalej zgadza się przy wielu przesunięciach, więc liczy się suma miejsc, a nie suma trafień.
        straight = max(straight, float(mask.mean()))
        covered |= mask
        near[max(0, best - 2):best + 3] = 0
    return Found(float(covered.mean()), straight)


def _agree(short, long, shift: int, size: int):
    """Które liczby krótszego odcisku zgadzają się z dłuższym przesuniętym o `shift`."""
    import numpy as np

    begin, end = max(0, -shift), min(size, len(long) - shift)
    mask = np.zeros(size, bool)
    if end - begin < WINDOW:
        return mask
    wrong = np.bitwise_count(short[begin:end] ^ long[begin + shift:end + shift]).astype(np.float32)
    mean = np.convolve(wrong, np.ones(WINDOW, np.float32) / WINDOW, "valid") <= BITS
    hits = np.r_[0, np.cumsum(mean)]
    n = np.arange(end - begin)
    mask[begin:end] = hits[np.minimum(n + 1, len(mean))] > hits[np.maximum(n - WINDOW + 1, 0)]
    return mask


# --- skąd pochodzi plik ------------------------------------------------------------------
#
# Koder stratny odcina górę: MP3 128 kb/s przy 16–17 kHz, 192 kb/s przy 19 kHz. Ślad zostaje po przerobieniu pliku na FLAC albo na MP3 320.
# Nagranie ciche, stare albo zwyczajnie ciemne też nie ma góry, ale gaśnie stopniowo i zostawia szum. Dlatego liczy się nie to, gdzie kończy się dźwięk,
# tylko czy kończy się nagle, a powyżej nie ma nic. Tak samo poznaje się koder, który górę uciął, choć nagranie miało jej niewiele.

RATE, SIZE, BAND = 44100, 4096, 9            # pasmo to 9 prążków, około 97 Hz
STEP = BAND * RATE / SIZE
LOUD = 98                                    # percentyl: chwile, w których górne pasma grają najgłośniej
DROP = 30.0                                  # dB na uskoku
EDGES = (9000.0, 19500.0)                    # wyżej kończą się też prawdziwe płyty i dobre MP3
TOP = 21500.0                                # nad tym zaczyna się filtr każdego pliku 44,1 kHz
MP3_BEST = 310                               # kb/s; od tylu MP3 obiecuje najlepszą jakość
SOURCES = ((12000, "MP3 64 kb/s"), (15600, "MP3 96 kb/s"), (17300, "MP3 128 kb/s"), (18300, "MP3 160 kb/s"), (EDGES[1], "MP3 192–256 kb/s"))


def levels(samples):
    """Głośność kolejnych pasm (dB) w kolejnych chwilach; `samples`: (n, 2)."""
    import numpy as np

    n = len(samples) // SIZE
    window = np.hanning(SIZE).astype(np.float32)
    power = (np.abs(np.fft.rfft(samples[:n * SIZE].reshape(n, SIZE, 2) * window[None, :, None], axis=1)) ** 2).mean(2)[:, 1:]
    bands = power.shape[1] // BAND
    return 10 * np.log10(power[:, :bands * BAND].reshape(n, bands, BAND).mean(2) / (window.sum() ** 2 / 4) + 1e-20).astype(np.float16)


def edge(level) -> tuple[float, float]:
    """(Hz, dB): najostrzejszy uskok, po którym do samej góry jest już cicho. `level`: głośność pasm."""
    import numpy as np

    at, found = (np.arange(len(level)) + 0.5) * STEP, (0.0, 0.0)
    for hz in np.arange(*EDGES, STEP):
        below, above = level[(at >= hz - 900) & (at < hz - 150)], level[(at >= hz + 250) & (at < TOP)]
        drop = float(np.median(below) - np.percentile(above, 90))
        if drop > found[1]:
            found = (float(hz), drop)
    return found


def source(hz: float) -> str:
    """Jaki plik ma zwykle uskok w tym miejscu."""
    return next((name for limit, name in SOURCES if hz < limit), SOURCES[-1][1])


def promises(r) -> bool:
    """Plik, który obiecuje najlepszą jakość. Przy częstotliwości próbkowania poniżej 44,1 kHz góry nie ma z definicji."""
    return (quality.is_lossless(r) or (r["format"] == "mp3" and (r["bitrate"] or 0) >= MP3_BEST)) and (r["sample_rate"] or 0) >= RATE


# --- wyniki -----------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    track_id INTEGER PRIMARY KEY,
    mtime REAL NOT NULL, size INTEGER NOT NULL,     -- plik, z którego pochodzi wynik
    print BLOB NOT NULL                             -- liczby uint32
);
CREATE TABLE IF NOT EXISTS words (word INTEGER NOT NULL, track_id INTEGER NOT NULL, PRIMARY KEY (word, track_id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_words_track ON words(track_id);
CREATE TABLE IF NOT EXISTS pairs (a INTEGER NOT NULL, b INTEGER NOT NULL, share REAL NOT NULL, straight REAL NOT NULL, PRIMARY KEY (a, b)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_pairs_b ON pairs(b);
CREATE TABLE IF NOT EXISTS last (finished TEXT, reason TEXT, done INTEGER, skipped INTEGER);
"""


def sampled(print_) -> list[int]:
    """Wartości do indeksu. Wybór zależy tylko od samej wartości, więc w obu plikach wypada tak samo."""
    import numpy as np

    values = np.unique(print_).astype(np.uint64)
    return values[((values * 2654435761) >> 13) % SAMPLED == 0].tolist()


class SoundService(quality.QualityService):
    """Przebieg, postęp, zatrzymanie i wznowienie są te same co przy uszkodzeniach."""

    def _go(self, todo: list[dict], roots: list[Path]) -> None:
        one_core()
        super()._go(todo, roots)

    def check(self, r: dict, roots: list[Path]) -> tuple | None:
        path = Path(r["path"])
        if not is_within(path, roots) or not self._unchanged(r):
            return None
        found = self._listen(path) if r["size"] else None
        # Zatrzymany, odłączony albo podmieniony w trakcie plik wróci przy następnym przebiegu.
        if self._stop.is_set() or not self._unchanged(r):
            return None
        return self._keep(r, found)

    def fresh(self, rows) -> dict[int, list]:
        """Wyniki, które dalej dotyczą tych samych plików."""
        with self._lock:
            return {r["id"]: found for r in rows if (found := self._results.get(r["id"])) and found[:2] == [r["mtime"], r["size"]]}

    def checked(self, conn: sqlite3.Connection) -> dict:
        rows = self._wanted(conn.execute("SELECT id, mtime, size, format, bitrate, sample_rate FROM tracks").fetchall())
        return self.state(len(rows), len(self.fresh(rows)))


def one_core() -> None:
    """Najniższy priorytet i jeden rdzeń dla tego wątku i programów, które uruchomi: samo `-threads 1` zostawia ffmpeg kilka wątków obok siebie."""
    with suppress(AttributeError, OSError):  # w Linuksie i jedno, i drugie ma każdy wątek osobno
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 19)
        os.sched_setaffinity(0, {max(os.sched_getaffinity(0))})


@contextmanager
def decoder(path: Path, *out: str) -> Iterator[subprocess.Popen]:
    """ffmpeg piszący na wyjście; po wyjściu z bloku na pewno już nie działa."""
    nice = ["nice", "-n", "19"] if shutil.which("nice") else []
    proc = subprocess.Popen([*nice, "ffmpeg", "-nostdin", "-v", "quiet", "-threads", "1", "-i", str(path), "-map", "0:a:0", "-t", str(LONGEST), "-ac", "2", "-threads", "1", *out, "pipe:1"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    late = threading.Timer(quality.FILE_LIMIT, proc.kill)    # dysk nie odpowiada
    late.start()
    try:
        yield proc
    finally:
        late.cancel()
        proc.kill()
        proc.communicate()


class SimilarService(SoundService):
    """Odciski i pary. `_results`: {id: [mtime, size]}."""

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.store, timeout=30)
        try:
            yield conn
        finally:
            conn.close()

    def _load(self) -> tuple[dict[int, list], dict | None]:
        for _ in range(2):
            try:
                with self._open() as conn, conn:
                    version = conn.execute("PRAGMA user_version").fetchone()[0]
                    if version == 1:             # wynik fałszywej jakości leżał tu razem z odciskami; zabiera go fakes()
                        self.fakes(conn)
                        version = VERSION
                    if version in (0, VERSION):
                        conn.execute("PRAGMA journal_mode=WAL")
                        conn.executescript(SCHEMA)
                        conn.execute(f"PRAGMA user_version={VERSION}")
                        last = conn.execute("SELECT finished, reason, done, skipped FROM last").fetchone()
                        return {r[0]: list(r[1:]) for r in conn.execute("SELECT track_id, mtime, size FROM files")}, \
                            last and dict(zip(("finished", "reason", "done", "skipped"), last))
            except sqlite3.DatabaseError as exc:
                log.warning("Wyniki porównywania dźwięku nie dały się odczytać, policzą się od nowa: %s", exc)
            for end in ("", "-wal", "-shm"):
                Path(f"{self.store}{end}").unlink(missing_ok=True)
        return {}, None

    def fakes(self, conn: sqlite3.Connection) -> None:
        """Przenosi dawny wynik fałszywej jakości do jego własnego pliku, żeby nie liczyć godzin od nowa."""
        store = self.store.with_name(FAKES)
        conn.execute("BEGIN")
        if not store.exists():
            files = {r[0]: list(r[1:]) for r in conn.execute("SELECT track_id, mtime, size, hz, fall FROM files")}
            last = conn.execute("SELECT finished, reason, done, skipped FROM last").fetchone()
            with suppress(OSError):
                store.write_text(json.dumps({"last": last and dict(zip(("finished", "reason", "done", "skipped"), last)), "files": files}), "utf-8")
        for column in ("hz", "fall"):
            conn.execute(f"ALTER TABLE files DROP COLUMN {column}")
        conn.execute(f"PRAGMA user_version={VERSION}")
        conn.commit()

    def _save(self) -> None:
        """Wyniki utworów zapisują się od razu w check(), tu zostaje podsumowanie i sprzątanie po utworach, których już nie ma."""
        with self._lock:
            last, known = self._last, set(self._results)
        try:
            with self._open() as conn, conn:
                for (i,) in conn.execute("SELECT track_id FROM files").fetchall():
                    if i not in known:
                        self._forget(conn, i)
                conn.execute("DELETE FROM last")
                if last:
                    conn.execute("INSERT INTO last VALUES(?, ?, ?, ?)", (last["finished"], last["reason"], last["done"], last["skipped"]))
        except sqlite3.Error as exc:  # brak miejsca nie może przerwać sprawdzania
            log.warning("Wyniki porównywania dźwięku nie zapisały się: %s", exc)

    @staticmethod
    def _forget(conn: sqlite3.Connection, track_id: int) -> None:
        for where in ("files WHERE track_id = ?", "words WHERE track_id = ?", "pairs WHERE a = ?", "pairs WHERE b = ?"):
            conn.execute(f"DELETE FROM {where}", (track_id,))

    def _keep(self, r: dict, found: bytes | None) -> tuple:
        self._store(r, found or b"")         # nieczytelny: zajmują się nim „Uszkodzone”
        return ()

    def _listen(self, path: Path) -> bytes | None:
        """Odcisk; None, gdy nie ma czytelnego dźwięku albo ktoś zatrzymał liczenie."""
        with decoder(path, "-f", "chromaprint", "-fp_format", "raw") as proc:
            while True:
                try:
                    return proc.communicate(timeout=0.3)[0] or None
                except subprocess.TimeoutExpired:
                    if self._stop.is_set():
                        return None

    def _store(self, r: dict, print_: bytes) -> None:
        import numpy as np

        mine = np.frombuffer(print_, "<u4")
        words = sampled(mine) if len(mine) * FRAME >= SHORTEST else []
        with self._open() as conn, conn:
            self._forget(conn, r["id"])
            votes: Counter = Counter()
            for w in words:
                owners = conn.execute("SELECT track_id FROM words WHERE word = ? LIMIT ?", (w, COMMON + 1)).fetchall()
                if len(owners) <= COMMON:
                    votes.update(i for i, in owners)
            for other, n in votes.most_common(COMMON):
                if n < VOTES:
                    break
                theirs = np.frombuffer(conn.execute("SELECT print FROM files WHERE track_id = ?", (other,)).fetchone()[0], "<u4")
                found = compare(mine, theirs)
                if found.share >= PART:
                    conn.execute("INSERT INTO pairs VALUES(?, ?, ?, ?)", (*sorted((r["id"], other)), *found))
            conn.execute("INSERT INTO files VALUES(?, ?, ?, ?)", (r["id"], r["mtime"], r["size"], print_))
            conn.executemany("INSERT INTO words VALUES(?, ?)", [(w, r["id"]) for w in words])

    def similar(self, conn: sqlite3.Connection, broken: set[int]) -> list[dict]:
        """[{match, share, ids: [lepszy, drugi]}]. Bez par, które widać już w „Powtórzonych”, i bez tych, które ktoś uznał za różne."""
        rows = {r["id"]: r for r in conn.execute(f"SELECT {quality.FIELDS}, mtime FROM tracks")}
        known = self.fresh(rows.values())
        with self._open() as side:
            pairs = [p for p in side.execute("SELECT a, b, share, straight FROM pairs") if p[0] in known and p[1] in known]
        if not pairs:
            return []
        # Kopie z „Powtórzonych” to dla tej listy jeden utwór, pokazywany najlepszym plikiem.
        lead = {r["id"]: g["files"][0]["id"] for g in quality.duplicates(conn, broken) for r in g["files"]}
        one = lambda i: lead.get(i, i)  # noqa: E731
        different = {tuple(sorted(map(one, p))) for p in skips(conn, "similar")}
        found: dict[tuple, dict] = {}
        for a, b, share, straight in sorted(pairs, key=lambda p: -p[2]):
            key = tuple(sorted((one(a), one(b))))
            if key[0] == key[1] or key in different or key in found:
                continue
            both = sorted((rows[i] for i in key), key=lambda r: quality.rank(r, r["id"] in broken), reverse=True)
            found[key] = {"match": match(*both, straight), "share": round(share, 2), "ids": [r["id"] for r in both]}
        order = ("same", "version", "part")
        return sorted(found.values(), key=lambda g: (order.index(g["match"]), -g["share"], g["ids"]))


class FakeService(SoundService):
    """Uskok w górze pasma, tylko dla plików, które obiecują najlepszą jakość. `_results`: {id: [mtime, size, hz, dB]}, w pliku JSON."""

    @staticmethod
    def _wanted(rows: list) -> list:
        return [r for r in rows if promises(r)]

    def _keep(self, _r: dict, found: tuple[float, float] | None) -> tuple:
        return found or (0.0, 0.0)

    def _listen(self, path: Path) -> tuple[float, float] | None:
        """(uskok w Hz, uskok w dB); None, gdy nie ma czytelnego dźwięku albo ktoś zatrzymał liczenie."""
        import numpy as np

        seen = []
        with decoder(path, "-ar", str(RATE), "-f", "f32le") as proc:
            while block := proc.stdout.read(SIZE * 2 * 4 * 128):
                if self._stop.is_set():
                    return None
                if len(block) >= SIZE * 2 * 4:
                    seen.append(levels(np.frombuffer(block[:len(block) // 8 * 8], "<f4").reshape(-1, 2)))
        return edge(np.percentile(np.concatenate(seen).astype(np.float32), LOUD, axis=0)) if seen else None

    def fake(self, conn: sqlite3.Connection) -> list[dict]:
        """[{id, hz, source}] od najsłabszego źródła. Plik uznany za dobry wraca na listę dopiero po podmianie."""
        rows = self._wanted(conn.execute("SELECT id, format, bitrate, sample_rate, mtime, size FROM tracks ORDER BY sort_artist, sort_title, id").fetchall())
        known, fine = self.fresh(rows), skips(conn, "fake")
        out = [{"id": r["id"], "hz": known[r["id"]][2], "source": source(known[r["id"]][2])} for r in rows
               if r["id"] in known and known[r["id"]][3] >= DROP and (r["id"], r["size"]) not in fine]
        return sorted(out, key=lambda x: x["hz"] // 500)


def match(a, b, straight: float) -> str:
    """same: prawdopodobnie to samo nagranie; version: opis mówi o innej wersji; part: wspólny jest tylko kawałek albo długość jest inna."""
    if versions(a) != versions(b):
        return "version"
    return "same" if straight >= SAME and abs((a["duration"] or 0) - (b["duration"] or 0)) <= LONGER else "part"


_VERSION = re.compile(r"\b(remix|rmx|mix|edit|live|na żywo|koncert|unplugged|acoustic|akustyczn|instrumental|karaoke|cover|nightcore|sped up|slowed|reverb|extended|"
                      r"bootleg|remaster|demo|dub|rework|vip|clean|explicit|version|wersja|podkład|minus|medley|megamix)", re.IGNORECASE)


def versions(r) -> tuple:
    """Słowa o wersji z tytułu i z nawiasów w nazwie pliku oraz goście „feat.”."""
    stem = os.path.splitext(os.path.basename(r["path"]))[0]
    title = text.same_mix(r["title"])
    words = {w.lower() for part in (title, *re.findall(r"[\(\[][^\)\]]*", text.same_mix(stem))) for w in _VERSION.findall(part)}
    key = text.recording_key(r["artist"], r["title"])
    return tuple(sorted(words)), key[3] if key else ""


# --- decyzje administratora ------------------------------------------------------------

def config(conn: sqlite3.Connection) -> dict[str, bool]:
    saved = db.get_setting(conn, SETTING, {})
    return {k: bool(saved.get(k, True)) for k in KINDS}


def switch(conn: sqlite3.Connection, changes: dict[str, bool]) -> None:
    db.set_setting(conn, SETTING, {**config(conn), **changes})


def skips(conn: sqlite3.Connection, kind: str) -> set[tuple[int, int]]:
    return {tuple(r) for r in conn.execute("SELECT a, b FROM sound_skips WHERE kind = ?", (kind,))}


def _keys(conn: sqlite3.Connection, kind: str, ids: list[int]) -> tuple[int, int] | None:
    if kind == "similar":
        return tuple(sorted(ids))
    r = conn.execute("SELECT size FROM main.tracks WHERE id = ?", (ids[0],)).fetchone()
    return r and (ids[0], r[0])


def skip(conn: sqlite3.Connection, kind: str, ids: list[int]) -> None:
    if key := _keys(conn, kind, ids):
        with db.transaction(conn):
            conn.execute("INSERT OR IGNORE INTO sound_skips(kind, a, b, at) VALUES(?, ?, ?, ?)", (kind, *key, utcnow()))


def unskip(conn: sqlite3.Connection, kind: str, ids: list[int]) -> None:
    """Bez `ids` cofa wszystkie decyzje tego rodzaju."""
    key = _keys(conn, kind, ids) if ids else None
    with db.transaction(conn):
        if key:
            conn.execute("DELETE FROM sound_skips WHERE kind = ? AND a = ? AND b = ?", (kind, *key))
        elif not ids:
            conn.execute("DELETE FROM sound_skips WHERE kind = ?", (kind,))
