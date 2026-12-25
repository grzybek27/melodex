"""SQLite: schemat, połączenia, ustawienia trzymane w bazie."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = 5

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
    id           INTEGER PRIMARY KEY,
    path         TEXT NOT NULL UNIQUE,      -- ścieżka absolutna wewnątrz kontenera
    mtime        REAL NOT NULL,
    size         INTEGER NOT NULL,
    title        TEXT NOT NULL,
    artist       TEXT NOT NULL,
    album        TEXT,
    genre        TEXT,
    year         INTEGER,
    track_no     INTEGER,
    duration     REAL,
    bitrate      INTEGER,
    sample_rate  INTEGER,
    format       TEXT NOT NULL,
    has_cover    INTEGER NOT NULL DEFAULT 0,
    sort_title   TEXT NOT NULL,
    sort_artist  TEXT NOT NULL,
    added_at     TEXT NOT NULL,
    plays        INTEGER NOT NULL DEFAULT 0,
    downloads    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_tracks_artist ON tracks(artist);
CREATE INDEX IF NOT EXISTS ix_tracks_genre ON tracks(genre);
CREATE INDEX IF NOT EXISTS ix_tracks_added ON tracks(added_at);

-- Indeks pełnotekstowy na tekście już „złożonym” (fold): bez polskich znaków, małe litery.
CREATE VIRTUAL TABLE IF NOT EXISTS tracks_fts USING fts5(
    title, artist, album, filename, tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- v5: liczniki sprzed ostatniego czyszczenia statystyk. Usunięty utwór znika i stąd,
-- więc nowy utwór z tym samym (ponownie nadanym) id nie dostanie cudzych liczników.
CREATE TABLE IF NOT EXISTS stats_backup (
    track_id   INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    plays      INTEGER NOT NULL,
    downloads  INTEGER NOT NULL,
    at         TEXT NOT NULL
);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    # check_same_thread=False: FastAPI otwiera połączenie w zależności w innym wątku puli niż wykonuje
    # endpoint. Bezpieczne, bo każde żądanie ma WŁASNE połączenie używane sekwencyjnie (nigdy współbieżnie).
    # Wykryte testem obciążeniowym (tests/e2e.sh): 55/66 żądań -> 500 ProgrammingError.
    conn = sqlite3.connect(db_path, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    from .categories import register_functions  # regexp() dla reguł kategorii
    register_functions(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Migracje przyrostowe — tylko ADD COLUMN, nigdy nie tracimy danych ani liczników."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(tracks)")}
    if "main_artist" not in cols:  # v2: główny wykonawca (bez „ft./feat.”) do grupowania
        conn.execute("ALTER TABLE tracks ADD COLUMN main_artist TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_tracks_main_artist ON tracks(main_artist)")
    if "folder" not in cols:  # v3: folder nadrzędny — kategorie „kolekcje”
        conn.execute("ALTER TABLE tracks ADD COLUMN folder TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_tracks_folder ON tracks(folder)")
    if "song_key" not in cols:  # v4: rdzeń tytułu — „inne wersje tego utworu”
        conn.execute("ALTER TABLE tracks ADD COLUMN song_key TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_tracks_song_key ON tracks(song_key)")


def init(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(db_path)) as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")


@contextmanager
def closing(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def get_setting(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value)),
    )
