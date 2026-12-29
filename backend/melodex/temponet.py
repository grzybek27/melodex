"""Uderzenia rytmu z dźwięku: mała sieć Beat This! (small0; MIT, Institute of Computational Perception, JKU Linz) policzona w samym numpy.

Działa w osobnym procesie (`python -m melodex.temponet PLIK DŁUGOŚĆ`), jak keynet.py. Wypisuje czasy uderzeń w kilku wycinkach utworu;
tempo liczy z nich bpm.py. Wagi: temponet.safetensors, z https://github.com/CPJKU/beat_this, zapisane w połowie dokładności
(float16); licencja w temponet.LICENSE.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from .keynet import RATE, decode

WEIGHTS = Path(__file__).with_name("temponet.safetensors")
FFT, HOP, MELS = 1024, 441, 128
FPS = RATE // HOP                # 50 klatek na sekundę
FRAMES = 1500                    # tyle naraz widziała sieć w nauce: 30 s
PARTS = 3                        # wycinki utworu
HEAD = 32


def load(path: Path = WEIGHTS) -> dict[str, np.ndarray]:
    raw = path.read_bytes()
    start = 8 + int.from_bytes(raw[:8], "little")
    out = {}
    for name, item in json.loads(raw[8:start]).items():
        if name != "__metadata__":
            a, b = item["data_offsets"]
            out[name] = np.frombuffer(raw[start + a:start + b], {"F16": "<f2", "F32": "<f4"}[item["dtype"]]).reshape(item["shape"]).astype(np.float32)
    return out


def _filters() -> np.ndarray:
    """Trójkątne pasma w skali mel (Slaney), 30–11000 Hz, takie same jak w torchaudio."""
    step, knee = 200 / 3, 1000.0
    log = np.log(6.4) / 27
    to_mel = lambda f: f / step if f < knee else knee / step + np.log(f / knee) / log  # noqa: E731
    mel = np.linspace(to_mel(30.0), to_mel(11000.0), MELS + 2)
    edges = np.where(mel < knee / step, mel * step, knee * np.exp(log * (mel - knee / step)))
    freqs = np.linspace(0, RATE // 2, FFT // 2 + 1)[:, None]
    width = np.diff(edges)
    return np.maximum(0, np.minimum((freqs - edges[:-2]) / width[:-1], (edges[2:] - freqs) / width[1:])).astype(np.float32)


def spectrogram(x: np.ndarray) -> np.ndarray:
    """Głośność (klatki × 128 pasm) w skali, na której uczono sieć."""
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(x, FFT // 2, mode="reflect"), FFT)[::HOP]
    window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(FFT) / FFT)).astype(np.float32)
    bands, out = _filters(), np.empty((len(frames), MELS), np.float32)
    for a in range(0, len(frames), 512):
        out[a:a + 512] = np.abs(np.fft.rfft(frames[a:a + 512] * window)).astype(np.float32) / np.sqrt(FFT) @ bands
    return np.log1p(1000 * out)


def _gelu(x: np.ndarray) -> np.ndarray:
    """x · Φ(x); dystrybuanta z przybliżenia Abramowitza i Steguna 7.1.26 (błąd do 1,5e-7)."""
    z = np.abs(x) * np.float32(np.sqrt(0.5))
    t = 1 / (1 + np.float32(0.3275911) * z)
    tail = 0.5 * np.exp(-z * z) * t * (0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429))))
    return x * np.where(x > 0, 1 - tail, tail)


class Net:
    def __init__(self, weights: dict[str, np.ndarray]):
        self.w = weights
        turn = np.arange(FRAMES)[:, None] * 10000.0 ** (-np.arange(0, HEAD, 2) / HEAD)
        self.cos, self.sin = np.cos(turn).astype(np.float32), np.sin(turn).astype(np.float32)

    def _rms(self, x, name):
        return x / np.maximum(np.sqrt((x * x).sum(-1, keepdims=True)), 1e-12) * np.float32(np.sqrt(x.shape[-1])) * self.w[name]

    def _norm(self, x, name):
        """Normalizacja partii (wartości z nauki) po pierwszej osi."""
        mean, var, scale, shift = (self.w[f"{name}.{k}"].reshape(-1, *[1] * (x.ndim - 1)) for k in ("running_mean", "running_var", "weight", "bias"))
        return (x - mean) / np.sqrt(var + 1e-5) * scale + shift

    def _rotate(self, x):
        n, a, b = x.shape[-2], x[..., ::2], x[..., 1::2]
        out = np.empty_like(x)
        out[..., ::2], out[..., 1::2] = a * self.cos[:n] - b * self.sin[:n], b * self.cos[:n] + a * self.sin[:n]
        return out

    def _attention(self, x, name):
        """x: (partia, długość, cechy)"""
        batch, n, dim = x.shape
        heads = dim // HEAD
        x = self._rms(x, f"{name}.norm.gamma")
        q, k, v = (x @ self.w[f"{name}.to_qkv.weight"].T).reshape(batch, n, 3, heads, HEAD).transpose(2, 0, 3, 1, 4)
        q, k = self._rotate(q), self._rotate(k).swapaxes(-1, -2)
        out = np.empty_like(q)
        for at in np.ndindex(batch, heads) if n > 200 else [slice(None)]:      # długie macierze pojedynczo, żeby zmieścić się w pamięci
            score = q[at] @ k[at] * np.float32(HEAD ** -0.5)
            score -= score.max(-1, keepdims=True)
            np.exp(score, out=score)
            score /= score.sum(-1, keepdims=True)
            out[at] = score @ v[at]
        gate = 1 / (1 + np.exp(-(x @ self.w[f"{name}.to_gates.weight"].T + self.w[f"{name}.to_gates.bias"])))
        out *= gate.transpose(0, 2, 1)[..., None]
        return out.transpose(0, 2, 1, 3).reshape(batch, n, dim) @ self.w[f"{name}.to_out.0.weight"].T

    def _feed(self, x, name):
        x = self._rms(x, f"{name}.net.0.gamma") @ self.w[f"{name}.net.1.weight"].T + self.w[f"{name}.net.1.bias"]
        return _gelu(x) @ self.w[f"{name}.net.4.weight"].T + self.w[f"{name}.net.4.bias"]

    def _conv(self, x, name):
        """Splot (kanały, pasma, czas): krok w pasmach równy wysokości jądra, w czasie trzy klatki z dopełnieniem."""
        w = self.w[name]
        height = w.shape[2]
        c, f, t = x.shape
        rows = np.pad(x, ((0, 0), (0, 0), (1, 1))).reshape(c, f // height, height, t + 2)
        out = np.zeros((w.shape[0], f // height * t), np.float32)
        for i in range(height):
            for j in range(3):
                out += w[:, :, i, j] @ rows[:, :, i, j:j + t].reshape(c, -1)
        return out.reshape(-1, f // height, t)

    def beats(self, spec: np.ndarray) -> np.ndarray:
        """Ocena każdej klatki; powyżej zera jest uderzenie. Najwyżej FRAMES klatek."""
        return self.scores(spec)[:, 0]

    def scores(self, spec: np.ndarray) -> np.ndarray:
        """(klatki × 2): ocena uderzenia i osobno pierwszego uderzenia taktu."""
        x = self._norm(spec.T, "frontend.stem.bn1d")[None]
        x = _gelu(self._norm(self._conv(x, "frontend.stem.conv2d.weight"), "frontend.stem.bn2d"))
        for i in range(3):
            name = f"frontend.blocks.{i}"
            x = x.transpose(2, 1, 0)                                             # czas, pasma, kanały
            for axis in "FT":
                x = x + self._attention(x, f"{name}.partial.attn{axis}")
                x = x + self._feed(x, f"{name}.partial.ff{axis}")
                x = x.swapaxes(0, 1)
            x = _gelu(self._norm(self._conv(x.transpose(2, 1, 0), f"{name}.conv2d.weight"), f"{name}.norm"))
        x = (x.reshape(-1, x.shape[-1]).T @ self.w["frontend.linear.weight"].T + self.w["frontend.linear.bias"])[None]
        for i in range(6):
            x = x + self._attention(x, f"transformer_blocks.layers.{i}.0")
            x = x + self._feed(x, f"transformer_blocks.layers.{i}.1")
        x = self._rms(x, "transformer_blocks.norm.gamma")[0]
        out = x @ self.w["task_heads.beat_downbeat_lin.weight"].T + self.w["task_heads.beat_downbeat_lin.bias"]
        out[:, 0] += out[:, 1]
        return out


def peaks(scores: np.ndarray) -> list[float]:
    """Czasy uderzeń w sekundach: najwyższe klatki w promieniu 70 ms, z dokładnością do ułamka klatki."""
    out = []
    padded = np.pad(scores, 3, constant_values=-1000)
    top = np.lib.stride_tricks.sliding_window_view(padded, 7).max(1)
    for i in np.flatnonzero((scores == top) & (scores > 0)):
        shift = 0.0
        if 0 < i < len(scores) - 1 and (bend := 2 * scores[i] - scores[i - 1] - scores[i + 1]) > 1e-6:
            shift = float(np.clip((scores[i + 1] - scores[i - 1]) / (2 * bend), -0.5, 0.5))
        if not out or (i + shift) / FPS - out[-1] > 0.05:
            out.append(round((i + shift) / FPS, 4))
    return out


def windows(duration: float) -> list[float]:
    """Początki wycinków, równo rozłożonych po utworze."""
    length = FRAMES / FPS
    if duration <= length:
        return [0.0]
    n = min(PARTS, int(duration // length))
    return [round(duration * (i + 0.5) / n - length / 2, 2) for i in range(n)]


def main(path: str, duration: str) -> None:
    net, out = Net(load()), []
    for start in windows(float(duration)):
        x = decode(path, start, FRAMES / FPS)
        out.append(peaks(net.beats(spectrogram(x)[:FRAMES])) if np.abs(x).max() >= 1e-4 else [])
    print(json.dumps(out))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:3])
    except RuntimeError as exc:
        sys.exit(str(exc))
