"""Konfiguracja startowa ze zmiennych środowiskowych (/opt/melodex/melodex.env).

Ustawienia zmieniane z UI (foldery biblioteki, interwał skanowania) żyją w bazie —
zmienne środowiskowe są tylko wartościami początkowymi przy pierwszym uruchomieniu.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

VERSION = "1.3.0"

AUDIO_EXTENSIONS = frozenset({".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wav"})

MIME_TYPES = {
    "mp3": "audio/mpeg",
    "flac": "audio/flac",
    "m4a": "audio/mp4",
    "aac": "audio/aac",
    "ogg": "audio/ogg",
    "opus": "audio/ogg",
    "wav": "audio/wav",
}

SKIP_DIRS = frozenset({"System Volume Information", "$RECYCLE.BIN", "@eaDir", "lost+found",
                       "melodex-tonacje", "melodex-kosz"})
# Foldery kosza na powtórki (filetrash.py): ukryty w folderze biblioteki i zwykły w miejscu, które wybrał administrator.
TRASH_DIRS = (".melodex-kosz", "melodex-kosz")

SCAN_INTERVALS = (0, 15, 30, 60, 360, 1440)  # minuty; 0 = wyłączone


@dataclass(frozen=True)
class Settings:
    default_music_dir: Path
    allowed_roots: tuple[Path, ...]
    data_dir: Path
    web_dir: Path
    default_scan_interval: int
    waveform_points: int = 200
    stems_socket: Path = Path("/srv/melodex-stems/stems.sock")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "melodex.db"

    @property
    def cover_cache(self) -> Path:
        return self.data_dir / "cache" / "covers"

    @property
    def cover_edits(self) -> Path:
        """Okładki przesłane przez administratora (edits.py). Nie w cache, bo nie da się ich odtworzyć z plików."""
        return self.data_dir / "covers"

    @property
    def waveform_cache(self) -> Path:
        return self.data_dir / "cache" / "waveforms"

    @property
    def uploads_dir(self) -> Path:
        """Folder na wgrane utwory w kontenerze (uploads.py). Jedyny folder biblioteki, który może leżeć poza `allowed_roots`."""
        return self.data_dir.resolve() / "wgrane"


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def load_settings() -> Settings:
    roots = os.environ.get("MELODEX_ALLOWED_ROOTS", "/music:/mnt:/media")
    interval = _env_int("MELODEX_SCAN_INTERVAL", 60)
    s = Settings(
        default_music_dir=Path(os.environ.get("MELODEX_MUSIC_DIR", "/music")).resolve(),
        allowed_roots=tuple(Path(r).resolve() for r in roots.split(":") if r.strip()),
        data_dir=Path(os.environ.get("MELODEX_DATA_DIR", "/opt/melodex/data")).resolve(),
        web_dir=Path(os.environ.get("MELODEX_WEB_DIR", "/opt/melodex/web")).resolve(),
        default_scan_interval=interval if interval in SCAN_INTERVALS else 60,
        stems_socket=Path(os.environ.get("MELODEX_STEMS_SOCKET", "/srv/melodex-stems/stems.sock")),
    )
    s.cover_cache.mkdir(parents=True, exist_ok=True)
    s.waveform_cache.mkdir(parents=True, exist_ok=True)
    return s


def is_within(path: Path, roots: tuple[Path, ...] | list[Path]) -> bool:
    """Czy `path` (po rozwiązaniu symlinków) leży w którymś z `roots`."""
    try:
        p = path.resolve()
    except OSError:
        return False
    return any(p == r or r in p.parents for r in roots)


def may_be_library(path: Path, settings: Settings) -> bool:
    """Czy z tego folderu wolno zrobić folder biblioteki."""
    return not in_trash(path) and (is_within(path, settings.allowed_roots) or os.path.realpath(path) == str(settings.uploads_dir))


def in_trash(path: Path) -> bool:
    """Czy to folder kosza albo coś w nim: takich plików nie wolno wziąć za muzykę."""
    return any(part in TRASH_DIRS for part in (*path.parts, *Path(os.path.realpath(path)).parts))
