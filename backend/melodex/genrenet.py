"""Gatunek z dźwięku: sieć CLAP2-M (LAION, Apache 2.0) z dostrojeniem do gatunków (LAION, CC BY 4.0), policzona w samym numpy.

Działa w osobnym procesie (`python -m melodex.genrenet WAGI PLIK DŁUGOŚĆ`), jak temponet.py. Wypisuje opis brzmienia utworu
(640 liczb) i ocenę rodzin gatunków; propozycje układa z nich genres.py. Duże wagi (258 MB) pobiera genres.py dopiero po włączeniu
funkcji. W repozytorium jest tylko dostrojenie, genrenet.safetensors, zapisane w połowie dokładności przez tools/gatunki/wagi.py.
Licencje: genrenet.LICENSE.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from .keynet import decode
from .temponet import _gelu

TUNING = Path(__file__).with_name("genrenet.safetensors")
RATE, FFT, HOP, MELS, PATCH = 32000, 1024, 320, 128, 16
SECONDS, SHORTEST = 20, 5        # długość wycinka i najkrótszy, który coś mówi
PLACES = (0.2, 0.5, 0.8)         # gdzie w utworze
DIM, HEADS, LAYERS = 640, 10, 12

Weights = dict[str, np.ndarray]


def load(path: Path, prefix: str = "") -> Weights:
    """Wagi prosto z pliku na dysku, bez wczytywania całości do pamięci: kontener ma domyślnie 1 GB."""
    with open(path, "rb") as f:
        size = int.from_bytes(f.read(8), "little")
        head = json.loads(f.read(size))
    out = {}
    for name, item in head.items():
        if name != "__metadata__" and name.startswith(prefix):
            kind = {"F16": "<f2", "F32": "<f4"}[item["dtype"]]
            a, _ = item["data_offsets"]
            out[name[len(prefix):]] = np.memmap(path, kind, "r", 8 + size + a, tuple(item["shape"]) or (1,))
    return out


def tuning() -> Weights:
    return {k: np.asarray(v, np.float32) for k, v in load(TUNING).items()}


def _filters() -> np.ndarray:
    """Trójkątne pasma w skali mel (HTK), 50–16000 Hz."""
    mel = lambda f: 2595 * np.log10(1 + f / 700)  # noqa: E731
    edges = 700 * (10 ** (np.linspace(mel(50), mel(16000), MELS + 2) / 2595) - 1)
    freqs, width = np.linspace(0, RATE // 2, FFT // 2 + 1)[:, None], np.diff(edges)
    return np.maximum(0, np.minimum((freqs - edges[:-2]) / width[:-1], (edges[2:] - freqs) / width[1:])).astype(np.float32)


def patches(x: np.ndarray) -> np.ndarray:
    """Głośność w decybelach pocięta na kafelki 16 pasm × 16 klatek: (8 rzędów pasm × czas, 256)."""
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(x, FFT // 2, mode="reflect"), FFT)[::HOP]
    window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(FFT) / FFT)).astype(np.float32)
    bands, out = _filters(), np.empty((len(frames), MELS), np.float32)
    for a in range(0, len(frames), 512):
        out[a:a + 512] = (np.abs(np.fft.rfft(frames[a:a + 512] * window)) ** 2).astype(np.float32) @ bands
    out = 10 * np.log10(np.maximum(out, 1e-10))
    out = np.pad(out, ((0, -len(out) % PATCH), (0, 0)), constant_values=out.min())
    return out.reshape(-1, PATCH, MELS // PATCH, PATCH).transpose(2, 0, 3, 1).reshape(-1, PATCH * PATCH)


def _softmax(x: np.ndarray) -> np.ndarray:
    x = np.exp(x - x.max(-1, keepdims=True))
    return x / x.sum(-1, keepdims=True)


class Net:
    def __init__(self, weights: Weights, tuned: Weights):
        self.w, self.t = weights, tuned

    def _linear(self, x, name):
        return x @ self.w[f"{name}.weight"].T + self.w[f"{name}.bias"]

    def _tuned(self, x, name):
        """Warstwa z dostrojeniem: poprawka niskiego rzędu liczona obok, bez kopii dużej macierzy."""
        return self._linear(x, f"encoder.vit.{name}") + (x @ self.t[f"{name}.a"].T) @ self.t[f"{name}.b"].T

    def _rms(self, x, name):
        return x / np.sqrt((x * x).mean(-1, keepdims=True) + np.float32(1e-6)) * self.w[f"encoder.vit.{name}.weight"]

    def _attention(self, x, name, cos, sin):
        size = DIM // HEADS
        q, k, v = self._tuned(x, f"{name}.qkv").reshape(-1, 3, HEADS, size).transpose(1, 2, 0, 3)
        out = np.empty_like(q)
        for h in range(HEADS):                                  # głowice pojedynczo, żeby zmieścić się w pamięci
            a, b = (self._rotate(m[h], cos, sin) for m in (q, k))
            out[h] = _softmax(a @ b.T * np.float32(size ** -0.5)) @ v[h]
        return self._tuned(out.transpose(1, 0, 2).reshape(-1, DIM), f"{name}.proj")

    @staticmethod
    def _rotate(x, cos, sin):
        """Położenie kafelka w paśmie i w czasie; pierwszy wiersz nie jest kafelkiem, więc zostaje."""
        out, a, b = x.copy(), x[1:, ::2], x[1:, 1::2]
        out[1:, ::2], out[1:, 1::2] = a * cos - b * sin, b * cos + a * sin
        return out

    def _feed(self, x, name):
        gate, x = np.split(self._linear(x, f"encoder.vit.{name}.fc1"), 2, axis=-1)
        return self._linear(gate / (1 + np.exp(-gate)) * x, f"encoder.vit.{name}.fc2")

    def _pool(self, x):
        """Jedno zapytanie do wszystkich kafelków."""
        name, size = "encoder.vit.attn_pool", DIM // HEADS
        q = self._linear(self.w[f"{name}.latent"].reshape(1, DIM), f"{name}.q").reshape(HEADS, 1, size)
        k, v = self._linear(x, f"{name}.kv").reshape(-1, 2, HEADS, size).transpose(1, 2, 0, 3)
        x = (_softmax(q @ k.swapaxes(1, 2) * np.float32(size ** -0.5)) @ v).reshape(1, DIM)
        x = self._linear(x, f"{name}.proj")
        y = self._rms(x, "attn_pool.norm")
        return x + self._linear(_gelu(self._linear(y, f"{name}.mlp.fc1")), f"{name}.mlp.fc2")

    def sound(self, tiles: np.ndarray) -> np.ndarray:
        """Opis brzmienia wycinka: 640 liczb."""
        rows = MELS // PATCH
        bands = 10000.0 ** (-np.arange(16) / 16)
        at = np.stack(np.divmod(np.arange(len(tiles)), len(tiles) // rows), 1)
        turn = (at[:, :, None] * bands).reshape(len(tiles), -1)
        cos, sin = np.cos(turn).astype(np.float32), np.sin(turn).astype(np.float32)
        x = np.vstack([self.w["encoder.vit.embeds.reg_token"].reshape(1, DIM), tiles @ self.w["encoder.vit.embeds.proj.weight"].T + self.w.get("encoder.vit.embeds.proj.bias", 0)])
        x = self._rms(x, "norm_pre")
        for i in range(LAYERS):
            name = f"blocks.{i}"
            x = x + self._attention(self._rms(x, f"{name}.norm1"), f"{name}.attn", cos, sin) * self.w[f"encoder.vit.{name}.gamma_1"]
            x = x + self._feed(self._rms(x, f"{name}.norm2"), f"{name}.mlp") * self.w[f"encoder.vit.{name}.gamma_2"]
        x = self._pool(self._rms(x, "norm")[1:])
        return self._linear(_gelu(self._linear(x, "proj.0")), "proj.2")[0]

    def families(self, sound: np.ndarray) -> np.ndarray:
        """Ocena rodzin gatunków (genres.FAMILIES) z 497 podgatunków."""
        t = self.t
        x = (sound - sound.mean()) / np.sqrt(sound.var() + 1e-5) * t["head.0.weight"] + t["head.0.bias"]
        for i in (1, 4, 7):
            x = x @ t[f"head.{i}.weight"].T + t[f"head.{i}.bias"]
            x = _gelu(x) if i < 7 else _softmax(x)
        return x @ t["families"]


def windows(duration: float) -> list[float]:
    """Początki wycinków; krótki utwór ma jeden."""
    out = [round(max(0.0, min(duration * p, duration - SECONDS - 1)), 2) for p in PLACES]
    return list(dict.fromkeys(out))


def describe(net: Net, parts: list[np.ndarray]) -> dict:
    found = [net.sound(patches(x)) for x in parts]
    sound = np.mean([s / np.linalg.norm(s) for s in found], 0)
    return {"sound": (sound / np.linalg.norm(sound)).round(5).tolist(), "families": np.mean([net.families(s) for s in found], 0).round(5).tolist()}


def main(weights: str, path: str, duration: str) -> None:
    parts = []
    for start in windows(float(duration)):
        try:
            x = decode(path, start, SECONDS, RATE)
        except RuntimeError:
            if not parts and start == 0:
                raise
            continue                                            # długość z opisu pliku bywa zawyżona
        if len(x) >= SHORTEST * RATE and np.abs(x).max() >= 1e-4:
            parts.append(x)
    print(json.dumps(describe(Net(load(Path(weights), "audio."), tuning()), parts) if parts else None))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:4])
    except RuntimeError as exc:
        sys.exit(str(exc))
