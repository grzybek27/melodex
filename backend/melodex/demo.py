"""Demo utworu: krótki fragment z refrenem dla słuchaczy bez dostępu do całości. Decyzja D33 w docs/DECYZJE.md.

Refren wskazuje przede wszystkim tekst (tabela lyrics), a dźwięk pomaga i zastępuje go, gdy tekstu nie ma.
Analiza działa w osobnym procesie (`python -m melodex.demo`): pamięć wraca do systemu, a numpy nie obciąża usługi.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
import zlib
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from . import pitch
from .text import fold

log = logging.getLogger(__name__)

ALGO_VERSION = 1              # podbij przy zmianie wykrywania: wyniki automatyczne policzą się od nowa
MIN_SECONDS, MAX_SECONDS, DEFAULT_SECONDS = 15, 60, 30
MAX_SHARE = 0.5               # automatyczne demo nigdy nie jest dłuższe niż połowa utworu
STRETCH = 5.0                 # o tyle demo może się wydłużyć lub skrócić, żeby nie uciąć linijki
FADE_IN, FADE_OUT = 0.25, 1.5
MAX_PENDING = 8               # kolejka na żądanie; dopełnianie biblioteki do niej nie wchodzi
ANALYZE_TIMEOUT, RENDER_TIMEOUT = 300, 120
RETRY_AFTER = 600             # po błędzie nie próbujemy przy każdym kliknięciu
FILL_SHARE = 0.8              # dopełnianie całej biblioteki zostawia miejsce na inne tonacje, inaczej wypychałoby własne pliki
MIN_LIMIT_MB, MAX_LIMIT_MB = 100, 1024 * 1024
MIN_FREE = 512 * 1024 * 1024
VARIANTS = ("instrumental", "vocals")   # fragment bez wokalu i sam wokal (demo_variants.py)
MAX_PER_USER = 3              # tyle innych tonacji jedno konto przygotowuje naraz, żeby nie zająć całej kolejki
MAX_FAILS = 3                 # po tylu błędach z rzędu „Spróbuj ponownie” czeka RETRY_AFTER
# Grupa 1: utwór i fragment (wspólne dla tonacji i wersji), grupa 2: id utworu.
FILE_RE = re.compile(r"((\d+)_\d+_\d+_\d+)_[+-]\d{1,2}(?:_(?:" + "|".join(VARIANTS) + r"|clean-[0-9a-f]{8}))?\.mp3")   # clean: z wyciszonymi słowami (clean.py)

SCHEMA = """
CREATE TABLE IF NOT EXISTS track_demos (
    track_id        INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    mtime           REAL,                  -- wynik automatyczny: stan pliku, algorytmu i tekstu przy analizie
    algo            INTEGER,
    lyrics_sig      TEXT,
    start           REAL,
    chorus          REAL,                  -- wykryty początek refrenu; demo zaczyna się tuż przed nim
    source          TEXT,                  -- lyrics | audio
    confidence      REAL,
    seconds         REAL,                  -- długość zmierzona przy dekodowaniu; ta z tagów bywa błędna (VBR bez nagłówka)
    error           TEXT,
    manual_start    REAL,                  -- poprawka administratora: wygrywa i zostaje po ponownym skanie
    manual_duration REAL
);
CREATE TABLE IF NOT EXISTS demo_orders (   -- limity dzienne: kto i co dziś zlecił; poprzednie dni znikają
    user_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day       TEXT NOT NULL,
    kind      TEXT NOT NULL,               -- keys | instrumental
    track_id  INTEGER NOT NULL,
    semitones INTEGER NOT NULL,            -- 0 dla instrumental: liczy się separacja, a ta jest jedna dla wszystkich tonacji
    PRIMARY KEY (user_id, day, kind, track_id, semitones)
) WITHOUT ROWID;
"""


# --- refren w tekście ---------------------------------------------------------------

_MARKER = re.compile(r"[\[(]?\s*(?:refren|refr|ref|chorus|hook)\b[\s.:\d]*(?:x\s*\d+)?\s*[\])]?[\s:.]*(?:x\s*\d+)?\s*(.*)")
_HEADING = re.compile(r"\s*[\[(][^\])]*[\])]\s*:?\s*")
_DIM = 1024
_MAX_LINES = 300
_MAX_BLOCK = 10
BACKTRACK = 14.0
_SAME = 0.42                  # podobieństwo bloków (cosinus trójek liter ponad tło tekstu)


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", fold(text)))


@dataclass
class Chorus:
    first: int                # pierwsza linijka wybranego wystąpienia
    last: int                 # za ostatnią
    visits: list[int]         # pierwsze linijki kolejnych wystąpień
    similarity: float
    has_title: bool


def text_chorus(texts: list[str], times: list[tuple[float, float]] | None = None, title: str = "",
                loudness=None) -> Chorus | None:
    """Najczęściej powtarzany blok kolejnych linijek; `loudness(start, end)` -> 0..1 rozstrzyga podobne bloki."""
    import numpy as np

    norm = [_norm(t) for t in texts[:_MAX_LINES]]
    keep = [i for i, t in enumerate(norm) if t]
    norm = [norm[i] for i in keep]
    n = len(norm)
    if n < 3:
        return None
    if times:
        spans = [times[i] for i in keep]
    else:  # bez czasów długość linijki szacujemy z liczby znaków
        spans, at = [], 0.0
        for t in norm:
            spans.append((at, at := at + max(1.2, len(t) / 11)))

    grams = np.zeros((n + 1, _DIM), np.float32)
    for i, t in enumerate(norm):
        padded = f" {t} "
        for k in range(len(padded) - 2):
            grams[i + 1, zlib.crc32(padded[k:k + 3].encode()) % _DIM] += 1
    # Trójki obecne w wielu linijkach („nie”, „się”) niewiele mówią, rzadkie rozstrzygają.
    grams = np.sqrt(grams) * np.log(1 + n / np.maximum(1, (grams > 0).sum(axis=0)))
    cum = np.cumsum(grams, axis=0)

    def blocks(k: int):
        x = cum[k:] - cum[:-k]
        return x / (np.linalg.norm(x, axis=1, keepdims=True) + 1e-9)

    unit = {k: blocks(k) for k in range(1, min(n, _MAX_BLOCK + 2) + 1)}
    wanted = _norm(re.sub(r"[(\[].*", "", title))
    best: tuple[float, Chorus] | None = None
    for k in range(1, min(_MAX_BLOCK, n // 2) + 1):
        # Rozpoznany tekst bywa inaczej podzielony na linijki, więc długość bloku może się różnić o 2.
        sims = np.zeros((n - k + 1, n), np.float32)
        ends = np.zeros((n - k + 1, n), np.int32)
        for m in range(max(1, k - 2), min(k + 2, max(unit)) + 1):
            s = unit[k] @ unit[m].T
            part = sims[:, :s.shape[1]]
            better = s > part + (0.02 if m != k else 0)
            part[better] = s[better]
            ends[:, :s.shape[1]][better] = m
        # Tło: jak podobne są do siebie zwykłe, niepowtarzane bloki tego tekstu.
        background = min(0.5, float(np.percentile(sims, 60)))
        sims = (sims - background) / (1 - background)
        for i in range(n - k + 1):
            text = " ".join(norm[i:i + k])
            words = len(set(text.split()))
            if k == 1 and words < 4:
                continue  # okrzyk
            taken = [(i, i + k, 1.0)]
            for j in np.argsort(-sims[i], kind="stable"):
                s = float(sims[i, j])
                if s < _SAME:
                    break
                end = int(j) + int(ends[i, j])
                if all(end <= a or j >= b for a, b, _ in taken):
                    taken.append((int(j), end, s))
            if len(taken) < 2:
                continue
            taken.sort()
            # Powtórki bez przerwy to jedno wystąpienie: „hej, hej, hej” nie jest refrenem dlatego, że trwa.
            visits = [taken[0]]
            for a, b in zip(taken, taken[1:]):
                if b[0] > a[1] or spans[b[0]][0] - spans[a[1] - 1][1] > 8:
                    visits.append(b)
            if len(visits) < 2:
                continue
            similarity = sum(s for a, _, s in taken if a != i) / (len(taken) - 1)
            seconds = spans[i + k - 1][1] - spans[i][0]
            has_title = bool(wanted) and f" {wanted} " in f" {text} "
            score = (min(len(visits), 5) + 0.25 * min(3, len(taken) - len(visits))) ** 0.7
            score *= similarity * min(1.0, max(seconds, 0.5) / 16) ** 0.6
            score *= min(1.0, 0.4 + words / 14) * (1.2 if has_title else 1.0)
            if times and loudness:
                score *= 1 + 0.3 * float(np.mean([loudness(spans[a][0], spans[b - 1][1]) for a, b, _ in visits]))
            if best is None or score > best[0] + 1e-6:
                best = (score, Chorus(i, i + k, [v[0] for v in visits], similarity, has_title))
    if best is None:
        return None
    c = best[1]
    size = c.last - c.first
    if times and loudness:  # pierwsze wystąpienie, chyba że to ciche wejście przed właściwym refrenem
        levels = [loudness(spans[a][0], spans[min(n, a + size) - 1][1]) for a in c.visits]
        c.first = next(a for a, x in zip(c.visits, levels) if x >= max(levels) - 0.35)
    else:
        c.first = c.visits[0]
    c.last = min(n, c.first + size)
    # Linijka z brzegu, której nie ma w innych wystąpieniach, należy już do zwrotki.
    line = unit[1] @ unit[1].T

    def repeated(i: int) -> bool:
        return any(line[i, max(0, v - 1):v + size + 1].max(initial=0) >= 0.45 for v in c.visits if v != c.first)

    while c.last - c.first > 1 and not repeated(c.first):
        c.first += 1
    # Najlepiej powtórzony kawałek bywa środkiem refrenu: cofamy się, dopóki linijki przed nim też wracają.
    # Pojedyncza przekręcona linijka nie zatrzymuje cofania, jeśli wraca ta przed nią.
    def returns(back: int) -> bool:
        hits = 0
        for v in c.visits:
            rest = [line[v - back, max(0, w - back - 1):max(0, w - back + 2)].max(initial=0) for w in c.visits if w != v]
            hits += v >= back and max(rest) >= 0.4
        return hits * 2 >= len(c.visits)

    anchor, back, limit = c.first, 0, spans[c.first][0] - BACKTRACK
    while back <= 10 and any(anchor - back - k >= 0 and spans[anchor - back - k][0] >= limit and returns(back + k) for k in (1, 2)):
        back += 1 if returns(back + 1) else 2
    c.first = anchor - back
    while c.last - c.first > 1 and not repeated(c.last - 1):
        c.last -= 1
    c.first, c.last, c.visits = keep[c.first], keep[c.last - 1] + 1, [keep[v] for v in c.visits]
    return c


def text_positions(text: str, title: str = "") -> tuple[list[float], bool] | None:
    """Tekst bez czasów: (położenie kolejnych refrenów w tekście 0..1, czy z oznaczeń [Refren])."""
    lines = text.split("\n")
    offsets, at = [], 0
    for line in lines:
        offsets.append(at)
        at += len(_norm(line)) + 1
    marks = [i for i, line in enumerate(lines) if _MARKER.fullmatch(fold(line).strip())]
    # „Ref mnie gonił” to też początek zwykłego wersu: bez nawiasu i dwukropka liczy się tylko sam znacznik.
    marks = [i for i in marks if re.match(r"\s*[\[(]|[^:]{0,12}:", lines[i]) or not _MARKER.fullmatch(fold(lines[i]).strip())[1]]
    if marks:
        if len(marks) == 1:  # refren wypisany raz, dalej bez oznaczenia: szukamy jego powtórzeń
            k = marks[0]
            inline = "" if lines[k].strip()[0] in "[(" else _MARKER.fullmatch(fold(lines[k]).strip())[1]
            block = [inline] if inline else []
            for line in lines[k + 1:]:
                if _HEADING.fullmatch(line) or (block and not line.strip()):
                    break
                if line.strip():
                    block.append(line)
            first = _norm(block[0]) if block else ""
            marks += [i for i, line in enumerate(lines) if i > k + len(block) and first and _norm(line) == first]
        return [offsets[i] / max(1, at) for i in marks], True
    found = text_chorus([("" if _HEADING.fullmatch(line) else line) for line in lines], title=title)
    return ([offsets[i] / max(1, at) for i in found.visits], False) if found else None


# --- analiza dźwięku -----------------------------------------------------------------

RATE = 11025
HOP = 256                     # ok. 23 ms
LONG = 15 * 60                # dłuższe pliki (sety): analizujemy tylko wycinek
LONG_WINDOW = 10 * 60


def decode(path: str, start: float = 0.0, seconds: float | None = None):
    import numpy as np

    cut = (["-ss", f"{start:.3f}"] if start else []) + (["-t", f"{seconds:.3f}"] if seconds else [])
    proc = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-threads", "1", *cut, "-i", path, "-map", "0:a:0",
                           "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"], capture_output=True, timeout=ANALYZE_TIMEOUT)
    x = np.frombuffer(proc.stdout[:len(proc.stdout) // 2 * 2], np.int16)
    if len(x) < RATE:  # uszkodzona końcówka nie przeszkadza, brak dźwięku tak
        raise RuntimeError(proc.stderr.decode(errors="replace").strip()[:300] or "brak dźwięku")
    return x


def _spectra(x, size: int, hop: int):
    """Widma amplitudowe porcjami, żeby nie trzymać ich wszystkich w pamięci."""
    import numpy as np

    window = np.hanning(size).astype(np.float32)
    frames = 1 + max(0, len(x) - size) // hop
    if len(x) < size:
        x = np.pad(x, (0, size - len(x)))
    view = np.lib.stride_tricks.sliding_window_view(x, size)[::hop]
    for a in range(0, frames, 512):
        yield a, np.abs(np.fft.rfft(view[a:a + 512] * (window / 32768), axis=1)).astype(np.float32)


class Audio:
    """Cechy liczone na uderzenie (ćwierćnutę): chroma, barwa, głośność, oraz siatka taktów."""

    def __init__(self, x, offset: float = 0.0):
        import numpy as np

        self.offset = offset
        self.seconds = len(x) / RATE
        frames = 1 + max(0, len(x) - 1024) // HOP
        # Pasma oktawowe: rytm (flux), bas i głos do oceny głośności.
        freq = np.fft.rfftfreq(1024, 1 / RATE)
        edges = [0, 120, 250, 500, 1000, 2000, 3500, 5600]
        bands = np.stack([(freq >= a) & (freq < b) for a, b in zip(edges, edges[1:])]).astype(np.float32)
        power = np.zeros((frames, len(bands)), np.float32)
        for a, mag in _spectra(x, 1024, HOP):
            power[a:a + len(mag)] = (mag ** 2) @ bands.T
        level = np.log10(power + 1e-5)
        flux = np.maximum(0, np.diff(level, axis=0, prepend=level[:1]))
        # Chroma 65–2100 Hz: niżej półtony się zlewają, wyżej są głównie alikwoty i talerze.
        freq = np.fft.rfftfreq(4096, 1 / RATE)
        note = 12 * np.log2(np.maximum(freq, 1) / 440) + 69
        use = (freq > 65) & (freq < 2100)
        to_class = np.zeros((len(freq), 12), np.float32)
        for pc in range(12):
            d = (note - pc + 6) % 12 - 6
            to_class[:, pc] = np.exp(-0.5 * (d / 0.3) ** 2) * use
        chroma = np.zeros((1 + max(0, len(x) - 4096) // 1024, 12), np.float32)
        for a, mag in _spectra(x, 4096, 1024):
            chroma[a:a + len(mag)] = np.log1p(20 * mag) @ to_class

        onset = flux.sum(axis=1)
        onset -= np.convolve(onset, np.ones(43) / 43, "same")
        self.beats = self._beats(np.maximum(onset, 0))
        self.beat_seconds = float(np.median(np.diff(self.beats))) if len(self.beats) > 1 else 0.5
        n = len(self.beats) - 1
        f = np.clip((self.beats * RATE / HOP).astype(int), 0, frames - 1)
        g = np.clip(((self.beats * RATE - 2048) / 1024).round().astype(int), 0, len(chroma) - 1)

        def per_beat(values, at):
            total = np.vstack([np.zeros((1, values.shape[1])), np.cumsum(values, axis=0, dtype=np.float64)])
            stop = np.maximum(at[1:], at[:-1] + 1)
            return ((total[stop] - total[at[:-1]]) / (stop - at[:-1])[:, None]).astype(np.float32)

        self.chroma = _unit(per_beat(chroma, g))
        timbre = per_beat(level, f)
        self.timbre = _unit(timbre - timbre.mean(axis=0), center=False)
        loud = 10 * np.log10(per_beat(power, f) @ np.array([1, 1, 1.2, 1.6, 2, 2, 1.5]) + 1e-6)
        lo, hi = np.percentile(loud, [10, 95]) if n else (0, 1)
        self.loud = np.clip((loud - lo) / max(hi - lo, 3.0), -0.5, 1.2)
        # Pierwsza miara taktu: bas i zmiana akordu.
        change = np.r_[0, 1 - (self.chroma[1:] * self.chroma[:-1]).sum(axis=1)] if n > 1 else np.zeros(n)
        bass = flux[:, 0][np.clip(f[:-1, None] + np.arange(-2, 4), 0, frames - 1)].max(axis=1)
        accent = change / (change.std() + 1e-6) + bass / (bass.std() + 1e-6)
        phase = int(np.argmax([accent[p::4].mean() if len(accent[p::4]) else -9 for p in range(4)]))
        self.bars = np.arange(phase, n, 4)

    def _beats(self, onset):
        """Tempo z autokorelacji i śledzenie uderzeń programowaniem dynamicznym (Ellis 2007)."""
        import numpy as np

        fps, n = RATE / HOP, len(onset)
        grid = np.arange(0, self.seconds + 0.01, 0.5)
        if n < 8 * fps or onset.std() < 1e-6:
            return grid
        onset = onset / onset.std()
        spectrum = np.fft.rfft(onset, 2 * n)
        acf = np.fft.irfft(np.abs(spectrum) ** 2)[:n]
        lags = np.arange(int(fps * 60 / 200), int(fps * 60 / 60) + 1)
        prior = np.exp(-0.5 * (np.log2(60 * fps / lags / 120) / 0.7) ** 2)
        # Takt i dwutakt potwierdzają tempo lepiej niż pojedynczy odstęp.
        strength = sum(np.interp(lags * m, np.arange(n), acf) for m in (1, 2, 4)) * prior
        period = int(lags[np.argmax(strength)])
        score, back = onset.astype(np.float64).copy(), np.zeros(n, int)
        reach = np.arange(-2 * period, -period // 2 + 1)
        cost = -100 * np.log(-reach / period) ** 2
        for t in range(2 * period, n):
            prev = score[t + reach] + cost
            k = int(prev.argmax())
            score[t] += prev[k]
            back[t] = t + reach[k]
        t = n - period + int(np.argmax(score[-period:]))
        beats = []
        while t >= 2 * period:
            beats.append(t)
            t = back[t]
        beats.append(t)
        while beats[-1] - period > 0:
            beats.append(beats[-1] - period)
        return np.array(beats[::-1]) * HOP / RATE

    def time(self, beat: int) -> float:
        return float(self.beats[beat]) + self.offset

    def index(self, t: float) -> int:
        import numpy as np

        return int(np.clip(np.searchsorted(self.beats, t - self.offset), 0, max(0, len(self.loud) - 1)))

    def covers(self, t: float) -> bool:
        return self.offset <= t <= self.offset + self.seconds

    def loudness(self, start: float, end: float) -> float:
        a = self.index(start)
        return float(self.loud[a:max(a + 1, self.index(end))].mean()) if len(self.loud) else 0.0


def _unit(x, center: bool = True):
    import numpy as np

    if center:
        x = x - x.mean(axis=1, keepdims=True)
    return x / (np.linalg.norm(x, axis=1, keepdims=True) + 1e-6)


def audio_chorus(a: Audio, seconds: float, expected: list[float] | None = None, variant: str = "full"):
    """(początek refrenu, pewność). `expected`: przewidywane chwile refrenów z tekstu bez czasów.

    variant "repeat" = same powtórzenia, "loud" = sama głośność; zostają do porównań w pomiarach.
    """
    import numpy as np

    n = len(a.loud)
    length = 32 if a.beat_seconds * 32 <= 24 else 16   # 8 taktów, przy wolnym tempie 4
    bars = a.bars[a.bars + length <= n]
    if len(bars) < 4:
        k = int(np.argmax(np.convolve(a.loud, np.ones(min(n, 8)), "valid"))) if n else 0
        return (a.time(k) if n else 0.0), 0.1
    cum = np.r_[0, np.cumsum(a.loud)]
    loud = (cum[bars + length] - cum[bars]) / length
    starts = np.arange(n - length + 1)

    def stacked(x):  # opis całego odcinka: kolejne uderzenia obok siebie
        w = np.lib.stride_tricks.sliding_window_view(x, length, axis=0)
        return w.transpose(0, 2, 1).reshape(len(w), -1) / np.sqrt(length)

    embedded, color = stacked(a.chroma), stacked(a.timbre)
    timbre = color[bars] @ color.T
    sim = 0.75 * (embedded[bars] @ embedded.T) + 0.25 * timbre
    for up in (1, 2, 3):  # ostatni refren bywa podniesiony o 1–3 półtony
        raised = stacked(np.roll(a.chroma, -up, axis=1))
        s = 0.75 * (embedded[bars] @ raised.T) + 0.25 * timbre - 0.05
        later = starts[None, :] > bars[:, None]
        sim = np.where(later, np.maximum(sim, s), sim)
        back = stacked(np.roll(a.chroma, up, axis=1))
        s = 0.75 * (embedded[bars] @ back.T) + 0.25 * timbre - 0.05
        sim = np.where(later, sim, np.maximum(sim, s))
    floor = max(0.35, float(np.median(sim)))
    repeat, peers = np.zeros(len(bars)), []
    for r, b in enumerate(bars):
        row, found = sim[r].copy(), []
        row[max(0, b - length + 1):b + length] = -1
        while len(found) < 4 and (j := int(row.argmax())) >= 0 and row[j] > floor + 0.1:
            found.append((j, float(row[j])))
            row[max(0, j - length + 1):j + length] = -1
        repeat[r] = sum((s - floor) / (1 - floor) for _, s in found) ** 0.7
        peers.append(found)
    top = repeat.max()
    rep = repeat / top if top > 0 else repeat
    before = np.array([a.loud[max(0, b - 8):b].mean() if b else 0.0 for b in bars])
    after = np.array([a.loud[b:b + 8].mean() for b in bars])
    jump = np.clip(after - before, -0.5, 0.8)
    at = a.beats[bars] / a.seconds
    place = np.clip(at / 0.12, 0, 1) * np.clip((0.95 - at) / 0.2, 0, 1)
    score = {"repeat": rep + 0.1 * place, "loud": loud + 0.1 * place,
             "full": 0.4 * rep + 0.4 * loud + 0.25 * jump + 0.15 * place}[variant]
    if expected:
        width = max(6.0, 0.06 * a.seconds)
        near = lambda t: max(np.exp(-0.5 * ((t - e) / width) ** 2) for e in expected)  # noqa: E731
        times = [[a.time(b), *(a.time(j) for j, _ in found)] for b, found in zip(bars, peers)]
        # Jak dobrze powtórzenia w dźwięku pokrywają kolejne refreny w tekście.
        cover = np.array([np.mean([max(np.exp(-0.5 * ((t - e) / width) ** 2) for t in ts) for e in expected]) for ts in times])
        score = score + 0.35 * cover + 0.35 * np.array([near(ts[0]) for ts in times])
    best = int(score.argmax())
    # Ten sam fragment wraca kilka razy: bierzemy pierwsze równie dobre wystąpienie.
    same = [best] + [int(np.abs(bars - j).argmin()) for j, _ in peers[best]]
    pick = min(r for r in same if score[r] >= score[best] - 0.12)
    others = [score[r] for r in range(len(bars)) if all(abs(bars[r] - bars[q]) >= length for q in same)]
    margin = float(score[best] - max(others)) if others else 0.1
    strength = max((s for _, s in peers[best]), default=0.0)
    return a.time(bars[pick]), float(np.clip(0.15 + 0.35 * strength + 0.8 * margin, 0.1, 0.8))


def lead_in(a: Audio | None, chorus: float, previous_end: float = 0.0) -> float:
    """Początek dema: ostatnia granica taktu przed refrenem, żeby wejście głośności nie zjadło pierwszego słowa."""
    earliest = max(0.0, chorus - 3.0)
    if a is not None and a.covers(chorus) and len(a.bars):
        latest = chorus - FADE_IN
        for grid in ([a.time(b) for b in a.bars], a.beats + a.offset):
            found = [float(t) for t in grid if max(earliest, previous_end - 0.2) <= t <= latest]
            if found:
                return found[-1]
    return max(0.0, chorus - 0.6)


def analyze(path: str, duration: float | None, seconds: float = DEFAULT_SECONDS, title: str = "",
            text: str = "", lines: list[dict] | None = None) -> dict:
    """{"start", "chorus", "source", "confidence", "seconds"}; wyjątek tylko wtedy, gdy pliku nie da się odczytać."""
    long = (duration or 0) > LONG
    offset = duration * 0.3 if long else 0.0
    x = decode(path, offset, LONG_WINDOW if long else None)
    a = Audio(x, offset)
    del x
    total = duration if long else a.seconds
    lines = sorted((x for x in lines or [] if x.get("text", "").strip() and 0 <= x["start"] < total), key=lambda x: x["start"])
    if lines:
        times = [(x["start"], max(x["start"], x.get("end") or x["start"])) for x in lines]
        found = text_chorus([x["text"] for x in lines], times, title, None if long else a.loudness)
        if found:
            chorus = times[found.first][0]
            previous = times[found.first - 1][1] if found.first else 0.0
            confidence = 0.35 + 0.35 * found.similarity + 0.08 * min(3, len(found.visits) - 1) + 0.08 * found.has_title
            return _result(total, lead_in(a, chorus, min(previous, chorus)), chorus, "lyrics", min(0.95, confidence))
    elif text.strip() and not long:
        if found := text_positions(text, title):
            # Śpiew zajmuje zwykle utwór bez krótkiego wstępu i zakończenia.
            chorus, confidence = audio_chorus(a, seconds, [total * (0.08 + 0.84 * p) for p in found[0]])
            return _result(total, lead_in(a, chorus), chorus, "lyrics", min(0.5, 0.1 + 0.5 * confidence + 0.1 * found[1]))
    chorus, confidence = audio_chorus(a, seconds)
    return _result(total, lead_in(a, chorus), chorus, "audio", confidence * (0.5 if long else 1))


def _result(total: float, start: float, chorus: float, source: str, confidence: float) -> dict:
    return {"start": round(start, 3), "chorus": round(chorus, 3), "source": source, "confidence": round(confidence, 2),
            "seconds": round(total, 3)}


def span(start: float, total: float | None, seconds: float, lines: list[dict] | None = None) -> tuple[float, float]:
    """(początek, długość) dema automatycznego: mieści się w utworze i nie urywa linijki, gdy da się tego uniknąć."""
    if not total:
        return start, float(seconds)
    length = min(float(seconds), total * MAX_SHARE)
    start = min(start, max(0.0, total - length))
    end = start + length
    for x in lines or []:
        if x["start"] + 0.3 < end < (x.get("end") or 0) - 0.1:
            longer, shorter = x["end"] + 0.3, x["start"] - 0.05
            limit = start + min(MAX_SECONDS, total * MAX_SHARE, length + STRETCH)
            if longer <= min(total, limit):
                end = longer
            elif end - shorter <= STRETCH and shorter - start >= length / 2:
                end = shorter
            break
    return round(start, 3), round(end - start, 3)


# --- plik dema -----------------------------------------------------------------------

def render_command(track: dict, start: float, seconds: float, semitones: int, rubberband: bool, out: Path) -> list[str]:
    """Wycinek kodowany od nowa, bez metadanych, okładki i rozdziałów źródła: nic poza fragmentem."""
    fade_in, fade_out = min(FADE_IN, seconds / 4), min(FADE_OUT, seconds / 4)
    chain = [pitch.audio_filter(semitones, track.get("sample_rate"), rubberband)] if semitones else []
    chain += [f"afade=t=in:d={fade_in:.3f}", f"afade=t=out:st={seconds - fade_out:.3f}:d={fade_out:.3f}",
              f"atrim=end={seconds:.3f}"]
    return ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", "-threads", "1",
            "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}", "-i", track["path"], "-map", "0:a:0", "-vn", "-sn", "-dn",
            "-af", ",".join(chain), "-ac", "2", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "192k",
            "-map_metadata", "-1", "-map_metadata:s:a", "-1", "-map_chapters", "-1",
            "-metadata", f"title={track['title']} (demo)", "-metadata", f"artist={track['artist']}", "-f", "mp3", str(out)]


def _low_priority(cmd: list[str]) -> list[str]:
    for tool, args in (("ionice", ["-c", "3"]), ("nice", ["-n", "15"])):
        if found := shutil.which(tool):
            cmd = [found, *args, *cmd]
    return cmd


# --- usługa ------------------------------------------------------------------------

@dataclass
class Job:
    track_id: int
    semitones: int
    status: str = "queued"          # queued | processing | error
    failed_at: float = 0.0
    done: threading.Event = field(default_factory=threading.Event, repr=False)
    user: int | None = None        # kto zlecił inną tonację (limit na konto)
    fails: int = 0


@dataclass
class Plan:
    """Co i skąd wyciąć. `start` = None, dopóki nie ma aktualnej analizy."""
    start: float | None
    duration: float | None
    source: str | None
    confidence: float | None
    error: str | None = None


class UserBusy(Exception):
    """To konto ma już tyle zleceń w toku, ile wolno."""


class DemoService:
    def __init__(self, cache_dir: Path, connect, cache_limit_mb: int = 1024):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        for p in self.cache_dir.glob("*.part"):  # resztki po przerwanym renderze
            p.unlink(missing_ok=True)
        self.cache_limit = cache_limit_mb * 1024 * 1024
        self.connect = connect
        self.rubberband: bool | None = None
        self.scanning = lambda: False
        self._jobs: dict[tuple[int, int], Job] = {}
        self._queue: list[Job] = []
        self._cond = threading.Condition()
        self._cpu = threading.Lock()  # jeden podproces naraz, także gdy zleca go demo_variants
        self._wakes = 0                                    # rośnie przy każdym sygnale dla wątku
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen | None = None
        self._stopped = False
        self._background = False
        self._fill_failed: set[tuple[int, float]] = set()
        self.filling = False
        self.run = lambda conn: None  # processing.Scope, gdy trwa przygotowywanie całej biblioteki
        self.on_done = lambda track, seconds, ok: None   # koniec utworu z przebiegu
        self._skip: tuple[str, set[int]] = ("", set())   # przebieg i utwory, których plik był w nim niedostępny
        self._made: set[int] = set()  # zrobione w tym przebiegu: przy małym limicie nie robimy ich w kółko
        self._since = ""              # przebieg samych nowych utworów: ich dema zastępują najdawniej używane
        self._library: tuple[float, dict] | None = None
        self._handled: dict[int, float] = {}    # utwór z biblioteki → kiedy skończony (świeższe niż _library)
        self._seen: tuple[list, float] | None = None
        self._swept: tuple | None = None

    # --- stan w bazie ---------------------------------------------------------------

    @staticmethod
    def settings(conn: sqlite3.Connection) -> dict:
        row = conn.execute("SELECT value FROM settings WHERE key = 'demo'").fetchone()
        return {"duration": DEFAULT_SECONDS, **(json.loads(row[0]) if row else {})}

    @classmethod
    def load(cls, conn: sqlite3.Connection, track_id: int) -> dict | None:
        """Utwór razem z wynikiem analizy i tekstem (d_* i l_*)."""
        return cls.load_many(conn, [track_id]).get(track_id)

    @classmethod
    def load_many(cls, conn: sqlite3.Connection, ids: list[int]) -> dict[int, dict]:
        """Jak load(), jednym zapytaniem dla całej strony wyników."""
        has_lyrics = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'lyrics'").fetchone()
        lyric = "l.text AS l_text, l.lines AS l_lines, l.source AS l_source, l.updated_at AS l_at" if has_lyrics else \
            "NULL AS l_text, NULL AS l_lines, NULL AS l_source, NULL AS l_at"
        rows = conn.execute(
            f"SELECT t.*, d.mtime AS d_mtime, d.algo AS d_algo, d.lyrics_sig AS d_sig, d.start AS d_start, d.source AS d_source, "
            f"d.confidence AS d_confidence, d.error AS d_error, d.seconds AS d_seconds, d.manual_start, d.manual_duration, {lyric} "
            f"FROM tracks t LEFT JOIN track_demos d ON d.track_id = t.id "
            f"{'LEFT JOIN lyrics l ON l.track_id = t.id' if has_lyrics else ''} WHERE t.id IN ({', '.join('?' * len(ids))})", ids)
        return {r["id"]: cls._loaded(r) for r in rows}

    @staticmethod
    def _loaded(row: sqlite3.Row) -> dict:
        track = dict(row)
        try:
            lines = json.loads(track["l_lines"]) if track["l_lines"] else []
            track["lines"] = [x for x in lines if isinstance(x.get("start"), (int, float)) and isinstance(x.get("text"), str)]
        except (ValueError, AttributeError, TypeError):
            track["lines"] = []
        # Skrót treści, nie daty: ponowny odczyt tego samego tekstu nie wymusza nowej analizy.
        body = f"{track['l_text'] or ''}\0{track['l_lines'] or ''}"
        if track["d_seconds"] and track["d_mtime"] == track["mtime"]:
            track["duration"] = track["d_seconds"]
        track["sig"] = f"{zlib.crc32(body.encode()):08x}" if body != "\0" else ""
        return track

    @staticmethod
    def plan(track: dict, seconds: float) -> Plan:
        total = track["duration"]
        if track["manual_start"] is not None:
            start, length = track["manual_start"], track["manual_duration"] or seconds
            if total:  # plik mógł zostać podmieniony na krótszy
                start = min(start, max(0.0, total - min(length, total)))
                length = min(length, total - start)
            return Plan(round(start, 3), round(length, 3), "manual", 1.0)
        if track["d_mtime"] != track["mtime"] or track["d_algo"] != ALGO_VERSION or track["d_sig"] != track["sig"]:
            return Plan(None, None, None, None)
        if track["d_start"] is None:
            return Plan(None, None, None, None, track["d_error"] or "Nie udało się odczytać utworu")
        start, length = span(track["d_start"], total, seconds, track["lines"])
        return Plan(start, length, track["d_source"], track["d_confidence"])

    def path_for(self, track: dict, plan: Plan, semitones: int, variant: str = "") -> Path:
        return self.cache_dir / (f"{track['id']}_{int(track['mtime'] * 1000)}_{int(plan.start * 1000)}"
                                 f"_{int(plan.duration * 1000)}_{semitones:+d}{variant and f'_{variant}'}.mp3")

    # --- zlecenia ---------------------------------------------------------------------

    def ready(self, track: dict, plan: Plan, semitones: int, variant: str = "") -> Path | None:
        if plan.start is None:
            return None
        path = self.path_for(track, plan, semitones, variant)
        return path if path.is_file() else None

    def job(self, track_id: int, semitones: int) -> Job | None:
        with self._cond:
            job = self._jobs.get((track_id, semitones))
            if job and job.status == "error" and time.monotonic() - job.failed_at > RETRY_AFTER:
                del self._jobs[track_id, semitones]
                return None
            return job

    def request(self, track_id: int, semitones: int, *, user: int | None = None, retry: bool = False) -> Job:
        """Istniejące zadanie albo nowe na początku kolejki, przed dopełnianiem. TooBusy przy pełnej kolejce,
        UserBusy przy zbyt wielu zleceniach konta `user`. `retry` ponawia zadanie zakończone błędem."""
        again = lambda j: retry and j.status == "error" and j.fails < MAX_FAILS  # noqa: E731
        if (job := self.job(track_id, semitones)) and not again(job):
            return job
        with self._cond:
            old = self._jobs.get((track_id, semitones))
            if old and not again(old):
                return old
            if len(self._queue) >= MAX_PENDING:
                raise pitch.TooBusy()
            if user is not None and sum(j.user == user and j.status != "error" for j in self._jobs.values()) >= MAX_PER_USER:
                raise UserBusy()
            job = self._jobs[track_id, semitones] = Job(track_id, semitones, user=user, fails=old.fails if old else 0)
            self._queue.append(job)
            self._wake()
        return job

    def forget(self, track_id: int) -> None:
        """Zmiana początku lub powrót do automatu: stare pliki i błędy przestają obowiązywać."""
        with self._cond:
            for key in [k for k, j in self._jobs.items() if k[0] == track_id and j.status == "error"]:
                del self._jobs[key]
            self._fill_failed = {k for k in self._fill_failed if k[0] != track_id}

    def poke(self) -> None:
        with self._cond:
            self._library = self._seen = None
            self._wake()

    def _wake(self) -> None:
        self._wakes += 1
        if self._thread is None and not self._stopped:
            self._thread = threading.Thread(target=self._loop, name="melodex-demo", daemon=True)
            self._thread.start()
        self._cond.notify_all()

    def start(self, scanning=None) -> None:
        """Wątek działa od razu; bibliotekę dopełnia tylko wtedy, gdy pozwala na to `run`, a skan nie trwa."""
        self.scanning = scanning or self.scanning
        with self._cond:
            self._background = True
            self._wake()

    def stop(self) -> None:
        with self._cond:
            self._stopped = True
            self._cond.notify_all()
            proc = self._proc
        if proc:
            proc.kill()

    # --- wątek roboczy: jedno zadanie naraz ----------------------------------------------

    def _loop(self) -> None:
        backlog: list[int] = []
        idle_until = 0.0
        while True:
            with self._cond:
                if self._stopped:
                    return
                wakes = self._wakes
                job = self._queue.pop(0) if self._queue else None
                if job:
                    job.status = "processing"
                elif not backlog and (not self._background or time.monotonic() < idle_until):
                    self.filling = False
                    woken = self._cond.wait(timeout=max(1.0, idle_until - time.monotonic()) if self._background else None)
                    if woken:
                        idle_until = 0.0
                    continue
            if job:
                self._run(job)
                continue
            try:
                if not backlog:
                    backlog = self._missing()
                    with self._cond:
                        # Przebieg zlecony w trakcie szukania nie może czekać minuty na następny obieg.
                        missed = wakes != self._wakes
                        if missed:
                            self._seen = None
                    idle_until = 0.0 if missed else time.monotonic() + 60
                elif self._fill_allowed():
                    self.filling = True
                    self._fill_one(backlog.pop(0))
                else:  # zaczął się skan albo przebieg dobiegł końca
                    backlog, self._seen = [], None
            except Exception as exc:  # np. zajęta baza; spróbujemy przy następnym obiegu
                log.warning("Dopełnianie dem przerwane: %s", exc)
                backlog, self._seen = [], None

    def _run(self, job: Job) -> None:
        try:
            self.prepare(job.track_id, job.semitones)
            with self._cond:
                self._jobs.pop((job.track_id, job.semitones), None)
        except Exception as exc:
            log.warning("Demo utworu %s nieudane: %s", job.track_id, exc)
            job.status, job.failed_at, job.fails = "error", time.monotonic(), job.fails + 1
        finally:
            job.done.set()

    def _fill_allowed(self) -> bool:
        with self._closing() as conn:
            return self.run(conn) is not None and not self.scanning()

    def _fill_one(self, track_id: int) -> None:
        room = (bool(self._since) or self.usage()["used_bytes"] < self.cache_limit * FILL_SHARE) and shutil.disk_usage(self.cache_dir).free > MIN_FREE
        begun = time.monotonic()
        try:
            self.prepare(track_id, 0, render=room)
            if room:
                self._made.add(track_id)
            self._handled[track_id] = time.monotonic()
            self.on_done({"duration": 0}, time.monotonic() - begun, True)
        except FileNotFoundError:
            self._skip[1].add(track_id)  # wróci w następnym przebiegu
        except Exception as exc:
            log.warning("Demo utworu %s nieudane: %s", track_id, exc)
            with self._closing() as conn:
                if track := self.load(conn, track_id):
                    self._fill_failed.add((track_id, track["mtime"]))
            self._handled[track_id] = time.monotonic()
            self.on_done({"duration": 0}, None, False)

    def _missing(self) -> list[int]:
        """Utwory z bieżącego przebiegu bez aktualnej analizy lub pliku."""
        self._sweep()
        if not self._fill_allowed():
            return []
        # Bez zmian w bibliotece nie czytamy jej co minutę od nowa.
        with self._closing() as conn:
            scope = self.run(conn)
            if scope is None:
                return []
            if self._skip[0] != scope.id:
                self._skip, self._made = (scope.id, set()), set()
            self._since = scope.since
            seen = [scope, tuple(conn.execute("SELECT COUNT(*), TOTAL(mtime), TOTAL(id) FROM tracks").fetchone()), ALGO_VERSION]
            try:
                seen.append(tuple(conn.execute("SELECT COUNT(*), MAX(updated_at), TOTAL(LENGTH(text)) FROM lyrics").fetchone()))
            except sqlite3.OperationalError:  # baza bez tekstów
                pass
        if self._seen and self._seen[0] == seen and time.monotonic() - self._seen[1] < 3600:
            return []
        self._seen = (seen, time.monotonic())
        with self._closing() as conn:
            return [x for x in self._waiting(conn, scope.since) if x not in scope.skip]

    def _sweep(self) -> None:
        """Pliki po usuniętych utworach; tylko po zmianie w bibliotece."""
        if self.scanning():
            return
        with self._closing() as conn:
            now = tuple(conn.execute("SELECT COUNT(*), TOTAL(id) FROM tracks").fetchone())
            if now == self._swept:
                return
            known = {r[0] for r in conn.execute("SELECT id FROM tracks")}
        for p, _ in self._files():
            if int(FILE_RE.fullmatch(p.name)[2]) not in known:
                p.unlink(missing_ok=True)
        self._swept = now

    def _waiting(self, conn: sqlite3.Connection, since: str = "") -> list[int]:
        """Najpierw utwory bez analizy, potem bez pliku. Cała biblioteka po zapełnieniu miejsca już tylko się analizuje,
        a nowe utwory (`since`) dostają pliki zawsze, w miejsce najdawniej używanych."""
        state = self._state()
        full = self.usage()["used_bytes"] >= self.cache_limit * FILL_SHARE
        ids = state["to_analyze"] + ([] if full and not since else state["to_render"])
        if since:
            ids = [x for x in ids if x not in self._made or x in state["to_analyze"]]
            new = {r[0] for r in conn.execute("SELECT id FROM tracks WHERE added_at >= ?", (since,))}
            ids = [x for x in ids if x in new]
        return [x for x in ids if x not in self._skip[1]]

    def left(self, conn: sqlite3.Connection, since: str = "") -> int:
        # Stan biblioteki bywa sprzed kilku sekund, a „zrobione” i „zostało” mają się zgadzać co do utworu.
        waiting = self._waiting(conn, since)
        read = self._library[0] if self._library else 0.0
        return sum(1 for x in waiting if self._handled.get(x, -1.0) < read)

    def library(self) -> dict:
        """Stan całej biblioteki: czytamy po jednym utworze, żeby nie trzymać wszystkich tekstów w pamięci."""
        files = {p.name for p, _ in self._files()}
        out = {"known": set(), "ready": 0, "failed": 0, "to_analyze": [], "to_render": []}
        with self._closing() as conn:
            seconds = self.settings(conn)["duration"]
            for (track_id,) in conn.execute("SELECT id FROM tracks ORDER BY plays DESC, id").fetchall():
                track = self.load(conn, track_id)
                if track is None:
                    continue
                out["known"].add(track_id)
                plan = self.plan(track, seconds)
                if plan.error or (track_id, track["mtime"]) in self._fill_failed:
                    out["failed"] += 1
                elif plan.start is None:
                    out["to_analyze"].append(track_id)
                elif self.path_for(track, plan, 0).name in files:
                    out["ready"] += 1
                else:
                    out["to_render"].append(track_id)
        return out

    def _state(self) -> dict:
        """library() najwyżej raz na 5 s: przy dużej bibliotece to odczyt wszystkich tekstów."""
        cached = self._library
        if cached is None or time.monotonic() - cached[0] > 5:
            cached = self._library = (time.monotonic(), self.library())
        return cached[1]

    def progress(self) -> dict:
        """Liczby do ustawień."""
        state = self._state()
        return {"total": len(state["known"]), "ready": state["ready"], "failed": state["failed"],
                "to_analyze": len(state["to_analyze"]), "to_render": len(state["to_render"])}

    # --- przygotowanie jednego dema ------------------------------------------------------

    @contextmanager
    def temp(self, track: dict) -> Iterator[Path]:
        """Miejsce na plik pomocniczy. Końcówkę .part sprząta start usługi, a FILE_RE jej nie rozpoznaje, więc taki plik nigdy nie jest demem."""
        if shutil.disk_usage(self.cache_dir).free < MIN_FREE:
            raise RuntimeError("za mało miejsca na dysku")
        path = self.cache_dir / f"{track['id']}_{uuid.uuid4().hex}.part"
        try:
            yield path
        finally:
            path.unlink(missing_ok=True)

    def prepare(self, track_id: int, semitones: int = 0, render: bool = True) -> Path | None:
        found = self.current(track_id)
        return self.render(*found, semitones) if found and render else None

    def current(self, track_id: int) -> tuple[dict, Plan] | None:
        """Utwór i jego fragment, w razie potrzeby po analizie. None: utwór usunięto w międzyczasie."""
        with self._closing() as conn:
            seconds = self.settings(conn)["duration"]
            track = self.load(conn, track_id)
            if track is None:
                return None
            if not os.path.isfile(track["path"]):  # np. odmontowany dysk: niczego nie zapisujemy w bazie
                raise FileNotFoundError(track["path"])
            plan = self.plan(track, seconds)
            if plan.start is None:
                self._analyze(conn, track, seconds)
                track = self.load(conn, track_id)
                plan = self.plan(track, seconds) if track else plan
            if plan.start is None:
                raise RuntimeError(plan.error or "utwór zmienił się w trakcie analizy")
        return track, plan

    def render(self, track: dict, plan: Plan, semitones: int, variant: str = "", source: Path | None = None, start: float = 0.0) -> Path:
        """Plik dema. Wersja `variant` powstaje z pliku ścieżki `source`, w którym fragment zaczyna się w chwili `start`;
        w każdym przypadku wychodzi z tego najwyżej `plan.duration` sekund."""
        out = self.path_for(track, plan, semitones, variant)
        if out.is_file():
            return out
        if self.rubberband is None and semitones:
            self.rubberband = pitch._has_rubberband()
        tmp = out.with_suffix(".mp3.part")
        if source is None:
            source, start = Path(track["path"]), plan.start
        else:  # ścieżki z separacji mają zawsze 44,1 kHz
            track = {**track, "path": str(source), "sample_rate": 44100, "title": f"{track['title']} ({'wyciszone niepożądane treści' if variant.startswith('clean') else variant})"}
        try:
            self._call(render_command({**track, "path": str(source)}, start, plan.duration, semitones, bool(self.rubberband), tmp), RENDER_TIMEOUT)
            if not tmp.is_file() or tmp.stat().st_size < 1000:
                raise RuntimeError("pusty fragment")
            os.replace(tmp, out)
        finally:
            tmp.unlink(missing_ok=True)
        current = FILE_RE.fullmatch(out.name)
        for p, _ in self._files():  # poprzednie wersje tego utworu: inny początek, długość lub plik
            m = FILE_RE.fullmatch(p.name)
            if m[2] == current[2] and m[1] != current[1]:
                p.unlink(missing_ok=True)
        self._cleanup(keep=out)
        return out

    def _analyze(self, conn: sqlite3.Connection, track: dict, seconds: float) -> None:
        request = {"path": track["path"], "duration": track["duration"], "seconds": seconds, "title": track["title"],
                   "text": track["l_text"] or "", "lines": track["lines"]}
        result = {"start": None, "chorus": None, "source": None, "confidence": None, "seconds": None}
        error = None
        try:
            out = self._call([sys.executable, "-m", "melodex.demo"], ANALYZE_TIMEOUT, json.dumps(request))
            result = json.loads(out)
        except Exception as exc:
            if self._stopped:
                raise
            log.warning("Analiza %s nieudana: %s", track["path"], exc)
            error = "Nie udało się odczytać utworu"
        conn.execute(
            "INSERT INTO track_demos(track_id, mtime, algo, lyrics_sig, start, chorus, source, confidence, seconds, error) "
            "SELECT id, :mtime, :algo, :sig, :start, :chorus, :source, :confidence, :seconds, :error FROM tracks WHERE id = :id "
            "ON CONFLICT(track_id) DO UPDATE SET mtime=excluded.mtime, algo=excluded.algo, lyrics_sig=excluded.lyrics_sig, "
            "start=excluded.start, chorus=excluded.chorus, source=excluded.source, confidence=excluded.confidence, "
            "seconds=excluded.seconds, error=excluded.error",
            {**result, "id": track["id"], "mtime": track["mtime"], "algo": ALGO_VERSION, "sig": track["sig"], "error": error})

    def _call(self, cmd: list[str], timeout: float, stdin: str | None = None) -> str:
        env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "PYTHONIOENCODING": "utf-8",
               "PYTHONUTF8": "1"}
        with self._cpu:
            with self._cond:
                if self._stopped:
                    raise RuntimeError("usługa się zatrzymuje")
                proc = self._proc = subprocess.Popen(
                    _low_priority(cmd), cwd=Path(__file__).parent.parent, env=env, text=True, encoding="utf-8", errors="replace",
                    stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                out, err = proc.communicate(stdin, timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise RuntimeError("przekroczono limit czasu")
            finally:
                self._proc = None
        if proc.returncode != 0:
            raise RuntimeError(err.strip()[-300:] or f"kod {proc.returncode}")
        return out

    # --- miejsce ----------------------------------------------------------------------------

    def _closing(self):
        from .db import closing

        return closing(self.connect())

    def _files(self) -> list[tuple[Path, os.stat_result]]:
        found = []
        for p in self.cache_dir.iterdir():
            if FILE_RE.fullmatch(p.name):
                try:
                    found.append((p, p.stat()))
                except OSError:
                    pass
        return sorted(found, key=lambda x: x[1].st_mtime)

    def usage(self) -> dict:
        files = self._files()
        return {"files": len(files), "used_bytes": sum(st.st_size for _, st in files)}

    def discard_variants(self, track_id: int) -> list[tuple[int, str]]:
        """Dema z podkładu, wokalu i z wyciszeniami powstały z poprzednich ścieżek utworu. Zwraca usunięte: (tonacja, wersja)."""
        found = [(p, m) for p, _ in self._files() if (m := re.fullmatch(rf"{track_id}_\d+_\d+_\d+_([+-]\d+)_(.+)\.mp3", p.name))]
        for p, _ in found:
            p.unlink(missing_ok=True)
        return [(int(m[1]), m[2]) for _, m in found]

    def set_limit(self, mb: int) -> None:
        self.cache_limit = mb * 1024 * 1024
        self._cleanup()

    def _cleanup(self, keep: Path | None = None) -> None:
        """Po przekroczeniu limitu znikają pliki najdawniej używane; odsłuch odświeża datę pliku."""
        files = self._files()
        total = sum(st.st_size for _, st in files)
        for p, st in files:
            if total <= self.cache_limit:
                break
            if p != keep:
                p.unlink(missing_ok=True)
                total -= st.st_size


def main() -> None:
    request = json.load(sys.stdin)
    json.dump(analyze(**request), sys.stdout)


if __name__ == "__main__":
    main()
