"""SQLite: schemat, połączenia, ustawienia trzymane w bazie."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, Iterator

from . import search

SCHEMA_VERSION = 8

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

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- v5: liczniki sprzed ostatniego czyszczenia statystyk. Usunięty utwór znika i stąd,
-- więc plik, który wróci pod swoim id, nie dostanie liczników sprzed czyszczenia.
CREATE TABLE IF NOT EXISTS stats_backup (
    track_id   INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    plays      INTEGER NOT NULL,
    downloads  INTEGER NOT NULL,
    at         TEXT NOT NULL
);

-- v6: teksty piosenek. Pusty tekst z source='asr' lub 'manual' znaczy „sprawdzono, brak śpiewu”.
CREATE TABLE IF NOT EXISTS lyrics (
    track_id   INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    text       TEXT NOT NULL,
    lines      TEXT,                      -- JSON [{start, end, text}] albo NULL
    source     TEXT NOT NULL,             -- asr | file | manual (rosnące pierwszeństwo)
    model      TEXT,
    language   TEXT,                      -- kod ISO, np. pl
    updated_at TEXT NOT NULL
);

-- v7: konta, sesje, ulubione i listy (docs/KONTA.md). AUTOINCREMENT: id usuniętego konta lub listy nie wraca do obiegu.
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    email         TEXT NOT NULL UNIQUE,   -- zawsze małymi literami
    name          TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
    can_download  INTEGER NOT NULL DEFAULT 0,
    blocked       INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash TEXT NOT NULL UNIQUE,      -- SHA-256 tokenu z ciasteczka
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at INTEGER NOT NULL           -- sekundy uniksowe
);
CREATE INDEX IF NOT EXISTS ix_sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS password_resets (
    user_id    INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,  -- nowy link unieważnia poprzedni
    token_hash TEXT NOT NULL UNIQUE,
    expires_at INTEGER NOT NULL
);

-- track_id w ulubionych i na listach celowo bez klucza obcego: utwór, który zniknął, ma tam zostać (gone_tracks).
CREATE TABLE IF NOT EXISTS favorites (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    track_id   INTEGER NOT NULL,
    added_at   TEXT NOT NULL,
    UNIQUE (user_id, track_id)
);
CREATE TABLE IF NOT EXISTS lists (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    visibility  TEXT NOT NULL DEFAULT 'private',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_lists_owner ON lists(owner_id);
CREATE TABLE IF NOT EXISTS list_items (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    list_id   INTEGER NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
    track_id  INTEGER NOT NULL,
    added_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    added_at  TEXT NOT NULL,
    UNIQUE (list_id, track_id)
);
CREATE INDEX IF NOT EXISTS ix_list_items_added_by ON list_items(added_by);

-- v7: utwory, których plik zniknął. Wypełnia je wyzwalacz, więc id żadnego usuniętego utworu nie wróci do obiegu,
-- listy pokazują jego tytuł, a plik, który wróci, dostaje z powrotem swoje id.
CREATE TABLE IF NOT EXISTS gone_tracks (
    id          INTEGER PRIMARY KEY,
    path        TEXT NOT NULL,
    title       TEXT NOT NULL,
    artist      TEXT NOT NULL,
    fingerprint TEXT
);

-- v8: współtwórcy list
CREATE TABLE IF NOT EXISTS list_members (
    list_id   INTEGER NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
    user_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    joined_at TEXT NOT NULL,
    PRIMARY KEY (list_id, user_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_list_members_user ON list_members(user_id);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    # check_same_thread=False: FastAPI otwiera połączenie w zależności w innym wątku puli niż wykonuje
    # endpoint. Bezpieczne, bo każde żądanie ma WŁASNE połączenie używane sekwencyjnie (nigdy współbieżnie).
    # Wykryte testem obciążeniowym (tests/e2e.sh): 55/66 żądań -> 500 ProgrammingError.
    conn = sqlite3.connect(db_path, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    # WAL ustawia init() (zapisuje się w pliku bazy), limit oczekiwania daje timeout.
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA mmap_size=268435456")  # wiersze tysięcy trafień bez osobnych odczytów z dysku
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
    if "has_lyrics" not in cols:  # v6: kopia informacji z tabeli lyrics, dla list i filtrów
        conn.execute("ALTER TABLE tracks ADD COLUMN has_lyrics INTEGER NOT NULL DEFAULT 0")
    if "lyrics_sig" not in cols:  # v6: stan plików .lrc/.txt przy ostatnim odczycie; NULL = jeszcze nie czytano
        conn.execute("ALTER TABLE tracks ADD COLUMN lyrics_sig TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_tracks_has_lyrics ON tracks(has_lyrics) WHERE has_lyrics = 1")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_tracks_sort_title ON tracks(sort_title)")
    if "fingerprint" not in cols:  # v7: rozmiar i skrót fragmentów pliku; po nim skaner poznaje przeniesiony plik
        conn.execute("ALTER TABLE tracks ADD COLUMN fingerprint TEXT")
    conn.execute("CREATE TRIGGER IF NOT EXISTS tr_tracks_gone AFTER DELETE ON tracks BEGIN "
                 "INSERT OR REPLACE INTO gone_tracks(id, path, title, artist, fingerprint) "
                 "VALUES(OLD.id, OLD.path, OLD.title, OLD.artist, OLD.fingerprint); END")
    if "file_genre" not in cols:  # v8: `genre` to gatunek obowiązujący, czyli nav_genre (z Navidrome), a bez niego file_genre (z pliku)
        conn.execute("ALTER TABLE tracks ADD COLUMN file_genre TEXT")
        conn.execute("ALTER TABLE tracks ADD COLUMN nav_genre TEXT")
        conn.execute("UPDATE tracks SET file_genre = genre")
    if "share_token" not in {r["name"] for r in conn.execute("PRAGMA table_info(lists)")}:  # v8: linki do listy, NULL = nie ma
        conn.execute("ALTER TABLE lists ADD COLUMN share_token TEXT")
        conn.execute("ALTER TABLE lists ADD COLUMN invite_token TEXT")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_lists_share ON lists(share_token) WHERE share_token IS NOT NULL")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_lists_invite ON lists(invite_token) WHERE invite_token IS NOT NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_lists_public ON lists(updated_at) WHERE visibility = 'public'")
    if "position" not in {r["name"] for r in conn.execute("PRAGMA table_info(list_items)")}:  # v8: kolejność ustalona przez użytkownika
        conn.execute("ALTER TABLE list_items ADD COLUMN position INTEGER NOT NULL DEFAULT 0")
        conn.execute("UPDATE list_items SET position = id")


def init(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(db_path)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        with suppress(OSError):  # skróty haseł i dane logowania do Navidrome; pliki -wal i -shm dziedziczą te prawa
            db_path.chmod(0o600)
        conn.executescript(SCHEMA)
        with transaction(conn):  # usługa i melodex-cli mogą wystartować razem
            _migrate(conn)
            if conn.execute("PRAGMA user_version").fetchone()[0] < 6:
                search.rebuild(conn)  # nowy układ indeksu: gatunek, teksty, krótkie prefiksy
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
