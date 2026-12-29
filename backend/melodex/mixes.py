"""Miks z osobnego wokalu i podkładu: plik miksera w innej tonacji i gotowy miks do pobrania.

Z miksu można też wyciszyć wokal w wybranych chwilach (`spans`, wyznacza je clean.py); podkład gra wtedy bez zmian.
Oba powstają z pliku o 4 kanałach z kontenera separacji (0-1 wokal, 2-3 podkład). Kolejka, limit miejsca i sprzątanie
są wspólne z plikami zmienionych tonacji (pitch.PitchService).
"""
from __future__ import annotations

import math
import re
import zlib
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from . import content_rules, pitch, stems

NAME = re.compile(r"(0|-?[1-9]\d?)(?:v(\d{1,3})i(\d{1,3}))?(w)?(?:c([1-9]\d{0,2}))?")
MUTED = re.compile(r"_(?:v\d+i\d+|mix)w?c\d+-")     # plik z wyciszeniami po końcówce nazwy z suffix()
PREPARED = re.compile(r"(\d+)_(-?\d+)_\+0_v100i100(c\d+-[0-9a-f]{8})\.")     # cały utwór z wyciszeniami: (utwór, mtime, muted())
STEP = 5   # procent; drobniejsze kroki tylko mnożyłyby prawie takie same pliki
RATE = 44100         # ścieżki z separacji mają zawsze tyle
FADE = 0.03          # s; tyle trwa ściszenie i powrót wokalu, żeby nic nie trzasnęło
SMOOTH = 0.25        # s; to samo przy włączonym wygładzaniu (clean_smooth): śpiew cichnie i wraca łagodnie
KIND_NAMES = {"vulgar": "wulgaryzmy", "sex": "seks", "violence": "przemoc", "drugs": "narkotyki", "alcohol": "alkohol", "hate": "nienawiść", "selfharm": "samobójstwo"}


@dataclass(frozen=True)
class Spec:
    """`levels` None = plik miksera (4 kanały) dla odtwarzacza, inaczej stereo do pobrania: (wokal, podkład) w procentach."""
    semitones: int
    levels: tuple[int, int] | None = None
    clean: int = 0                                  # rodzaje treści do wyciszenia, bity z content_rules
    spans: tuple[tuple[float, float], ...] = ()     # kiedy wokal milczy, w sekundach
    levelled: bool = False                          # podkład wyrównany (instrumental_level) zamiast oryginalnego
    fade: float = FADE                              # ile trwa ściszenie przed wyciszeniem i powrót po nim

    @property
    def name(self) -> str:
        return f"{self.semitones}" + ("v%di%d" % self.levels if self.levels else "") + "w" * self.levelled + (f"c{self.clean}" if self.clean else "")

    @property
    def backing(self) -> str:
        return "instrumental_level" if self.levelled else "instrumental"

    @property
    def problem(self) -> str | None:
        if not pitch.MIN_SEMITONES <= self.semitones <= pitch.MAX_SEMITONES:
            return f"Zmiana tonacji musi być w zakresie {pitch.MIN_SEMITONES}…+{pitch.MAX_SEMITONES} półtonów"
        if self.clean > content_rules.ALL:
            return "Nie ma takiego rodzaju treści"
        if self.levels is None:
            return None if self.semitones or self.clean else "Plik w oryginalnej tonacji jest już gotowy"
        if any(v > 100 or v % STEP for v in self.levels):
            return f"Głośność musi być od 0 do 100, co {STEP}"
        if not any(self.levels):
            return "Ustaw głośność wokalu albo podkładu"
        whole = not self.semitones and self.levels == (100, 100) and not self.levelled and not self.clean
        return "To jest cały oryginalny utwór. Zmień głośność albo tonację" if whole else None

    @property
    def label(self) -> str:
        parts = []
        if self.levels and not (self.clean and self.levels == (100, 100)):
            v, i = self.levels
            parts.append("bez wokalu" if not v and i == 100 else "sam wokal" if not i and v == 100 else f"wokal {v}%, podkład {i}%")
            if self.levelled and i:
                parts.append("podkład wyrównany")
        if self.semitones:
            parts.append(pitch.label(self.semitones))
        if self.clean:      # nigdy „czysta”: automat mógł coś przeoczyć
            names = [KIND_NAMES[k] for k, bit in content_rules.BITS.items() if self.clean & bit]
            parts.append(f"wyciszone: {', '.join(names)}" if len(names) < 4 else "wyciszone niepożądane treści")
        return ", ".join(parts)


def parse(name: str) -> Spec | None:
    m = NAME.fullmatch(name)
    return Spec(int(m[1]), (int(m[2]), int(m[3])) if m[2] else None, int(m[5] or 0), levelled=bool(m[4])) if m else None


def version(spec: Spec) -> str:
    """Odcisk listy wyciszeń: inny tekst, słownik albo poprawka administratora daje nowy plik."""
    return f"{zlib.crc32(repr((1, spec.fade, spec.spans)).encode()):08x}"


def muted(spec: Spec) -> str:
    """Które rodzaje i które miejsca milkną w pliku."""
    return f"c{spec.clean}-{version(spec)}"


def suffix(spec: Spec, job: dict | None) -> str:
    """Końcówka nazwy pliku. Ponownie rozdzielony utwór ma inne ścieżki, więc i inną końcówkę.
    Plik z wyciszeniami nie zależy od ścieżek: ma działać także wtedy, gdy kontener separacji już je usunął albo jest wyłączony."""
    kind = ("v%di%d" % spec.levels if spec.levels else "mix") + "w" * spec.levelled
    if spec.clean:
        return f"_{kind}{muted(spec)}"
    # Ścieżki MP3 z dwóch modeli mają ten sam rozmiar, więc liczy się też czas ich powstania. Starszy kontener go nie podaje.
    made = ",".join([*(str(job["files"][s]["size"]) for s in ("vocals", spec.backing)), *([str(job["created"])] if job.get("created") else [])])
    return f"_{kind}-{zlib.crc32(made.encode()):08x}"


def extension(spec: Spec, track: dict) -> str:
    return pitch.output_ext(track["format"]) if spec.levels else "flac"


def gain(spans: tuple[tuple[float, float], ...], fade: float = FADE) -> Iterator[bytes]:
    """Głośność wokalu próbka po próbce (mono, f32le), bez końca: ffmpeg czyta ją z potoku tak długo, jak trwa nagranie.
    Dzięki temu kilkaset wyciszeń nie wydłuża polecenia, a brzegi są gładkie i dokładne.
    W przerwie krótszej niż dwa brzegi wokal wraca tylko częściowo i od razu znów cichnie, bez skoku głośności."""
    n = round(fade * RATE)
    down = array("f", (0.5 + 0.5 * math.cos(math.pi * (i + 1) / (n + 1)) for i in range(n)))
    up, block = array("f", reversed(down)), 1 << 16
    ones, zeros = array("f", [1.0]) * block, array("f", [0.0]) * block

    def flat(samples: array, count: int) -> Iterator[bytes]:
        while count > 0:
            yield samples[:min(count, block)].tobytes()
            count -= block

    at = None       # koniec poprzedniego wyciszenia
    for a, b in spans:
        start, end = round(a * RATE), round(b * RATE)
        if at is None:
            yield from flat(ones, start - n)
            yield down[max(0, n - start):].tobytes()
        else:
            rise = min(n, (start - at) // 2)
            fall = min(n, start - at - rise)
            yield up[:rise].tobytes()
            yield from flat(ones, start - at - rise - fall)
            yield down[n - fall:].tobytes()
        yield from flat(zeros, end - start)
        at = end
    if at is not None:
        yield up.tobytes()
    while True:
        yield ones.tobytes()


def command(spec: Spec, track: dict, source: Path, out: Path, rubberband: bool, cut: tuple[float, float] | None = None, mixed: bool = False) -> list[str]:
    """`cut` (początek, długość): bezstratny wycinek bez metadanych i okładki, zamiast całego pliku.
    `mixed`: źródło to ta sama wersja w oryginalnej tonacji, więc zostaje sama zmiana tonacji."""
    chain, spans = [], () if mixed else spec.spans
    if spec.levels and not mixed:
        v, i = (n / 100 for n in spec.levels)
        chain.append(f"aformat=sample_fmts=fltp,pan=stereo|c0={v}*c0+{i}*c2|c1={v}*c1+{i}*c3")
    if spec.semitones:
        # channels=together: oba tory zostają zgrane ze sobą co do próbki.
        chain.append(pitch.audio_filter(spec.semitones, RATE, rubberband) + (":channels=together" if rubberband else ""))
    if spec.levels:
        chain.append("alimiter=limit=0.98:level=disabled:latency=1")    # podkład bywa podbity, więc suma mogłaby trzeszczeć; latency=1 oddaje 5 ms, o które limiter spóźnia dźwięk
    head = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", *(["-ss", f"{cut[0]:.3f}", "-t", f"{cut[1]:.3f}"] if cut else []), "-i", str(source)]

    def sound(index: int) -> list[str]:
        """Filtry, a przy wyciszeniach także wejście `index` z głośnością wokalu."""
        if not spans:
            return ["-af", ",".join(chain)]
        # Mnożymy sam wokal i składamy z powrotem ten sam układ 4 kanałów. channelmap tylko go nazywa, bez mieszania.
        muted = (f"[0:a]aformat=sample_fmts=fltp,asplit=2[a][b];[a]pan=stereo|c0=c0|c1=c1[v];[b]pan=stereo|c0=c2|c1=c3[i];"
                 f"[{index}:a]pan=stereo|c0=c0|c1=c0[g];[v][g]amultiply[q];[q][i]amerge=inputs=2,channelmap=map=0|1|2|3:channel_layout=quad")
        return ["-f", "f32le", "-ar", str(RATE), "-ac", "1", "-i", "pipe:0", "-filter_complex", ",".join([muted, *chain]) + "[out]"]

    if cut or not spec.levels:
        return [*head, *sound(1), *(["-map", "[out]"] if spans else []), "-map_metadata", "-1", "-c:a", "flac", "-sample_fmt", "s16", "-compression_level", "3",
                "-progress", "pipe:1", "-f", "flac", str(out)]
    ext = extension(spec, track)
    codec = ["-c:a", "flac", "-sample_fmt", "s16"] if ext == "flac" else ["-c:a", "libmp3lame", "-b:a", f"{min(320, max(192, track.get('bitrate') or 192))}k"]
    cover = ["-map", "1:v:0", "-c:v", "copy", "-disposition:v:0", "attached_pic"] if pitch._has_video(track["path"]) else []
    return [*head, "-i", track["path"], *sound(2), "-map", "[out]" if spans else "0:a:0", *cover, *codec, "-map_metadata", "1",
            "-metadata", f"title={track['title']} ({spec.label})", "-progress", "pipe:1", "-f", ext, str(out)]


def fragment(worker: stems.StemsClient, track: dict, spans: tuple[tuple[float, float], ...], start: float, seconds: float, out: Path, fade: float = FADE) -> None:
    """Sam fragment utworu z wyciszeniami `spans` (czasy całego utworu), dla dema. Plik z całymi ścieżkami istnieje tylko na czas cięcia."""
    spec = Spec(0, (100, 100), spans=tuple((max(0.0, a - start), b - start) for a, b in spans), fade=fade)
    source = out.with_suffix(".mix.part")
    try:
        worker.save(worker.key(track), "mix", source)
        pitch.PitchService.run_ffmpeg(pitch.Job(out.name, track["id"], 0, out), {"duration": seconds},
                                      command(spec, track, source, out, False, (start, seconds)), gain(spec.spans, spec.fade) if spec.spans else None)
    finally:
        source.unlink(missing_ok=True)


def request(service: pitch.PitchService, worker: stems.StemsClient, track: dict, spec: Spec, job: dict | None, base: Path | None = None) -> pitch.Job:
    """`base`: ta sama wersja w oryginalnej tonacji, na wypadek gdyby kontener nie miał już ścieżek."""
    key = worker.key(track)

    def render(pending: pitch.Job, tmp: Path) -> None:
        source = tmp.with_name(tmp.name.removesuffix(".part") + ".mix")    # po przerwaniu sprząta go PitchService
        try:
            mixed = False
            try:
                worker.save(key, "mix_level" if spec.levelled else "mix", source)
            except (stems.WorkerError, stems.Offline):
                if not base:
                    raise
                mixed = True
            service.run_ffmpeg(pending, track, command(spec, track, base if mixed else source, tmp, service.rubberband, mixed=mixed), gain(spec.spans, spec.fade) if spec.spans and not mixed else None)
        except stems.WorkerError as exc:
            raise pitch.Failed(exc.detail) from exc
        except stems.Offline as exc:
            raise pitch.Failed("Kontener separacji jest niedostępny") from exc
        finally:
            source.unlink(missing_ok=True)

    return service.request(track, spec.semitones, suffix(spec, job), extension(spec, track), render)


def status(service: pitch.PitchService, track: dict, spec: Spec, job: dict | None) -> pitch.Job | None:
    return service.status(track, spec.semitones, suffix(spec, job), extension(spec, track))
