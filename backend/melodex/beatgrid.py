"""Siatka rytmu całego utworu: gdzie wypada każde uderzenie i które zaczyna takt. Z ocen sieci (temponet.py) robi listę dla metronomu.

Sieć ocenia każdą klatkę osobno. Tu dochodzi wiedza, że takty mają stałą liczbę uderzeń, a krótkie przerwy w rytmie da się uzupełnić równym odliczaniem.
"""
from __future__ import annotations

import json
import sys
from statistics import median

import numpy as np

from . import temponet
from .keynet import decode

METERS = (4, 3)
RESET = 12.0         # kara za zmianę miejsca w takcie w środku utworu (w jednostkach oceny sieci)
CLIP = 6.0           # jedna bardzo pewna klatka nie może przegłosować kilku taktów
FILL = 8             # tyle brakujących uderzeń z rzędu uzupełniamy
SAME = 0.12          # odstęp różniący się od sąsiednich najwyżej o tyle należy do równego rytmu
EVEN, SURE = 0.9, 6.0        # od tylu uznajemy rytm za równy, a początek taktu za wyraźny (pomiar na nagraniach GTZAN: docs/API.md)
OVERLAP = 6.0        # s wspólne dla sąsiednich okien sieci; brzegi okna mają gorsze oceny


def scores(net: temponet.Net, spec: np.ndarray) -> np.ndarray:
    """Oceny całego utworu; okna zachodzą na siebie, a z zakładki każde oddaje połowę bliższą swojego środka."""
    size, step = temponet.FRAMES, temponet.FRAMES - int(OVERLAP * temponet.FPS)
    if len(spec) <= size:
        return net.scores(spec)
    starts = [*range(0, len(spec) - size, step), len(spec) - size]
    out = np.empty((len(spec), 2), np.float32)
    for i, a in enumerate(starts):
        part = net.scores(spec[a:a + size])
        begin = a if i == 0 else (starts[i - 1] + size + a) // 2
        out[begin:a + size] = part[begin - a:]
    return out


def bars(down: np.ndarray) -> list[int]:
    """Miejsce każdego uderzenia w takcie, od 1. `down`: ocena „tu zaczyna się takt” przy kolejnych uderzeniach. Najlepsze ułożenie taktów na 4 albo na 3."""
    best: tuple[float, list[int]] = (-np.inf, [])
    d = np.clip(down, -CLIP, CLIP)
    for meter in METERS:
        fit = np.where(np.arange(meter) == 0, d[:, None], -d[:, None] / (meter - 1))
        total, back = fit[0].copy(), []
        for row in fit[1:]:
            stay, jump = np.roll(total, 1), int(total.argmax())
            came = np.where(stay >= total[jump] - RESET, (np.arange(meter) - 1) % meter, jump)
            total = np.maximum(stay, total[jump] - RESET) + row
            back.append(came)
        at = int(total.argmax())
        path = [at]
        for came in reversed(back):
            path.append(at := int(came[at]))
        if total.max() > best[0]:
            best = (float(total.max()), [p + 1 for p in reversed(path)])
    return best[1]


def fill(times: list[float]) -> list[float]:
    """Dokłada uderzenia w przerwach, które są wielokrotnością sąsiednich odstępów."""
    gaps = [b - a for a, b in zip(times, times[1:])]
    out = times[:1]
    for i, gap in enumerate(gaps):
        near = median(sorted(gaps[max(0, i - 8):i] + gaps[i + 1:i + 9]) or [gap])
        n = round(gap / near)
        if 2 <= n <= FILL + 1 and abs(gap / n / near - 1) < SAME:
            out += [times[i] + gap * k / n for k in range(1, n)]
        out.append(times[i + 1])
    return out


def grid(s: np.ndarray) -> tuple[list[tuple[float, int]], float, float]:
    """([(sekunda, miejsce w takcie)], jaka część uderzeń idzie równo, o ile początki taktów odstają od reszty uderzeń)"""
    times = temponet.peaks(s[:, 0])
    if len(times) < 8:
        return [], 0.0, 0.0
    times = fill(times)
    # Ocena początku taktu bywa przesunięta o klatkę lub dwie względem uderzenia.
    down = np.array([s[max(0, (f := round(t * temponet.FPS)) - 2):f + 3, 1].max(initial=-CLIP) for t in times])
    gaps = [b - a for a, b in zip(times, times[1:])]
    even = sum(abs(g / median(gaps[max(0, i - 4):i + 5]) - 1) < SAME for i, g in enumerate(gaps)) / len(gaps)
    place, down = np.array(bars(down)), np.clip(down, -CLIP, CLIP)
    first = place == 1
    sure = float(down[first].mean() - down[~first].mean()) if first.any() and not first.all() else 0.0
    return [(round(t, 3), int(p)) for t, p in zip(times, place)], round(even, 2), round(sure, 1)


def main(path: str, duration: str) -> None:
    x = decode(path, 0, float(duration))
    found = grid(scores(temponet.Net(temponet.load()), temponet.spectrogram(x))) if np.abs(x).max(initial=0) >= 1e-4 else ([], 0.0, 0.0)
    print(json.dumps(found))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:3])
    except RuntimeError as exc:
        sys.exit(str(exc))
