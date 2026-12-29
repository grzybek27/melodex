"""Własny układ utworu: to samo nagranie złożone z wybranych części, np. bez drugiej zwrotki albo z powtórzonym refrenem.

Kontrakt: docs/API.md, „Własny układ utworu”. Część to para (od, do) w sekundach oryginału. Tam, gdzie części nie idą po sobie, powstaje szew:
początek następnej części dosuwamy o kilka milisekund tak, żeby uderzenia trafiły w to samo miejsce, i łączymy oba brzegi krótkim przejściem.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import numpy as np

from . import db, pitch
from .accounts import utcnow

RATE, CHANNELS = 44100, 2
FRAME = CHANNELS * 2              # bajtów na próbkę (s16le)
FADE = 0.03                       # s; przejście kończy się tuż przed miejscem cięcia, więc uderzenie słychać całe
LEAD = 0.005
EDGE = 0.01                       # s; początek i koniec w środku nagrania bez trzasku
ENDING = 4.0                      # s; wyciszenie na końcu
SHIFT, AROUND = 0.045, 0.35       # s; jak daleko szukamy zgodnych uderzeń i ile dźwięku wokół cięcia porównujemy
HOP = 44                          # próbek (1 ms): dokładność obwiedni
SURE = 0.3                        # słabsze podobieństwo niczego nie dowodzi, więc cięcie zostaje tam, gdzie było
TOUCH = 0.002                     # s; części, które się stykają, grają bez szwu

Part = tuple[float, float]


def decode(source: str | Path, out: Path, timeout: float = 600) -> None:
    """Całe nagranie jako surowe próbki na dysku: kwadrans to ok. 160 MB, za dużo na pamięć małego kontenera."""
    done = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", str(source), "-map", "0:a:0", "-ac", str(CHANNELS), "-ar", str(RATE), "-f", "s16le", str(out)],
                          capture_output=True, text=True, timeout=timeout)
    if done.returncode or not out.exists() or out.stat().st_size < FRAME * RATE // 10:
        raise RuntimeError((done.stderr or "").strip()[-300:] or "Nie udało się odczytać nagrania")


def samples(raw: Path) -> np.ndarray:
    return np.memmap(raw, dtype="<i2", mode="r", shape=(raw.stat().st_size // FRAME, CHANNELS))


def _attacks(x: np.ndarray, at: int, reach: int) -> np.ndarray | None:
    """Narastanie głośności co milisekundę wokół próbki `at`; None, gdy nagranie się tam kończy."""
    pad = 8 * HOP                                                # brzeg wygładzania udawałby uderzenie, więc go odcinamy
    a, b = at - reach - pad, at + reach + pad
    if a < 0 or b > len(x):
        return None
    mono = x[a:b].astype(np.float32).mean(axis=1)
    mono = np.diff(mono, prepend=mono[:1])                       # wysokie tony wyraźniej pokazują uderzenie niż bas
    n = len(mono) // HOP
    level = np.log1p(np.sqrt((mono[:n * HOP].reshape(n, HOP) ** 2).mean(axis=1)))
    smooth = np.convolve(level, np.ones(5) / 5, "same")
    return np.maximum(np.diff(smooth), 0)[7:-8]


def align(x: np.ndarray, end: int, start: int) -> int:
    """O ile próbek przesunąć `start`, żeby rytm szedł dalej tak, jakby po `end` nic nie wycięto."""
    near, extra = round(AROUND * RATE), round(SHIFT * RATE)
    old, new = _attacks(x, end, near), _attacks(x, start, near + extra)
    if old is None or new is None:
        return 0
    old = old - old.mean()
    n, best, shift = len(old), SURE, 0
    for k in range(len(new) - n + 1):
        part = new[k:k + n] - new[k:k + n].mean()
        size = float(np.sqrt((old ** 2).sum() * (part ** 2).sum()))
        score = float((old * part).sum()) / size if size else 0.0
        offset = k * HOP - extra
        score -= 0.05 * abs(offset) / extra                      # przy równych ocenach wygrywa mniejsze przesunięcie
        if score > best:
            best, shift = score, offset
    return shift


def seams(x: np.ndarray, parts: list[Part], aligned: bool = True) -> list[tuple[int, int]]:
    """Części w próbkach, po sklejeniu tych, które się stykają, i po dosunięciu początków za szwami."""
    out: list[list[int]] = []
    for a, b in parts:
        start, end = max(0, round(a * RATE)), min(len(x), round(b * RATE))
        if end <= start:
            continue
        if out and abs(start - out[-1][1]) <= TOUCH * RATE:
            out[-1][1] = end
            continue
        if out and aligned:
            start = max(0, start + align(x, out[-1][1], start))
        out.append([start, end])
    return [(a, b) for a, b in out]


def render(x: np.ndarray, parts: list[tuple[int, int]], ending: bool = False) -> Iterator[bytes]:
    """Gotowe nagranie po kawałku (s16le). Szew: ostatnie FADE sekund starej części przechodzi w dźwięk sprzed nowej, a jej pierwsze uderzenie gra już całe."""
    fade, lead, block = round(FADE * RATE), round(LEAD * RATE), RATE * 4
    up = np.sin(np.linspace(0, np.pi / 2, fade, dtype=np.float32))[:, None]
    down = up[::-1]
    total, done = sum(b - a for a, b in parts), 0
    tail = min(round(ENDING * RATE), total // 2) if ending else round(EDGE * RATE) if parts and parts[-1][1] < len(x) else 0
    head = round(EDGE * RATE) if parts and parts[0][0] else 0

    def shaped(chunk: np.ndarray) -> bytes:
        """Łagodny początek i koniec całości."""
        nonlocal done
        at = np.arange(done, done + len(chunk))
        done += len(chunk)
        if (head and at[0] < head) or (tail and done > total - tail):
            level = np.ones(len(chunk), np.float32)
            if head:
                level *= np.clip(at / head, 0, 1)
            if tail:
                left = np.clip((total - 1 - at) / tail, 0, 1)
                level *= left if not ending else np.sin(left * np.pi / 2) ** 2
            chunk = chunk.astype(np.float32) * level[:, None]
        return np.clip(np.rint(chunk), -32768, 32767).astype("<i2").tobytes() if chunk.dtype != np.int16 else chunk.tobytes()

    for i, (a, b) in enumerate(parts):
        begin = a - lead if i and a >= lead + fade else a        # po szwie gramy od chwili sprzed cięcia
        joins = i + 1 < len(parts) and parts[i + 1][0] >= lead + fade and b - begin > lead + fade
        stop = b - lead - fade if joins else b
        for p in range(begin, stop, block):
            yield shaped(np.asarray(x[p:min(p + block, stop)]))
        if joins:
            n = parts[i + 1][0]
            old, new = x[stop:stop + fade].astype(np.float32), x[n - lead - fade:n - lead].astype(np.float32)
            yield shaped(old * down + new * up)


# --- zamówienia: kolejka, limit miejsca i sprzątanie są wspólne z plikami zmienionych tonacji (pitch.PitchService) ---------------

MAX_SOURCE, MAX_TOTAL, MAX_PARTS = 20 * 60, 30 * 60, 60       # s, s, sztuk
SHORTEST = 0.5
VERSION = 1                                                   # podbij przy zmianie składania: gotowe pliki powstaną od nowa
NAME = re.compile(r"(0|-?[1-9]\d?)-([0-9a-f]{16})")
LABEL = "własny układ"


@dataclass(frozen=True)
class Spec:
    parts: tuple[Part, ...]
    ending: bool = False
    semitones: int = 0

    @property
    def digest(self) -> str:
        return hashlib.sha256(json.dumps([VERSION, self.parts, self.ending]).encode()).hexdigest()[:16]

    @property
    def name(self) -> str:
        return f"{self.semitones}-{self.digest}"

    @property
    def label(self) -> str:
        return label_of(self.semitones)


def label_of(semitones: int) -> str:
    return LABEL + (f", {pitch.label(semitones)}" if semitones else "")


def checked(parts: list[tuple[float, float]], duration: float | None) -> tuple[Part, ...]:
    """Części po zaokrągleniu i przycięciu do nagrania; ValueError z powodem dla człowieka."""
    if not duration or duration > MAX_SOURCE:
        raise ValueError(f"Układ można zmienić w utworach do {MAX_SOURCE // 60} minut")
    if not parts:
        raise ValueError("Zostaw przynajmniej jedną część")
    if len(parts) > MAX_PARTS:
        raise ValueError(f"Układ może mieć najwyżej {MAX_PARTS} części")
    out = tuple((round(max(0.0, a), 3), round(min(b, duration), 3)) for a, b in parts)
    if any(b - a < SHORTEST for a, b in out):
        raise ValueError("Każda część musi trwać przynajmniej pół sekundy i mieścić się w utworze")
    if sum(b - a for a, b in out) > MAX_TOTAL:
        raise ValueError(f"Gotowy utwór może trwać najwyżej {MAX_TOTAL // 60} minut")
    return out


def unchanged(spec: Spec, duration: float) -> bool:
    """Części idą po sobie od początku do końca, więc wyszedłby ten sam utwór."""
    at = 0.0
    for a, b in spec.parts:
        if abs(a - at) > 0.05:
            return False
        at = b
    return at > duration - 0.05 and not spec.ending


def command(track: dict, semitones: int, out: Path, rubberband: bool) -> list[str]:
    """Nagranie wchodzi potokiem, a opisy i okładka idą z pliku utworu."""
    ext = pitch.output_ext(track["format"])
    codec = ["-c:a", "flac"] if ext == "flac" else ["-c:a", "libmp3lame", "-b:a", f"{min(320, max(192, track.get('bitrate') or 192))}k"]
    cover = ["-map", "1:v:0", "-c:v", "copy", "-disposition:v:0", "attached_pic"] if pitch._has_video(track["path"]) else []
    tune = ["-af", pitch.audio_filter(semitones, RATE, rubberband)] if semitones else []
    return ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", "-f", "s16le", "-ar", str(RATE), "-ac", str(CHANNELS), "-i", "pipe:0", "-i", track["path"],
            "-map", "0:a:0", *cover, *tune, *codec, "-map_metadata", "1", "-metadata", f"title={track['title']} ({label_of(semitones)})", "-progress", "pipe:1", "-f", ext, str(out)]


def _suffix(digest: str) -> str:
    return f"_arr-{digest}"


def status(service: pitch.PitchService, track: dict, semitones: int, digest: str) -> pitch.Job | None:
    return service.status(track, semitones, _suffix(digest))


def request(service: pitch.PitchService, track: dict, spec: Spec) -> pitch.Job:
    def make(job: pitch.Job, tmp: Path) -> None:
        raw = tmp.with_name(tmp.name.removesuffix(".part") + ".mix")       # po przerwaniu sprząta go PitchService
        try:
            decode(track["path"], raw)
            x = samples(raw)
            parts = seams(x, list(spec.parts))
            if not parts:
                raise pitch.Failed("Te części wypadają poza nagraniem")
            service.run_ffmpeg(job, {"duration": sum(b - a for a, b in parts) / RATE}, command(track, spec.semitones, tmp, service.rubberband), render(x, parts, spec.ending))
        finally:
            raw.unlink(missing_ok=True)

    return service.request(track, spec.semitones, _suffix(spec.digest), None, make)


# --- zapisane układy na koncie -------------------------------------------------------------------------------------------------

NAME_MAX, PER_TRACK, PER_USER = 60, 20, 2000


class Missing(Exception):
    """Ta osoba nie ma takiego układu tego utworu."""


class Full(Exception):
    """Limit zapisanych układów; treść dla użytkownika."""


def _out(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "name": r["name"], "parts": json.loads(r["parts"]), "ending": bool(r["ending"]), "semitones": r["semitones"]}


def of_track(conn: sqlite3.Connection, user_id: int, track_id: int) -> list[dict]:
    return [_out(r) for r in conn.execute("SELECT * FROM arrangements WHERE user_id = ? AND track_id = ? ORDER BY id", (user_id, track_id))]


def _one(conn: sqlite3.Connection, user_id: int, track_id: int, item_id: int) -> dict:
    row = conn.execute("SELECT * FROM arrangements WHERE id = ? AND user_id = ? AND track_id = ?", (item_id, user_id, track_id)).fetchone()
    if row is None:
        raise Missing()
    return _out(row)


def add(conn: sqlite3.Connection, user_id: int, track_id: int, name: str, spec: Spec) -> dict:
    with db.transaction(conn):
        here, total = conn.execute("SELECT COALESCE(SUM(track_id = ?), 0), COUNT(*) FROM arrangements WHERE user_id = ?", (track_id, user_id)).fetchone()
        if here >= PER_TRACK or total >= PER_USER:
            raise Full(f"Możesz zapisać najwyżej {PER_TRACK} układów jednego utworu. Usuń któryś, żeby zapisać nowy." if here >= PER_TRACK else
                       f"Możesz mieć najwyżej {PER_USER} zapisanych układów. Usuń któryś, żeby zapisać nowy.")
        new = conn.execute("INSERT INTO arrangements(user_id, track_id, name, parts, ending, semitones, created_at) VALUES(?, ?, ?, ?, ?, ?, ?)",
                           (user_id, track_id, name, json.dumps(spec.parts), spec.ending, spec.semitones, utcnow())).lastrowid
    return _one(conn, user_id, track_id, new)


def change(conn: sqlite3.Connection, user_id: int, track_id: int, item_id: int, name: str, spec: Spec) -> dict:
    conn.execute("UPDATE arrangements SET name = ?, parts = ?, ending = ?, semitones = ? WHERE id = ? AND user_id = ? AND track_id = ?",
                 (name, json.dumps(spec.parts), spec.ending, spec.semitones, item_id, user_id, track_id))
    return _one(conn, user_id, track_id, item_id)


def remove(conn: sqlite3.Connection, user_id: int, track_id: int, item_id: int) -> None:
    conn.execute("DELETE FROM arrangements WHERE id = ? AND user_id = ? AND track_id = ?", (item_id, user_id, track_id))
