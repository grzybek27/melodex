"""Cały utwór w innym tempie, bez zmiany wysokości dźwięku (albo razem z inną tonacją): plik do odsłuchu i pobrania.

Kontrakt: docs/API.md, „Utwór w innym tempie”. Kolejka, limit miejsca i sprzątanie są wspólne z plikami zmienionych tonacji (pitch.PitchService).
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from . import pitch

MIN_SPEED, MAX_SPEED = 500, 1500       # promile zwykłego tempa
NAME = re.compile(r"(0|-?[1-9]\d?)-(\d{3,4})")
_TIMED = re.compile(r"\[\d{1,3}:\d{2}")


def percent(speed: int) -> str:
    return f"{speed / 10:g}%".replace(".", ",")


def label_of(speed: int, semitones: int) -> str:
    return f"tempo {percent(speed)}" + (f", {pitch.label(semitones)}" if semitones else "")


def audio_filter(speed: int, semitones: int, sample_rate: int | None, rubberband: bool) -> str:
    tempo = f"{speed / 1000:.3f}"
    if rubberband:
        return f"rubberband=tempo={tempo}:pitch={2 ** (semitones / 12):.6f}:pitchq=quality:formant=preserved"
    return ",".join([*([pitch.audio_filter(semitones, sample_rate, False)] if semitones else []), f"atempo={tempo}"])


def timed_lyrics(path: str) -> list[str]:
    """Pola z tekstem, w których są czasy wersów: w nagraniu innej długości mówiłyby nieprawdę."""
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "json", path], capture_output=True, text=True, timeout=20).stdout
        tags = json.loads(out or "{}").get("format", {}).get("tags", {})
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    return [k for k, v in tags.items() if "lyrics" in k.lower() and _TIMED.search(str(v))]


def command(track: dict, speed: int, semitones: int, bpm: float | None, out: Path, rubberband: bool) -> list[str]:
    """`bpm`: pewne tempo utworu; bez niego dawny wpis o tempie znika z pliku, bo już się nie zgadza."""
    ext = pitch.output_ext(track["format"])
    codec = ["-c:a", "flac"] if ext == "flac" else ["-c:a", "libmp3lame", "-b:a", f"{min(320, max(128, track.get('bitrate') or 192))}k"]
    cover = ["-map", "0:v:0", "-c:v", "copy", "-disposition:v:0", "attached_pic"] if pitch._has_video(track["path"]) else []
    tags = {"title": f"{track['title']} ({label_of(speed, semitones)})", "TBPM" if ext == "mp3" else "BPM": str(round(bpm * speed / 1000)) if bpm else "",
            **{k: "" for k in timed_lyrics(track["path"])}}
    return ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", track["path"], "-map", "0:a:0", *cover,
            "-af", audio_filter(speed, semitones, track.get("sample_rate"), rubberband), *codec, "-map_metadata", "0",
            *[x for k, v in tags.items() for x in ("-metadata", f"{k}={v}")], "-progress", "pipe:1", "-f", ext, str(out)]


def _suffix(speed: int) -> str:
    return f"_tempo-{speed}"


def status(service: pitch.PitchService, track: dict, speed: int, semitones: int) -> pitch.Job | None:
    return service.status(track, semitones, _suffix(speed))


def request(service: pitch.PitchService, track: dict, speed: int, semitones: int, bpm: float | None) -> pitch.Job:
    def make(job: pitch.Job, tmp: Path) -> None:
        service.run_ffmpeg(job, {"duration": (track["duration"] or 0) * 1000 / speed}, command(track, speed, semitones, bpm, tmp, service.rubberband))

    return service.request(track, semitones, _suffix(speed), None, make)
