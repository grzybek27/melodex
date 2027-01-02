"""SQLite: schemat, połączenia, ustawienia trzymane w bazie."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, Iterator

from . import content_rules, search

SCHEMA_VERSION = 53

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

-- v21: statystyki w czasie (trends.py), liczniki całego sklepu bez śladu, czyje to odsłuchy. day to RRRR-MM-DD w strefie serwera,
-- a track_id nie ma klucza obcego: usunięty utwór zostaje w statystykach. demos to część plays.
CREATE TABLE IF NOT EXISTS daily_tracks (
    day        TEXT NOT NULL,
    track_id   INTEGER NOT NULL,
    plays      INTEGER NOT NULL DEFAULT 0,
    demos      INTEGER NOT NULL DEFAULT 0,
    downloads  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, track_id)
) WITHOUT ROWID;
-- Wiersz jest dla każdego dnia, w którym zbieraliśmy dane, także bez ruchu. Brak wiersza = brak danych.
CREATE TABLE IF NOT EXISTS daily_totals (
    day             TEXT PRIMARY KEY,
    new_accounts    INTEGER NOT NULL DEFAULT 0,
    active_accounts INTEGER NOT NULL DEFAULT 0
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS daily_tracks_backup (   -- para do stats_backup
    day        TEXT NOT NULL,
    track_id   INTEGER NOT NULL,
    plays      INTEGER NOT NULL,
    demos      INTEGER NOT NULL,
    downloads  INTEGER NOT NULL,
    PRIMARY KEY (day, track_id)
) WITHOUT ROWID;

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

-- v9: panel użytkownika i społeczność. track_id bez klucza obcego z tego samego powodu co w ulubionych.
CREATE TABLE IF NOT EXISTS avatars (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    data    BLOB NOT NULL                 -- WebP; wersja do adresu jest w users.avatar
);
CREATE TABLE IF NOT EXISTS history (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    track_id INTEGER NOT NULL,
    kind     TEXT NOT NULL CHECK (kind IN ('play', 'download')),
    at       TEXT NOT NULL,
    seconds  REAL NOT NULL DEFAULT 0      -- ile z tego odtworzenia wysłuchano
);
CREATE INDEX IF NOT EXISTS ix_history_user ON history(user_id, id);
CREATE INDEX IF NOT EXISTS ix_history_track ON history(user_id, track_id, id);
-- v22: personalizacja (prefs.py). Wiersz bez wyborów = zachęta już zamknięta
CREATE TABLE IF NOT EXISTS user_prefs (
    user_id    INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    sections   TEXT,                       -- JSON [{id, on}], NULL = układ sklepu
    genres     TEXT NOT NULL DEFAULT '[]', -- JSON [nazwa]
    tiles      TEXT NOT NULL DEFAULT 'normal' CHECK (tiles IN ('small', 'normal', 'large')),
    start      TEXT NOT NULL DEFAULT 'home',
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS inbox (           -- v24: powiadomienia pod dzwonkiem (inbox.py)
    id      INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind    TEXT NOT NULL,
    key     TEXT,                         -- to samo zdarzenie tylko raz; NULL = bez pilnowania
    data    TEXT NOT NULL,                -- JSON
    at      TEXT NOT NULL,
    read    INTEGER NOT NULL DEFAULT 0,
    gone    INTEGER NOT NULL DEFAULT 0,   -- usunięte przez odbiorcę; zostaje ślad z kluczem
    UNIQUE (user_id, key)
);
CREATE TABLE IF NOT EXISTS inbox_prefs (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    off     TEXT NOT NULL                 -- JSON [rodzaj], których ta osoba nie chce
);
CREATE TABLE IF NOT EXISTS digest_subs (     -- v24: e-mail z nowościami (digest.py)
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    every   TEXT CHECK (every IN ('week', 'month')),  -- NULL = wypisany; wiersz zostaje, żeby stare linki działały
    token   TEXT NOT NULL UNIQUE,         -- pozwala wyłącznie się wypisać
    slot    TEXT NOT NULL,                -- termin ostatniej wysyłki, którą ta osoba ma za sobą (czas serwera)
    since   TEXT NOT NULL                 -- utwory dodane później są dla tej osoby nowe
);
CREATE TABLE IF NOT EXISTS follows (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    artist  TEXT NOT NULL,                -- główny wykonawca, jak w GET /api/artists
    since   TEXT NOT NULL,
    seen    TEXT NOT NULL,
    PRIMARY KEY (user_id, artist)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS user_keys (
    user_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    track_id  INTEGER NOT NULL,
    semitones INTEGER NOT NULL,
    PRIMARY KEY (user_id, track_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ratings (
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    track_id INTEGER NOT NULL,
    value    INTEGER NOT NULL CHECK (value BETWEEN 1 AND 5),
    PRIMARY KEY (user_id, track_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_ratings_track ON ratings(track_id, value);
CREATE TABLE IF NOT EXISTS comments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    track_id   INTEGER,
    list_id    INTEGER REFERENCES lists(id) ON DELETE CASCADE,
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK ((track_id IS NULL) <> (list_id IS NULL))
);
CREATE INDEX IF NOT EXISTS ix_comments_track ON comments(track_id, id);
CREATE INDEX IF NOT EXISTS ix_comments_list ON comments(list_id, id);
CREATE INDEX IF NOT EXISTS ix_comments_user ON comments(user_id);
CREATE TABLE IF NOT EXISTS comment_reports (
    comment_id INTEGER NOT NULL REFERENCES comments(id) ON DELETE CASCADE,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (comment_id, user_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_comment_reports_user ON comment_reports(user_id);

-- v10: utwory o podobnym brzmieniu według Navidrome (sonic.py), zapamiętane odpowiedzi
CREATE TABLE IF NOT EXISTS requests (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    artist     TEXT NOT NULL,
    key        TEXT NOT NULL UNIQUE,
    status     TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'talks', 'added', 'rejected')),
    track_id   INTEGER,
    reply      TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS request_votes (
    request_id INTEGER NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    note       TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (request_id, user_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_request_votes_user ON request_votes(user_id);
CREATE TABLE IF NOT EXISTS sonic_similar (
    track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    matches  TEXT NOT NULL,               -- JSON [[id w Navidrome, podobieństwo 0-1]], najbliższe pierwsze
    at       TEXT NOT NULL
);

-- v13: co administratorzy zrobili z kontami (users.py). Nazwy jako tekst, żeby wpis przeżył usunięcie konta; bez adresów e-mail i IP.
CREATE TABLE IF NOT EXISTS account_log (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    at     TEXT NOT NULL,
    actor  TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL
);

-- v16: pliki zaliczone do limitu pobrań (access.py); wpisy starsze niż limit miesięczny znikają przy następnym pobraniu
CREATE TABLE IF NOT EXISTS download_log (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item    TEXT NOT NULL,                -- track:5 | pitch:5:-2 | stem:5:vocals
    at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_download_log_user ON download_log(user_id, at);

-- v20: grupy kont (groups.py); zasady grupy są przepisane do kolumn `users` jej członków
CREATE TABLE IF NOT EXISTS account_groups (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL,
    note         TEXT NOT NULL DEFAULT '',     -- widzi ją tylko administrator
    can_download INTEGER NOT NULL DEFAULT 0,
    access_until TEXT,                         -- wspólny ostatni dzień albo NULL
    days         INTEGER,                      -- zamiast niego: ile dni od przypisania konta
    dl_limit     INTEGER,
    dl_period    TEXT,
    visible      INTEGER NOT NULL DEFAULT 0    -- czy członek widzi nazwę grupy
);

-- v26: paczki utworów (packs.py). track_id bez klucza obcego z tego samego powodu co na listach.
CREATE TABLE IF NOT EXISTS packs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    cover       TEXT,                          -- nazwa okładki jak w edits.store_cover(), NULL = mozaika z utworów
    visible     INTEGER NOT NULL DEFAULT 0,    -- 0 = szkic, widzi go tylko administrator
    position    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pack_items (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    pack_id  INTEGER NOT NULL REFERENCES packs(id) ON DELETE CASCADE,
    track_id INTEGER NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    UNIQUE (pack_id, track_id)
);

-- v27: własne podstrony sklepu (pages.py), np. regulamin. `body` to tekst z prostym formatowaniem, nigdy HTML.
CREATE TABLE IF NOT EXISTS pages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    slug       TEXT NOT NULL UNIQUE,
    title      TEXT NOT NULL,
    body       TEXT NOT NULL DEFAULT '',
    visible    INTEGER NOT NULL DEFAULT 0,
    footer     INTEGER NOT NULL DEFAULT 1,     -- link w stopce
    signup     INTEGER NOT NULL DEFAULT 0,     -- link przy zakładaniu konta
    position   INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

-- v43: zgody na regulamin (consents.py). Wersje i zgody zostają po usunięciu strony, bo są dowodem, na co ktoś się zgodził.
CREATE TABLE IF NOT EXISTS page_versions (
    page_id    INTEGER NOT NULL,
    version    INTEGER NOT NULL,
    title      TEXT NOT NULL,
    body       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (page_id, version)
);
CREATE TABLE IF NOT EXISTS consents (
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    page_id    INTEGER NOT NULL,
    version    INTEGER NOT NULL,
    title      TEXT NOT NULL,
    at         TEXT NOT NULL,
    PRIMARY KEY (user_id, page_id, version)
);
CREATE INDEX IF NOT EXISTS ix_consents_page ON consents(page_id, version);

-- v28: prośby o pełny dostęp (jedna na konto) i kody dostępu (joining.py)
CREATE TABLE IF NOT EXISTS access_requests (
    user_id    INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    status     TEXT NOT NULL,             -- open | granted | declined
    note       TEXT NOT NULL,
    answer     TEXT NOT NULL,
    created_at TEXT NOT NULL,
    decided_at TEXT
);
CREATE TABLE IF NOT EXISTS access_codes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT NOT NULL,
    key         TEXT NOT NULL UNIQUE,     -- bez odstępów i myślników, wielkimi literami
    note        TEXT NOT NULL,
    group_id    INTEGER REFERENCES account_groups(id) ON DELETE CASCADE,
    days        INTEGER,                  -- bez grupy: ile dni dostępu, NULL = bez końca
    dl_limit    INTEGER,
    dl_period   TEXT,
    max_uses    INTEGER,                  -- NULL = bez ograniczeń
    valid_until TEXT,
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS access_code_uses (
    code_id INTEGER NOT NULL REFERENCES access_codes(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    at      TEXT NOT NULL,
    PRIMARY KEY (code_id, user_id)
) WITHOUT ROWID;

-- v14: opisy poprawione przez administratora (edits.py), tylko pola naprawdę zmienione. track_id bez klucza obcego: utwór,
-- który zniknął i wrócił, odzyskuje poprawki razem ze swoim id. value i file_value bez typu, bo rok jest liczbą.
CREATE TABLE IF NOT EXISTS track_edits (
    track_id   INTEGER NOT NULL,
    field      TEXT NOT NULL,             -- title | artist | album | year | genre | cover
    value,                                -- NULL = celowo puste; dla cover nazwa pliku w katalogu covers
    file_value,                           -- wartość z pliku; dla cover 0/1, dla genre NULL (jest w nav_genre i file_genre)
    at         TEXT NOT NULL,
    PRIMARY KEY (track_id, field)
) WITHOUT ROWID;

-- v15: jakie treści są w tekście (content.py). Wynik obowiązujący jest w tracks.content; bity opisuje content_rules.KINDS.
CREATE TABLE IF NOT EXISTS track_content (
    track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    version  INTEGER NOT NULL,            -- content_rules.RULES_VERSION; 0 = do ponownego sprawdzenia
    found    INTEGER NOT NULL,            -- wynik automatyczny; -1 = język, którego słownik nie zna
    at       TEXT NOT NULL
);
-- Poprawka administratora zawsze wygrywa. Bez klucza obcego z tego samego powodu co track_edits.
CREATE TABLE IF NOT EXISTS content_manual (
    track_id INTEGER PRIMARY KEY,
    kinds    INTEGER NOT NULL,
    at       TEXT NOT NULL
);

-- v19: tempo w uderzeniach na minutę (bpm.py). Wynik obowiązujący jest w tracks.bpm.
CREATE TABLE IF NOT EXISTS track_bpm (
    track_id   INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    mtime      REAL NOT NULL,             -- plik, z którego pochodzi wynik
    version    INTEGER NOT NULL,          -- bpm.ANALYSIS_VERSION
    value      REAL,                      -- NULL = brak wyraźnego rytmu
    confidence REAL NOT NULL,             -- część odstępów między uderzeniami zgodna z wynikiem
    at         TEXT NOT NULL
);
-- Poprawka administratora zawsze wygrywa. Bez klucza obcego z tego samego powodu co track_edits.
CREATE TABLE IF NOT EXISTS bpm_manual (
    track_id INTEGER PRIMARY KEY,
    value    REAL NOT NULL,
    at       TEXT NOT NULL
);
-- v29: wersja z wyciszonymi słowami (clean.py). Czasy słów leżą osobno, bo tekst z pliku ma pierwszeństwo i nic go nie zmienia.
-- mark jak w asr_jobs: czasy i poprawki dotyczą tylko tego nagrania, z którego powstały.
CREATE TABLE IF NOT EXISTS track_words (
    track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    mark     TEXT NOT NULL,
    lines    TEXT NOT NULL,               -- JSON [[[początek, koniec, słowo], …], …]: linijki, a w nich słowa
    at       TEXT NOT NULL
);
-- Miejsca poprawione przez administratora. Bez klucza obcego z tego samego powodu co track_edits.
CREATE TABLE IF NOT EXISTS clean_edits (
    track_id INTEGER PRIMARY KEY,
    mark     TEXT NOT NULL,
    places   TEXT NOT NULL,               -- JSON {add, skip: [[początek, koniec, rodzaj]], done: [[rodzaj, linijka]]}
    at       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS clean_jobs (
    track_id    INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,            -- nazwa miksu (mixes.Spec.name)
    asked_words INTEGER NOT NULL DEFAULT 0,
    asked_stems INTEGER NOT NULL DEFAULT 0,
    error       TEXT,
    PRIMARY KEY (track_id, name)
) WITHOUT ROWID;

-- v31: rozmowy klientów z obsługą (support.py) i wiadomości administratora do klientów (broadcasts.py)
CREATE TABLE IF NOT EXISTS support_threads (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    subject    TEXT NOT NULL,
    track_id   INTEGER,                   -- bez klucza obcego: utwór może zniknąć i wrócić z tym samym id
    track      TEXT,                      -- jego opis z chwili pisania
    closed     INTEGER NOT NULL DEFAULT 0,
    waiting    INTEGER NOT NULL DEFAULT 1, -- ostatni pisał klient
    news       INTEGER NOT NULL DEFAULT 0, -- obsługa odpisała, a klient jeszcze tego nie widział
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_support_threads_user ON support_threads(user_id);
CREATE TABLE IF NOT EXISTS support_messages (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id INTEGER NOT NULL REFERENCES support_threads(id) ON DELETE CASCADE,
    staff     INTEGER NOT NULL,           -- 1 = obsługa, 0 = klient
    text      TEXT NOT NULL,
    at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_support_messages_thread ON support_messages(thread_id);
CREATE TABLE IF NOT EXISTS broadcasts (   -- u odbiorców leżą w inbox pod kluczem broadcast:<id>
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    title        TEXT NOT NULL,
    text         TEXT NOT NULL,
    link         TEXT NOT NULL,           -- '' = bez linku
    audience     TEXT,                    -- nazwa grupy z chwili wysłania, NULL = wszyscy
    count        INTEGER NOT NULL,        -- do ilu osób poszła
    sent_at      TEXT NOT NULL,
    withdrawn_at TEXT
);

-- v32: wyszukiwania bez wyników (missing.py); celowo bez konta, adresu i godziny
CREATE TABLE IF NOT EXISTS missing_searches (
    phrase TEXT NOT NULL,                 -- małe litery, pojedyncze odstępy
    day    TEXT NOT NULL,                 -- RRRR-MM-DD w strefie serwera
    count  INTEGER NOT NULL,
    PRIMARY KEY (phrase, day)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_missing_searches_day ON missing_searches(day);

-- v33: utwory wgrane przez stronę (uploads.py); tylko ich pliki administrator może z niej skasować
CREATE TABLE IF NOT EXISTS uploads (
    track_id INTEGER PRIMARY KEY,         -- bez klucza obcego: plik, który zniknie i wróci, zachowuje swoje id
    at       TEXT NOT NULL
);

-- v33: kosz na usunięte listy (list_trash.py). Usuniętej listy nie ma w `lists`, a `data` trzyma wszystko, z czego da się ją odtworzyć.
CREATE TABLE IF NOT EXISTS deleted_lists (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    track_count INTEGER NOT NULL,
    shared      INTEGER NOT NULL,         -- miała współtwórców
    live        INTEGER NOT NULL,         -- sama się uzupełniała
    size        INTEGER NOT NULL,         -- bajty migawki razem z komentarzami, do limitu konta
    deleted_at  TEXT NOT NULL,
    data        TEXT NOT NULL             -- JSON: wiersze z lists, list_items i list_members
);
CREATE INDEX IF NOT EXISTS ix_deleted_lists_owner ON deleted_lists(owner_id);
CREATE INDEX IF NOT EXISTS ix_deleted_lists_at ON deleted_lists(deleted_at);
CREATE TABLE IF NOT EXISTS deleted_list_comments (   -- osobno, żeby usunięcie konta zabrało jego komentarze także z cudzego kosza
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    trash_id INTEGER NOT NULL REFERENCES deleted_lists(id) ON DELETE CASCADE,
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    data     TEXT NOT NULL                -- JSON: wiersz z comments i kto go zgłosił
);
CREATE INDEX IF NOT EXISTS ix_deleted_list_comments_trash ON deleted_list_comments(trash_id);
CREATE INDEX IF NOT EXISTS ix_deleted_list_comments_user ON deleted_list_comments(user_id);

-- v33: obserwowane gatunki, dekady, kolekcje i wyszukiwania (watches.py)
CREATE TABLE IF NOT EXISTS watches (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    q             TEXT NOT NULL,          -- '' = cała kategoria
    category      TEXT NOT NULL,          -- '' = cały katalog; nie NULL, bo UNIQUE nie widziałoby powtórzeń
    category_name TEXT NOT NULL,          -- nazwa z chwili zapisu: kolekcji, która zniknęła, nie da się już nazwać
    since         TEXT NOT NULL,
    seen          TEXT NOT NULL,          -- utwory dodane później są dla tej osoby nowe
    state         TEXT NOT NULL DEFAULT '',  -- stan biblioteki, dla którego policzono dwie następne kolumny
    fresh         INTEGER NOT NULL DEFAULT 0,
    newest        TEXT,
    UNIQUE (user_id, q, category)
);

-- v34: utwory ukryte przed słuchaczami (visibility.py). track_id bez klucza obcego: plik, który na chwilę zniknął, wraca ukryty.
CREATE TABLE IF NOT EXISTS hidden_tracks (
    track_id INTEGER PRIMARY KEY,
    until    TEXT,                        -- chwila premiery (UTC); NULL = dopóki administrator sam nie pokaże
    fresh    INTEGER NOT NULL DEFAULT 0,  -- słuchacze jeszcze go nie widzieli, więc po pokazaniu jest nowością; 1 = czeka na decyzję administratora, 2 = już ją podjął
    at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_hidden_tracks_until ON hidden_tracks(until) WHERE until IS NOT NULL;
-- Zawsze pusta. U słuchacza zasłania ją widok z numerami ukrytych (visibility.only_visible). Tabela, bo kopii bazy z widokiem nie da się przywrócić (backup.py).
CREATE TABLE IF NOT EXISTS unseen (track_id INTEGER PRIMARY KEY);

-- v35: Tonacja do mojego głosu (voice.py). Wysokości to numery MIDI, 60 = C4.
-- Skala bez klucza obcego: gdy utwór zniknie i wróci, wokalu, z którego powstała, może już nie być w kontenerze.
CREATE TABLE IF NOT EXISTS track_voice (
    track_id INTEGER PRIMARY KEY,
    mark     TEXT NOT NULL,               -- nagranie, z którego pochodzi wynik: tracks.fingerprint albo size:<bajty>
    version  INTEGER NOT NULL,            -- voice.VERSION
    made     REAL NOT NULL,               -- kiedy powstał zmierzony wokal: po rozdzieleniu od nowa liczymy jeszcze raz
    low      REAL,                        -- skrajne dźwięki melodii; NULL = nikt nie śpiewa wyraźnej melodii
    high     REAL,
    at       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS user_voice (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    low     INTEGER NOT NULL,
    high    INTEGER NOT NULL,
    at      TEXT NOT NULL
);

-- v36: scalone utwory (merges.py) i wykonawcy połączeni ręcznie (artists.py). Bez kluczy obcych: plik, który zniknie i wróci, dalej jest scalony.
CREATE TABLE IF NOT EXISTS track_merges (
    track_id INTEGER PRIMARY KEY,         -- kopia, której nie widać w sklepie
    into_id  INTEGER NOT NULL,            -- utwór, który zostaje
    moved    TEXT NOT NULL,               -- JSON: co przeszło z kopii, żeby dało się to oddać
    at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_track_merges_into ON track_merges(into_id);
CREATE TABLE IF NOT EXISTS artist_merges (
    key     TEXT PRIMARY KEY,             -- text.fold(nazwa), której już nie używamy
    name    TEXT NOT NULL,
    into_key TEXT NOT NULL,
    into_name TEXT NOT NULL,
    follows TEXT NOT NULL,                -- JSON [[konto, since, seen, czy obserwowało już drugą nazwę]]
    at      TEXT NOT NULL
);

-- v37: pomyłki w utworach zgłoszone przez klientów (reports.py)
CREATE TABLE IF NOT EXISTS track_reports (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id   INTEGER NOT NULL,          -- bez klucza obcego: utwór może zniknąć i wrócić z tym samym id
    track      TEXT NOT NULL,             -- jego opis z chwili zgłoszenia
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL,             -- reports.KINDS
    at_sec     REAL,                      -- miejsce w utworze albo NULL
    note       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    done_at    TEXT                       -- NULL = czeka na administratora
);
CREATE INDEX IF NOT EXISTS ix_track_reports_track ON track_reports(track_id);
CREATE INDEX IF NOT EXISTS ix_track_reports_user ON track_reports(user_id);

-- v39: uderzenia całego utworu dla metronomu (metronome.py)
CREATE TABLE IF NOT EXISTS track_beats (
    track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    mtime    REAL NOT NULL,               -- plik, z którego pochodzi wynik
    version  INTEGER NOT NULL,            -- metronome.VERSION
    beats    TEXT NOT NULL,               -- JSON [[sekunda, miejsce w takcie], …]
    even     REAL NOT NULL,               -- jaka część uderzeń idzie równo
    sure     REAL NOT NULL,               -- o ile początki taktów odstają od reszty uderzeń
    at       TEXT NOT NULL
);

-- v40: własne etykiety sklepu (labels.py). Bez klucza do utworów: plik, który wróci po skanie, odzyskuje swoje etykiety.
CREATE TABLE IF NOT EXISTS labels (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name     TEXT NOT NULL,
    key      TEXT NOT NULL UNIQUE,        -- nazwa po fold: „Kolęda” i „koleda” to jedna etykieta
    position INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS track_labels (
    label_id INTEGER NOT NULL REFERENCES labels(id) ON DELETE CASCADE,
    track_id INTEGER NOT NULL,
    PRIMARY KEY (label_id, track_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_track_labels_track ON track_labels(track_id);

-- v41: utwory tylko dla grup kont (visibility.py). Bez kluczy obcych: plik, który na chwilę zniknął, wraca tak samo ograniczony, a usuwanie grupy załatwia visibility.group_gone.
CREATE TABLE IF NOT EXISTS track_groups (
    track_id INTEGER NOT NULL,
    group_id INTEGER NOT NULL,
    fresh    INTEGER NOT NULL DEFAULT 0,  -- 1 = pozostali słuchacze jeszcze go nie znali, więc po pokazaniu wszystkim jest nowością
    at       TEXT NOT NULL,
    PRIMARY KEY (track_id, group_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_track_groups_group ON track_groups(group_id);

-- v44: odrzucone propozycje porządków w opisach (tidy.py). Inna propozycja dla tego samego utworu znowu się pokaże.
CREATE TABLE IF NOT EXISTS tidy_skips (
    track_id INTEGER NOT NULL,
    artist   TEXT NOT NULL,
    title    TEXT NOT NULL,
    PRIMARY KEY (track_id, artist, title)
) WITHOUT ROWID;

-- v46: zapisane fragmenty (loops.py). track_id bez klucza obcego: utwór, który zniknął, może wrócić.
CREATE TABLE IF NOT EXISTS loops (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    track_id   INTEGER NOT NULL,
    name       TEXT NOT NULL,
    start_sec  REAL NOT NULL,
    end_sec    REAL NOT NULL,
    tempo      INTEGER NOT NULL,          -- procent
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_loops_user ON loops(user_id, track_id);
CREATE INDEX IF NOT EXISTS ix_loops_track ON loops(track_id);

-- v47: zapisane własne układy utworów (arrange.py). track_id bez klucza obcego, jak w loops.
CREATE TABLE IF NOT EXISTS arrangements (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    track_id   INTEGER NOT NULL,
    name       TEXT NOT NULL,
    parts      TEXT NOT NULL,             -- [[od, do], …] w sekundach oryginału
    ending     INTEGER NOT NULL DEFAULT 0,
    semitones  INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_arrangements_user ON arrangements(user_id, track_id);
CREATE INDEX IF NOT EXISTS ix_arrangements_track ON arrangements(track_id);

-- v48: brzmienie utworu policzone przez sieć (genres.py): z niego układają się podpowiedzi gatunku.
CREATE TABLE IF NOT EXISTS track_sounds (
    track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    mtime    REAL NOT NULL,             -- plik, z którego pochodzi wynik
    version  INTEGER NOT NULL,          -- genres.ANALYSIS_VERSION
    sound    BLOB,                      -- 640 liczb float16; NULL = nagranie bez dźwięku
    families BLOB,                      -- ocena rodzin gatunków, 16 liczb float16
    at       TEXT NOT NULL
);
-- Utwory, dla których administrator nie chce podpowiedzi.
CREATE TABLE IF NOT EXISTS genre_skips (
    track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE
);

-- v49: podział na głosy (duets.py). Klucz jak w user_keys, track_id bez klucza obcego.
CREATE TABLE IF NOT EXISTS duets (
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    track_id   INTEGER NOT NULL,
    names      TEXT NOT NULL,             -- JSON [pierwsza osoba, druga osoba], '' = bez imienia
    parts      TEXT NOT NULL,             -- JSON [[wers, 0 nikt | 1 | 2 | 3 razem], …]
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, track_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_duets_track ON duets(track_id);
-- v49: dziennik zmian (journal.py); zmiany na kontach są dalej w account_log
CREATE TABLE IF NOT EXISTS journal (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    at     TEXT NOT NULL,
    actor  TEXT NOT NULL,                 -- nazwa z chwili zmiany
    helper INTEGER NOT NULL DEFAULT 0,
    area   TEXT NOT NULL,
    text   TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT ''
);
-- v49: linki do pełnych utworów dla osób bez konta (track_links.py)
CREATE TABLE IF NOT EXISTS track_links (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    token      TEXT NOT NULL UNIQUE,
    track_id   INTEGER NOT NULL,
    note       TEXT NOT NULL DEFAULT '',  -- dla administratora: dla kogo
    until      TEXT NOT NULL,             -- ostatni dzień, liczony w całości
    plays_max  INTEGER,                   -- NULL = bez limitu
    plays      INTEGER NOT NULL DEFAULT 0,
    last_at    TEXT,
    created_at TEXT NOT NULL,
    author     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_track_links_track ON track_links(track_id);
-- v49: konta używane naraz na wielu urządzeniach (sharing.py); same liczby, bez adresów
CREATE TABLE IF NOT EXISTS account_sharing (
    user_id     INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    since       TEXT NOT NULL,
    last_at     TEXT NOT NULL,
    devices     INTEGER NOT NULL,         -- najwięcej naraz
    addresses   INTEGER NOT NULL,
    days        INTEGER NOT NULL,         -- w ilu dniach to zauważono
    quiet_until TEXT                      -- administrator uznał, że jest w porządku
);
-- v50: zapisy poprawek w plikach z muzyką (filewrites.py). track_id bez klucza obcego: plik może zniknąć i wrócić.
CREATE TABLE IF NOT EXISTS file_writes (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id INTEGER NOT NULL,
    path     TEXT NOT NULL,
    at       TEXT NOT NULL,
    state    TEXT NOT NULL,                -- writing | done | undoing; „writing” i „undoing” po nagłym wyłączeniu rozstrzyga settle()
    title    TEXT NOT NULL,                -- opis z chwili zapisu, do listy
    artist   TEXT NOT NULL,
    fields   TEXT NOT NULL,                -- JSON {pole: [było, jest]}
    temp     TEXT,                         -- plik roboczy obok utworu, dopóki zapis trwa
    old_mark TEXT NOT NULL,                -- scanner.fingerprint() pliku przed zapisem i po nim
    new_mark TEXT,
    kept     TEXT,                         -- nazwa pliku z tym, co zapis zastąpił; NULL = cofnąć się już nie da
    bytes    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_file_writes_track ON file_writes(track_id, id);
-- v50: pliki przeniesione do kosza (filetrash.py)
CREATE TABLE IF NOT EXISTS file_trash (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id INTEGER NOT NULL,
    kind     TEXT NOT NULL,                -- copy = scalona kopia | track = utwór usunięty ze sklepu | swap = plik zastąpiony lepszym (fileswap.py)
    into_id  INTEGER,                      -- utwór, który został w sklepie; przy swap ten sam, przy track NULL
    path     TEXT NOT NULL,                -- gdzie plik leżał
    file     TEXT NOT NULL,                -- gdzie leży teraz
    title    TEXT NOT NULL,
    artist   TEXT NOT NULL,
    size     INTEGER NOT NULL,
    at       TEXT NOT NULL,
    state    TEXT NOT NULL,                -- moving | trashed | restoring | deleting
    known    TEXT NOT NULL                 -- JSON: stan utworu do przywrócenia (Trash.remember)
);
-- v53: zmienione nazwy plików (filenames.py). track_id bez klucza obcego: plik może zniknąć i wrócić.
CREATE TABLE IF NOT EXISTS file_renames (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id INTEGER NOT NULL,
    old      TEXT NOT NULL,                -- pełne ścieżki; folder jest zawsze ten sam
    new      TEXT NOT NULL,
    texts    TEXT NOT NULL,                -- JSON [[dawna nazwa, nowa nazwa]]: pliki .lrc i .txt, które idą razem z utworem
    title    TEXT NOT NULL,
    artist   TEXT NOT NULL,
    at       TEXT NOT NULL,
    state    TEXT NOT NULL                 -- moving | texts | done | undoing | untexts
);
CREATE INDEX IF NOT EXISTS ix_file_renames_track ON file_renames(track_id);
-- v51: braki, których administrator nie chce uzupełniać (gaps.py). Bez klucza obcego: plik, który zniknął, może wrócić.
CREATE TABLE IF NOT EXISTS gap_skips (
    track_id INTEGER NOT NULL,
    kind     TEXT NOT NULL,               -- gaps.KINDS
    PRIMARY KEY (track_id, kind)
) WITHOUT ROWID;
-- v51: „to nie pomyłka” w porządku w albumach (albums.py); mark to skrót tego, co administrator widział, więc po zmianie pytamy od nowa
CREATE TABLE IF NOT EXISTS album_skips (
    mark TEXT PRIMARY KEY
) WITHOUT ROWID;
-- v51: pomniejszone okładki do porównywania w albumach
CREATE TABLE IF NOT EXISTS cover_marks (
    track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    version  TEXT NOT NULL,               -- albums.version(): zmienia się razem z okładką
    mark     BLOB                         -- NULL = obrazu nie da się odczytać
);

-- v52: decyzje z „Podobnych nagrań” i „Fałszywej jakości” (sound.py). Bez kluczy obcych: plik, który zniknie i wróci, nie wraca na listę.
CREATE TABLE IF NOT EXISTS sound_skips (
    kind TEXT NOT NULL,                   -- similar: to różne nagrania | fake: plik jest dobry
    a    INTEGER NOT NULL,                -- utwór; przy similar ten o niższym numerze
    b    INTEGER NOT NULL,                -- similar: drugi utwór | fake: rozmiar ocenionego pliku, żeby podmieniony sprawdzić jeszcze raz
    at   TEXT NOT NULL,
    PRIMARY KEY (kind, a, b)
) WITHOUT ROWID;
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
    # v50: po zapisie poprawek w pliku mtime, size i fingerprint dalej mówią, z którego nagrania są policzone wyniki, a disk_* opisują plik na dysku.
    # NULL = plik jest taki jak nagranie. Kto porównuje z dyskiem, czyta disk_*; kto szuka gotowych wyników, tamte.
    _add_columns(conn, "tracks", {"disk_mtime": "REAL", "disk_size": "INTEGER", "disk_mark": "TEXT"})
    conn.execute("DROP TRIGGER IF EXISTS tr_tracks_gone")
    conn.execute("CREATE TRIGGER tr_tracks_gone AFTER DELETE ON tracks BEGIN "
                 "INSERT OR REPLACE INTO gone_tracks(id, path, title, artist, fingerprint) "
                 "VALUES(OLD.id, OLD.path, OLD.title, OLD.artist, COALESCE(OLD.disk_mark, OLD.fingerprint)); END")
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
    _migrate_v9(conn)
    if "last_active" not in {r["name"] for r in conn.execute("PRAGMA table_info(users)")}:  # v13: NULL = nikt się jeszcze nie zalogował
        conn.execute("ALTER TABLE users ADD COLUMN last_active TEXT")
        # Dotąd każde konto zaczynało się od zalogowania, więc bez żywej sesji ostatnia pewna data to założenie konta.
        conn.execute("UPDATE users SET last_active = COALESCE((SELECT MAX(COALESCE(s.last_seen, s.created_at)) FROM sessions s "
                     "WHERE s.user_id = users.id), created_at)")
    if "cover_edit" not in cols:  # v14: nazwa okładki przesłanej przez administratora, kopia z track_edits
        conn.execute("ALTER TABLE tracks ADD COLUMN cover_edit TEXT")
    if "content" not in cols:  # v15: NULL = niesprawdzony, -1 = nieobsługiwany język, 0 = nic nie znaleziono, inaczej bity rodzajów
        conn.execute("ALTER TABLE tracks ADD COLUMN content INTEGER")
    # Inny tekst: stary wynik przestaje obowiązywać od razu, kimkolwiek jest zapisujący. Poprawka administratora zostaje.
    manual = f"(SELECT kinds | {content_rules.MANUAL} FROM content_manual WHERE track_id = {{row}})"
    for name, event, row in (("changed", "UPDATE OF text ON lyrics WHEN NEW.text IS NOT OLD.text", "NEW.track_id"), ("deleted", "DELETE ON lyrics", "OLD.track_id")):
        conn.execute(f"CREATE TRIGGER IF NOT EXISTS tr_content_{name} AFTER {event} BEGIN DELETE FROM track_content WHERE track_id = {row}; "
                     f"UPDATE tracks SET content = {manual.format(row=row)} WHERE id = {row}; END")
    conn.execute("CREATE TRIGGER IF NOT EXISTS tr_content_back AFTER INSERT ON tracks WHEN EXISTS (SELECT 1 FROM content_manual WHERE track_id = NEW.id) "
                 f"BEGIN UPDATE tracks SET content = {manual.format(row='NEW.id')} WHERE id = NEW.id; END")
    if "note" not in {r["name"] for r in conn.execute("PRAGMA table_info(list_items)")}:  # v18: lista na występ (stage.py)
        conn.execute("ALTER TABLE list_items ADD COLUMN note TEXT")
        conn.execute("ALTER TABLE list_items ADD COLUMN semitones INTEGER")  # NULL = „Moja tonacja” oglądającego albo oryginał
    _add_columns(conn, "tracks", {"bpm": "REAL", "bpm_state": "INTEGER"})  # v19: tempo; stan 0 niepewne, 1 pewne, 2 od administratora
    conn.execute("CREATE TRIGGER IF NOT EXISTS tr_bpm_back AFTER INSERT ON tracks WHEN EXISTS (SELECT 1 FROM bpm_manual WHERE track_id = NEW.id) "
                 "BEGIN UPDATE tracks SET bpm = (SELECT value FROM bpm_manual WHERE track_id = NEW.id), bpm_state = 2 WHERE id = NEW.id; END")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_tracks_bpm ON tracks(bpm)")  # v33: „Co pasuje do tego utworu” (pairing.py)
    if "own_artist" not in cols:  # v23: pisownia wykonawcy sprzed scalenia (artists.py), NULL = taka sama
        conn.execute("ALTER TABLE tracks ADD COLUMN own_artist TEXT")
    _add_columns(conn, "users", {"access_until": "TEXT",      # v16: ostatni dzień pełnego dostępu (RRRR-MM-DD), NULL = bez końca
                                 "dl_limit": "INTEGER",       # ile plików wolno pobrać w okresie, NULL = bez limitu
                                 "dl_period": "TEXT"})        # day | month
    _add_columns(conn, "users", {"clean": "INTEGER NOT NULL DEFAULT 0"})   # v29: „Odtwarzaj bez wulgaryzmów”
    _add_columns(conn, "account_log", {"detail": "TEXT"})     # v16: np. „do 31.12.2026”
    _add_columns(conn, "users", {"group_id": "INTEGER REFERENCES account_groups(id) ON DELETE SET NULL",  # v20
                                 "group_since": "TEXT"})      # dzień przypisania do grupy
    _add_columns(conn, "lists", {"rule": "TEXT"})             # v25: warunki listy, która sama się uzupełnia (JSON), NULL = zwykła lista
    _add_columns(conn, "requests", {"spotify_id": "TEXT",     # v30: link do utworu w Spotify (spotify.py)
                                    "spotify_title": "TEXT",  # tytuł, który podało Spotify
                                    "spotify_state": "TEXT"})  # ok | unknown (nie odpowiedziało) | missing (nie ma takiego utworu)
    _add_columns(conn, "users", {"helper": "INTEGER NOT NULL DEFAULT 0"})          # v33: pomocnik (helpers.py); rola zostaje 'user'
    _add_columns(conn, "support_messages", {"author_id": "INTEGER", "author": "TEXT"})  # v33: kto z obsługi napisał; NULL = klient albo wpis sprzed v33
    _add_columns(conn, "pages", {"consent": "INTEGER NOT NULL DEFAULT 0",    # v43: wymaga zgody (consents.py)
                                 "version": "INTEGER NOT NULL DEFAULT 0",    # numer ostatniej treści; 0 = zgoda nie była jeszcze wymagana
                                 "required": "INTEGER NOT NULL DEFAULT 0"})  # od której wersji zgoda jest ważna
    conn.execute("CREATE INDEX IF NOT EXISTS ix_users_group ON users(group_id) WHERE group_id IS NOT NULL")
    _add_columns(conn, "track_edits", {"written": "INTEGER NOT NULL DEFAULT 0"})   # v50: poprawka jest już w pliku
    _add_columns(conn, "lyrics", {"written": "TEXT"})     # v50: tekst jest już w pliku; skrót tego, co skaner z niego odczytał


def _add_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    present = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
    for name, kind in columns.items():
        if name not in present:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")


# Średnia z poprawką: trzy umowne głosy po 3,5, żeby jedna piątka nie wyprzedzała utworu z wieloma dobrymi ocenami.
RATING = ("UPDATE tracks SET (rating_count, rating_avg, rating_score) = (SELECT COUNT(*), AVG(value), "
           "CASE WHEN COUNT(*) > 0 THEN (SUM(value) + 10.5) / (COUNT(*) + 3) END FROM ratings WHERE track_id = {id}) WHERE id = {id}")


def _migrate_v9(conn: sqlite3.Connection) -> None:
    for table, columns in {
        "users": {"avatar": "TEXT", "history_on": "INTEGER NOT NULL DEFAULT 1"},
        "sessions": {"user_agent": "TEXT", "ip": "TEXT", "last_seen": "TEXT", "preview": "TEXT"},  # v42: podgląd jako klient (preview.py), NULL = nie trwa
        "tracks": {"rating_count": "INTEGER NOT NULL DEFAULT 0", "rating_avg": "REAL", "rating_score": "REAL",  # liczą wyzwalacze
                   "nav_id": "TEXT"},  # v10: id tego utworu w Navidrome
        "request_votes": {"news": "INTEGER NOT NULL DEFAULT 0"},  # v12: administrator odpowiedział, a osoba jeszcze tego nie widziała
    }.items():
        _add_columns(conn, table, columns)
    conn.execute("CREATE INDEX IF NOT EXISTS ix_tracks_nav_id ON tracks(nav_id) WHERE nav_id IS NOT NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_tracks_rated ON tracks(rating_count) WHERE rating_count > 0")
    # Usunięcie konta kasuje oceny kaskadą, a ta też uruchamia wyzwalacze. Utwór, który wrócił po skanie, odzyskuje swoje oceny.
    for name, event, track in (("insert", "INSERT ON ratings", "NEW.track_id"), ("update", "UPDATE ON ratings", "NEW.track_id"),
                               ("delete", "DELETE ON ratings", "OLD.track_id"), ("back", "INSERT ON tracks", "NEW.id")):
        conn.execute(f"CREATE TRIGGER IF NOT EXISTS tr_ratings_{name} AFTER {event} BEGIN {RATING.format(id=track)}; END")


def init(db_path: Path) -> None:
    from . import artists  # korzysta z tego modułu pośrednio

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
            artists.unify(conn)  # zaraz po aktualizacji i po przywróceniu kopii, bez czekania na skan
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
