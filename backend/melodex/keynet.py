"""Tonacja z dźwięku: mała sieć neuronowa drone-v2 (MIT, autor: lvndry) policzona w samym numpy. Decyzja D47.

Działa w osobnym procesie (`python -m melodex.keynet PLIK POCZĄTEK DŁUGOŚĆ`): pamięć wraca do systemu, a numpy nie obciąża usługi.
Wagi: keynet.safetensors, bez zmian z https://github.com/lvndry/drone (weights/drone-v2.safetensors); licencja w keynet.LICENSE.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np

WEIGHTS = Path(__file__).with_name("keynet.safetensors")
RATE, HOP = 22050, 4096
PAD, CORE = 4, 192                           # zapas półtonów z każdej strony i kolumny, które widzi sieć (2 na półton)
BINS = CORE + 4 * PAD
LOW = 440 * 2 ** ((24 - 69 - PAD) / 12)      # C1 minus zapas


def load(path: Path = WEIGHTS) -> dict[str, np.ndarray]:
    raw = path.read_bytes()
    start = 8 + int.from_bytes(raw[:8], "little")
    out = {}
    for name, item in json.loads(raw[8:start]).items():
        if name != "__metadata__" and item["dtype"] == "F32":
            a, b = item["data_offsets"]
            out[name] = np.frombuffer(raw[start + a:start + b], "<f4").reshape(item["shape"])
    return out


def decode(path: str, start: float, seconds: float, rate: int = RATE) -> np.ndarray:
    run = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-threads", "1", "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}",
                          "-i", path, "-map", "0:a:0", "-ac", "1", "-ar", str(rate), "-f", "f32le", "pipe:1"], capture_output=True)
    if len(run.stdout) < 4 * rate // 10:
        raise RuntimeError(run.stderr.decode("utf-8", "replace").strip()[:300] or "brak dźwięku")
    return np.frombuffer(run.stdout[:len(run.stdout) // 4 * 4], "<f4")


def spectrum(x: np.ndarray) -> np.ndarray:
    """Widmo o stałym Q, 24 kolumny na oktawę: ta sama skala co librosa.cqt, na którym uczono sieć."""
    freqs = LOW * 2.0 ** (np.arange(BINS) / 24)
    ratio = 2.0 ** (2 / 24)
    lengths = (ratio + 1) / (ratio - 1) * RATE / freqs
    frames = 1 + len(x) // HOP
    out = np.empty((BINS, frames), np.float32)
    for first in range(0, BINS, 24):
        rows = np.arange(first, min(first + 24, BINS))
        size = 2 ** int(np.ceil(np.log2(lengths[first])))
        kernel = np.zeros((len(rows), size), np.complex64)
        for row, i in enumerate(rows):
            t = np.arange(-lengths[i] // 2, lengths[i] // 2)
            hann = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(len(t)) / len(t))
            at = (size - len(t)) // 2
            kernel[row, at:at + len(t)] = hann / hann.sum() * np.exp(2j * np.pi * freqs[i] / RATE * t) * np.sqrt(lengths[i])
        kernel = np.conj(np.fft.fft(kernel)[:, :size // 2 + 1]).astype(np.complex64).T / size
        padded = np.pad(x, size // 2)
        for a in range(0, frames, 64):
            block = np.stack([padded[k * HOP:k * HOP + size] for k in range(a, min(a + 64, frames))])
            out[rows, a:a + len(block)] = np.abs(np.fft.rfft(block).astype(np.complex64) @ kernel).T
    return np.log1p(out)


def _conv(x: np.ndarray, w: np.ndarray, bias: np.ndarray) -> np.ndarray:
    channels, h, t = x.shape
    padded = np.pad(x, ((0, 0), (1, 1), (1, 1)))
    out = np.zeros((len(w), h * t), np.float32)
    for i in range(3):
        for j in range(3):
            out += w[:, :, i, j] @ padded[:, i:i + h, j:j + t].reshape(channels, -1)
    return (out + bias[:, None]).reshape(-1, h, t)


def forward(x: np.ndarray, w: dict[str, np.ndarray]) -> np.ndarray:
    """Trzy bloki: dwa sploty 3×3 z normalizacją i ELU, potem maksimum z 2×2; na końcu średnia po czasie i 24 wyniki."""
    x = x[None]
    for block in (0, 7, 14):
        for layer in (block, block + 3):
            x = _conv(x, w[f"net.{layer}.weight"], w[f"net.{layer}.bias"])
            mean, var, scale, shift = (w[f"net.{layer + 1}.{k}"][:, None, None] for k in ("running_mean", "running_var", "weight", "bias"))
            x = (x - mean) / np.sqrt(var + 1e-5) * scale + shift
            x = np.where(x > 0, x, np.expm1(np.minimum(x, 0)))
        c, h, t = x.shape
        x = x[:, :h // 2 * 2, :t // 2 * 2].reshape(c, h // 2, 2, t // 2, 2).max((2, 4))
    return w["head.weight"] @ x.mean(2).reshape(-1) + w["head.bias"]


def probabilities(spec: np.ndarray, w: dict[str, np.ndarray]) -> np.ndarray:
    """Szanse 24 tonacji (najpierw 12 durowych od C, potem molowe): średnia z 9 odsłuchów przesuniętych o −4…+4 półtony."""
    if spec.shape[1] < 8:                    # sieć trzy razy dzieli czas na pół
        spec = np.pad(spec, ((0, 0), (0, 8 - spec.shape[1])))
    total = np.zeros((12, 2))
    for shift in range(-PAD, PAD + 1):
        at = 2 * (PAD + shift)
        scores = forward(spec[at:at + CORE], w)
        p = np.exp(scores - scores.max())
        total += np.roll((p / p.sum()).reshape(12, 2), shift, axis=0)
    return (total / (2 * PAD + 1)).T.reshape(-1)


def main(path: str, start: str, seconds: str) -> None:
    x = decode(path, float(start), float(seconds))
    if np.abs(x).max() < 1e-4:
        raise RuntimeError("brak dźwięków o określonej wysokości")
    print(json.dumps([round(float(v), 5) for v in probabilities(spectrum(x), load())]))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:4])
    except RuntimeError as exc:
        sys.exit(str(exc))
