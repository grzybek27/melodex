# Melodex — kontrakt API (v1)

Wspólna umowa między backendem (FastAPI) a UI (statyczne pliki w `web/`).
UI i API serwowane są z **tego samego originu** (`http://<ip-kontenera>:8080`), więc nie ma CORS,
a Web Audio `AnalyserNode` działa na strumieniu bez ograniczeń.

Wszystkie odpowiedzi JSON w UTF-8. Błędy: `{"detail": "opis"}` + kod HTTP (400/404/409/422/500).

## Obiekt `Track`

```json
{
  "id": 42,
  "title": "Boten Anna",
  "artist": "Basshunter",
  "main_artist": "Basshunter", // główny wykonawca bez „ft./feat./featuring” (np. "2Pac ft. Ice Cube" -> "2Pac"); do linkowania i grupowania
  "album": null,
  "genre": null,
  "year": null,
  "track_no": null,
  "duration": 203.4,          // sekundy (float)
  "bitrate": 320,             // kbps (int) lub null
  "sample_rate": 44100,
  "size": 8137216,            // bajty
  "format": "mp3",
  "has_cover": true,
  "has_lyrics": false,        // czy da się szukać po słowach piosenki; samego tekstu API nie podaje
  "added_at": "2026-12-24T10:00:00Z",
  "plays": 3,
  "downloads": 1,
  "cover_url": "/api/tracks/42/cover",      // null gdy has_cover=false -> UI rysuje placeholder
  "stream_url": "/api/tracks/42/stream",
  "download_url": "/api/tracks/42/download"
}
```

`title`/`artist` są zawsze wypełnione: gdy brak tagów ID3, backend wyciąga je z nazwy pliku
(`"Wykonawca - Tytuł (Official Video).mp3"` -> artist=`Wykonawca`, title=`Tytuł`; dopiski typu
`(Official Video)`, `[HD]`, `www.xxx.pl` są usuwane). Gdy nie da się ustalić wykonawcy: `"Nieznany wykonawca"`.

## Endpointy

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/health` | `{"status":"ok","version":"1.1.0","tracks":621,"with_lyrics":12}` |
| GET | `/api/tracks` | lista z filtrami, patrz niżej |
| GET | `/api/tracks/{id}` | jeden `Track` |
| GET | `/api/tracks/{id}/stream` | audio, obsługuje `Range` (206) — do `<audio>` i przewijania |
| GET | `/api/tracks/{id}/download` | plik jako załącznik, nazwa `Wykonawca - Tytuł.mp3`; zwiększa `downloads` |
| GET | `/api/tracks/{id}/cover?size=300` | `image/jpeg` (size: 64–1000, domyślnie 300); 404 gdy brak okładki |
| GET | `/api/tracks/{id}/waveform` | `{"peaks":[0.0..1.0 × 200], "duration":203.4}` — liczone raz, potem z cache; pierwsze wywołanie może trwać ~1 s |
| POST | `/api/tracks/{id}/play` | zlicza odtworzenie, `204` |
| POST | `/api/download/zip` | body JSON `{"ids":[1,2,3]}` **lub** formularz `application/x-www-form-urlencoded` `ids=1,2,3` (max 200) -> `application/zip` jako załącznik `melodex-<n>-utworow.zip`. Formularz (`<form method=post>`) pozwala przeglądarce zapisywać ZIP strumieniowo na dysk, bez trzymania go w RAM. `422` przy złej liście, `404` gdy któryś utwór nie istnieje |
| GET | `/api/artists` | `{"items":[{"name","track_count","total_duration","cover_track_id"}]}` — **grupowane po `main_artist`** (współprace „ft.” trafiają do głównego wykonawcy; „&”, „x”, „,” nie są dzielone), sort. po nazwie |
| GET | `/api/genres` | `{"items":[{"name","track_count"}]}` |
| GET | `/api/stats` | statystyki biblioteki do wizualizacji, patrz niżej |
| GET | `/api/scan` | `{"running":false,"processed":621,"total":621,"last_scan":"…","added":0,"removed":0,"updated":0,"with_lyrics":12}` |
| POST | `/api/scan` | uruchamia ponowne skanowanie, `202`; `409` gdy już trwa |

### Administracja i ustawienia (wymagają zalogowania administratora)

Hasło administratora ustawia się na stronie przy pierwszym wejściu (`/api/admin/setup`) albo podaje instalatorowi
w `MELODEX_ADMIN_PASSWORD`; ma od 6 do 512 znaków. Logowanie ustawia ciasteczko `melodex_admin` (HttpOnly, SameSite=Strict, 7 dni);
przeglądarka wysyła je sama — UI nie musi przechowywać tokenu. Endpointy oznaczone 🔒 zwracają `401` bez sesji.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/admin/me` | `{"authenticated": true, "setup_required": false}` (bez 🔒); `setup_required` = hasła jeszcze nie ustawiono |
| POST | `/api/admin/setup` | pierwsze hasło: body `{"password":"…"}` -> `204` + ciasteczko; `409` gdy hasło już jest; `422` przy złej długości |
| PUT 🔒 | `/api/admin/password` | body `{"current_password":"…","new_password":"…"}` -> `204` + nowe ciasteczko, pozostałe sesje są wylogowane; `403` przy złym obecnym haśle; `422` przy złej długości; `429` wspólnie z logowaniem |
| POST | `/api/admin/login` | body `{"password":"…"}` -> `204` + ciasteczko; `401` przy złym haśle lub gdy hasła jeszcze nie ustawiono; `429` po 5 błędach/min |
| POST | `/api/admin/logout` | `204` |
| GET 🔒 | `/api/settings` | `{"library_dirs":["/music"],"scan_interval":60,"allowed_roots":["/music","/mnt","/media"]}` |
| PUT 🔒 | `/api/settings` | body `{"library_dirs":[…],"scan_interval":60}` -> nowe ustawienia + automatyczny rescan; `422` gdy folder nie istnieje / poza `allowed_roots` (`detail` mówi który) |
| GET 🔒 | `/api/fs?path=/music` | przeglądarka folderów: `{"path":"/music","parent":null,"dirs":[{"name":"Rock","path":"/music/Rock"}]}`; `path` musi leżeć w `allowed_roots`; bez `path` -> lista `allowed_roots` jako `dirs` |
| POST 🔒 | `/api/scan` | (j.w. — skanowanie teraz wymaga admina) |

`library_dirs` to ścieżki **wewnątrz kontenera**. Foldery z hosta Proxmox trafiają tam jako punkty montowania
(`/music`, `/mnt/…`) — dodaje je instalator / skrypt hosta, nie UI. UI powinno to wyjaśnić krótką notką.

### `GET /api/tracks` — parametry

| Parametr | Domyślnie | Opis |
|---|---|---|
| `q` | — | wyszukiwanie, do 500 znaków; składnia niżej. Prefiksowe i **bez względu na polskie znaki** (`zycie` znajdzie `Życie`) |
| `artist` | — | dokładna nazwa: pasuje do `artist` **lub** `main_artist` — `artist=2Pac` zwróci też „2Pac ft. Ice Cube” |
| `genre` | — | dokładny gatunek |
| `sort` | `title`, z `q`: `relevance` | `relevance` (trafność, wymaga `q`; `order` jej nie zmienia) \| `title` \| `artist` \| `added` \| `duration` \| `plays` \| `downloads` \| `random` |
| `order` | `asc` | `asc` \| `desc` |
| `limit` | `50` | 1–500 |
| `offset` | `0` | paginacja |

Odpowiedź: `{"total": 621, "limit": 50, "offset": 0, "items": [Track, …]}`

#### Składnia `q`

| Zapis | Znaczenie |
|---|---|
| `abba queen` | oba słowa, w dowolnych polach: tytuł, wykonawca, album, gatunek, nazwa pliku, tekst piosenki |
| `"let it be"` | dokładna fraza |
| `-remix`, `-"radio edit"`, `-wykonawca:abba` | bez tego |
| `abba LUB queen` (`OR`) | jedno albo drugie; wielkie litery |
| `tytuł:` `wykonawca:` `album:` `gatunek:` `plik:` `tekst:` | słowo w jednym polu, kilka słów w cudzysłowie (`title` `artist` `album` `genre` `file` `lyrics`) |
| `rok:1999` `rok:1990-1999` `rok:>2005` | zakres; tak samo `czas:<4:00` (`3:30` albo minuty) i `bitrate:>=256` (`year` `time` `bitrate`) |
| `format:flac` | rodzaj pliku, kilka po przecinku |
| `ma:tekst` `ma:okładka` | (`has:lyrics` `has:cover`) |

Każde zapytanie jest poprawne: niezrozumiały filtr jest pomijany z uwagą w `query.notes`, a słowa ponad limit 16 nie liczą się. `q` łączy się z pozostałymi parametrami.
Przy `q` odpowiedź ma dodatkowo:

```json
{
  "query": { "filters": [{ "field": "year", "label": "Rok", "text": "rok:>1990", "negated": false }], "notes": [] },
  "items": [{ "…": "Track", "match": { "field": "lyrics", "snippet": [{ "t": "raz jeszcze ", "hit": false }, { "t": "srebrne", "hit": true }] } }]
}
```

`match` jest tylko wtedy, gdy zapytanie trafiło w tekst piosenki; `snippet` ma najwyżej 12 słów i jest zwykłym tekstem, nie HTML-em.

### `GET /api/stats`

```json
{
  "tracks": 621, "artists": 469, "albums": 12, "genres": 8,  // artists: BEZ grupy „Nieznany wykonawca” (/api/artists ją zawiera, żeby te utwory były osiągalne — stąd 470 vs 469)
  "total_duration": 142000.5, "total_size": 4939212800, "avg_bitrate": 215.3,
  "formats":   [{"name":"mp3","count":621}],
  "bitrates":  [{"name":"≤128","count":239},{"name":"129–192","count":90},{"name":"193–256","count":12},{"name":"257–320","count":217},{"name":">320","count":0},{"name":"nieznany","count":0}], // tylko niepuste przedziały, w tej kolejności
  "durations": [{"name":"<2 min","count":10},{"name":"2–3 min","count":200},{"name":"3–4 min","count":300},{"name":"4–5 min","count":80},{"name":">5 min","count":31}],
  "top_artists":   [{"name":"ItaloBrothers","count":9}],  // po main_artist
  "top_genres":    [{"name":"Dance","count":120}],
  "years":         [{"name":"2010","count":30}],
  "most_played":   [Track, …],   // max 10
  "most_downloaded":[Track, …],  // max 10
  "recently_added":[Track, …]    // max 12
}
```

## Kategorie (sklep) — v1.1

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/categories` | `{"items":[Category, …]}` — tylko niepuste, w kolejności: polecane → kolekcje → gatunki → dekady |
| GET | `/api/tracks?category=<id>` | utwory kategorii; łączy się z `q`, `sort`, `order`, `limit`, `offset`. Bez `sort`/`order` używa domyślnego sortowania kategorii, a z `q` trafności. `422` dla nieznanego id |
| GET | `/api/tracks/{id}` | jak wcześniej + pole `"collection": {"id":"folder:…","name":"Top 100 DJs Chart","track_count":100}` lub `null` (tylko w tym endpoincie — strona produktu „Z tej kolekcji”) |

```json
Category = {
  "id": "remix",                 // stabilne; do URL-a koduj encodeURIComponent (folder:… zawiera „/”)
  "kind": "featured",            // featured | collection | genre | decade
  "name": "Remiksy",
  "description": "Remiksy, bootlegi i nowe wersje znanych utworów",
  "track_count": 109,
  "cover_ids": [12, 40, 7, 99]   // 0–4 id utworów z okładką -> /api/tracks/{id}/cover?size=300 (mozaika na kaflu)
}
```

| id | Nazwa | Reguła | Domyślne sortowanie |
|---|---|---|---|
| `new` | Nowości | 50 ostatnio dodanych | added desc |
| `popular` | Najczęściej pobierane | downloads > 0 | downloads desc |
| `remix` | Remiksy | tytuł: remix, rmx, bootleg, refresh, rework, flip, mashup, vip mix | title asc |
| `extended` | Wersje rozszerzone | tytuł: extended, club mix, original mix, dub mix | title asc |
| `sets` | Sety DJ | czas ≥ 20 min | duration desc |
| `hifi` | Hi-Fi | ≥ 256 kb/s lub FLAC/WAV | title asc |
| `folder:<ścieżka>` | nazwa folderu | podfolder biblioteki z ≥ 3 utworami (korzeń biblioteki się nie liczy) | title asc |
| `genre:<nazwa>` | gatunek | tag gatunku, ≥ 3 utwory, bez „Other/Unknown” | title asc |
| `decade:<rok>` | „Lata 2010.” | tag roku, ≥ 3 utwory | title asc |

## Inne wersje utworu — v1.1

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/tracks/{id}/versions` | `{"items":[Track + "same_artist": bool, …]}`, maks. 24, bez bieżącego utworu; `404` dla nieznanego id |

- Dopasowanie po **rdzeniu tytułu** (`song_key`): bez nawiasów, segmentów wersji („- Extended”), „feat.”, słów typu remix/edit/mix,
  bez wielkości liter i znaków diakrytycznych. „Alone (Jack Wins Remix)” = „Alone”.
- Rdzeń krótszy niż 5 znaków lub ogólny („Intro”, „Outro”, „Interlude”, „Untitled”…) → brak wersji (pusta lista).
- Kolejność: najpierw `same_artist: true` (wersje/remiksy tego samego wykonawcy, porównanie bez wielkości liter),
  potem `false`, czyli inne wykonania **lub inne utwory o tym samym tytule** (np. „Aliens” dwóch różnych artystów).
  UI powinien podpisać tę drugą grupę ostrożnie: „Inne wykonania / ten sam tytuł”.

## Transpozycja (zmiana tonacji) — v1.1

Bez logowania (to funkcja sklepu). Tempo i długość się nie zmieniają (rubberband, formanty zachowane).

| Metoda | Ścieżka | Opis |
|---|---|---|
| POST | `/api/tracks/{id}/pitch` | body `{"semitones": n}`, n ∈ −12…12 bez 0 (UI proponuje −6…6). `200` PitchJob gotowy (z cache), `202` przyjęty/w toku, `422` złe n (w tym 0), `404`, `429` kolejka pełna (4 zadania) |
| GET | `/api/tracks/{id}/pitch` | `{"items":[PitchJob]}`: gotowe i przygotowywane tonacje utworu, od najwyższej, bez nieudanych |
| GET | `/api/tracks/{id}/pitch/{n}` | PitchJob; `404`, gdy nikt nie zlecił tej tonacji (i nie ma jej w cache) |
| GET | `/api/tracks/{id}/pitch/{n}/stream` | audio (Range jak w `/stream`); `409`, gdy jeszcze niegotowe |
| GET | `/api/tracks/{id}/pitch/{n}/download` | `attachment; filename="Wykonawca - Tytuł (+2 półtony).mp3"`, zwiększa `downloads` utworu; `409`, gdy niegotowe |

```json
PitchJob = {
  "semitones": 2,
  "label": "+2 półtony",          // gotowa etykieta PL: „+1 półton”, „−2 półtony”, „+5 półtonów”
  "status": "processing",         // queued | processing | ready | error
  "progress": 0.42,               // 0–1 (dla queued 0)
  "error": null,                  // komunikat PL przy status=error
  "stream_url": null,             // wypełnione dopiero przy ready
  "download_url": null
}
```

- Format wyniku: FLAC/WAV → FLAC (bezstratnie), reszta → MP3 o bitrate źródła (128–320 kb/s); okładka i tagi zachowane.
- Renderowanie: jedno naraz, w tle; czas ≈ **5 s na minutę nagrania** (4 min → ~18 s, set 86 min → ~7,5 min na 2 rdzeniach).
  Pliki > 3 h → `422`. Wyniki zostają na dysku; po przekroczeniu limitu nowe zastępują najdawniej używane (odsłuch i pobranie odnawiają plik).
- UI: po `202` odpytuj GET co 0,5–1 s aż do `ready`/`error`.

### Tonacja utworu

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/tracks/{id}/key` | TrackKey. Zapisany wynik od razu; brakujący jest liczony w tle (`processing`, odpytuj co 1–2 s) |
| PUT 🔒 | `/api/tracks/{id}/key` | body `{"key":{"tonic":9,"mode":"minor"}}`: poprawka administratora dla wszystkich; `{"key":null}` przywraca wynik automatyczny. Zwraca TrackKey; `422` zła tonacja |

```json
TrackKey = {
  "status": "ready",              // ready | processing | error (ponowna próba najwcześniej po godzinie)
  "key": {"tonic": 9, "mode": "minor", "name": "a-moll (Am)"},   // tonika 0–11 od C; mode: major | minor; null, gdy nie ready
  "source": "auto",               // tag (z pliku) | auto (analiza dźwięku) | manual (poprawka administratora)
  "confidence": 0.82,             // szacowana szansa trafienia; UI oznacza wynik poniżej 0,6 jako niepewny. Dla tag i manual zawsze 1
  "alternative": {"tonic": 0, "mode": "major", "name": "C-dur (C)"}   // drugi kandydat, tylko dla auto
}
```

- Nazwa po zmianie o `n` półtonów: tonika `(tonic + n) mod 12`, ten sam tryb. Polskie H = B, polskie B = B♭.
- Z nagrań dłuższych niż 4 min analizowane są 4 minuty ze środka. Jedna analiza naraz, po renderach tonacji.
- `MELODEX_KEY_BACKFILL=1` w `melodex.env` dolicza w tle całą bibliotekę (domyślnie wyłączone).

### Limit i folder plików

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/pitch` | PitchSettings |
| PUT 🔒 | `/api/settings/pitch` | dowolny podzbiór `{"limit_mb":2048,"location":"/mnt/dysk"}` → PitchSettings. `location: null` = folder domyślny. `422` zły limit albo folder (poza `allowed_roots`, nie istnieje, bez prawa zapisu), `409` folder zmieniany w trakcie renderowania lub przenoszenia |

```json
PitchSettings = {
  "limit_mb": 2048, "min_limit_mb": 100, "max_limit_mb": 1048576,
  "location": null,                                  // wybrany folder; pliki trafiają do podfolderu melodex-tonacje
  "path": "/opt/melodex/data/cache/pitch",           // gdzie pliki są zapisywane teraz
  "default_path": "/opt/melodex/data/cache/pitch",
  "files": 14, "used_bytes": 152000000, "free_bytes": 6900000000,
  "moving": false,                                   // trwa przenoszenie do nowego folderu (w tle)
  "warning": null                                    // np. wybrany dysk był niedostępny przy starcie usługi
}
```

`MELODEX_PITCH_CACHE_MB` to tylko wartość początkowa, dopóki limitu nie zmieniono w panelu.

### Czyszczenie statystyk

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/stats` | StatsSettings |
| POST 🔒 | `/api/settings/stats/reset` | body `{"password":"…","plays":true,"downloads":true}` → StatsSettings. Zeruje wybrane liczniki (`plays`, `downloads`) wszystkich utworów i zapisuje kopię do cofnięcia. `403` złe hasło, `422` nic nie wybrano lub złe dane, `429` wspólnie z logowaniem |
| POST 🔒 | `/api/settings/stats/undo` | → StatsSettings. Dodaje liczby z kopii do bieżących i kasuje kopię; bez hasła. `409`, gdy nie ma czego cofnąć |

```json
StatsSettings = {
  "plays": 12, "downloads": 5,        // sumy w całej bibliotece
  "undo": {"at": "2026-12-24T10:00:00Z", "plays": 340, "downloads": 81}   // ostatnie czyszczenie; null, gdy nie ma czego cofnąć
}
```

Kopia jest jedna: kolejne czyszczenie ją zastępuje, chyba że wybrane liczniki są już zerowe (wtedy nic się nie zmienia).
Obejmuje tylko wyczyszczone liczniki, a utwory usunięte z biblioteki z niej znikają.

## Separacja wokal / podkład — v1.2

Działa, gdy jest zainstalowany osobny kontener **Melodex Stems** (`melodex-stems.sh`). Gotowe ścieżki są publiczne;
zlecać może administrator albo każdy (ustawienie `access`).

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/stems` | `{"available":true,"can_order":false,"max_minutes":15}`. `available=false` → UI nie pokazuje sekcji |
| POST | `/api/tracks/{id}/stems` | zleca separację. `200` gotowe z cache, `202` przyjęte/w toku, `401` tylko dla administratora, `422` za długi, `429` kolejka pełna, `503` kontener niedostępny lub model niepobrany, `507` brak miejsca |
| GET | `/api/tracks/{id}/stems` | StemsJob (`status:"none"`, gdy nikt jeszcze nie zlecił); `404` funkcja wyłączona, `503` |
| DELETE 🔒 | `/api/tracks/{id}/stems` | przerywa zadanie lub usuwa gotowy wynik, `204` |
| GET | `/api/tracks/{id}/stems/{vocals\|instrumental}/stream` | audio, Range jak w `/stream`; `404`, gdy niegotowe |
| GET | `/api/tracks/{id}/stems/{vocals\|instrumental}/download` | załącznik „Wykonawca - Tytuł (podkład).flac” (lub `.mp3`), zwiększa `downloads` |

```json
StemsJob = {
  "status": "processing",      // none | queued | processing | ready | error
  "progress": 0.42, "error": null,
  "queue_position": 0,         // 1 = następny w kolejce; 0 = w trakcie / gotowe
  "stems": [                   // puste, dopóki status != ready
    {"id":"vocals","label":"Wokal","size":26000000,"format":"flac","stream_url":"…","download_url":"…"},
    {"id":"instrumental","label":"Podkład","size":26000000,"format":"flac","stream_url":"…","download_url":"…"}]
}
```
Separacja trwa **minuty**, nie sekundy (na 4 rdzeniach ok. 3,5 × długość utworu, czyli ok. 14 min dla 4-minutowego): odpytuj co 3–5 s i nie blokuj strony. Zadanie działa dalej po jej zamknięciu.

### Ustawienia separacji 🔒

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/stems` | StemsSettings |
| PUT 🔒 | `/api/settings/stems` | dowolny podzbiór: `{"enabled":true,"access":"admin","max_minutes":15,"worker":{"threads":0,"output":"flac","cache_mb":8192,"max_queue":4}}` → StemsSettings. `422`, `503` (tylko gdy wysłano `worker`) |
| DELETE 🔒 | `/api/settings/stems/cache` | usuwa wszystkie gotowe ścieżki, `{"removed":3}` |

```json
StemsSettings = {
  "enabled": true, "access": "admin",      // admin | everyone
  "max_minutes": 15,                        // 1–60
  "state": "online",                        // online | offline | not_installed (dla dwóch ostatnich worker=null)
  "worker": {
    "version": "1.0.0",
    "config": {"threads":0,"output":"flac","cache_mb":8192,"max_queue":4},
                                            // threads 0 = wszystkie; output: flac|mp3_320; cache_mb ≥ 512; max_queue 1–50
    "model": {"name":"Mel-Band RoFormer","author":"Kimberley Jensen","license":"MIT","source_url":"https://huggingface.co/KimberleyJSN/melbandroformer","ready":true},
                                            // ready=false: model niepobrany, naprawia go `bash melodex-stems.sh repair`
    "system": {"cpus":4,"memory":{"total":8589934592,"available":8000000000},"disk":{"total":21474836480,"free":18000000000}},
    "jobs": {"active":null,"queued":0,"cache_bytes":0,"cache_items":0}
  }
}
```
Liczbę rdzeni, RAM i dysk samego kontenera zmienia skrypt hosta (`bash melodex-stems.sh`): kontener celowo nie ma władzy nad hostem.
Najstarsze wyniki znikają po przekroczeniu `cache_mb` oraz wtedy, gdy na dysku kontenera zostaje mało wolnego miejsca.
