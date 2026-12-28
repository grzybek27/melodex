"""Skala melodii: najniższy i najwyższy dźwięk, który trzeba zaśpiewać. Liczy się z rozdzielonego wokalu, w samym numpy.

Działa w osobnym procesie (`python -m melodex.melody PLIK`), jak temponet.py. Wysokość każdej klatki daje metoda YIN (de Cheveigné, Kawahara 2002),
a do skali wchodzi tylko to, co ktoś naprawdę trzyma: bez ślizgów, szeptu, pogłosu, resztek basu i pojedynczych pomyłek o oktawę.
Wysokości to numery MIDI z ułamkiem: 69 = a¹ (440 Hz), jeden to półton.
"""
from __future__ import annotations

import json
import subprocess
import sys

import numpy as np

RATE, HOP = 16000, 160           # klatka co 10 ms
FILTER = "highpass=f=200"        # bez basu, który zostaje po separacji. Niski głos i tak słychać w wyższych składowych, a YIN szuka powtórzeń, nie tonu podstawowego
WINDOW = 640                     # 40 ms: tyle dźwięku porównujemy z nim samym po przesunięciu
LOWEST, HIGHEST = 65.0, 1100.0   # Hz, od C do c³
CLEAR = 0.2                      # próg YIN: powyżej nie słychać jednego wyraźnego dźwięku
BEST = 0.05                      # o tyle najwyżej gorszy od najlepszego może być wcześniejszy dołek; głośniejszy bywa ton o oktawę wyższy od śpiewanego
QUIET = 30.0                     # dB poniżej głośnego śpiewu: to już pogłos i resztki po separacji
SILENT = -45.0                   # dB: ciszej nikt nie śpiewa, a z utworu bez śpiewu separacja zostawia same ciche resztki instrumentów
STEADY, HOLD = 1.0, 9            # przez tyle klatek wysokość zmienia się najwyżej o tyle półtonów
GAP, SWAY = 18, 1.5              # krótsza przerwa (w klatkach) i mniejsza zmiana wysokości, np. wibrato, nie kończą dźwięku
NEAR, LEAP = 1000, 8.5           # dźwięk o tyle półtonów wyżej albo niżej niż śpiew z NEAR klatek przed nim i po nim to pomyłka o oktawę albo chórek,
LONG, STEP = 150, 6.0            # chyba że trwa tyle klatek albo melodia dochodzi do niego krokami mniejszymi niż tyle półtonów
EDGE, EDGE_SHARE = 0.4, 0.007    # skrajny dźwięk musi trwać łącznie tyle sekund i taką część śpiewu, inaczej to pomyłka albo okrzyk
APART, FEW = 7.0, 0.05           # dźwięki o tyle półtonów dalej niż reszta i z mniejszą częścią śpiewu to przeciek innego instrumentu
MIN_SUNG = 8.0                   # s; mniej śpiewu to za mało, żeby mówić o melodii (rap, mowa, utwór bez wokalu)
BLOCK = 2000


def decode(path: str) -> np.ndarray:
    out = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0", "-af", FILTER, "-ac", "1", "-ar", str(RATE), "-f", "f32le", "pipe:1"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if out.returncode or not out.stdout:
        raise RuntimeError(out.stderr.decode("utf-8", "replace").strip()[-300:] or "pusty dźwięk")
    return np.frombuffer(out.stdout, "<f4")


def pitch(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(wysokość, głośność w dB) w każdej klatce; NaN tam, gdzie nie słychać jednego wyraźnego dźwięku."""
    shortest, longest = int(RATE / HIGHEST), int(RATE / LOWEST) + 2
    size, fft = WINDOW + longest, 1024
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(x, (size // 2, size)), size)[::HOP][:len(x) // HOP + 1]
    lags = np.arange(longest + 1)
    midi, level = np.full(len(frames), np.nan), np.empty(len(frames))
    for at in range(0, len(frames), BLOCK):
        f = frames[at:at + BLOCK].astype(np.float64)
        power = np.cumsum(np.pad(f * f, ((0, 0), (1, 0))), axis=1)
        energy = power[:, WINDOW:WINDOW + longest + 1] - power[:, :longest + 1]                 # to samo okno przesunięte o każdy odstęp
        shared = np.fft.irfft(np.fft.rfft(f, fft) * np.fft.rfft(f[:, :WINDOW], fft).conj(), fft)[:, :longest + 1]
        diff = np.maximum(energy[:, :1] + energy - 2 * shared, 0)
        diff[:, 0] = 0
        norm = np.ones_like(diff)
        norm[:, 1:] = diff[:, 1:] * lags[1:] / np.maximum(np.cumsum(diff[:, 1:], axis=1), 1e-12)
        limit = np.minimum(norm[:, shortest:-1].min(axis=1, keepdims=True) + BEST, CLEAR)
        dip = (norm[:, 1:-1] < limit) & (norm[:, 1:-1] <= norm[:, :-2]) & (norm[:, 1:-1] < norm[:, 2:])
        dip[:, :shortest - 1] = False
        rows = np.flatnonzero(dip.any(axis=1))
        lag = dip[rows].argmax(axis=1) + 1                                                      # pierwszy dołek, bo kolejne to ten sam dźwięk oktawę niżej
        a, b, c = norm[rows, lag - 1], norm[rows, lag], norm[rows, lag + 1]
        exact = lag + 0.5 * (a - c) / np.maximum(a - 2 * b + c, 1e-12)                          # wierzchołek paraboli: dokładniej niż jedna próbka
        midi[at + rows] = 69 + 12 * np.log2(RATE / exact / 440)
        level[at:at + len(f)] = 10 * np.log10(energy[:, 0] / WINDOW + 1e-12)
    return midi, level


def held(midi: np.ndarray, level: np.ndarray) -> np.ndarray:
    """Wysokości klatek, w których ktoś trzyma dźwięk: głośno, bez ślizgu i bez krótkich odskoków od melodii."""
    if not np.isfinite(midi).any():
        return np.empty(0)
    loud = np.percentile(level[np.isfinite(midi)], 90)
    around = np.lib.stride_tricks.sliding_window_view(np.pad(midi, HOLD // 2, constant_values=np.nan), HOLD)
    steady = np.max(around, axis=1) - np.min(around, axis=1) <= STEADY       # NaN w pobliżu daje fałsz
    at = np.flatnonzero(steady & (level > max(loud - QUIET, SILENT)))
    if not len(at):
        return np.empty(0)
    notes = np.median(around[at], axis=1)
    sounds = np.split(np.arange(len(at)), np.flatnonzero((np.diff(at) > GAP) | (np.abs(np.diff(notes)) > SWAY)) + 1)
    middle, sure = [np.median(notes[s]) for s in sounds], []
    for s, m in zip(sounds, middle):
        near = notes[np.searchsorted(at, at[s[0]] - NEAR):np.searchsorted(at, at[s[-1]] + NEAR, "right")]
        sure.append(abs(m - np.median(near)) < LEAP or at[s[-1]] - at[s[0]] >= LONG)
    for order in (range(len(sounds)), range(len(sounds) - 1, -1, -1)):       # sąsiad może być przed dźwiękiem albo po nim
        last = None
        for i in order:
            if sure[i] or (last is not None and abs(middle[i] - last) < STEP):
                sure[i], last = True, middle[i]
    return np.concatenate([np.empty(0), *(notes[s] for s, ok in zip(sounds, sure) if ok)])


def scale(found: np.ndarray) -> tuple[float, float] | None:
    """(najniższy, najwyższy) dźwięk melodii; None, gdy śpiewu jest za mało."""
    sung = len(found) * HOP / RATE
    if sung < MIN_SUNG:
        return None
    notes = np.sort(found)
    lasting = np.searchsorted(notes, notes + 1, "right") - np.arange(len(notes)) >= max(EDGE, EDGE_SHARE * sung) * RATE / HOP
    starts = notes[lasting]                 # w półtonie od każdej z tych wysokości ktoś śpiewa dość długo
    if not len(starts):
        return None
    while len(gaps := np.flatnonzero(np.diff(starts) > APART)):
        if np.mean(notes <= starts[gaps[0]] + 1) < FEW:
            starts = starts[gaps[0] + 1:]
        elif np.mean(notes >= starts[gaps[-1] + 1]) < FEW:
            starts = starts[:gaps[-1] + 1]
        else:
            break
    top = notes[np.searchsorted(notes, starts[-1] + 1, "right") - 1]      # od góry tak samo jak od dołu: cały półton, a nie sam jego skraj
    low, high = (float(np.median(notes[(notes >= at) & (notes <= at + 1)])) for at in (starts[0], top - 1))
    return round(low, 1), round(high, 1)


def main(path: str) -> None:
    json.dump(scale(held(*pitch(decode(path)))), sys.stdout)


if __name__ == "__main__":
    main(sys.argv[1])
