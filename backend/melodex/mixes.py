"""Miks z osobnego wokalu i podkładu: plik miksera w innej tonacji i gotowy miks do pobrania.

Oba powstają z pliku o 4 kanałach z kontenera separacji (0-1 wokal, 2-3 podkład). Kolejka, limit miejsca i sprzątanie
są wspólne z plikami zmienionych tonacji (pitch.PitchService).
"""
from __future__ import annotations

import re
import zlib
from dataclasses import dataclass
from pathlib import Path

from . import pitch, stems

NAME = re.compile(r"(0|-?[1-9]\d?)(?:v(\d{1,3})i(\d{1,3}))?(w)?")
STEP = 5   # procent; drobniejsze kroki tylko mnożyłyby prawie takie same pliki


@dataclass(frozen=True)
class Spec:
    """`levels` None = plik miksera (4 kanały) dla odtwarzacza, inaczej stereo do pobrania: (wokal, podkład) w procentach."""
    semitones: int
    levels: tuple[int, int] | None = None
    levelled: bool = False      # podkład wyrównany (instrumental_level) zamiast oryginalnego

    @property
    def name(self) -> str:
        return f"{self.semitones}" + ("v%di%d" % self.levels if self.levels else "") + "w" * self.levelled

    @property
    def backing(self) -> str:
        return "instrumental_level" if self.levelled else "instrumental"

    @property
    def problem(self) -> str | None:
        if not pitch.MIN_SEMITONES <= self.semitones <= pitch.MAX_SEMITONES:
            return f"Zmiana tonacji musi być w zakresie {pitch.MIN_SEMITONES}…+{pitch.MAX_SEMITONES} półtonów"
        if self.levels is None:
            return None if self.semitones else "Plik w oryginalnej tonacji jest już gotowy"
        if any(v > 100 or v % STEP for v in self.levels):
            return f"Głośność musi być od 0 do 100, co {STEP}"
        if not any(self.levels):
            return "Ustaw głośność wokalu albo podkładu"
        whole = not self.semitones and self.levels == (100, 100) and not self.levelled
        return "To jest cały oryginalny utwór. Zmień głośność albo tonację" if whole else None

    @property
    def label(self) -> str:
        parts = []
        if self.levels:
            v, i = self.levels
            parts.append("bez wokalu" if not v and i == 100 else "sam wokal" if not i and v == 100 else f"wokal {v}%, podkład {i}%")
            if self.levelled and i:
                parts.append("podkład wyrównany")
        if self.semitones:
            parts.append(pitch.label(self.semitones))
        return ", ".join(parts)


def parse(name: str) -> Spec | None:
    m = NAME.fullmatch(name)
    return Spec(int(m[1]), (int(m[2]), int(m[3])) if m[2] else None, bool(m[4])) if m else None


def suffix(spec: Spec, job: dict) -> str:
    """Końcówka nazwy pliku. Ponownie rozdzielony utwór ma inne ścieżki, więc i inną końcówkę."""
    sizes = ",".join(str(job["files"][s]["size"]) for s in ("vocals", spec.backing))
    kind = ("v%di%d" % spec.levels if spec.levels else "mix") + "w" * spec.levelled
    return f"_{kind}-{zlib.crc32(sizes.encode()):08x}"


def extension(spec: Spec, track: dict) -> str:
    return pitch.output_ext(track["format"]) if spec.levels else "flac"


def command(spec: Spec, track: dict, source: Path, out: Path, rubberband: bool) -> list[str]:
    chain = []
    if spec.levels:
        v, i = (n / 100 for n in spec.levels)
        chain.append(f"aformat=sample_fmts=fltp,pan=stereo|c0={v}*c0+{i}*c2|c1={v}*c1+{i}*c3")
    if spec.semitones:
        # channels=together: oba tory zostają zgrane ze sobą co do próbki.
        chain.append(pitch.audio_filter(spec.semitones, track.get("sample_rate"), rubberband) + (":channels=together" if rubberband else ""))
    if spec.levels:
        chain.append("alimiter=limit=0.98:level=disabled")   # podkład bywa podbity pod wokalem, więc suma ścieżek mogłaby trzeszczeć
    head = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", str(source)]
    if not spec.levels:
        return [*head, "-af", ",".join(chain), "-map_metadata", "-1", "-c:a", "flac", "-sample_fmt", "s16", "-compression_level", "3",
                "-progress", "pipe:1", "-f", "flac", str(out)]
    ext = extension(spec, track)
    codec = ["-c:a", "flac", "-sample_fmt", "s16"] if ext == "flac" else ["-c:a", "libmp3lame", "-b:a", f"{min(320, max(192, track.get('bitrate') or 192))}k"]
    cover = ["-map", "1:v:0", "-c:v", "copy", "-disposition:v:0", "attached_pic"] if pitch._has_video(track["path"]) else []
    return [*head, "-i", track["path"], "-map", "0:a:0", *cover, "-af", ",".join(chain), *codec, "-map_metadata", "1",
            "-metadata", f"title={track['title']} ({spec.label})", "-progress", "pipe:1", "-f", ext, str(out)]


def request(service: pitch.PitchService, worker: stems.StemsClient, track: dict, spec: Spec, job: dict) -> pitch.Job:
    key = worker.key(track)

    def render(pending: pitch.Job, tmp: Path) -> None:
        source = tmp.with_name(tmp.name.removesuffix(".part") + ".move")   # po przerwaniu sprząta go PitchService
        try:
            worker.save(key, "mix_level" if spec.levelled else "mix", source)
            service.run_ffmpeg(pending, track, command(spec, track, source, tmp, service.rubberband))
        finally:
            source.unlink(missing_ok=True)

    return service.request(track, spec.semitones, suffix(spec, job), extension(spec, track), render)


def status(service: pitch.PitchService, track: dict, spec: Spec, job: dict) -> pitch.Job | None:
    return service.status(track, spec.semitones, suffix(spec, job), extension(spec, track))
