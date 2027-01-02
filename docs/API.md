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
  "cover_url": "/api/tracks/42/cover?v=1766570400",  // `v` zmienia się razem z okładką; null gdy has_cover=false -> UI rysuje placeholder
  "stream_url": "/api/tracks/42/stream",
  "download_url": "/api/tracks/42/download",
  "demo": { "start": 62.4, "duration": 30, "source": "lyrics" },  // fragment demo; null = jeszcze nieprzygotowany; source: manual | lyrics | audio
  "rating": { "average": 4.67, "count": 3 },  // null bez ocen
  "content": { "checked": true, "kinds": ["vulgar"], "source": "auto" },  // kontrowersyjne treści w tekście (niżej, „Oznaczanie treści”); pola nie ma, gdy administrator wyłączył oznaczanie
  "bpm": { "value": 124.0, "sure": true, "source": "auto" },  // tempo (niżej, „Tempo utworu”); null = jeszcze nie wiadomo albo brak wyraźnego rytmu; pola nie ma, gdy funkcja jest wyłączona
  "hidden": { "premiere": "2027-01-05T17:00:00Z", "waiting": false }  // tylko przy utworze ukrytym przed słuchaczami, czyli widzi to wyłącznie administrator (niżej, „Ukrywanie i premiery”)
}
```

`title`/`artist` są zawsze wypełnione: gdy brak tagów ID3, backend wyciąga je z nazwy pliku
(`"Wykonawca - Tytuł (Official Video).mp3"` -> artist=`Wykonawca`, title=`Tytuł`; dopiski typu
`(Official Video)`, `[HD]`, `www.xxx.pl` są usuwane). Gdy nie da się ustalić wykonawcy: `"Nieznany wykonawca"`.
Poprawki administratora mają pierwszeństwo przed tym, co jest w pliku (niżej, „Poprawianie opisów”).

## Dostęp do pełnych utworów

Pełny dostęp ma administrator i konto z `can_download`, dopóki nie minął jego termin (niżej, „Termin i limit pobrań”). Pozostali, także goście:

- `/api/tracks/{id}/stream` oddaje im wyłącznie demo, dokładnie jak `GET /api/tracks/{id}/demo` (także `202`, gdy demo dopiero powstaje);
- `403` zwracają: pobieranie, ZIP, zlecanie, odsłuch i pobieranie całych utworów w innej tonacji oraz całych ścieżek separacji;
- zalogowane konto może za to zamówić **demo** w innej tonacji i bez wokalu, jeśli pozwala na to administrator (niżej, „Inne wersje dema”). Dostaje wtedy zawsze tylko fragment.

Ograniczenie włącza się razem z pierwszym kontem administratora (`/api/auth/setup`); do tego czasu pełny dostęp ma każdy, jak w wersji 1.0.
`GET /api/auth/me` podaje wynik w polu `access`: `full` albo `demo`. Lista chronionych endpointów jest w `backend/melodex/access.py`.

### Termin i limit pobrań

- `access_until` (`RRRR-MM-DD`) to ostatni dzień pełnego dostępu, liczony w całości: dostęp kończy się o północy po nim. Liczy się zegar i strefa serwera (kontener dostaje strefę hosta).
  Rozstrzyga data w chwili żądania, więc nic nie działa w tle, a konto zostaje zalogowane i wraca do dem. Pobieranie rozpoczęte przed północą dobiega końca. `null` = bez końca.
- `download_limit = {"count": 1–100000, "period": "day"|"month"}` ogranicza pobrane pliki w dniu albo miesiącu kalendarzowym serwera; `null` = bez limitu. Administrator nie ma limitu.
- Liczy się plik, nie żądanie: utwór, utwór w danej tonacji, wokal i podkład to osobne pliki, a ZIP to tyle, ile ma utworów. Plik już zaliczony można w tym samym okresie, a co najmniej przez 24 godziny,
  pobrać jeszcze raz, wznowić albo ściągać w kawałkach (`Range`) bez zużywania limitu. Za to pierwszy kawałek zalicza plik niezależnie od `Range`. `HEAD` tylko sprawdza.
- Po wyczerpaniu limitu pobieranie zwraca `429` z opisem i `Retry-After`. ZIP, w którym jest więcej nowych utworów, niż zostało, jest odrzucany w całości i nic nie zalicza.
- Odsłuch (`stream`) nie zużywa limitu i działa po jego wyczerpaniu. Dźwięk całego utworu trafia wtedy do przeglądarki, więc limit nie powstrzyma kogoś, kto go stamtąd zapisze.
- `Quota = {count, period, used, left, resets_at}`: stan limitu, w `GET /api/auth/me` i `GET /api/users/{id}` jako `quota` (`null` = bez limitu).

## Endpointy

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/health` | `{"status":"ok","version":"1.0.0","tracks":621,"with_lyrics":12}` |
| GET | `/api/tracks` | lista z filtrami, patrz niżej |
| GET | `/api/tracks/{id}` | jeden `Track` |
| GET | `/api/tracks/{id}/stream?seek=1` | audio, obsługuje `Range` (206) — do `<audio>` i przewijania. Z `seek=1` MP3 o zmiennym bitrate przychodzi jako `audio/mp4` z tymi samymi ramkami i dokładnym spisem położeń (przeglądarka przewija wtedy co do ramki); pozostałe pliki bez zmian |
| GET | `/api/tracks/{id}/download` | plik jako załącznik, nazwa `Wykonawca - Tytuł.mp3`; zwiększa `downloads` |
| GET | `/api/tracks/{id}/cover?size=300` | `image/jpeg` (size: 64–1000, domyślnie 300); 404 gdy brak okładki. Z aktualnym `v` z `cover_url` przeglądarka trzyma ją dobę, bez `v` 5 minut, ze starym `v` pyta za każdym razem; `ETag` daje `304` |
| GET | `/api/tracks/{id}/waveform` | `{"peaks":[0.0..1.0 × 200], "duration":203.4}` — liczone raz, potem z cache; pierwsze wywołanie może trwać ~1 s |
| POST | `/api/tracks/{id}/play` | zlicza odtworzenie, `204`. `?demo=true`, gdy konto z pełnym dostępem słucha dema; bez pełnego dostępu to zawsze demo |
| POST | `/api/download/zip` | body JSON `{"ids":[1,2,3]}` **lub** formularz `application/x-www-form-urlencoded` `ids=1,2,3` (max 200) -> `application/zip` jako załącznik `melodex-<n>-utworow.zip`. Formularz (`<form method=post>`) pozwala przeglądarce zapisywać ZIP strumieniowo na dysk, bez trzymania go w RAM. `422` przy złej liście, `404` gdy któryś utwór nie istnieje |
| GET | `/api/artists` | `{"items":[{"name","track_count","total_duration","cover_track_id"}]}` — **grupowane po `main_artist`** (współprace „ft.” trafiają do głównego wykonawcy; „&”, „x”, „,” nie są dzielone), sort. po nazwie. Pisownie, które różnią się tylko znakami diakrytycznymi lub wielkością liter („Rybinski”, „Rybiński”), są jednym wykonawcą: wygrywa podana przez administratora, potem ta z polskimi znakami. Pliki zostają bez zmian |
| GET | `/api/suggest?q=` | `{"suggestion": {"q": "coldplay", "total": 3} \| null}`: poprawka literówek, gdy wyszukiwanie nic nie dało. `null` dla zapytań z filtrami i gdy poprawiona fraza też nic nie znajduje |
| GET | `/api/genres` | `{"items":[{"name","track_count"}]}`, bez nazw bez treści („Other”, „Unknown”) |
| GET | `/api/stats` | statystyki biblioteki do wizualizacji, patrz niżej |
| GET | `/api/scan` | `{"running":false,"processed":621,"total":621,"last_scan":"…","added":0,"removed":0,"updated":0,"errors":0,"missing":0,"last_error":null,"with_lyrics":12}`; `missing`: niedostępne foldery biblioteki. Od założenia konta administratora tylko dla niego (`401`, `403`), bo zawiera m.in. ścieżki z błędów |
| POST | `/api/scan` | uruchamia ponowne skanowanie, `202`; `409` gdy już trwa |

### Konta i logowanie

Ciasteczko `melodex_session` (HttpOnly, SameSite=Strict, przy https także Secure) działa 30 dni. `401` = brak sesji, `403` = brak uprawnień.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/auth/me` | `{"user": User\|null, "setup": null\|"new"\|"claim", "registration": true, "mail": false, "features": ["list-order", …], "access": "full"\|"demo"}`. Zalogowany dostaje też `inbox` (KONTA.md, „Powiadomienia”), `quota` i `group` (nazwa grupy, jeśli administrator pozwolił ją pokazać, inaczej `null`). `features` = funkcje, które ten serwer obsługuje, a dla zalogowanego także `demo-keys`, `demo-instrumental` i `demo-vocals`, czyli wersje dema, które wolno mu zamawiać; `mail`: poczta jest włączona. Zalogowany dostaje też `news: {"followed": 2, "watched": 1, "requests": 1}`: nowe utwory obserwowanych wykonawców oraz gatunków i wyszukiwań, nieobejrzane odpowiedzi na zgłoszenia, administrator `server_alert` (patrz „Stan serwera”), a pomocnik `desk` (KONTA.md, „Pomocnik”). `new` = świeża instalacja, `claim` = jest tylko dawne hasło administratora |
| POST | `/api/auth/setup` | `{email, name, password}` -> `201` User i sesja administratora. Przy `claim` hasło musi być dotychczasowe: `403` przy złym, `429` wspólnie z logowaniem. `409`, gdy administrator ma już konto |
| POST | `/api/auth/register` | `{email, name, password}` -> `201` User i sesja; `403` rejestracja wyłączona albo nie ma jeszcze administratora, `409` zajęty adres, `429` po 10 próbach w 10 min |
| POST | `/api/auth/login` | `{email, password}` -> `200` User; `401` zły e-mail lub hasło, `403` konto zablokowane, `429` po 5 błędach/min |
| POST | `/api/auth/logout` | `204`, kończy sesję także na serwerze |
| PUT | `/api/auth/password` | `{current_password, new_password}` -> `204` i nowe ciasteczko, pozostałe sesje i link do resetu przestają działać; `403` złe obecne hasło |
| POST | `/api/auth/reset` | `{token, new_password}` -> `204`, kończy wszystkie sesje konta; `404` link zły, zużyty lub starszy niż 24 h |
| GET, PUT 🔒 | `/api/settings/accounts` | `{"registration": true, "comments": true, "requests": true, "request_links": true, "data_export": true, "new_access": {"can_download": false, "days": null, "download_limit": null, "group_id": null}}`; w PUT wystarczy jedno pole. `new_access`: od czego zaczyna nowe zwykłe konto; `days` (1–3650) to liczba dni pełnego dostępu po dniu założenia, `null` = bez końca. `new_access` zapisuje się w całości |

`User = {id, name, email, role: "user"|"admin", helper, can_download, access_until, download_limit, avatar_url, created_at, clean, clean_kinds}`; `helper`: pomocnik, zawsze `false` u administratora; `clean`: odtwarzaj bez niepożądanych treści, `clean_kinds`: których (wszystkie, gdy wyłączone albo nikt nie wybrał); `avatar_url` to gotowy adres obrazu albo `null`.
`can_download` mówi, jak jest teraz: po terminie jest `false`, a `access_until` zostaje i pokazuje, kiedy dostęp się skończył.
Nazwa ma 1–40 znaków, hasło 6–512. E-mail widzi tylko właściciel konta i administrator, a pomocnik wtedy, gdy administrator na to pozwoli.

### Zarządzanie kontami 🔒

Tylko administrator (`401` gość, `403` zwykłe konto). Odpowiedzi mają `Cache-Control: no-store`.
`AdminUser = User + {blocked, last_active, group: {id, name} | null}`; `last_active` ma dokładność 5 minut i zostaje po wylogowaniu, `null` = nikt się jeszcze nie zalogował.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/users?q=&role=&access=&blocked=&activity=&group=&sort=oldest&limit=50&offset=0` | `{"total": 2, "items": [AdminUser]}`. `q`: nazwa i e-mail, bez polskich znaków; `role`: `user` (bez pomocników), `helper`, `admin`; `access`: `full` (także każdy administrator), `demo`; `blocked`: `true`, `false`; `activity`: `active` (ostatnie 30 dni), `inactive` (dawniej), `never`; `group`: numer grupy, `0` = bez grupy; `sort`: `oldest`, `newest`, `name`, `active`; `limit` do 1000 |
| GET | `/api/users/summary` | `{total, new, active, full, blocked}`; `new` i `active` z ostatnich 30 dni, `full` jak filtr `access=full` |
| POST | `/api/users` | `{email, name, role?, helper?, group_id?}` albo `{…, can_download?, access_until?, download_limit?}` -> `201` `{"user": AdminUser, "link": ResetLink}`. Działa też przy wyłączonej rejestracji. Hasła nie przyjmuje ani nie zwraca (`422`): ustawia je właściciel konta linkiem. Pominięty dostęp i limit bierze z `new_access`. `409` zajęty adres |
| GET | `/api/users/{id}` | AdminUser + `quota`, `counts: {favorites, lists, comments, requests}` i `sessions` jak w `GET /api/me/sessions`. Tylko liczby: treści list i historii słuchania administrator nie dostaje |
| PATCH | `/api/users/{id}` | dowolny podzbiór `{role, helper, blocked, can_download, access_until, download_limit}` albo `group_id` zamiast dostępu i limitu -> AdminUser. Nadanie roli administratora odbiera rolę pomocnika; `409`: `helper` dla administratora. Działa od razu, blokada kończy sesje. `access_until` tylko razem z `can_download: true`; samo `can_download: true` znaczy dostęp bez końca. `422`: dzień, który już minął. `409`: termin albo limit dla administratora, własna rola lub blokada albo nie zostałby żaden aktywny administrator |
| DELETE | `/api/users/{id}` | `204`, usuwa też listy i ulubione konta; `409` jak wyżej (własne konto usuwa się przez `DELETE /api/me`) |
| DELETE | `/api/users/{id}/sessions` | wylogowuje ze wszystkich urządzeń, `204`; na własnym koncie poza bieżącym |
| POST | `/api/users/{id}/reset-link` | `ResetLink = {token, path: "#/reset/<token>", expires_at}`; ważny 24 h, nowy unieważnia poprzedni |
| POST | `/api/users/bulk` | `{ids: [1–500], can_download, access_until?}`, `{ids, download_limit}`, `{ids, group_id}` albo `{ids, blocked}` -> `{changed, unchanged, failed: [{id, name, reason}]}`. Odmowa (własne konto, zabranie dostępu administratorowi, nieistniejące konto) nie zatrzymuje pozostałych. Rola i usuwanie tylko pojedynczo |
| POST | `/api/users/import/check` | `{rows: [{name, email, group}]}` (1–500, `group` to nazwa grupy albo pusty tekst) -> `{items: [{name, email, group, error}]}` w tej samej kolejności. Niczego nie zapisuje |
| POST | `/api/users/import` | to samo -> `201 {items: [{id, name, email, group, path, expires_at}]}`. Dodaje wszystkie konta albo żadnego: `409`, gdy któryś wiersz ma błąd. Bez grupy konto dostaje to, co nowe konta. `path` to link do ustawienia hasła, ważny 7 dni; serwer nie wysyła go sam |
| GET | `/api/users/log?limit=20&offset=0` | `{total, items: [{id, at, actor, action, target, detail}]}`, najnowsze pierwsze. `actor` i `target` to nazwy z chwili zmiany. `action`: `created`, `role_admin`, `role_user`, `helper_on`, `helper_off`, `access_on`, `access_off`, `limit_on`, `limit_off`, `group_on`, `group_off`, `group_created`, `group_changed`, `group_deleted` (w `target` nazwa grupy), `blocked`, `unblocked`, `reset_link`, `sessions_ended`, `deleted`, `request_deleted` (usunięte zgłoszenie utworu, w `target` „Wykonawca – Tytuł”), `comment_deleted` (cudzy komentarz usunięty przez obsługę; w `target` autor, w `detail` początek treści). `detail`: dopisek dla człowieka, np. `do 31.12.2026` albo `10 na dzień`, zwykle `null` |

- Aktywny administrator to taki, który nie jest zablokowany i choć raz się zalogował.
- Dziennik trzyma 1000 ostatnich wpisów, bez adresów e-mail, IP, haseł i linków. Zmiana, która już obowiązywała, nie dodaje wpisu.
- Dla kont sprzed wersji z `last_active` bez trwającej sesji jest to data założenia konta.

### Grupy kont 🔒

`Group = {id, name, note, can_download, access_until, days, download_limit, visible, members, tracks}` (`tracks`: ile utworów widzi tylko ta grupa albo ona i inne wybrane). Tylko administrator.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/settings/groups` | `{items: [Group]}`, w kolejności utworzenia |
| POST | `/api/settings/groups` | `{name, note?, can_download?, access_until? \| days?, download_limit?, visible?}` -> `201` jak GET. `409`: nazwa zajęta albo jest już 100 grup |
| PUT | `/api/settings/groups/{id}` | całość zasad jak wyżej; od razu obejmuje wszystkich członków |
| DELETE | `/api/settings/groups/{id}` | `204`. `409`, gdy do grupy skierowane jest ogłoszenie. Utwory, które widziała tylko ona, zostają ukryte |

- Konto należy najwyżej do jednej grupy, administrator do żadnej. Zasady grupy są przepisywane na konta członków, więc działają tak samo jak własne.
- Konto w grupie nie ma własnego dostępu ani limitu: próba ich zmiany daje `409`. Po wypisaniu (`group_id: null`) albo usunięciu grupy konto zachowuje to, co miało.
- `days`: liczba dni po dniu przypisania. Ponowne przypisanie do tej samej grupy liczy je od nowa.
- `new_access.group_id`: grupa, w której zaczynają nowe konta; pozostałe pola `new_access` się wtedy nie liczą.

### Prośby i kody

Administrator włącza osobno prośby i kody. Zwykłe konto widzi wtedy w `features` `access-request` i `access-codes`, a w `GET /api/auth/me` pole
`access_request: {status: "open"|"declined", note, created_at, answer, again_at}|null`.

| Metoda | Ścieżka | Opis |
|---|---|---|
| POST | `/api/me/access-request` | `{note}` (do 500 znaków) -> `access_request`. `409`: prośby wyłączone, konto ma już pełny dostęp, prośba już czeka albo od odmowy nie minęło 7 dni |
| DELETE | `/api/me/access-request` | wycofuje czekającą prośbę, `204` |
| POST | `/api/me/code` | `{code, check}` -> `{access_until, download_limit, group}`. `check: true` tylko mówi, co daje kod. `404`: nie ma takiego kodu; `409`: kod nie działa, jest już użyty albo dałby mniej niż obecny dostęp (wtedy zostaje do wykorzystania); `429`: za dużo złych kodów |
| GET, PUT 🔒 | `/api/settings/joining` | `{requests, codes, waiting}`; PUT przyjmuje podzbiór `{requests, codes}` |
| GET 🔑 | `/api/settings/joining/requests` | `{total, groups: [Group], items: [{user: {id, name, email, created_at, access_until}, note, created_at}]}`, najstarsze pierwsze. `groups`: grupy z pełnym dostępem, do których można przypisać osobę, bez `note`, `members` i `visible` |
| POST 🔑 | `/api/settings/joining/requests/{user_id}` | `{decision: "grant"\|"decline", answer?}` i przy zgodzie `group_id` albo `can_download, access_until?, download_limit?` -> jak GET. `404`: prośba już nie czeka, `409`: własna prośba |
| GET 🔒 | `/api/settings/joining/codes?limit&offset` | `{total, items: [Code]}`, najnowsze pierwsze |
| POST 🔒 | `/api/settings/joining/codes` | `{note?, count?: 1–200, code?, group_id? \| days?, download_limit?, max_uses?, valid_until?}` -> `201` `{items: [Code]}`. `max_uses`: domyślnie 1, `null` = bez ograniczeń; `days: null` = bez końca |
| PATCH, DELETE 🔒 | `/api/settings/joining/codes/{id}` | `{active}` albo usunięcie, `204`. Przyznany już dostęp zostaje |
| GET 🔒 | `/api/settings/joining/codes/{id}/uses` | `{items: [{id, name, at}]}` |

`Code = {id, code, note, state: "active"|"off"|"expired"|"used", group: {id, name}|null, days, download_limit, max_uses, used, valid_until, active, created_at}`.
Wielkość liter, spacje i myślniki w kodzie nie mają znaczenia. Jedno konto używa danego kodu raz.

### Wiadomości

Rozmowy klientów z obsługą. Zwykłe konto widzi `support` w `features` i liczbę rozmów z nową odpowiedzią w `news.support` (`GET /api/auth/me`). Cudza rozmowa daje `404`.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/me/support` | `{items: [Thread]}`, ostatnio zmienione pierwsze |
| POST | `/api/me/support` | `{subject, text, track_id?}` -> `201` rozmowa z `messages`. Temat do 100 znaków, treść do 2000. `409`: wyłączone, 5 otwartych rozmów albo 30 wiadomości w ciągu doby |
| GET | `/api/me/support/{id}` | Thread + `messages: [{id, staff, text, at}]`, najstarsze pierwsze |
| POST | `/api/me/support/{id}` | `{text}` dopisuje -> jak GET. Zamknięta rozmowa otwiera się ponownie |
| POST | `/api/me/support/{id}/seen` | odpowiedź przeczytana, `204`; gasi też wpis pod dzwonkiem |
| GET 🔑, PUT 🔒 | `/api/settings/support` | `{on, bell, mail, waiting}`; PUT przyjmuje `{on}`. `bell`: czy dzwonek pokazuje odpowiedzi, `waiting`: ile otwartych rozmów czeka na odpowiedź (bez zablokowanych kont) |
| GET 🔑 | `/api/settings/support/threads?state=open\|closed&limit&offset` | `{total, waiting, items: [Thread]}`, czekające na odpowiedź pierwsze |
| GET, PATCH 🔑, DELETE 🔒 | `/api/settings/support/threads/{id}` | cała rozmowa; `{closed}` -> jak GET; usunięcie także u klienta, `204` |
| POST 🔑 | `/api/settings/support/threads/{id}` | `{text, close?}` -> jak GET. Odpowiedź trafia do rozmowy, pod dzwonek i, gdy działa poczta, na e-mail |

`Thread = {id, subject, track: {id|null, name}|null, closed, waiting, created_at, updated_at, last: {staff, text}}`, u klienta także `news`, u obsługi `user: {id, name, email, blocked}`, a przy odpowiedziach `author`: kto odpisał. Klient tego nie dostaje, widzi „Obsługa sklepu”.
Po wyłączeniu nikt nie pisze ani nie odpowiada, a rozmowy zostają. Wyłączony dzwonek niczego nie zatrzymuje: odpowiedź jest w rozmowie, a pod dzwonkiem pojawi się po jego włączeniu.

Wiadomość administratora do klientów, tylko pod dzwonek:

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET, PUT 🔒 | `/api/settings/broadcasts` | `{on, bell}`; PUT przyjmuje `{on}` |
| GET 🔒 | `/api/settings/broadcasts/audience?group_id` | `{count}`: do ilu osób trafi; bez `group_id` do wszystkich |
| GET 🔒 | `/api/settings/broadcasts/sent?limit&offset` | `{total, items: [{id, title, text, link, group, count, sent_at, state: "sent"\|"withdrawn"\|"expired"}]}`, najnowsze pierwsze |
| POST 🔒 | `/api/settings/broadcasts/sent` | `{title, text, link?, group_id?}` -> `201`. Tytuł do 100 znaków, treść do 1000; `link` zaczyna się od `#/`, `http://` albo `https://`. `409`: wyłączone, dzwonek tego nie pokazuje, nie ma odbiorców |
| DELETE 🔒 | `/api/settings/broadcasts/sent/{id}` | cofa: znika wszystkim spod dzwonka, na liście zostaje jako `withdrawn`, `204` |

- Odbiorcy to klienci z chwili wysłania, bez administratorów i zablokowanych. Konto założone albo dopisane do grupy później wiadomości nie dostaje; dla nowych osób jest ogłoszenie.
- `count` to liczba odbiorców. Nie widać, kto przeczytał ani kto ma te wiadomości wyłączone; taka osoba zobaczy je po włączeniu.
- Wiadomość znika spod dzwonka po 60 dniach (`expired`), a po wyłączeniu funkcji do czasu jej włączenia.

### Ulubione i listy (wymagają konta)

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/me/library` | `{"favorites": [id], "lists": [ListSummary], "following": [wykonawca], "keys": {"<id>": półtony}, "ratings": {"<id>": 1–5}, "watches": [{"id", "q", "category"}]}`; bez utworów, których plik zniknął |
| GET | `/api/me/favorites` | `{"items": [ListItem], "unavailable": 0}`, najnowsze pierwsze. `unavailable`: ile ulubionych jest teraz ukrytych przed pytającym (niżej, „Ukrywanie i premiery”) |
| PUT, DELETE | `/api/me/favorites/{track_id}` | `204`, powtórzenie nie jest błędem; `404` nieznany utwór (tylko PUT) |
| GET | `/api/lists` | `{"items": [ListSummary]}`, własne i współtworzone (`role: "editor"`), ostatnio zmienione pierwsze |
| POST | `/api/lists` | `{name, description}` -> `201` ListSummary. Nazwa 1–80 znaków, opis do 300, najwyżej 200 list na konto |
| GET | `/api/lists/{id}` | ListSummary + `"items": [ListItem]`, `unavailable` (jak w ulubionych) i `share_token` (tylko dla `public`, inaczej `null`); cudza lista daje `404`, także administratorowi |
| PATCH, DELETE | `/api/lists/{id}` | PATCH: podzbiór `{name, description}` -> ListSummary; DELETE: `{"trash_id": 7}`, patrz „Kosz na usunięte listy”. Tylko właściciel, współtwórca dostaje `403` |
| POST | `/api/lists/{id}/items` | `{track_ids: [1–500], stage?: [{track_id, note, semitones}]}` -> `{added, skipped}`; pomijane są duplikaty i nieznane utwory. `stage` nadaje notatki i tonacje tylko nowym pozycjom (cofnięcie usunięcia, kopia, import). Lista mieści 5000 pozycji (`422`) |
| DELETE | `/api/lists/{id}/items` | `{item_ids: [1–500]}` -> `204` |
| GET | `/api/lists/{id}/stage` | Stage: wszystko na występ w jednej odpowiedzi. Właściciel i współtwórca, obcy `404`; `403`, gdy `stage` jest wyłączone. `?text=false` pomija teksty (dopytywanie o tonacje) |
| PATCH | `/api/lists/{id}/items/{item_id}` | `{"note": "wejście po 4 taktach", "semitones": -2}`, pola pominięte zostają -> `{item_id, note, semitones}`. Notatka do 200 znaków, półtony −12…12; `null` czyści. Dostęp jak wyżej |
| PUT | `/api/lists/{id}/order` | `{item_ids: [wszystkie pozycje w nowej kolejności]}` -> `204`; `409`, gdy zbiór pozycji jest inny niż na liście |
| DELETE | `/api/lists/{id}/membership` | współtwórca opuszcza listę, `204`; właściciel `409` |
| POST | `/api/lists/paste` | lista z wklejonego spisu: `{lines: [str]}` (1–300) -> `{items: [{text, artist, title, choice: id\|null, tracks: [{id, title, artist, duration}]}]}`. `choice` to pewne trafienie; przy kilku możliwych albo literówce wybiera człowiek z `tracks` (najwyżej 6), a pusta lista znaczy, że utworu nie ma. Puste wiersze i nagłówki z dwukropkiem na końcu znikają. Niczego nie zapisuje; `404` po wyłączeniu (`paste`) |
| POST | `/api/lists/match` | import: `{entries: [{path, artist, title}]}` (1–500, pola opcjonalne) -> `{track_ids: [id\|null]}` w tej samej kolejności |

```json
ListSummary = {"id": 10, "name": "Na imprezę", "description": "", "visibility": "private", "role": "owner", "owner": {"id": 2, "name": "Ola"},
               "track_count": 5, "total_duration": 1012.4, "cover_track_ids": [12, 40], "updated_at": "2026-12-26T10:00:00Z"}
ListItem = {"item_id": 11, "track": Track, "title": "Boten Anna", "artist": "Basshunter", "added_by": {"id": 2, "name": "Ola"}, "added_at": "…"}
             // GET /api/lists/{id} dodaje "note" i "semitones" (także przy wyłączonym trybie występu); GET /api/shared/{token} nigdy ich nie podaje
Stage = {"id": 10, "name": "Koncert", "text": true, "items": [{"item_id": 11, "track_id": 5, "title": "…", "artist": "…", "duration": 215.0,
         "note": "wejście po 4 taktach", "semitones": null, "my_semitones": 2,   // null = domyślnie: tonacja pytającego (0 = nie ma), potem oryginał
         "key": {"tonic": 9, "mode": "minor", "name": "a-moll (Am)"}, "key_sure": true, "key_status": "ready",   // tonacja oryginału; ready | processing | error
         "bpm": {"value": 124.0, "sure": true, "source": "auto"},   // jak w Track
         "text": "…"}]}   // text tylko, gdy "text": true, czyli dla administratora i kont z pełnym dostępem przy włączonym stage_text
```

#### Listy, które same się uzupełniają

Zamiast pozycji taka lista ma warunki (`rule`), a utwory wylicza przy każdym otwarciu ta sama wyszukiwarka co w `/api/tracks`. Działa, gdy serwer zgłosi `"live-lists"` w `features`. Opis zachowania: [KONTA.md](KONTA.md).

| Metoda | Ścieżka | Opis |
|---|---|---|
| POST | `/api/live-lists` | `{name, description, rule}` -> `201` ListSummary; `422` przy niezrozumiałych warunkach albo po przekroczeniu limitu na konto |
| PUT | `/api/live-lists/{id}` | jak wyżej, zmienia całość. Tylko właściciel; `409` dla zwykłej listy |
| POST | `/api/live-lists/preview` | `{rule, list_id?}` -> `{total, track_count, total_duration, items: [do 5 Track], notes, rule}`; niczego nie zapisuje. `total` to wszystkie pasujące, `track_count` tyle, ile wejdzie na listę |
| POST | `/api/live-lists/{id}/freeze` | zamiana na zwykłą listę z obecnymi utworami -> ListSummary; działa także po wyłączeniu funkcji |
| GET, PUT 🔒 | `/api/settings/live-lists` | `{"on": true, "limit": 20}`: włącznik i liczba takich list na konto (1–200). `PUT` przyjmuje dowolny podzbiór i zwraca całość |

```json
Rule = {"q": "remix rok:2010-2020", "category": "genre:Dance", "sort": "new", "limit": 100}
```

- `q`: składnia wyszukiwarki, może być puste. `category`: id z `/api/categories` albo `null`. `sort`: `new`, `title`, `artist` albo `popular` (pobrania, potem odsłuchy). `limit`: 1–500.
- ListSummary takiej listy ma dodatkowo `"live": true`, a u właściciela także `rule` z polem `category_name` (`null`, gdy kategorii już nie ma). W ListItem `item_id` jest równe id utworu, `added_by` to `null`, a `added_at` to data dodania do katalogu.
- `POST` i `DELETE` pozycji, zmiana kolejności i nowe zaproszenie dają `409`. Po wyłączeniu funkcji `409` dają też tworzenie, zmiana warunków i podgląd.

#### Kosz na usunięte listy

Usunięte listy trafiają do kosza, gdy serwer zgłosi `"list_trash"` w `features`. Każdy widzi tylko swój kosz, także po wyłączeniu funkcji. Opis zachowania: [KONTA.md](KONTA.md).

| Metoda | Ścieżka | Opis |
|---|---|---|
| DELETE | `/api/lists/{id}?promised=true` | `{"trash_id": 7}`; `null`: kosz jest wyłączony i lista zniknęła na stałe. `promised` (domyślnie `false`): pytanie obiecało, że listę da się przywrócić; gdy to już nieprawda, `409` i lista zostaje |
| GET | `/api/me/deleted-lists` | `{on, days: 30, nearly_full, items: [{id, name, track_count, deleted_at, days_left, shared, live}]}`, ostatnio usunięte pierwsze. `nearly_full`: następne usunięte listy mogą wypchnąć najstarsze przed terminem |
| POST | `/api/me/deleted-lists/{id}/restore` | `{"without_full": false}`, treść opcjonalna -> ListSummary. `404`: listy nie ma już w koszu; `422`: konto ma komplet list; `409`: ktoś ze współtwórców ma ich komplet, a `without_full: true` przywraca listę bez niego. Po odmowie lista zostaje w koszu |
| DELETE | `/api/me/deleted-lists/{id}`, `/api/me/deleted-lists` | usuwa na stałe jedną listę albo wszystkie, `204`; powtórzenie nie jest błędem |
| GET, PUT 🔒 | `/api/settings/list-trash` | `{"on": true}`; wyłączenie niczego nie usuwa z kosza |

#### Obserwowanie gatunków i wyszukiwań

Działa, gdy serwer zgłosi `"watches"` w `features`. Endpointy klienta (`/api/me/watches`) i zachowanie: [KONTA.md](KONTA.md).

`GET /api/settings/watches` 🔒, `PUT /api/settings/watches` 🔒: `{"on": true, "limit": 20}`, włącznik i liczba obserwowań na konto (1–50). `PUT` przyjmuje dowolny podzbiór i zwraca całość. Wyłączenie niczego nie kasuje, a mniejszy limit nie rusza już zapisanych. Nie widać, kto co obserwuje.

### Panel użytkownika, oceny, komentarze i poczta

Pełna lista endpointów jest w [KONTA.md](KONTA.md), sekcje „Etap 3” i „Etap 4”. Uzupełnienia:

- `POST` komentarza zwraca `201`. Przy wyłączonych komentarzach czytanie, dodawanie i zgłaszanie daje `403`, a usuwanie i moderacja działają dalej.
- Usunięcie komentarza: `403` cudzy, `404` nie istnieje. Konto może mieć najwyżej 5000 komentarzy i 2000 obserwowanych (`422`).
- Usunięcie ostatniej oceny zwraca `{"average": null, "count": 0}`.
- Avatar większy niż 512 KB daje `413`. Serwer zapisuje go od nowa jako WebP 256 × 256, bez danych EXIF.
- `GET /api/me/stats?days=365` obejmuje dwanaście miesięcy kalendarzowych razem z bieżącym.
- Obserwowanie wykonawcy, którego nie ma w bibliotece, daje `404`. Przestać obserwować można zawsze.
- `last_seen` urządzenia ma dokładność 5 minut. Zakończenie nieistniejącej albo cudzej sesji daje `204` i nic nie robi.
- Prośby o nowe hasło: 5 na 10 minut z jednego adresu IP (`429`). Na jedno konto wychodzą najwyżej 3 wiadomości na godzinę, o czym odpowiedź nie mówi.

### Zgłoszenia brakujących utworów (wymagają konta)

Jedno zgłoszenie na utwór; kolejne osoby dokładają głos. Ten sam utwór poznajemy bez wielkości liter, znaków diakrytycznych, interpunkcji i „feat.”.
Działają, gdy `features` zawiera `"requests"` (wyłącznik w `/api/settings/accounts`). Po wyłączeniu podpowiedzi, zgłaszanie i głosowanie dają `403`, a reszta działa dalej.

| Metoda | Ścieżka | Opis |
|---|---|---|
| POST | `/api/requests/batch` | braki ze spisu: `{items: [{title, artist}]}` (1–50) -> `{sent, known, left}`; `left`: nie zmieściły się w limicie zgłoszeń konta |
| POST | `/api/requests/link` | `{url, title?}` -> `Spotify`: sprawdza link przed wysłaniem. `422`: to nie jest link do utworu ani playlisty albo Spotify go nie zna (także playlista prywatna), `403`: linki wyłączone, `429`: ponad 20 na minutę |
| POST | `/api/requests` | `{title, artist?, note?, spotify?}` -> `Request` + `created`; przy linku do playlisty `title` i `artist` są zbędne i pomijane; `201` nowe, `200` głos na istniejące, `409` utwór jest już w katalogu, `422` złe dane albo ponad 200 zgłoszeń konta, `429` ponad 10 na minutę |
| GET | `/api/requests/matches?title=&artist=` | `{"items": [Request]}`: do 5 podobnych, bez odrzuconych |
| PUT, DELETE | `/api/requests/{id}/vote` | dołączenie do zgłoszenia i wycofanie głosu, `204` |
| GET | `/api/me/requests` | `{"items": [Request + "note", "voted_at", "news"]}`; `news`: nowy status, utwór albo odpowiedź, których ta osoba jeszcze nie widziała |
| POST | `/api/me/requests/seen` | `204`, wszystkie odpowiedzi obejrzane |
| GET 🔑 | `/api/requests?status=&q=&sort=votes\|newest&limit=30&offset=0&playable=false` | `{"total", "counts": {"new": 1, "talks": 0, "added": 0, "rejected": 0}, "items": [Request + "candidate", "voters"]}`. `candidate`: utwór z katalogu, który wygląda na zgłoszony, albo `null`. W `candidate` i `track` jest tu też `hidden` (jak w Track albo `null`), a `waits: true` znaczy, że utwór ze zgłoszenia jest ukryty, więc odpowiedź jeszcze czeka. `playable=true`: tylko z działającym linkiem do Spotify, a bez `status` tylko nowe i w rozmowach (do odsłuchu). `voters`: do 50 osób `{name, note, at}` |
| GET 🔑 | `/api/requests/artists?limit=10` | `{"items": [{"artist", "people", "requests"}]}`: ile różnych osób czeka na wykonawcę (zgłoszenia nowe i w rozmowach) |
| PATCH 🔑 | `/api/requests/{id}` | podzbiór `{title, artist, status, track_id, reply, spotify}` (pusty `spotify` usuwa link) -> `204`; `409`, gdy zgłoszenie o tej nazwie już jest |
| POST 🔑 | `/api/requests/{id}/merge` | `{into}` -> `204`; głosy przechodzą do `into`, a zgłoszenie znika |
| DELETE 🔑 | `/api/requests/{id}` | `204` |

`Request = {id, title, artist, status: "new"|"talks"|"added"|"rejected", votes, voted, track: {id, title, artist}|null, spotify: Spotify|null, reply, created_at, updated_at}`.
`Spotify = {url, kind: "track"|"playlist", title, state: "ok"|"unknown"|"missing", same: true|false|null}`: `title` podało Spotify, `same` mówi, czy pasuje do tytułu zgłoszenia. `unknown`: Spotify nie odpowiedziało, link sprawdzi się ponownie przy otwarciu listy przez administratora. Zgłoszenie trzyma pierwszy działający link. Zgłoszenie playlisty nazywa się tak jak ona w Spotify (albo „Playlista ze Spotify”, dopóki Spotify nie odpowie), nie ma wykonawcy, `candidate` ani `same`, nie trafia do `matches`, a tę samą playlistę poznajemy po numerze. Wyłącznik: `request_links` w `/api/settings/accounts`, w `features` jako `request-links`.
#### Odsłuch zgłoszeń (`speaker`)

Zgłoszenia z linkami grają jedno po drugim. Z połączonym kontenerem „spotify-player” gra serwer, przez podłączone do niego głośniki, także po zamknięciu przeglądarki. Bez połączenia strona gra sama w ramce `open.spotify.com/embed`, a serwer w tym nie pośredniczy.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/speaker` | `{url, username, has_password}` |
| PUT 🔒 | `/api/settings/speaker` | `{url, username, password?}`; sprawdza panel i logowanie, a potem zapisuje. `422` z opisem, gdy się nie łączy. Bez `password` obowiązuje zapisane, ale tylko przy tym samym `url` i `username`. Trwający odsłuch się kończy |
| DELETE 🔒 | `/api/settings/speaker` | wyłącza odsłuch i usuwa dane logowania |
| GET 🔑 | `/api/requests/speaker` | `Speaker`, `no-store` |
| GET 🔑 | `/api/requests/speaker/status` | `{link: Link \| null}`, `no-store`; `null` = nie połączono. Wynik jest ważny 5 s (po odrzuconym haśle 5 minut, żeby nie wysyłać go w kółko); `?fresh=true` sprawdza od razu |
| PUT 🔑 | `/api/requests/speaker` | podzbiór `{on, id, status, q, sort, again}` -> `Speaker`. `on: true` zaczyna od pierwszego zgłoszenia, `id` od wskazanego; `status`, `q` i `sort` jak w `GET /api/requests`, obowiązują do wyłączenia. `on: false` ucisza. `409` bez połączenia, `404` zgłoszenie bez działającego linku |
| POST 🔑 | `/api/requests/speaker/{next\|previous\|pause\|resume}` | -> `Speaker`; `503`, gdy odtwarzacz nie odpowiada |

`Speaker = {configured, on, state: "starting"|"playing"|"paused"|"offline"|null, request: {id, title, artist, votes, kind, url}|null, song: {title, artist, position, length}|null, elsewhere, done, total, songs: {at, total}|null, again, error, note}`: `songs` to miejsce w playliście (`total: null`, gdy długość nieznana), `song` to, co odtwarzacz naprawdę gra, `elsewhere: true` znaczy, że Spotify gra na innym urządzeniu, `error` to bieżący kłopot, a `note` mówi, dlaczego odsłuch wyłączył się sam.

`Link = {state, name, output, song: {title, artist}|null, seen}`: `name` to nazwa odtwarzacza w Spotify, `output` wybrane w jego panelu gniazdo, a `seen` ostatnia odpowiedź odtwarzacza od uruchomienia Melodexa (albo `null`). `state`:
`ready` i `playing` działa, `elsewhere` Spotify gra na innym urządzeniu, `unplugged` karta dźwiękowa nie wykryła wtyczki w wybranym gnieździe (nie każda robi to dobrze, więc to ostrzeżenie), `no_spotify` kontener działa bez Spotify, `refused` zły login lub hasło, `offline` brak odpowiedzi.

- Odsłuch jest jeden na sklep i widzi go każdy, kto zajmuje się zgłoszeniami. Lista jest świeża przed każdym utworem, więc nowe zgłoszenia dołączają same. `again` zaczyna od nowa po ostatnim.
- Playlista gra w całości. Jej długość (a do 99 utworów także zawartość) serwer czyta z publicznej strony Spotify, bo po ostatnim utworze Spotify samo dogrywa podobne. Gdy Spotify długości nie poda, serwer pyta ponownie przy każdym kolejnym utworze, a do tego czasu playlista może się przeciągnąć o dogrywane.
- Gdy ktoś puści na odtwarzaczu coś innego (przy playliście ponad 99 utworów nie da się tego rozpoznać) albo ruszy jego własna kolejka, odsłuch się wyłącza i nie przerywa tej muzyki. Wyłącza się też po trzech zgłoszeniach z rzędu, których nie udało się zagrać, i po 5 minutach bez odpowiedzi odtwarzacza.
- Po ponownym uruchomieniu Melodexa odsłuch jest wyłączony, żeby muzyka nie ruszyła sama. Utwór, który gra, dogra do końca.
- **Hasło do panelu leży w bazie zwykłym tekstem**, bo panel nie zna innego logowania. API go nie zwraca, a plik bazy ma prawa `600`, ale jest też w kopiach zapasowych. Użyj hasła, którego nie ma nigdzie indziej.

Tytuł i wykonawca mają do 200 znaków, uwaga i odpowiedź do 500. Uwagi i nazwy osób widzi tylko obsługa. Głosy zablokowanych kont się nie liczą.

### Udostępnianie list

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET, PATCH | `/api/lists/{id}/share` | ListShare; PATCH `{"visibility": "private"\|"link"\|"public"}`. Tylko właściciel: `403` współtwórca, `404` obcy |
| POST | `/api/lists/{id}/share/link` | nowy `share_token`, stary od razu przestaje działać |
| POST, DELETE | `/api/lists/{id}/share/invite` | nowy `invite_token` (stary przestaje działać) albo jego wyłączenie; obecni współtwórcy zostają |
| DELETE | `/api/lists/{id}/share/members/{user_id}` | usuwa współtwórcę, powtórzenie nie jest błędem |
| GET | `/api/shared/{token}` | bez konta: jak `GET /api/lists/{id}`, ale `added_by: null` i bez utworów, których plik zniknął. `404` dla złego tokenu, listy `private` i zablokowanego właściciela |
| GET | `/api/shared?q=&limit=24&offset=0` | bez konta: listy `public`, `{total, items: [ListSummary + share_token]}`; `q` szuka w nazwie i autorze, `limit` do 100 |
| GET | `/api/invites/{token}` | bez konta: `{"list": {"name", "owner": {"id", "name"}}}`; `404` |
| POST | `/api/invites/{token}` | dołącza jako współtwórca -> ListSummary; `401` gość, `422` po przekroczeniu 100 współtwórców |

`ListShare = {visibility, share_token, invite_token, members: [{id, name}]}`. Pobieranie i pełny odsłuch z listy udostępnionej podlegają tym samym regułom co w katalogu.

`track: null` znaczy, że plik zniknął z biblioteki; `title` i `artist` zostają. Gdy plik wróci, pozycja działa znowu, bo utwór odzyskuje swoje `id`.

### Administracja i ustawienia (wymagają zalogowania administratora)

Endpointy 🔒 zwracają `401` bez sesji i `403` zwykłemu kontu. 🔑 wpuszcza też pomocnika, któremu administrator włączył ten dział (KONTA.md, „Pomocnik”). Poniższe logowanie samym hasłem działa tylko do założenia konta administratora
(`/api/auth/setup`); potem `setup`, `login` i `password` zwracają `409`, a `me` i `logout` dotyczą sesji konta.

Hasło administratora ustawia się na stronie przy pierwszym wejściu (`/api/admin/setup`) albo podaje instalatorowi
w `MELODEX_ADMIN_PASSWORD`; ma od 6 do 512 znaków. Logowanie ustawia ciasteczko `melodex_admin` (HttpOnly, SameSite=Strict, 7 dni);
przeglądarka wysyła je sama — UI nie musi przechowywać tokenu.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/admin/me` | `{"authenticated": true, "setup_required": false}` (bez 🔒); `setup_required` = hasła jeszcze nie ustawiono |
| POST | `/api/admin/setup` | pierwsze hasło: body `{"password":"…"}` -> `204` + ciasteczko; `409` gdy hasło już jest; `422` przy złej długości |
| PUT 🔒 | `/api/admin/password` | body `{"current_password":"…","new_password":"…"}` -> `204` + nowe ciasteczko, pozostałe sesje są wylogowane; `403` przy złym obecnym haśle; `422` przy złej długości; `429` wspólnie z logowaniem |
| POST | `/api/admin/login` | body `{"password":"…"}` -> `204` + ciasteczko; `401` przy złym haśle lub gdy hasła jeszcze nie ustawiono; `429` po 5 błędach/min |
| POST | `/api/admin/logout` | `204` |
| GET 🔒 | `/api/settings` | `{"library_dirs":["/music"],"scan_interval":60,"allowed_roots":["/music","/mnt","/media"],"uploads_folder":null}`; `uploads_folder`: folder na wgrane utwory, gdy wgrywanie jest włączone |
| PUT 🔒 | `/api/settings` | body `{"library_dirs":[…],"scan_interval":60}` -> nowe ustawienia + automatyczny rescan; `422` gdy folder nie istnieje / poza `allowed_roots` (`detail` mówi który) |
| GET 🔒 | `/api/fs?path=/music` | przeglądarka folderów: `{"path":"/music","parent":null,"dirs":[{"name":"Rock","path":"/music/Rock"}]}`; `path` musi leżeć w `allowed_roots`; bez `path` -> lista `allowed_roots` jako `dirs` |
| POST 🔒 | `/api/scan` | (j.w. — skanowanie teraz wymaga admina) |

`library_dirs` to ścieżki **wewnątrz kontenera**. Foldery z hosta Proxmox trafiają tam jako punkty montowania
(`/music`, `/mnt/…`) — dodaje je instalator / skrypt hosta, nie UI. UI powinno to wyjaśnić krótką notką.

### Wgrywanie utworów 🔒

Administrator dodaje pliki z przeglądarki. Trafiają do jednego, osobnego folderu: `<dane>/wgrane` albo dowolnego z `allowed_roots`, w którym Melodex może zapisywać.
Tylko w nim Melodex zapisuje i kasuje pliki; **folderów z muzyką nie zmienia**. Domyślnie wyłączone, dopóki administrator nie wybierze folderu.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/uploads` | UploadSettings |
| PUT 🔒 | `/api/settings/uploads` | `{"on": true, "folder": "/mnt/dysk/wgrane"}` → UploadSettings; bez `folder` obowiązuje ostatnio wybrany. `422` z powodem, gdy folder się nie nadaje. `{"on": false}` niczego nie usuwa |
| POST 🔒 | `/api/settings/uploads/check` | `{"folder": "/mnt/dysk/wgrane"}` → `{"folder", "room_bytes", "has_audio"}`: sprawdza folder przed zapisaniem; `422` z powodem |
| POST 🔒 | `/api/uploads` | `{"name": "Zespół - Utwór.mp3", "size": 9400000}` → `201 {"id": "…", "received": 0}`. `409` wyłączone, folder niedostępny albo brak miejsca (wtedy także `"space": true`), `422` nieobsługiwany format, plik pusty lub za duży |
| PUT 🔒 | `/api/uploads/{id}?offset=0` | surowa treść kolejnej części → `{"received": 8388608}`. `409 {"detail", "received"}`, gdy część nie zaczyna się tam, gdzie kończy się to, co już dotarło; `413` część powyżej 16 MB, `422` więcej bajtów, niż zapowiedziano |
| GET 🔒 | `/api/uploads/{id}` | `{"id", "name", "size", "received"}`: od `received` wznawia się przesyłanie, także po restarcie usługi; `404`, gdy już go nie ma |
| POST 🔒 | `/api/uploads/{id}/finish` | po ostatniej części → `{"status": "added", "track": Track, "file": "Zespół - Utwór (2).mp3", "versions": [Track]}`; powtórzone daje ten sam wynik. `409 {"detail", "received"}` brakuje części, `422` tego nie da się odtworzyć, `503` spróbuj ponownie |
| DELETE 🔒 | `/api/uploads/{id}` | przerywa i usuwa to, co dotarło; `204` |
| GET 🔒 | `/api/uploads?limit=10&offset=0` | `{"total": 3, "items": [{"track": Track, "file": "Zespół - Utwór.mp3", "at": "…"}]}` od ostatnio wgranych; `limit` 1–100. Puste, gdy wgrywanie jest wyłączone |
| DELETE 🔒 | `/api/uploads/tracks/{track_id}` | kasuje plik z dysku i utwór z katalogu, `204`. `404`, gdy pliku nie wgrano przez stronę, `409`, gdy leży poza obecnym folderem na wgrane utwory |

```json
UploadSettings = {
  "on": true,
  "folder": "/mnt/dysk/wgrane",                      // ostatnio wybrany, także po wyłączeniu; null = jeszcze żaden
  "problem": null,                                   // zdanie, gdy z folderu nie da się teraz korzystać, np. dysk jest odłączony
  "room_bytes": 512000000000,                        // ile nowych plików się zmieści, bez zapasu i trwających przesyłań; null, gdy wyłączone albo jest problem
  "own_folder": "/opt/melodex/data/wgrane", "own_room_bytes": 5200000000,   // folder w kontenerze, działa bez przygotowań na hoście
  "reserve_bytes": 1073741824, "max_bytes": 2147483648, "part_bytes": 8388608,   // zapas wolnego miejsca, limit jednego pliku, zalecana część
  "formats": [".aac", ".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav"]
}
```

- **Folder.** Wybrany jest dopisywany do `library_dirs`, więc dalej to zwykły folder biblioteki. Odrzucany jest folder, który (po rozwiązaniu dowiązań) jest folderem z muzyką,
  zawiera go albo w nim leży, folder tonacji i innych danych Melodexa oraz folder bez prawa zapisu. Sprawdzane ponownie przed każdym zapisem i kasowaniem.
  Zmiana folderu nie przenosi plików: dawny zostaje w bibliotece. Usunięcie folderu z biblioteki wyłącza wgrywanie.
- **Części.** Wysyłaj po `part_bytes`, a gdy pośrednik odpowie `413`, mniejsze. Niedokończone pliki leżą w podfolderze `.melodex-wgrywanie`, którego skaner nie czyta, i znikają po dobie bez nowej części.
- **Sprawdzenie.** Ostatni krok czyta plik jak skaner i dekoduje jego początek. Ten sam plik (skrót jak przy przenoszeniu plików) nie jest dodawany drugi raz: `status` to wtedy `duplicate`,
  a `track` to utwór, który już jest. `versions` to inne nagrania o tym samym tytule i wykonawcy; nie przeszkadzają w dodaniu.
- **Nazwa** traci ścieżkę, znaki sterujące i niedozwolone oraz kropkę na początku, a zajęta dostaje „ (2)”. Niczego nie nadpisujemy.
- Utwór jest w katalogu od razu, bez skanowania. Prace po skanie (Navidrome, przygotowywanie na zapas) ruszają 20 s po ostatnim pliku.
- `uploads` w `features` z `/api/auth/me` dostaje tylko administrator. Kopia zapasowa zawiera ustawienie i opisy, ale nie pliki.

### `GET /api/tracks` — parametry

| Parametr | Domyślnie | Opis |
|---|---|---|
| `q` | — | wyszukiwanie, do 500 znaków; składnia niżej. Prefiksowe i **bez względu na polskie znaki** (`zycie` znajdzie `Życie`) |
| `artist` | — | dokładna nazwa: pasuje do `artist` **lub** `main_artist` — `artist=2Pac` zwróci też „2Pac ft. Ice Cube” |
| `genre` | — | dokładny gatunek |
| `sort` | `title`, z `q`: `relevance` | `relevance` (trafność, wymaga `q`; `order` jej nie zmienia) \| `title` \| `artist` \| `added` \| `duration` \| `plays` \| `downloads` \| `rating` (średnia z poprawką na małą liczbę ocen, utwory bez ocen zawsze na końcu) \| `random` |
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
| `bpm:120-130` `bpm:>=140` | tempo zaokrąglone do całości (`tempo:`); także `bpm:pewne` `bpm:niepewne` `bpm:brak` |
| `etykieta:wesele` `etykieta:"pierwszy taniec"` | cała nazwa etykiety (`label:`) |
| `ma:tekst` `ma:okładka` | (`has:lyrics` `has:cover`) |
| `treść:przemoc` | wykryty rodzaj: `wulgaryzmy` `seks` `przemoc` `narkotyki` `alkohol` `nienawiść` `samobójstwo` (`content:`) |
| `treść:bez-wulgaryzmów` | tylko utwory sprawdzone, w których danego rodzaju nie znaleziono; tak samo `bez-seks` itd. Samo wykluczenie `-treść:wulgaryzmy` zostawia też niesprawdzone |
| `treść:sprawdzona` `treść:niesprawdzona` `treść:czysta` | sprawdzone, niesprawdzone, sprawdzone i nic nie znaleziono |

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
| GET | `/api/tracks/{id}` | jak wcześniej + pole `"collection": {"id":"folder:…","name":"Top 100 DJs Chart","track_count":100}` lub `null` (tylko w tym endpoincie — strona produktu „Z tej kolekcji”) i `"sections"`: widoczne sekcje strony utworu, w kolejności ustawionej przez administratora |

```json
Category = {
  "id": "remix",                 // stabilne; do URL-a koduj encodeURIComponent. folder:… to skrót ścieżki, bo sama ścieżka nie jest publiczna
  "kind": "featured",            // featured | collection | genre | decade | label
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
| `folder:<skrót>` | nazwa folderu | podfolder biblioteki z ≥ 3 utworami (korzeń biblioteki się nie liczy) | title asc |
| `genre:<nazwa>` | gatunek | tag gatunku, ≥ 3 utwory, bez „Other/Unknown” | title asc |
| `decade:<rok>` | „Lata 2010.” | tag roku, ≥ 3 utwory | title asc |
| `label:<id>` | „Wesele” | etykieta nadana przez administratora, ≥ 1 utwór | title asc |

`genre` w całym API to gatunek obowiązujący: z Navidrome, gdy jest połączony i zna utwór, a w pozostałych przypadkach z tagu pliku.
Dawne id kolekcji z pełną ścieżką (`folder:/music/…`) nadal działa w `?category=`, ale API go nie zwraca.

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

Zlecanie, odsłuch i pobieranie wymagają pełnego dostępu (`403`). Tempo i długość się nie zmieniają (rubberband, formanty zachowane).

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
  Pliki > 3 h → `422`. Wyniki zostają na dysku; po przekroczeniu limitu nowe zastępują najdawniej używane (odsłuch i pobranie odnawiają plik). Wersje bez niepożądanych treści znikają jako ostatnie, dopóki zajmują najwyżej połowę limitu.
- UI: po `202` odpytuj GET co 0,5–1 s aż do `ready`/`error`.

### Tonacja utworu

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/tracks/{id}/key` | TrackKey. Zapisany wynik od razu; brakujący jest liczony w tle (`processing`, odpytuj co 1–2 s) |
| PUT 🔒 | `/api/tracks/{id}/key` | body `{"key":{"tonic":9,"mode":"minor"}}`: poprawka administratora dla wszystkich; `{"key":null}` przywraca wynik automatyczny. Zwraca TrackKey; `422` zła tonacja |
| GET 🔒 | `/api/settings/keys?limit=20&offset=0` | utwory z rozpoznaną, ale niepewną tonacją (poniżej 0,6), najczęściej słuchane pierwsze: `{total, known, tracks, items: [{track, key, alternative, confidence}]}`; `known` = utwory z tonacją, `tracks` = wszystkie |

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
- Całą bibliotekę na zapas liczy przebieg z `/api/settings/processing` (domyślnie wyłączone).

### Tempo utworu

Tempo (BPM) liczy się samo, w tle: jeden wątek, jeden utwór naraz, z najniższym priorytetem i dopiero wtedy, gdy nie trwa skan, zmiana tonacji, demo, rozpoznawanie tonacji ani przygotowywanie na zapas.
Pierwsze idą utwory, na które ktoś patrzy, potem najczęściej słuchane. Zmieniony plik liczy się od nowa, a do tego czasu obowiązuje poprzedni wynik.
Uderzenia wskazuje mała sieć [Beat This!](https://github.com/CPJKU/beat_this) (`backend/melodex/temponet.py`, trafność: `tools/tempo/WYNIKI.md`).

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/tracks/{id}/bpm` | `{"status": "ready", "bpm": …}`, gdzie `bpm` jest takie jak w `Track`; `processing` = czeka w kolejce (odpytuj co kilka sekund), `error` = ponowna próba najwcześniej po godzinie |
| PUT 🔒 | `/api/tracks/{id}/bpm` | `{"value": 128}` (20–400): poprawka dla wszystkich, zostaje także po zmianie pliku; `{"value": null}` przywraca wynik automatyczny. Odpowiedź jak wyżej |
| GET 🔒 | `/api/settings/bpm` | `{tracks, known, unsure, manual, waiting, failed}`, liczby utworów |

`sure: false` znaczy, że mniej niż 90% odstępów między uderzeniami zgadza się z wynikiem; UI pokazuje wtedy „ok. 124 BPM · niepewne”. `source`: `auto` | `manual`.
Funkcja `bpm` wyłączona w `/api/settings/processing` znika wszystkim, także administratorowi (`404`), i nic się nie liczy; wyniki zostają.

### Co pasuje do tego utworu

Podpowiedzi, co zagrać następne: zgodna tonacja i podobne tempo. Dla wszystkich, także bez konta. Po wyłączeniu `matching` w `/api/settings/processing` dostaje je tylko administrator.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/tracks/{id}/matches?limit=12` | Matches, `limit` 1–50, najlepsze pierwsze; `404` nieznany utwór albo wyłączone podpowiedzi |

```json
Matches = {
  "key": "used", "tempo": "used",     // po czym dobrano: used | unsure (wynik tego utworu jest niepewny) | unknown (nie ma wyniku) | off (wyłączona funkcja pitch albo bpm)
  "items": [{…Track, "fit": {
    "key": {"tonic": 4, "mode": "minor", "name": "e-moll (Em)"}, "relation": "near",   // same | relative (te same dźwięki, np. a-moll i C-dur) | near (sąsiednia na kole kwintowym); null, gdy nie dobrano po tonacji
    "bpm": 64.0, "pace": "half"}}]                                                     // same | half (dwa razy wolniejszy) | double; null, gdy nie dobrano po tempie
}
```

- Tempo różni się najwyżej o 6%, także od połowy i podwojenia.
- Liczą się tylko pewne dane: tonacja od 0,6 albo poprawiona przez administratora i tempo z `sure: true`. Gdy na pewno znamy tylko jedną cechę utworu, dobieramy po niej samej, a bez obu `items` jest puste.
- Kolejność jest stała: ta sama tonacja przed zgodną, to samo tempo przed połową i podwojeniem, mniejsza różnica tempa (z dokładnością do 2%), ten sam gatunek, popularność, `id`.
- Jedna wersja każdej piosenki, bez wersji tego utworu, i najwyżej dwa utwory jednego wykonawcy.
- Brakująca tonacja utworu liczy się w tle, jak po `GET /api/tracks/{id}/key`.

### Tonacja do mojego głosu

Podpowiada, o ile zmienić tonację, żeby melodia zmieściła się w czyimś głosie. Skalę melodii oddaje wszystkim, także bez konta, a podpowiedź widzi na stronie ten, kto może zmienić tonację: osoba z pełnym dostępem albo konto z demem w innych tonacjach. Po wyłączeniu `voice` w `/api/settings/processing` dostaje ją tylko administrator i liczą się tylko utwory, które otworzy, a po wyłączeniu `pitch` nie dostaje jej nikt.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/tracks/{id}/voice` | `{"status": "ready", "scale": {"low": 57, "high": 74}}`: skrajne dźwięki melodii jako numery MIDI (60 = C4, jeden to półton); `404` nieznany utwór albo wyłączona funkcja |
| GET, PUT, DELETE | `/api/me/voice` | głos zalogowanej osoby, docs/KONTA.md; głos gościa zostaje w jego przeglądarce |

`status`: `ready` (`scale: null` = nikt nie śpiewa tu wyraźnej melodii, np. rap) | `processing` (liczy się z gotowego wokalu, odpytuj co kilka sekund) | `splitting` (utwór właśnie się rozdziela) | `no_stems` (nie ma ani skali, ani wokalu) | `error` (ponowna próba najwcześniej po godzinie).

- Skalę liczy `backend/melodex/melody.py` z wokalu, który rozdzielił kontener separacji: bez sieci neuronowej, w osobnym procesie i jednym wątku. Utwór, na który ktoś patrzy, idzie pierwszy, a pozostałe rozdzielone liczą się same, gdy nie trwa nic ważniejszego.
- Wynik zostaje w bazie także wtedy, gdy kontener usunie ścieżki, ktoś wyłączy separację albo utwór zniknie z biblioteki i wróci. Należy do nagrania: przeniesiony plik zachowuje skalę, inny pod tą samą ścieżką nie, a po rozdzieleniu od nowa liczy się ona jeszcze raz.
- Skrajny dźwięk musi trwać łącznie co najmniej 0,4 s i 0,7% czasu śpiewu, więc pojedyncze okrzyki i pomyłki się nie liczą. Krótki dźwięk daleko od śpiewu z 10 sekund przed nim i po nim liczy się tylko wtedy, gdy melodia dochodzi do niego krokami; inaczej to zwykle chórek albo pomyłka o oktawę. Cichych resztek instrumentów też nie bierze pod uwagę, dlatego utwór bez śpiewu ma `scale: null`. Chórki i ozdobniki, które słychać w wokalu, mogą jednak poszerzyć skalę.
- O ile zmienić tonację, liczy strona (`web/js/voice-fit.js`): najmniejsza zmiana, przy której melodia mieści się w głosie, także śpiewana oktawę niżej albo wyżej niż w nagraniu. Taka oktawa liczy się jak 4 półtony, więc wygrywa dopiero, gdy oszczędza większą zmianę. Gdy melodia nie mieści się nigdzie, wygrywa zmiana, przy której wystaje najmniej.
- Śpiew do mikrofonu rozpoznaje sama przeglądarka (`web/js/voice-pitch.js`): nic nie jest nagrywane ani wysyłane. Przeglądarki dają mikrofon tylko stronom z HTTPS; bez niego dźwięki wybiera się z listy.

### Limit i folder plików

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/pitch` | PitchSettings |
| PUT 🔒 | `/api/settings/pitch` | dowolny podzbiór `{"limit_mb":2048,"kept_limit_mb":4096,"location":"/mnt/dysk"}` → PitchSettings. `location: null` = folder domyślny. `422` zły limit albo folder (poza `allowed_roots`, nie istnieje, bez prawa zapisu), `409` folder zmieniany w trakcie renderowania lub przenoszenia |

```json
PitchSettings = {
  "limit_mb": 2048, "min_limit_mb": 100, "max_limit_mb": 1048576,
  "location": null,                                  // wybrany folder; pliki trafiają do podfolderu melodex-tonacje
  "path": "/opt/melodex/data/cache/pitch",           // gdzie pliki są zapisywane teraz
  "default_path": "/opt/melodex/data/cache/pitch",
  "files": 14, "used_bytes": 152000000, "free_bytes": 6900000000,
  "kept_files": 9, "kept_bytes": 74000000, "kept_limit_mb": 4096,   // wersje bez niepożądanych treści (całe utwory w oryginalnej tonacji) mają osobny limit; `files` i `used_bytes` ich nie liczą
  "moving": false,                                   // trwa przenoszenie do nowego folderu (w tle)
  "warning": null                                    // np. wybrany dysk był niedostępny przy starcie usługi
}
```

`MELODEX_PITCH_CACHE_MB` to tylko wartość początkowa, dopóki limitu nie zmieniono w panelu.

### Wygląd sklepu

Nazwa, logo, kolor i powitanie wspólne dla wszystkich odwiedzających. Jasność i kontrast każdy wybiera osobno w swojej przeglądarce.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/brand` | `Brand` |
| GET | `/api/brand/logo?v=` | PNG; `404` bez własnego logo |
| GET | `/api/brand/icon/{kind}?v=` | kwadratowa ikona PNG z logo; `kind`: `tab` (64 px), `192`, `512`, `apple` (180 px), `maskable` (512 px); `404` bez logo |
| GET | `/api/brand/style.css?v=` | zmienne CSS z kolorem sklepu; puste przy kolorze domyślnym |
| PUT 🔒 | `/api/settings/brand` | `{name, color, welcome_title, welcome_text}` -> `Brand`; pola pominięte zostają bez zmian, `color: null` = domyślny. `422`: nazwa 1–40 znaków, tytuł do 80, opis do 500, kolor `#rrggbb` |
| DELETE 🔒 | `/api/settings/brand` | przywraca wszystko, co domyślne, i usuwa logo -> `Brand` |
| GET 🔒 | `/api/settings/brand/palette?color=%23rrggbb` | podgląd: `{dark: {"--accent-soft": "#…", …}, light: {…}}`; bez `color` domyślne odcienie |
| POST 🔒 | `/api/settings/brand/logo` | sprawdza plik i zwraca `Logo` z adresem `data:`, niczego nie zapisuje |
| PUT 🔒 | `/api/settings/brand/logo` | treść to plik PNG, JPEG albo WebP (do 2 MB i 16 mln pikseli, boki najwyżej 8:1) -> `Brand`; `413` za duży, `422` inny plik, także SVG |
| DELETE 🔒 | `/api/settings/brand/logo` | -> `Brand` |

- `Brand = {name, color, welcome_title, welcome_text, logo: Logo | null, icon, touch_icon, style}`; trzy ostatnie to gotowe adresy albo `null`.
- `Logo = {url, width, height, plate: "light" | "dark" | null, wide}`. `plate`: przezroczyste logo potrzebuje jasnej podkładki w ciemnym motywie albo ciemnej w jasnym. `wide`: logo zastępuje nazwę na pasku.
- Teksty są zwykłe, UI wstawia je jako tekst. Adresy zawierają wersję (`v`), więc wolno je długo buforować.
- Serwer wpisuje te same dane w `index.html` (nazwa, logo, arkusz koloru, `<meta name="melodex-brand">`) i w `manifest.webmanifest`; `ETag` obu zmienia się po zmianie ustawień.
- Odcienie liczy `backend/melodex/brand.py`: osobno dla jasnego i ciemnego motywu, z kontrastem tekstu co najmniej 4,5:1. Duży kontrast ma własne kolory.
- Logo leży w `<katalog danych>/brand/logo-<wersja>.png`, a jego zapis także w bazie, więc wchodzi do kopii zapasowej. Reszta jest w bazie (tabela `settings`, klucz `brand`).
- Nazwa sklepu trafia też do nadawcy i treści e-maili oraz do nazwy pobieranego pliku ZIP.

### Strona główna i ogłoszenie

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/home` | `{sections: ["featured", …], picked: {title, href, items: [Track]} \| null, packs: [PackSummary] \| null, notice: {id, text, kind, link, label} \| null, hint}`; tylko włączone sekcje, po kolei, a dla zalogowanego w jego układzie. `hint`: pokaż zachętę do personalizacji. `no-store`, bo wynik zależy od osoby |
| GET 🔒 | `/api/settings/home` | `{sections: [{id, on}], list_id, title, notice, notice_active, lists: [{id, name, count}]}`; `lists` to własne listy administratora i ta już wybrana |
| PUT 🔒 | `/api/settings/home` | `{sections, list_id, title}` -> jak GET. `sections` musi mieć każdą sekcję dokładnie raz. `422`: włączona półka bez listy albo cudza lista |
| GET, PUT 🔒 | `/api/settings/track-page` | układ strony utworu: `{sections: [{id, on}], default: [{id, on}]}`; `PUT` przyjmuje `{sections}` z każdą sekcją dokładnie raz, inaczej `422`. `on: false` ukrywa sekcję wszystkim, ale nie wyłącza funkcji |
| PUT 🔒 | `/api/settings/notice` | `{text, kind: info \| important, audience: all \| guests \| users \| limited \| group, group_id, link, label, until: "RRRR-MM-DD" \| null}` -> jak GET. `422`: pusta treść lub ponad 300 znaków, adres inny niż `http(s)://…` i `#/…`, miniona data |
| DELETE 🔒 | `/api/settings/notice` | -> jak GET |

- Sekcje: `featured`, `picked`, `packs`, `new`, `popular`, `recent`, `foryou`, `mygenres`, `followed`, `label`, `collection`, `genre`, `decade`. `picked`, `popular`, `mygenres` i `followed` są domyślnie wyłączone.
- Sekcje strony utworu: `listen`, `demo_versions`, `clean`, `pitch`, `stems`, `lyrics`, `content`, `versions`, `artist`, `matching`, `similar`, `collection`, `comments`. `GET /api/tracks/{id}` podaje tylko te, których administrator nie ukrył, jednakowo dla wszystkich; strona pokazuje z nich te, do których osoba ma prawo i które mają treść. Nagłówek z okładką jest stale na górze.
- `packs` (12 pierwszych paczek) jest włączona, ale w `GET /api/home` pojawia się dopiero, gdy sklep ma widoczną paczkę.
- `picked` to 12 pierwszych utworów z listy, które są w bibliotece. Nazwa i autor listy nie wychodzą na zewnątrz, a `href` jest tylko przy liście publicznej.
- `limited` to zalogowani bez pełnego dostępu. `until` jest ostatnim dniem według zegara serwera.
- `id` ogłoszenia zależy od treści, więc zamknięte przez kogoś wraca dopiero po zmianie. Tekst jest zwykły, UI wstawia go jako tekst.

### Podgląd linku do utworu

Adres utworu to `/#/t/{id}`, a tego, co stoi po `#`, komunikatory nie wysyłają do serwera. Przycisk „Udostępnij” na stronie utworu daje więc `/u/{id}`.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET, HEAD | `/u/{id}` | strona HTML z opisem utworu dla komunikatora, która od razu przenosi człowieka do `../#/t/{id}`: `og:title` („Wykonawca – Tytuł”), `og:description`, `og:site_name`, `og:url`, `og:image` z wymiarami, `twitter:card`, `noindex`. Gdy utworu nie ma albo funkcja jest wyłączona, `303` pod ten sam adres, bez żadnych danych |
| GET, PUT 🔒 | `/api/settings/link-preview` | `{enabled, site, reachable, example: {id, shop, title, text, image, side} \| null}`; `PUT` przyjmuje `{enabled}`. `example`: jak wyjdzie link do najnowszego utworu z okładką, `image` to ścieżka w sklepie, a `side` bok obrazka w pikselach |

- Domyślnie włączony, w `/api/auth/me` jako `link_preview`. Po wyłączeniu „Udostępnij” daje `/#/t/{id}`, a wysłane wcześniej `/u/{id}` dalej otwierają utwór.
- Widać tylko to, co gość widzi w katalogu (połączenie z `get_conn`). Opis zachęca do fragmentu, bo gość słyszy najwyżej demo, a przy wyłączonym demie tylko do zajrzenia do katalogu.
- `og:image` to okładka 600 × 600, zawsze poniżej 400 kB (WhatsApp pomija obrazki ponad 600 kB). Zamiast okładki, której nie ma albo jest mniejsza niż 200 px, jest logo sklepu, a bez niego znak Melodexa, 512 × 512.
- Roboty komunikatorów (`User-Agent` z `facebookexternalhit`, `WhatsApp/`, `TelegramBot` i podobne) dostają tę samą stronę bez przenoszenia, bo inaczej część z nich czytałaby opis strony głównej.
- Pełny adres to „Adres tej strony” z ustawień poczty albo `Host` i protokół z żądania (także z `X-Forwarded-Proto`); pierwszeństwo ma ten, który może działać poza domową siecią. Przy dziwnym nagłówku `Host` strona nie ma `og:url` ani `og:image`.
- `reachable: false`: adres z domowej sieci (`192.168.…`, `.local`, sama nazwa), więc komunikator go nie otworzy.
- Odpowiedzi mają `no-store`, `nosniff` i CSP bez skryptów, a dane utworu są zakodowane w HTML.

### Powiadomienia klientów

`GET /api/settings/inbox` 🔒, `PUT /api/settings/inbox` 🔒: włączniki dzwonka `{on, followed, watched, request, access, access_reply, support_reply, broadcast}`, wszystkie domyślnie `true`. `PUT` przyjmuje dowolny podzbiór i zwraca całość. Wyłączenie niczego nie kasuje. Nie widać, kto co dostał.

E-mail z nowościami, domyślnie wyłączony (po stronie klienta: KONTA.md):

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET, PUT 🔒 | `/api/settings/digest` | `{enabled, weekday, hour, count, intro, mail, subscribers: {week, month}, state, next}`; `PUT` przyjmuje podzbiór pierwszych pięciu. `409`: włączenie bez działającej poczty |
| GET 🔒 | `/api/settings/digest/preview` | `{subject, text, html, recent, empty}`: wiadomość dla zalogowanego administratora; `recent: false` = w ostatnim tygodniu nic nie przybyło, więc są starsze utwory |
| POST 🔒 | `/api/settings/digest/test` | wysyła ją na adres zalogowanego administratora -> `{to}`; `409` bez poczty lub utworów, `422` z opisem błędu serwera poczty |

- `weekday`: 0 = poniedziałek; `hour`: 0–23 według zegara serwera; `count`: 3–20 utworów w jednej części; `intro`: do 500 znaków. Co miesiąc = pierwszy taki dzień miesiąca.
- `subscribers` to same liczby, bez zablokowanych kont. `state` to ostatnia wysyłka: `{slot, at, sent, empty, failed, waiting, error}` albo `null`; `empty`: osoby, dla których nic nowego nie było, `waiting`: czekają na ponowną próbę.
- Wysyła jeden wątek, po jednej wiadomości z sekundą przerwy. Termin osoby zapisuje się przed oddaniem wiadomości, więc po restarcie nikt nie dostaje jej drugi raz; gdy połączenie padnie w trakcie oddawania, nie ma powtórki. Odrzucony adres dostaje 3 próby co 15 minut i nie zatrzymuje reszty. Gdy nie działa sama poczta, wszyscy czekają 30 minut. Termin spóźniony o ponad dobę przepada.

### Paczki utworów

Gotowe zestawy ułożone przez administratora. Bez cen: dema dla każdego, a „Pobierz całość” to zwykłe `POST /api/download/zip` z utworami paczki, więc z pełnym dostępem i limitem pobrań.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/packs` | `{items: [PackSummary]}`: widoczne paczki, w których jest choć jeden utwór, po kolei. Gdy paczki są wyłączone, pusta lista |
| GET | `/api/packs/{id}` | PackSummary oraz `on` i `items: [{item_id, track, title, artist}]`. `404` dla szkicu i przy wyłączonych paczkach, poza administratorem |
| GET | `/api/packs/{id}/cover?size=300` | własna okładka, JPEG (64–1000). `404`, gdy jej nie ma. Z `v` z `cover_url` przeglądarka trzyma ją bez końca |
| GET 🔒 | `/api/settings/packs` | `{on, max_tracks, items: [PackSummary]}`, razem ze szkicami |
| PUT 🔒 | `/api/settings/packs` | `{on}` -> jak GET. Wyłączenie niczego nie kasuje |
| PUT 🔒 | `/api/settings/packs/order` | `{ids}`: wszystkie paczki po kolei -> jak GET. `409`, gdy lista jest nieaktualna |
| POST 🔒 | `/api/packs` | `{name, description, track_ids}` -> `201`, paczka jak w GET. Nowa jest szkicem na początku listy |
| PATCH 🔒 | `/api/packs/{id}` | dowolne z `{name, description, visible}`. `422`: zła nazwa (1–80 znaków), opis ponad 500 znaków, pokazanie pustej paczki |
| DELETE 🔒 | `/api/packs/{id}` | `204` |
| POST 🔒 | `/api/packs/{id}/items` | `{track_ids}` -> `{added, pack}`. Dopisuje na końcu te, których jeszcze nie ma. `422` powyżej 200 utworów |
| DELETE 🔒 | `/api/packs/{id}/items` | `{item_ids}` -> paczka |
| PUT 🔒 | `/api/packs/{id}/order` | `{item_ids}`: wszystkie pozycje po kolei -> paczka. `409`, gdy lista jest nieaktualna |
| PUT 🔒 | `/api/packs/{id}/cover` | w treści plik JPG, PNG albo WebP -> paczka. Te same granice co przy okładce utworu (`413`, `422`) |
| DELETE 🔒 | `/api/packs/{id}/cover` | wraca mozaika -> paczka |

- PackSummary: `{id, name, description, visible, track_count, missing, hidden, total_duration, cover_url, cover_track_ids, updated_at}`. `track_count` i czas liczą utwory, które są w bibliotece, a `missing` te, których pliku nie ma.
  `hidden`: ile z `track_count` jest ukrytych przed klientami. Dla klientów zawsze 0, bo ich `track_count` już ich nie liczy. `cover_url: null` = mozaika z `cover_track_ids` (0–4).
- Utwór, którego plik zniknął, widzi tylko administrator (`track: null`). Gdy plik wróci, wraca na swoje miejsce.
- Okładki leżą w `covers/` razem z okładkami utworów, więc obejmuje je też kopia zapasowa.

### Własne podstrony

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/pages` | `{items: [{slug, title, footer, signup, consent}], consents: [{id, slug, title, version}]}`: widoczne strony, po kolei, i te, na które trzeba się zgodzić przy zakładaniu konta. Gdy strony są wyłączone, puste listy |
| GET | `/api/pages/{slug}` | `{slug, title, body, updated_at, visible, on}`. `404` dla szkicu i przy wyłączonych stronach, poza administratorem |
| GET 🔒 | `/api/settings/pages` | `{on, items: [{id, slug, title, body, visible, footer, signup, consent, version, consents, updated_at}]}` |
| PUT 🔒 | `/api/settings/pages` | `{on}` -> jak GET. Wyłączenie niczego nie kasuje |
| PUT 🔒 | `/api/settings/pages/order` | `{ids}`: wszystkie strony po kolei -> jak GET. `409`, gdy lista jest nieaktualna |
| POST 🔒 | `/api/settings/pages` | `{title, slug, body, visible, footer, signup, consent, renew}` -> `201`, jak GET oraz `page` |
| PUT 🔒 | `/api/settings/pages/{id}` | jak wyżej, zawsze komplet pól |
| DELETE 🔒 | `/api/settings/pages/{id}` | -> jak GET |

- `footer`: link w stopce, `signup`: link przy zakładaniu konta. `409`: adres ma już inna strona. `422`: pusty tytuł, zły adres (`a-z`, `0-9`, myślniki, do 60 znaków), treść ponad 50 000 znaków, pokazanie strony bez treści.
- `body` to zwykły tekst: `## nagłówek`, `### mniejszy`, `**pogrubienie**`, `- lista`, `1. lista`, `[napis](adres)`. Serwer nie robi z niego HTML. `web/js/markup.js` buduje z niego elementy, a linki dopuszcza tylko do `http(s)://`, `mailto:` i `#/`.

### Pobranie swoich danych

`GET /api/me/export` 👤 → plik ZIP: `dane.json` (wszystko, co sklep ma o tym koncie), arkusze CSV z tym, co ktoś ma na koncie, zdjęcie i `czytaj.txt`. Najwyżej 5 plików na 10 minut, potem `429`.

- Wyłącznik: `data_export` w `/api/settings/accounts` (domyślnie `true`), w `features` jako `my-data`. Po wyłączeniu `403`.
- Nie ma w nim cudzych danych, haseł ani linków, a utwór ukryty przed tą osobą nie zdradza tytułu.
- Nowa tabela z danymi osoby musi trafić do `data_export.collect` albo do `SKIPPED` z powodem; pilnuje tego `test_data_export.py`.

### Zgody

Strona z `consent: true`, która jest widoczna, wymaga zgody klienta. Każda zmiana jej treści dostaje kolejny numer wersji, a tekst wersji zostaje na zawsze, także po usunięciu strony.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 👤 | `/api/me/consents` | `{due: [{id, slug, title, version, again}], items: [{page_id, title, version, at}]}`: czego brakuje i na co ta osoba już się zgodziła |
| POST 👤 | `/api/me/consents` | `{accepted: [{id, version}]}` -> jak GET. `409`, gdy czegoś brakuje albo treść zmieniła się w międzyczasie |
| GET 👤 | `/api/me/consents/{id}/{version}` | `{version, title, body, at}`: treść, na którą ta osoba się zgodziła |
| GET 🔒 | `/api/settings/pages/{id}/versions` | `{items: [{version, title, body, created_at, accepted}]}`, od najnowszej; `accepted`: ile kont zgodziło się na tę wersję |

- `POST /api/auth/register` przyjmuje `accepted` tak samo. Bez kompletu aktualnych zgód: `422` i konto nie powstaje.
- `GET /api/auth/me` ma `consents_due` (jak `due`), gdy czegoś brakuje. Strona zasłania wtedy sklep prośbą o zgodę; pozostałych endpointów serwer nie blokuje.
- `renew: false` przy zapisie strony: nowa treść dostaje numer wersji, ale wcześniejsze zgody nadal się liczą. Domyślnie `true`.
- Administrator i podgląd jako klient nie potrzebują zgody. `consents: {accepted, accounts}` w ustawieniach: ile kont ma ważną zgodę i ile powinno.

### Personalizacja

`GET /api/settings/personal` 🔒, `PUT /api/settings/personal` 🔒: włączniki `{on, layout, genres, followed, tiles, start, hint}`, wszystkie domyślnie `true`. `PUT` przyjmuje dowolny podzbiór i zwraca całość.

- `on` to główny włącznik. `layout`: własny układ strony głównej, `genres`: ulubione gatunki, `followed`: półka obserwowanych we własnym układzie (działa tylko z `layout`), `tiles`: wielkość kafli, `start`: strona startowa, `hint`: zachęta na stronie głównej.
- Wyłączenie niczego nie kasuje. Klient widzi wtedy układ sklepu, a po włączeniu wracają jego wybory. Administrator nie widzi wyborów poszczególnych osób.
- Endpointy klienta: KONTA.md, „Personalizacja”.

### Kończące się dostępy 🔒

Karta w Ustawienia → Użytkownicy: komu pełny dostęp niedługo minie, komu niedawno minął i przedłużanie wielu osób naraz. Bez administratorów i zablokowanych.

- `GET /api/settings/ending?days=14` → `{"reminder": true, "days": 14, "soon": {"total": 2, "items": [{"id", "name", "email", "access_until", "days": 3, "group": null}]}, "ended": {…}}`.
  `days` od 1 do 90 w obie strony od dzisiaj; w elemencie to liczba dni do końca (0 = ostatni dzień, ujemna = minął). `group`: nazwa grupy, z której wynika termin. Najwyżej 500 osób w części.
- `PUT /api/settings/ending` `{"reminder": false}` ukrywa sprawę `ending` na Pulpicie. Karta działa dalej.
- `POST /api/settings/ending/extend` `{"people": [{"id": 7, "access_until": "2026-12-30"}], "by": "30d", "leave_group": false, "check": true}`
  → `{"changed": 1, "people": [{"id", "name", "from", "to": "2027-01-29", "group": null, "reason": null}]}`.
  - `by`: `30d`, `3m`, `1y`, `date` (z `until`) albo `forever` (`to` ma wtedy null). Liczy się od obecnego końca, gdy dostęp trwa, a od dzisiaj, gdy minął. Miesiące są kalendarzowe.
  - `check: true` tylko pokazuje, co się stanie. Bez tego wszystko zapisuje się w jednej transakcji, z osobnym wpisem w dzienniku kont.
  - `reason`: dlaczego osoba zostaje bez zmian, np. termin jest już inny niż `access_until` z żądania (dlatego powtórzone żądanie nie dodaje dni drugi raz) albo dostęp trwa już dłużej niż do wybranego dnia.
  - Termin osoby w grupie ustala grupa. `leave_group: true` wypisuje ją z grupy i zostawia jej limit pobrań; bez tego jest pomijana.

### Dzielenie konta 🔒

Ostrzega, gdy z jednego konta korzysta naraz (w tym samym kwadransie) więcej urządzeń, niż ustawił administrator. Niczego nie blokuje. Zapisuje tylko liczby: ile urządzeń i z ilu adresów, bez samych adresów. Administratorzy są pomijani.

- `GET /api/settings/sharing` → `{"on": true, "limit": 3, "items": [{"user": {"id", "name", "email"}, "since", "last_at", "devices": 6, "addresses": 4, "days": 3}]}`. `devices` i `addresses` to najwięcej naraz, `days`: w ilu dniach się powtórzyło. Ostrzeżenie znika po 60 dniach ciszy.
- `PUT /api/settings/sharing` `{"on"?, "limit"? 1–20}` → to samo. Wyłączenie kasuje zebrane liczby.
- `POST /api/settings/sharing/{user_id}/fine`: w porządku, przez 30 dni bez ostrzeżeń o tym koncie, `204`.

To samo urządzenie po ponownym zalogowaniu liczy się raz, ale dwie przeglądarki na jednym komputerze to dwa urządzenia, a telefon, który przeszedł z Wi-Fi na sieć komórkową, może policzyć się jako drugi adres. Liczba jest więc wskazówką, nie dowodem.

### Dziennik zmian 🔒

Kto i co zmienił w sklepie, w jednej liście z dziennikiem kont (`/api/users/log`). Zostaje 5000 ostatnich wpisów.

- `GET /api/settings/journal?area=&actor=&q=&limit=50&offset=0` → `{"on", "total", "areas": [{"id": "tracks", "name": "Utwory"}], "actors": ["Anna"], "items": [{"id", "at", "actor", "helper", "area", "text", "action", "target", "detail"}]}`, od najnowszych. `text` to gotowe zdanie; w wpisach z dziennika kont jest `null`, a rodzaj zmiany podaje `action`.
- `PUT /api/settings/journal` `{"on": false}` przestaje zapisywać nowe wpisy. Dziennik kont zapisuje się zawsze.

Wpis powstaje po udanym żądaniu administratora albo pomocnika. Nie ma w nim haseł ani treści wiadomości. Każda trasa zapisu musi być w `journal.ENTRIES` albo, z powodem, w `journal.SKIPPED`; pilnuje tego `test_journal.py`.

### Pełny utwór z linku

Wybrana osoba bez konta słucha jednego utworu w całości pod adresem `#/pelny/{token}`. Działa także dla utworu ukrytego przed klientami.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/track-links?track_id=` | `{"on", "items": [Link]}`, od najnowszego |
| PUT 🔒 | `/api/settings/track-links` | `{"on": false}` odbiera dźwięk wszystkim linkom od razu, `true` przywraca te z ważnym terminem |
| POST 🔒 | `/api/settings/track-links` | `{"track_id", "days": 1–365, "plays": 1–1000 \| null, "note"}` → `201` Link; `409`, gdy wyłączone albo jest już 500 linków |
| DELETE 🔒 | `/api/settings/track-links/{id}` | usuwa link, `204` |
| DELETE 🔒 | `/api/settings/track-links` | usuwa tylko te, które i tak nie działają |
| GET | `/api/full/{token}` | `{"track": {"title", "artist", "album", "duration", "format", "cover_url"}, "until", "left"}`; `404` z powodem. Niczego nie zużywa |
| POST | `/api/full/{token}/listen` | zalicza odsłuch → `{"stream_url", "left"}`; `409`, gdy odsłuchy się skończyły |
| GET | `/api/full/{token}/stream?pass=` | dźwięk, z Range; `403` bez ważnej przepustki z `listen` |

`Link = {id, path, track: {id, title, artist}, note, until, plays, plays_max, created_at, last_at, author, state: "ok"|"expired"|"spent"|"gone"}`. Przepustka jest ważna przez dwie długości utworu i 15 minut, więc odświeżenie strony nie zużywa kolejnego odsłuchu.
Strona nie ma przycisku pobierania, ale dźwięk odtwarzany w przeglądarce da się technicznie zapisać. Link nie zabezpiecza przed kopiowaniem.

### Pulpit

`GET /api/settings/dashboard` 🔒: sprawy do załatwienia i skrót tego, co się dzieje. Zbiera dane z pozostałych modułów, `Cache-Control: no-store`.

```json
{
  "todo": [{"kind": "requests", "count": 3}],       // tylko to, co wymaga działania, w kolejności pokazywania
  "unavailable": ["queue"],                         // źródła, których nie dało się odczytać; ich część ma null
  "accounts": {"total": 60, "new": 2, "latest": [{"name": "Ola", "created_at": "…"}]},          // new: ostatnie 7 dni
  "library": {"tracks": 621, "scan": {"running": false, "processed": 621, "total": 621, "last_scan": "…"}},
  "processing": {"run": {"scanning": false, "done": 40, "left": 60, "seconds": 3600, "finish": "2026-12-27T05:10"}, "next": null, "last_failed": 0, "lyrics_failed": 0},
  "queue": {"state": "online", "paused": false, "waiting": 3, "failed": 0, "now": [{"kind": "stems", "title": "…", "artist": "…", "progress": 0.4}]},
  "first_steps": {"on": false, "steps": [ … ]},     // jak w „Pierwszych krokach” niżej
  "server": {"ok": false, "problems": 2}            // tylko gdy działa moduł „Stan serwera”
}
```

- `kind`: `folders` (niedostępne foldery), `scan_errors` (nieodczytane pliki), `scan`, `update`, `update_stems`, `queue` (nieudane zadania), `processing` (błędy ostatniego
  przygotowywania), `server` (problem ze „Stanu serwera”, ma też `id`, `title`, `hint`), `access` (prośby o dostęp),
  `reports` (utwory ze zgłoszonymi pomyłkami),
  `sharing` (konta, które wyglądają na dzielone),
  `ending` (komu dostęp skończy się w ciągu 7 dni; można wyłączyć w „Kończących się dostępach”), `requests`, `visibility` (nowe pliki, które czekają ukryte na decyzję), `comments`, `mail` (poczta wyłączona; nie ma jej, dopóki widać pierwsze kroki).
- `queue` bez zainstalowanego kontenera to `{"state": "not_installed"}`. Na odpowiedź kontenera czeka się razem najwyżej 2 s, potem źródło jest niedostępne.
- `run` jest `null`, gdy nic nie trwa; `done` i `left` to suma prac, `finish` to czas serwera, a `seconds` i `finish` są `null`, dopóki nie wiadomo.

### Pierwsze kroki

`GET /api/settings/first-steps` 🔒: krótka lista rzeczy do ustawienia w nowym sklepie. Włącza ją założenie pierwszego konta administratora (`setup: "new"`); w sklepie, który działał wcześniej, jest wyłączona.

```json
{
  "on": true,            // lista jest włączona i zostało na niej coś do zrobienia
  "steps": [{"id": "music", "state": "done"}, {"id": "brand", "state": "todo"}, {"id": "mail", "state": "skipped"}, {"id": "access", "state": "todo"}],
  "tracks": 621, "full": false   // full: nowe konto od razu słucha całych utworów
}
```

- Stan wynika z ustawień sklepu: `music` (są utwory albo trwa skan), `brand` (własna nazwa albo logo), `mail` (poczta włączona), `access` (administrator zapisał `new_access` w `/api/settings/accounts` albo wysłał `access: true`).
- `PUT /api/settings/first-steps` 🔒 przyjmuje dowolne z `{on, skipped: ["mail"], access}` i zwraca całość. `skipped` to pełna lista pominiętych kroków, `access: true` znaczy „zostaje tak, jak jest”. Włączenie wyłączonej listy przywraca pominięte kroki, chyba że żądanie podaje własne `skipped`.
- Gdy każdy krok jest zrobiony albo pominięty, lista wyłącza się sama i nie wraca, nawet jeśli potem coś się zmieni. Włączona wtedy ręcznie, też od razu się wyłączy.

### Aktualizacje

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/update` | `{enabled, time: "04:00", server_time: "02:35", melodex: Part, stems: Part}` |
| GET 🔒 | `/api/settings/update/log?part=melodex\|stems` | `{"text": "…"}`: przebieg ostatnich aktualizacji kontenera (domyślnie `melodex`) z konsoli i z panelu (koniec dziennika, do 64 KB, bez kolorów); puste, gdy żadnej jeszcze nie zapisano. Dla `stems`: `503` kontener nie odpowiada, `409` ma wersję bez dziennika |
| PUT 🔒 | `/api/settings/update` | dowolne z `{enabled, time}`: automatyczna aktualizacja obu kontenerów, domyślnie wyłączona. `time` to pełna godzina albo pół (`04:00`, `23:30`), domyślnie `04:00`, według zegara kontenera; aktualizacja zaczyna się do 10 minut później |
| POST 🔒 | `/api/settings/update/run` | aktualizuje oba kontenery teraz; `409`, gdy w kontenerze nie ma jeszcze usługi aktualizacji |

`Part = {state: online|offline|not_installed, version, commit, supported, pending, busy, last: {state: waiting|running|ok|error, at, message} | null}`.
Podczas aktualizacji Melodexa API przez chwilę nie odpowiada. Stems czeka najpierw na koniec zleconych zadań (najwyżej 6 godzin).

### Kopia zapasowa

Baza w jednym pliku ZIP: `manifest.json` (wersja aplikacji i schematu, data, suma SHA-256) i `melodex.db` ze zdjęciami profilowymi
oraz okładki utworów i paczek przesłane przez administratora (`covers/*.jpg`). Bez muzyki, także wgranej przez stronę, dem, tonacji, okładek z plików i ścieżek. Pliki `<dane>/archives/melodex-<wersja>-RRRRMMDD-GGMMSS-{reczna|nocna|przed}.zip` (czas kontenera, prawa 0600) są niezależne
od kopii bazy, które robi `update` (`<dane>/backups/*.db`).

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/backup` | Backup |
| PUT 🔒 | `/api/settings/backup` | `{enabled, at: "GG:MM", keep: 1–60}` → Backup. Kopia nocna, domyślnie włączona, 03:00, 7 sztuk |
| POST 🔒 | `/api/settings/backup` | tworzy kopię → `201` Backup; `409` trwa inna operacja albo jest już 20 ręcznych, `500` nie udało się (powód także w `error`) |
| POST 🔒 | `/api/settings/backup/upload` | surowa treść pliku (do 1 GB) → `{created_at, version, size}`. Tylko sprawdza archiwum i odkłada je na godzinę; `413` za duży, `422` to nie jest kopia |
| POST 🔒 | `/api/settings/backup/{name}/link` | `{password}` → `{url}`: adres jednego pobrania, ważny 60 s i tylko dla tego konta |
| GET 🔒 | `/api/settings/backup/download/{token}` | plik; `404`, gdy żeton jest zużyty albo wygasł |
| POST 🔒 | `/api/settings/backup/{name}/delete` | `{password}` → Backup |
| POST 🔒 | `/api/settings/backup/{name}/restore` | `{password}` → `202 {created_at}`; `name` = `upload` przywraca przysłany plik. `422` z powodem, gdy kopia nie przejdzie sprawdzenia (nic się wtedy nie zmienia) |

```json
Backup = {
  "enabled": true, "at": "03:00", "keep": 7, "max_keep": 60, "max_manual": 20, "next": "2026-12-28T03:00",
  "busy": false, "restoring": false,
  "items": [{"name": "melodex-1.3.0-20261227-030012-nocna.zip", "kind": "manual|nightly|before_restore", "created_at": "2026-12-27T02:00:12Z", "size": 9400000}],
  "last": null,      // najnowsza pozycja z items
  "error": null,     // {at, message}, gdy ostatnia próba się nie udała
  "restore": null    // {at, ok, error, created_at}: wynik ostatniego przywracania, przez 7 dni
}
```

Hasło to hasło zalogowanego administratora: `403` złe, `429` wspólnie z logowaniem. Po `202` usługa startuje od nowa: zapisuje obecny stan jako
kopię `before_restore`, podmienia bazę jedną transakcją i migruje ją zwykłą drogą. Sesje, linki do hasła i klucz ciasteczek z kopii nie wracają,
więc udane przywrócenie to `401` na `GET /api/settings/backup`. Gdy sesja nadal działa i `restoring` jest `false`, wróciła poprzednia baza, a powód jest w `restore`.
Odrzucane są kopie z nowszego schematu, z obcymi wyzwalaczami lub widokami, bez aktywnego administratora i z folderami muzyki spoza dozwolonych.

### Stan serwera

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/status` | ServerStatus: problemy i dane do karty „Stan serwera”. Tylko odczyt, `Cache-Control: no-store` |

```json
ServerStatus = {
  "ok": false,
  "problems": [{"id": "disk", "level": "error", "title": "…", "hint": "co zrobić", "target": "demo-limit"}],  // najpoważniejsze pierwsze; level: error | warn
  "version": "1.3.0", "commit": "a1b2c3d", "started_at": "2026-12-26T10:00:00Z", "uptime": 86400,             // sekundy od startu usługi
  "cpu": {"cpus": 2, "percent": 12},                 // cały kontener od poprzedniego odczytu; percent null = za mało odczytów
  "memory": {"total": 1073741824, "available": 671088640, "source": "meminfo"},   // meminfo | cgroup
  "disk": {"total": 8589934592, "used": 2791728742, "free": 5798205850},          // dysk z danymi Melodexa
  "sizes": {"demo": 432013312, "pitch": 159383552, "covers": 100663296, "undo": 41943040, "backups": 220200960}, "pitch_own_disk": false,
  "database": {"bytes": 25165824, "backups": 10, "last_backup": "2026-12-24T03:07:00Z"},
  "folders": [{"path": "/music", "state": "ok"}],    // ok | empty | missing | unreadable | timeout | null
  "stems": {"enabled": true, "state": "online", "version": "1.2.2", "active": true, "queued": 3},   // state jak w /api/settings/stems albo null
  "scan": {"running": false, "processed": 60, "total": 60, "last_scan": "…", "last_error": null},
  "update": {"state": "ok", "at": "…", "message": "…"},                           // ostatnia z panelu albo null
  "queues": {"pitch": 0, "demo": 0, "lyrics": 12},   // zlecenia czekające w Melodexie
  "processing": {"run": {"source": "schedule", "started": "…", "done": 48, "failed": 1}, "next": null},
  "log": {"errors": 0, "warnings": 1, "last": [{"at": "…", "level": "warning", "count": 1, "message": "…"}]}
}
```

- Czego nie da się odczytać, to `null` (system bez cgroup, brak katalogu, pierwszy odczyt jeszcze trwa). Panel pisze wtedy „brak danych”.
- Rozmiary katalogów i dostęp do folderów sprawdza osobny wątek, najwyżej raz na minutę, a kontener separacji najwyżej co 5 s. Odpowiedź czeka na nie do 50 ms,
  więc pierwszy odczyt przy dużym cache może mieć `null`. Folder, który nie odpowiada 10 s, ma stan `timeout`.
- `target` to pole `target` z `web/js/views/settings-index.js`: ustawienie, do którego prowadzi przycisk. `null`, gdy problem usuwa się poza Melodexem.
- Pamięć pochodzi z `/proc/meminfo`, bo w LXC na Proxmoxie podstawia je lxcfs, a limit kontenera leży w grupie nadrzędnej i `memory.max` pokazuje `max`.
  Limit z cgroup wygrywa, gdy jest niższy, czyli bez lxcfs. Bufory plików liczą się jako wolne. Użycie procesora pochodzi z cgroup, bo średnie obciążenie w LXC dotyczy zwykle całego hosta.

| Problem | Ostrzeżenie (`warn`) | Poważny (`error`) |
|---|---|---|
| `disk` | wolne mniej niż 10% dysku (na dużym najwyżej 5 GB) albo mniej niż dwa razy próg obok | wolne mniej niż 512 MB (nie powstają nowe dema) albo mniej niż rozmiar bazy + 256 MB (nie zmieści się kopia przed aktualizacją) |
| `memory` | wolne mniej niż 10% | wolne mniej niż 5% |
| `folder` | – | folder nie istnieje, nie daje się odczytać, nie odpowiada albo jest pusty, choć w bibliotece są z niego utwory |
| `no_folder`, `scan`, `update`, `errors` | brak folderów, nieudane skanowanie, nieudana aktualizacja, błędy usługi z ostatniej doby | – |
| `stems`, `stems_model` | kontener separacji nie odpowiada albo nie ma modelu, a separacja lub teksty są włączone | – |

`backups` i `last_backup` liczą razem kopie bazy sprzed aktualizacji i kopie zapasowe z panelu. `log` leży w pamięci (50 ostatnich różnych komunikatów, liczniki godzinowe z 24 godzin)
i zaczyna się od nowa po restarcie usługi. Z komunikatów znikają e-maile, hasła, tokeny i adresy. Pełny dziennik: `journalctl -u melodex`.

Poważny problem widać też bez otwierania karty: `GET /api/auth/me` podaje administratorowi `server_alert: true` i „Ustawienia” w menu dostają znacznik. Inni nie dostają tego pola.

### Oznaczanie treści

Teksty z tabeli `lyrics` sprawdza w tle, na tym serwerze, słownik polskich i angielskich wyrażeń (`backend/melodex/content_rules.py`; trafność i porównanie z modelami: `tools/content/WYNIKI.md`).
Utwór bez wyniku, z nowym tekstem albo sprawdzony starszą wersją słownika sam trafia do kolejki. **Wynik jest automatyczny**: „nic nie znaleziono” nie znaczy, że takich treści na pewno nie ma.

```json
Content = {"checked": true, "kinds": ["vulgar", "sex"], "source": "auto"}   // source: auto | manual (ustalił administrator). [] = nic nie znaleziono
        | {"checked": false, "reason": "no_text"}                           // no_text (brak tekstu) | waiting (w kolejce) | language (słownik zna tylko polski i angielski)
```

`kinds`: `vulgar` wulgaryzmy, `sex` seks, `violence` przemoc, `drugs` narkotyki, `alcohol` alkohol, `hate` nienawiść i poniżanie, `selfharm` samobójstwo i samookaleczenie.
Słuchacze dostają sam wynik w `Track.content`, bez cytatów, i tylko gdy `features` zawiera `"content"` (wyłącznik w `/api/settings/processing`). Po wyłączeniu znika też pole `treść:` w wyszukiwarce i `present` z rozdziału „Bez niepożądanych treści”; sprawdzanie w tle działa dalej, a administrator widzi wyniki na stronie utworu.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/tracks/{id}/content` | Content + `automatic` i `manual` (`{kinds, at}` albo `null`) + `hits`: linijki tekstu, z których wynika oznaczenie |
| PUT 🔒 | `/api/tracks/{id}/content` | `{"kinds": ["sex"]}`: poprawka, która wygrywa z automatem także po zmianie tekstu; `[]` = nic takiego nie ma, `null` = wróć do automatu. Odpowiedź jak wyżej |
| GET 🔒 | `/api/settings/content` | `{tracks, checked, clean, manual, waiting, no_text, language, found: {"vulgar": 12, …}}`, liczby utworów |
| GET 🔒 | `/api/settings/content/words` | własny słownik: `{"mute": [{"text": "bimb*", "kind": "alcohol"}], "skip": ["sztuka"]}` |
| PUT 🔒 | `/api/settings/content/words` | zawsze cały słownik, do 300 wpisów na liście; po zmianie wszystkie teksty sprawdzają się od nowa. `422` z powodem: zły wpis albo to samo słowo na obu listach |
| GET 🔒 | `/api/settings/content/words/where?text=…` | `{"tracks": 4, "samples": [{track_id, title, artist, line}]}`: gdzie to słowo jest teraz, najwyżej 5 przykładów |
| POST 🔒 | `/api/settings/content/check` | wszystkie teksty jeszcze raz, `202` i to samo co wyżej. Dotychczasowe wyniki obowiązują, dopóki nie zastąpią ich nowe |

Wpis własnego słownika to całe słowo albo wyrażenie, bez różnicy w wielkości liter i polskich znakach; `*` na końcu słowa zastępuje dowolną końcówkę. `mute` wystarcza do oznaczenia utworu i wyciszenia tego słowa.
Trafienie wbudowanego słownika, które zahacza o `skip`, przepada. Oznaczenia i miejsca ustalone ręcznie przez administratora mają pierwszeństwo przed oboma.

`hits`: `[{"kind": "vulgar", "enough": true, "lines": [{"line": 5, "text": "…", "marks": [[13, 18]]}], "more": 0}]`. `marks` to miejsca w znakach Unicode; `enough: false` znaczy słabe poszlaki, za mało do oznaczenia.

### Powiadomienia o problemach 🔒

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/settings/notices` | `{enabled, recipients: [], admins: ["szef@example.com"], mail: true}`. `recipients` puste = wszyscy niezablokowani administratorzy (`admins`); `mail`: poczta jest włączona |
| PUT | `/api/settings/notices` | dowolne z `{enabled, recipients}`, do 10 adresów. `409`: włączenie bez działającej poczty, `422`: zły adres |
| POST | `/api/settings/notices/test` | wysyła próbną wiadomość na zapisane adresy -> `{to: [...]}`; `409` bez poczty, `422` z opisem błędu serwera poczty |

- Powiadamia o problemach poważnych (`error` w tabeli wyżej) i o nieudanej aktualizacji Melodexa lub kontenera separacji. Domyślnie wyłączone; wyłączone niczego nie sprawdza.
- Sprawdza co 5 minut. Wiadomość wychodzi raz, gdy problem trwa co najmniej 10 minut, i raz, gdy nie ma go od 30 minut. Ten sam problem przypomni o sobie najwcześniej 6 godzin po poprzedniej wiadomości o nim.
- O czym już wysłano, pamięta baza, więc restart usługi niczego nie powtarza. Gdy poczta odmówi, następna próba jest po 30 minutach. Wiadomość ma tytuł problemu, radę i link do karty, bez haseł i tokenów.

### Poprawianie opisów 🔒

Administrator poprawia tytuł, wykonawcę, album, rok, gatunek, numer utworu i okładkę. Zmiana trafia tylko do bazy (okładka do `covers/` w katalogu danych);
plik z muzyką na dysku zmienia dopiero zatwierdzony zapis (niżej, „Zapisywanie w plikach”). Poprawiony opis dostaje pobierana kopia (niżej, „Pobierany plik”).
Poprawka zapisana w pliku nie jest już na liście poprawionych: plik mówi to samo.
Zapamiętywane są wyłącznie poprawione pola. Przetrwają ponowne skanowanie, także gdy plik się zmieni; pozostałe pola dalej idą za plikiem.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/tracks/{id}/edits` | TrackEdits: wartość obowiązująca i ta z pliku |
| PATCH 🔒 | `/api/tracks/{id}/edits` | dowolne z `{title, artist, album, genre, year, track_no, reset: ["album", "cover"]}` -> TrackEdits. `reset` przywraca wartość z pliku; wpisanie takiej samej jak w pliku działa tak samo. Puste `album`, `genre`, `year: null` i `track_no: null` znaczą „brak”; pusty tytuł lub wykonawca, rok spoza czterech cyfr, numer spoza 1–9999 i zbyt długi tekst (300 znaków, gatunek 100) dają `422` |
| DELETE 🔒 | `/api/tracks/{id}/edits` | cofa wszystkie poprawki, także okładkę -> TrackEdits |
| GET 🔒 | `/api/tracks/{id}/edits/cover?size=300` | okładka z pliku, także gdy obowiązuje przesłana |
| PUT 🔒 | `/api/tracks/{id}/cover` | treść żądania to sam obraz JPG, PNG albo WebP -> TrackEdits. Najwyżej 10 MB (`413`) i 24 megapiksele (`422`); serwer zapisuje go od nowa jako JPEG o boku do 1400 px |
| DELETE 🔒 | `/api/tracks/{id}/cover` | wraca okładka z pliku -> TrackEdits |
| GET 🔒 | `/api/settings/edits?limit=20&offset=0` | `{"total": 2, "items": [{"track": Track, "at": "…", "fields": [{"field": "title", "value": "Yellow", "file": "yellow_final2"}]}]}`, ostatnio poprawione pierwsze. Dla `cover` `value` to `true`, a `file` mówi, czy okładkę ma plik. `last_bulk`: `{"id", "at", "tracks": 34, "fields": ["album"]}` ostatniej zmiany wielu naraz, dopóki da się ją cofnąć, albo `null` |
| POST 🔒 | `/api/edits/preview` | `{ids, artist?, album?, year?, genre?, cover?: true}` -> `{"total": 15, "changed": 12, "fields": {"album": {"mixed": true, "value": null, "distinct": 3, "examples": ["A", null, "C"], "changes": 12}, …}, "cover": {"mixed": true, "track_id": null, "changes": 0}}`. Obecne wartości i to, ilu utworom coś zmieni zapis; sam niczego nie zapisuje |
| PUT 🔒 | `/api/edits/cover` | obraz jak wyżej -> `{"cover": "w-…"}`, nazwa do `POST /api/edits`. Nieużyta okładka znika przy sprzątaniu po godzinie |
| POST 🔒 | `/api/edits` | `{ids: 1–500, artist?, album?, year?, genre?, cover?: "w-…"}` -> `{"changed": 12, "undo": "…"}`. Zmieniają się tylko podane pola, `null` znaczy „brak”. Wszystko w jednej transakcji: `409`, gdy brakuje któregoś utworu lub okładki, i wtedy nic się nie zmienia. `undo` to `null`, gdy nie było czego zmieniać |
| POST 🔒 | `/api/edits/undo` | `{id}` -> `{"restored": 12, "skipped": 0}`. Przywraca poprawki sprzed ostatniej zmiany wielu naraz, przez dobę; `409`, gdy już się nie da. Pola poprawione później zostają (`skipped` liczy takie utwory) |

```json
TrackEdits = {
  "id": 42,
  "fields": {"title": {"value": "Yellow", "file": "yellow_final2", "edited": true}, "artist": {…}, "album": {…}, "year": {…}, "genre": {…}, "track_no": {…}},
  "genre_source": "file",      // "navidrome": `file` przy gatunku to nazwa z Navidrome
  "cover": {"edited": false, "file": true, "file_url": "/api/tracks/42/edits/cover?v=1766570400"}   // file_url: null bez okładki w pliku
}
```

- Utwory w Navidrome są rozpoznawane po wartościach **z pliku**, bo Navidrome zna tylko plik. Import list rozpoznaje obie nazwy.
- Po zmianie wykonawcy obserwujący dostają też nową nazwę, jeśli stara znika z biblioteki.
- Okładka ustawiona wielu utworom naraz jest jednym plikiem. Znika dopiero, gdy nie używa jej żaden utwór ani czekające „Cofnij”.
- **Pobierany plik.** Utwór bez poprawek idzie bajt w bajt z dysku. Z poprawkami ma nowe tagi i okładkę, a dźwięk i pozostałe tagi te same; celowo puste pole znika z tagów.
  Dotyczy pojedynczego pobrania, ZIP, tonacji, wokalu i podkładu oraz własnego miksu. Kopia powstaje w locie (tagi w pamięci, dźwięk prosto z dysku), więc nie zajmuje miejsca.
  Ma `ETag`, stały dla tej samej poprawki, a `If-Range` z innym `ETag` daje cały plik od nowa. Po zmianie tytułu lub wykonawcy oba pola są takie jak w katalogu.
  Obsługiwane: MP3, FLAC, M4A, Ogg Vorbis, Opus, WAV i AAC. Pliku uszkodzonego albo nietypowego (np. M4A w kawałkach, WAV powyżej 4 GB) Melodex nie rusza: pobiera się oryginał, a w dzienniku jest powód.
- Kopia bazy robiona przy aktualizacji nie obejmuje folderu `covers/` (kopia zapasowa z panelu tak). Gdy brakuje pliku przesłanej okładki, widać tę z utworu.

### Zapisywanie w plikach 🔒

Domyślnie wyłączone. Poprawki opisu, okładki i teksty trafiają do samych plików z muzyką, ale tylko te, które administrator zobaczył na liście i zatwierdził.
Do tego kosz na pliki scalonych kopii. Bez włączenia wszystko poza odczytem ustawień, historii i kosza daje `409`. Odpowiedzi mają `Cache-Control: no-store`.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/files` | FilesState |
| PUT 🔒 | `/api/settings/files` | `{on, asr, tools?}` -> FilesState. `tools`: usuwanie i podmiana przy utworach (domyślnie tak, a `file_tools` w `features` konta); pominięte zostaje bez zmian. `asr`: zapisuj też teksty rozpoznane automatycznie, a nie tylko wpisane lub poprawione przez administratora. `409` w trakcie zadania |
| POST 🔒 | `/api/settings/files/check` | próbny zapis w każdym folderze biblioteki (plik próbny od razu znika) -> `{"folders": […]}` |
| GET 🔒 | `/api/settings/files/job` | `{"job"}`: sam stan zadania, bez sprawdzania folderów |
| DELETE 🔒 | `/api/settings/files/job` | zatrzymuje zadanie po bieżącym pliku, a skończone usuwa z ekranu -> `{"job"}` |
| GET 🔒 | `/api/settings/files/pending?limit=20&offset=0` | `{"total": 34, "mark": "…", "items": [{"track": Track, "path", "mark": "…", "fields": [Field]}]}`, ostatnio poprawione pierwsze, `limit` do 50. Bez scalonych kopii |
| POST 🔒 | `/api/settings/files/write` | `{"items": [{"id", "mark"}]}` (1–1000) albo `{"all": "<mark całej listy>"}` -> `202 {"job"}`. `409`, gdy poprawki zmieniły się od pokazania listy |
| GET 🔒 | `/api/settings/files/history?limit=20&offset=0` | `{"total", "bytes", "items": [{"id", "track_id", "title", "artist", "at", "path", "fields": [Field], "can_undo"}]}`; `bytes`: miejsce na dane do cofania |
| POST 🔒 | `/api/settings/files/history/undo` | `{"ids": [7]}` -> `202 {"job"}`. Plik wraca co do bajta, a poprawki znowu czekają na zapis |
| DELETE 🔒 | `/api/settings/files/history` | usuwa dane do cofania -> FilesState. Plików z muzyką nie zmienia |
| GET 🔒 | `/api/settings/files/copies?limit=20&offset=0` | `{"total", "bytes", "mark", "items": [{"id", "title", "artist", "path", "format", "bitrate", "size", "kept": {…}}]}`: pliki scalonych kopii; `kept` to utwór, który zostaje |
| POST 🔒 | `/api/settings/files/trash` | `{"ids": [12]}` albo `{"all": "<mark>"}` -> `202 {"job"}`: przenosi kopie do kosza |
| POST 🔒 | `/api/settings/files/trash/tracks` | `{"tracks": [12]}` (1–1000) -> `202 {"job"}`: dowolne utwory znikają ze sklepu, a ich pliki trafiają do kosza |
| PUT 🔒 | `/api/settings/files/trash` | `{"folder": "/mnt/x/Kosz"}` albo `null` (ukryty folder w bibliotece) -> FilesState. `422` z powodem, gdy folderu nie ma, leży poza dozwolonymi lokalizacjami, jest folderem z muzyką albo na wgrane utwory, nie da się w nim pisać albo cała biblioteka jest na innym dysku |
| GET 🔒 | `/api/settings/files/trash?limit=20&offset=0` | `{"total", "bytes", "items": [{"id", "kind", "title", "artist", "path", "file", "size", "at", "kept": {…} \| null}]}`; `path`: dawne miejsce, `file`: gdzie plik leży teraz; `kind`: `copy` scalona kopia, `track` utwór usunięty ze sklepu, `swap` plik zastąpiony lepszym |
| POST 🔒 | `/api/settings/files/trash/restore` | `{"ids": [3]}` -> `202 {"job"}`: pliki wracają na miejsce z tym samym id; kopie dalej scalone, a przy `swap` pliki zamieniają się miejscami |
| POST 🔒 | `/api/settings/files/trash/delete` | `{"ids": [3], "confirm": "na zawsze"}` -> `202 {"job"}`: usuwa pliki z dysku |

```json
FilesState = {
  "on": true, "asr": false, "tools": true,
  "folders": [{"path": "/music", "state": "ok", "message": null, "help": null}],   // ok | readonly | denied | full | missing | stuck | error
  "pending": 34, "copies": 5,                                                      // jak folders: null, gdy wyłączone albo trwa zadanie
  "history": {"total": 120, "bytes": 5242880}, "trash": {"total": 2, "bytes": 9437184, "folder": "/mnt/x/Kosz",              // null: domyślny
            "places": ["/mnt/x/Kosz/melodex-kosz"],                               // dokąd trafią następne pliki
            "problem": null, "apart": []},                                         // dlaczego kosz teraz nie działa; foldery biblioteki na innym dysku niż kosz
  "job": {"kind": "write", "total": 34, "done": 12, "failed": 1, "current": "Akcent – Królowa Nocy", "errors": [{"id", "label", "message"}],
          "started_at", "finished_at": null, "stopping": false, "halted": null}    // kind: write | undo | trash | restore | delete | swap; "made": [7] numery nowych wpisów w koszu, do cofnięcia; halted: dlaczego zadanie zatrzymało się samo
}
Field = {"field": "title", "old": "krolowa nocy", "new": "Królowa Nocy"}           // cover: old/new mówią, czy okładka jest; lyrics: początek tekstu, "timed", "source": "manual" | "asr"
```

- **Zapis.** Nowa wersja powstaje obok jako `.melodex-zapis-*`, na tym samym dysku. Zanim zajmie miejsce starej, Melodex odtwarza z niej stary plik i porównuje sumę SHA-256, sprawdza odczyt i długość, a na koniec, czy nikt nie zmienił oryginału. Podmiana to jedna operacja systemu plików.
- **Przerwany zapis** (brak prądu, zerwany udział) kończy się albo cofa przy starcie usługi, po skanie i przed następnym zadaniem. Dopóki dysk nie odpowiada, nic się nie zmienia.
- Melodex nie rusza plików zmienionych od ostatniego skanu, dowiązań, plików z kilkoma nazwami (twarde dowiązanie) i tych o nietypowej budowie. Powód jest w `errors`.
- Teksty: MP3, AAC i WAV dostają `USLT`, a przy znanych czasach wersów także `SYLT`; FLAC, Ogg i Opus pole `LYRICS`, a M4A `©lyr` (z czasami w formacie LRC).
- Id utworu, data dodania, liczniki, tonacje, tempo, ścieżki i dema zostają, bo dźwięk się nie zmienił. `tracks.mtime`, `size` i `fingerprint` opisują nagranie, a `disk_*` plik na dysku po zapisie.
- Gdy inny program zmieni plik po zapisie, obowiązuje to, co jest w pliku, a cofnięcie tamtego zapisu dostaje odmowę.
- Kosz to domyślnie ukryty folder `.melodex-kosz` w folderze biblioteki, a po wybraniu miejsca podfolder `melodex-kosz` w nim. Skaner pomija tylko te podfoldery, a folderem biblioteki ani folderem na wgrane utwory nie mogą zostać.
- Przeniesienie to zawsze zmiana nazwy na tym samym dysku. Gdy kosz jest na innym (także wtedy, gdy ten sam udział podłączono drugi raz), plik zostaje, a `errors` mówi dlaczego; Melodex nie kopiuje i nie kasuje. Sprawdza to przy każdym pliku, więc odłączony udział nie założy kosza na dysku kontenera.
- Zmiana miejsca niczego nie przenosi: każdy wpis pamięta swój plik. Na zawsze znika tylko plik, który Melodex sam tam włożył i którego nikt nie podmienił.
- Kopia trafia do niego tylko wtedy, gdy jej główny utwór ma na dysku dobry plik, a na zawsze usuwa ją dopiero `confirm`, też tylko przy istniejącym głównym pliku. Utwór usunięty wprost ze sklepu (`track`) takiego zabezpieczenia nie ma: może być jedynym plikiem nagrania.
- Przywrócony utwór ma z powrotem to, co ginie z bazy razem z plikiem: wpisany albo rozpoznany tekst, liczniki (chyba że w tym czasie wyczyszczono statystyki) i datę dodania. Listy, ulubione, oceny i poprawki opisu czekają na niego same.
- Dane do cofania są w `cofanie/` w katalogu danych i nie wchodzą do kopii zapasowej.

### Podmiana pliku 🔒

Utwór dostaje lepszy plik, a poza tym nic się nie zmienia: id, opis, okładka, tekst, listy, ulubione, oceny i liczniki. Wymaga włączonego zapisu w plikach i `tools`.

| Metoda | Ścieżka | Opis |
|---|---|---|
| POST 🔒 | `/api/settings/files/replace` | `{"track_id": 12, "name": "Utwór.flac", "size": 31457280}` -> `201 {"id", "received": 0}` |
| GET 🔒 | `/api/settings/files/replace/{key}` | `{"id", "name", "size", "received"}`, do wznowienia |
| PUT 🔒 | `/api/settings/files/replace/{key}?offset=0` | surowa treść kolejnej części, jak w „Wgrywaniu utworów” -> `{"received"}` |
| POST 🔒 | `/api/settings/files/replace/{key}/check` | `{"id", "track_id", "old": {"format", "bitrate", "sample_rate", "duration", "size", "title", "artist"}, "new": {…}, "warnings": ["length"], "same_as": {…} \| null}`. `422` dla pliku, który się nie odtwarza albo jest identyczny |
| POST 🔒 | `/api/settings/files/replace/{key}` | `{"track_id": 12}` -> `202 {"job"}`; tylko po udanym sprawdzeniu |
| DELETE 🔒 | `/api/settings/files/replace/{key}` | rezygnacja -> `204` |

- `warnings`: `length` (długość różni się o ponad 2 s), `bitrate` (niższy niż teraz), `lossy` (stratny zamiast bezstratnego). Ostrzeżenie niczego nie blokuje.
- Plik czeka w `podmiana/` w katalogu danych, najwyżej dobę. Nowy powstaje w całości obok dawnego i dopiero wtedy dawny trafia do kosza, a nowy na jego miejsce, pod tą samą nazwą (z innym rozszerzeniem, gdy zmienia się format). Po nagłym wyłączeniu podmiana kończy się albo cofa przy starcie.
- Opis dawnego pliku zostaje jako poprawki. Z nowego wchodzą tylko pola, których dotąd brakowało. Tempo, tonacja, demo i ścieżki liczą się od nowa, bo to inny plik.

### Porównywanie kopii 🔒

| Metoda | Ścieżka | Opis |
|---|---|---|
| POST 🔒 | `/api/settings/merges/decide` | `{"keep": [12, 15], "drop": [13]}` -> `{"job": {…} \| null}`. `drop` scala się z pierwszym z `keep` i trafia do kosza (wymaga zapisu w plikach). Gdy zostaje kilka, ta grupa znika z listy powtórzonych, dopóki nie dojdzie do niej nowy plik |
| DELETE 🔒 | `/api/settings/quality/kept` | zostawione w całości grupy wracają na listę -> `204` |

`GET /api/settings/quality` ma też `writes` (czy włączono zapis w plikach) i `duplicates.kept` (ile grup zostawiono w całości).


### Nazwy plików 🔒

Nazwy plików według opisu w sklepie: `Wykonawca - Tytuł.mp3`. Domyślnie wyłączone, wymaga też włączonego zapisywania w plikach; inaczej lista i zmiany dają `409`.
Zmienia się tylko nazwa, folder nigdy. Zadanie jest wspólne z „Zapisywaniem w plikach”: naraz działa jedno, a zatrzymuje je i zamyka `DELETE /api/settings/files/job`.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/filenames` | `{"on", "files", "pending": 26, "history": 3, "busy", "job"}`. `files`: czy zapisywanie w plikach jest włączone; `pending`: `null`, gdy wyłączone albo trwa zadanie; `job` jak w FilesState, kind `rename` albo `unrename` |
| PUT 🔒 | `/api/settings/filenames` | `{"on"}` -> to samo co GET |
| GET 🔒 | `/api/settings/filenames/pending?limit=20&offset=0` | `{"total", "mark", "items": [{"track": Track, "folder", "old": "01.mp3", "new": "Akcent - Królowa Nocy.mp3", "mark"}]}`, `limit` do 100 |
| POST 🔒 | `/api/settings/filenames/rename` | `{"items": [{"id", "mark"}]}` (1–1000) albo `{"all": "<mark całej listy>"}` -> `202 {"job"}`. `409`, gdy lista się zmieniła |
| GET 🔒 | `/api/settings/filenames/history?limit=20&offset=0` | `{"total", "items": [{"id", "track_id", "title", "artist", "at", "folder", "old", "new", "can_undo"}]}` |
| POST 🔒 | `/api/settings/filenames/history/undo` | `{"ids": [7]}` -> `202 {"job"}`: dawne nazwy wracają |
| DELETE 🔒 | `/api/settings/filenames/history` | czyści listę zmian; nazw plików nie rusza |

- Nazwa przechodzi przez te same zasady co wgrywane pliki: bez znaków, których nie przyjmie Windows, i najwyżej 180 bajtów. `/` w opisie zamienia się w `-`.
- Zajęta nazwa dostaje numer: `… (2).mp3`. Zajęta jest także wtedy, gdy różni się tylko wielkością liter albo gdy pod nią leży cudzy plik z tekstem. Ostatnie słowo ma dysk, więc numer może być inny niż na liście.
- Pliki `.lrc` i `.txt` o tej samej nazwie idą razem z utworem. Gdy korzystają z nich dwa nagrania obok siebie, oba zostają bez zmian.
- Na liście nie ma scalonych kopii ani utworów bez znanego wykonawcy. Plików zmienionych od ostatniego skanu i dowiązań Melodex nie rusza.
- Utwór zostaje ten sam: numer, opis, tekst, liczniki, tonacje i ścieżki. Przerwaną zmianę Melodex kończy albo cofa tak jak przerwany zapis.
- Przywrócić nie da się nazwy pliku, który od tego czasu znowu zmienił nazwę, ani takiej, pod którą leży już inny plik.

### Porządki w opisach 🔒

Podejrzane opisy z gotową poprawką. Melodex porównuje tytuły i wykonawców w samej bazie: nic nie wychodzi do internetu i nic nie zmienia się bez zgody administratora.
Zatwierdzona propozycja to zwykła poprawka z rozdziału wyżej, więc utwór pojawia się też na liście poprawionych opisów.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/tidy?kind=unknown&limit=50&offset=0` | `{"counts": {"unknown": {"total": 1008, "sure": 834}, "swapped": {…}, "leftover": {…}}, "total": 1008, "skipped": 2, "last": {"id", "at", "tracks": 40}, "items": [{"id": 42, "kind": "unknown", "sure": true, "old": {"artist": "Nieznany wykonawca", "title": "Akcent Krolowa Nocy"}, "new": {"artist": "Akcent", "title": "Królowa Nocy"}}]}`. Najpierw pewne. Bez `kind` wszystkie rodzaje, `limit` do 100. `last`: ostatnie zatwierdzenie, które da się cofnąć, albo `null` |
| POST 🔒 | `/api/settings/tidy` | `{"items": [{"id", "old", "new"}]}`, 1–500, `old` i `new` jak w liście -> `{"changed": 40, "stale": 1, "undo": "…"}`. `stale`: utwory, których opis w międzyczasie się zmienił albo które zniknęły; te zostają bez zmian |
| POST 🔒 | `/api/settings/tidy/undo` | `{"id"}` -> `{"restored": 40, "skipped": 0}`. Cofnąć da się 20 ostatnich zatwierdzeń, każde przez dobę; potem `409`. Opis poprawiony później zostaje (`skipped`) |
| POST 🔒 | `/api/settings/tidy/skips` | treść jak przy zatwierdzaniu; odrzuca propozycje na stałe -> `204` |
| DELETE 🔒 | `/api/settings/tidy/skips` | odrzucone wracają na listę -> `204` |

- `unknown`: utwór bez wykonawcy, a tytuł zaczyna się nazwą wykonawcy, który ma w bibliotece inne utwory, albo jest taki sam jak tytuł jednego znanego wykonawcy.
- `swapped`: tytuł jest wykonawcą, a wykonawca tytułem. Pewne tylko wtedy, gdy w bibliotece jest też poprawny zapis. Gdy nie wiadomo, który z dwóch zapisów jest dobry, na liście są oba.
- `leftover`: dopiski typu „Official Video”, „(320 kbps)”, „Full HD 1080p”, „.mp3”, „TEKST PIOSENKI” albo wykonawca powtórzony w tytule.
- Jeśli wykonawca ma już ten sam tytuł z polskimi znakami, propozycja bierze pisownię z niego.
- Utwory z tytułem albo wykonawcą poprawionym wcześniej przez administratora nie dostają propozycji.

### Lista braków 🔒

Utwory bez okładki, albumu, roku, gatunku albo tekstu, do uzupełniania po kolei. Ten rozdział tylko liczy braki i podpowiada.
Wartości zapisują trasy, które już są: `PATCH /api/tracks/{id}/edits`, `PUT /api/tracks/{id}/cover` i `PUT /api/tracks/{id}/lyrics`, więc każda jest zwykłą poprawką i można ją cofnąć.
`{kind}` to `cover`, `album`, `year`, `genre` albo `lyrics`. Gdy lista jest wyłączona, wszystko poza dwiema pierwszymi trasami zwraca `409`.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/gaps` | `{"enabled": true, "tracks": 5120, "counts": {"cover": 31, "album": 840, "year": 1210, "genre": 355, "lyrics": 2900}, "skipped": {"cover": 0, …}}`; wyłączona: `{"enabled": false}` |
| PUT 🔒 | `/api/settings/gaps` | `{"enabled": true}` -> jak wyżej. Domyślnie włączona |
| GET 🔒 | `/api/settings/gaps/{kind}` | `{"ids": [42, 7, …]}`: wszystkie utwory z tym brakiem, wykonawcami i albumami |
| GET 🔒 | `/api/settings/gaps/{kind}/{track_id}` | `{"track": Track, "missing": true, "hints": [{"value": "Dobra płyta", "why": "z tego samego folderu"}], "from": [], "known": ["Dobra płyta"]}`. `missing: false`: ktoś uzupełnił go w międzyczasie. `from` (okładka i tekst): utwory, od których można je wziąć, `{"id", "title", "artist", "why"}`, dla okładki też `album` i `cover_url`. `known`: albumy tego wykonawcy |
| POST 🔒 | `/api/settings/gaps/cover` | `{"id": 42, "source": 7}`: utwór `42` dostaje okładkę utworu `7` -> jak `GET /api/tracks/{id}/edits`. `409`, gdy okładki nie da się odczytać |
| POST 🔒 | `/api/settings/gaps/skips` | `{"kind": "album", "id": 42}`: utwór ma zostać bez albumu, więc nie jest już brakiem -> `204` |
| DELETE 🔒 | `/api/settings/gaps/skips/{kind}` | takie utwory wracają na listę -> `204` |

- Brakiem jest też album albo gatunek z nazwą bez treści, np. „Unknown Album” czy „Other”. Pole celowo wyczyszczone przez administratora to decyzja, a nie brak.
- Utwór, w którym rozpoznawanie tekstu nie znalazło śpiewu, nie liczy się jako utwór bez tekstu.
- Podpowiedzi biorą się tylko z tej biblioteki: z innych plików tego samego utworu, z tego samego albumu, z folderu i jego nazwy oraz z innych utworów wykonawcy. Nic nie wychodzi do internetu.

### Porządek w albumach 🔒

Ten sam album pod kilkoma nazwami, różne okładki w jednym albumie oraz powtórzone i brakujące numery utworów. Nic nie zmienia się bez zgody administratora, a zatwierdzona poprawka to zwykła poprawka opisu.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/albums?kind=spelling&limit=20&offset=0` | `{"enabled": true, "counts": {"spelling": {"total": 12, "sure": 9}, "covers": {…}, "numbers": {…}}, "total": 12, "skipped": 1, "last": {"id", "at", "tracks": 4}, "compare": {…}, "items": […]}`; wyłączony: `{"enabled": false}`. Bez `kind` wszystkie rodzaje, `limit` do 100 |
| PUT 🔒 | `/api/settings/albums` | `{"enabled": true}` -> `{"enabled": true}`. Domyślnie włączony |
| POST 🔒 | `/api/settings/albums` | `{"items": [{"id", "name": "Dobra płyta"}]}`, 1–100; zamiast `name` dla okładek `"track_id"` (utwór z dobrą okładką), a dla numerów `"numbers": {"42": 3, "43": null}` -> `{"changed": 4, "stale": 0, "undo": "…"}`. `changed`: utwory, `stale`: albumy, które w międzyczasie wyglądają inaczej i zostają bez zmian. `409`, gdy wybranej okładki nie da się odczytać |
| POST 🔒 | `/api/settings/albums/undo` | `{"id"}` -> `{"restored": 4, "skipped": 0}`. 20 ostatnich zatwierdzeń, każde przez dobę; potem `409`. Opis poprawiony później zostaje (`skipped`) |
| POST 🔒, DELETE 🔒 | `/api/settings/albums/skips` | `{"ids": […]}`: „to nie pomyłka”; `DELETE` przywraca wszystkie -> `204` |
| GET 🔒 | `/api/settings/albums/compare` | `{"running": true, "done": 40, "total": 300, "waiting": 260, "failed": 0}`: porównywanie okładek |
| POST 🔒, DELETE 🔒 | `/api/settings/albums/compare` | zaczyna porównywanie w tle (`202`) i przerywa je -> stan. Po zleceniu nowe okładki porównują się same po każdym skanie, aż do przerwania |

- Każda pozycja: `{"id", "kind", "sure", "album", "artists", "artist_count", "total", "tracks": [Track]}`. `id` opisuje to, co administrator widział, więc po zmianie albumu ta sama pozycja ma inny `id`. `tracks` ma najwyżej 500 utworów.
  Nazwy: `"names": [{"name", "count"}]`, a `album` to propozycja. Okładki: `"covers": [{"track_id", "count"}]` od najczęstszej i `"bare"`, czyli utwory bez okładki. Numery: `"repeated": [2]`, `"missing": [3]`, `"suggested": {"43": 3}`.
- Album to nazwa i główny wykonawca. Ten sam tytuł u różnych wykonawców to różne albumy. Składanka jest jednym albumem tylko wtedy, gdy ma własny folder, i zawsze trafia „do sprawdzenia” (`sure: false`).
- Pewne nazwy różnią się tylko wielkością liter, polskimi znakami, odstępami albo interpunkcją. Literówki są do sprawdzenia, a nazwy z innym numerem („Vol. 1” i „Vol. 2”) to różne albumy.
- Numery liczą się w każdym folderze osobno, żeby druga płyta nie wyglądała jak powtórka. Dwa pliki tego samego utworu mogą mieć ten sam numer. Propozycje biorą się z początku nazwy pliku. Luka w numeracji pokazuje się, gdy jest co najmniej połowa albumu.
- Okładki porównują się po obrazie, więc inny rozmiar i jakość nie przeszkadzają. Jeden wątek czyta je z plików, a wynik zostaje w bazie.

### Podpowiedzi gatunku 🔒

Dwa gatunki do wyboru dla utworów, które go nie mają. Domyślnie wyłączone. Utworów słucha sieć w kontenerze Melodexa (`backend/melodex/genrenet.py`, trafność: `tools/gatunki/WYNIKI.md`), a z internetu pobierają się raz same jej wagi.
Nic nie ustawia się samo. Wybrany gatunek to zwykła poprawka opisu, więc utwór pojawia się też na liście poprawionych opisów.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/genres?limit=50&offset=0` | pola stanu (niżej) oraz `{"total": 355, "last": {"id", "at", "tracks": 1}, "items": [Track + {"genres": ["Hip-hop", "Pop"]}]}`; `last` bywa `null` |
| GET 🔒 | `/api/settings/genres/state` | sam stan: `{"enabled", "now", "night", "from": 1, "until": 6, "model": {"ready", "bytes", "loaded", "error"}, "waiting", "failed", "without", "taught", "skipped"}` |
| PUT 🔒 | `/api/settings/genres` | `{"enabled": true}` -> stan. Włączenie pobiera wagi (258 MB) do `<dane>/models`, wyłączenie je usuwa; policzone utwory zostają |
| POST 🔒, DELETE 🔒 | `/api/settings/genres/run` | liczenie od razu, bez czekania na noc, i powrót do liczenia w nocy -> stan. `POST` ponawia też nieudane; `409`, gdy funkcja jest wyłączona |
| POST 🔒 | `/api/settings/genres` | `{"items": [{"id", "genre"}]}`, 1–500 -> `{"changed": 1, "stale": 0, "undo": "…"}`. `stale`: utwory, które zniknęły albo mają już gatunek |
| POST 🔒 | `/api/settings/genres/undo` | `{"id"}` -> `{"restored": 1, "skipped": 0}`. 50 ostatnich wyborów, każdy przez dobę; potem `409`. Gatunek zmieniony później zostaje (`skipped`) |
| POST 🔒, DELETE 🔒 | `/api/settings/genres/skips` | `{"ids": […]}`: bez podpowiedzi dla tych utworów; `DELETE` przywraca wszystkie -> `204` |

- Bez gatunku jest utwór z pustym polem albo z nazwą bez treści, np. „Other”. Gatunek celowo wyczyszczony przez administratora to decyzja, więc nie ma podpowiedzi.
- `model.loaded`: pobrane bajty albo `null`, gdy nic się nie pobiera. `now`: liczenie na żądanie. `night`: czy trwają godziny `from`–`until` (czas serwera).
- Liczy się jeden utwór naraz, z najniższym priorytetem i dopiero wtedy, gdy nie trwa nic ważniejszego (skan, przygotowywanie na zapas, tonacje, dema, tempo).
- `items` są w kolejności liczenia: najpierw najczęściej słuchane, a nowe trafiają na koniec.
- Podpowiedzi uczą się od razu z każdego gatunku nadanego przez administratora, także na stronie utworu (`taught`). Nazwy mają pisownię używaną w sklepie, a własna nazwa staje się podpowiedzią od trzeciego utworu.

### Ukrywanie i premiery 🔒

Administrator ukrywa utwór, pokazuje go tylko wybranym grupom kont albo wybiera chwilę, w której utwór sam pojawi się w katalogu. Pliki zostają na miejscu, a skanowanie dalej je odświeża.
Ukryty utwór widzi tylko administrator, a utwór tylko dla grup także ich członkowie. Dla wszystkich pozostałych nie istnieje: nie ma go w katalogu, wyszukiwarce, podpowiedziach, licznikach, listach, paczkach, historii,
rankingach, „Nowościach”, powiadomieniach ani w e-mailu z nowościami, a każdy adres z jego numerem (strona, okładka, odsłuch, demo, pobranie, ZIP) odpowiada tak, jak przy nieznanym utworze.

| Metoda | Ścieżka | Opis |
|---|---|---|
| POST 🔒 | `/api/visibility` | `{ids: 1–5000, state: "visible" \| "groups" \| "hidden" \| "premiere", at?, groups?: [id grupy]}` -> `{"changed": 3, "premiere": "2027-01-05T17:00:00Z" \| null}`. `at` to chwila premiery ze strefą czasową, tylko przy `premiere`: późniejsza niż teraz i najdalej za 5 lat (`422`). `groups`: wymagane przy `groups`, a przy `premiere` zawęża ją do tych grup; bez niego premiera jest dla wszystkich. `409`, gdy brakuje któregoś utworu albo grupy, i wtedy nic się nie zmienia |
| GET 🔒 | `/api/settings/visibility?limit=20&offset=0&group=2` | `{"hide_new": false, "total": 12, "planned": 3, "limited": 4, "items": [Track]}`: najpierw nowe pliki do decyzji, potem najbliższe premiery, na końcu reszta od ostatnio zmienionych. `planned`: ile ma datę premiery, `limited`: ile nie jest ukrytych, tylko widzą je wybrane grupy. `group`: tylko utwory tej grupy |
| PUT 🔒 | `/api/settings/visibility` | `{"hide_new": true}`: utwory znalezione przy skanowaniu i wgrane przez stronę czekają ukryte, aż administrator je pokaże. Domyślnie wyłączone. Pliku, który zmienił się na dysku, to nie dotyczy |

- W `Track.hidden` `premiere` to chwila premiery albo `null`, a `waiting: true` znaczy, że to nowy plik, o którym administrator jeszcze nie zdecydował. Każda decyzja, także „zostaje ukryty”, zdejmuje go z Pulpitu.
- `Track.groups` (`[{"id", "name"}]`, tylko administrator): utwór widzą jedynie te grupy. Razem z `hidden.premiere` znaczy: do premiery nie widzi go nikt, a potem tylko one. Każda zmiana ustawia stan od nowa, więc `visible` i `hidden` zdejmują grupy.
- Członek grupy ma jej utwory wszędzie tam, gdzie pozostałe, bez żadnego znaku i bez nazwy grupy. O tym, czy słyszy całość, czy demo, dalej decyduje dostęp konta. Wypisanie z grupy działa od następnego żądania.
- Usunięcie grupy ukrywa utwory, które widziała tylko ona, także te z zaplanowaną premierą.
- Premiera spóźnia się najwyżej o 20 sekund. Gdy serwer był wtedy wyłączony, utwór pojawia się po włączeniu, a gdy pliku nie ma w bibliotece, po jego powrocie.
- Po premierze utwór jest nowością: `added_at` zmienia się na chwilę pokazania. Tak samo utwór, którego słuchacze nie znali: nowy plik albo ukryty w ciągu doby od dodania.
  Znany wcześniej i pokazany z powrotem, także po odwołanej premierze, zachowuje datę.
- Nowy plik utworu tylko dla grup dostaje te same grupy. Nowy plik ukrytego utworu (ten sam główny wykonawca i ten sam tytuł bez dopisków) też czeka ukryty, z tą samą datą premiery, więc poprawiony plik pod inną nazwą nie pokaże go przed czasem.
  Gdy w tagach zmieni się też tytuł, Melodex go nie rozpozna i pomoże tylko `hide_new`.
- Zgłoszenie oznaczone ukrytym utworem ma dla klientów dalej stan `talks`, bez `track` i `reply`. Odpowiedź dostają, gdy utwór się pojawi.
  Obsługa zna prawdziwy stan i odpowiedź (`waits: true`), ale pomocnik nie dowie się, o który utwór chodzi: `track` jest u niego puste.
- Listy, ulubione, oceny, komentarze i historia zostają w bazie, więc po pokazaniu utwór wraca na swoje miejsce. Właściciel listy widzi tylko liczbę niedostępnych pozycji, bez tytułów.
- W kodzie: połączenie z bazą każdego poza administratorem (`get_conn`, `open_conn`) ma widok `tracks` tylko z utworami, które widzi to konto (`visibility.only_visible(conn, konto)`, dla gościa `None`), więc nowe zapytanie samo ich nie pokaże. Zapis do tabeli utworów na takim połączeniu wymaga nazwy `main.tracks`.
  Trasa, która czyta listy albo historię bez tabeli utworów, pomija numery z widoku `unseen`.

### Gatunki z Navidrome

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/navidrome` | NavidromeSettings |
| PUT 🔒 | `/api/settings/navidrome` | `{url, username, password?}`: sprawdza połączenie, zapisuje i zaczyna pobieranie. `422` z opisem, gdy się nie uda (nic nie zapisuje). Bez `password` tylko przy tym samym adresie i użytkowniku |
| DELETE 🔒 | `/api/settings/navidrome` | usuwa połączenie i wraca do gatunków z plików; przy bardzo dużej bibliotece kończy w tle |
| POST 🔒 | `/api/settings/navidrome/sync` | pobiera ponownie; `409` bez połączenia |

```json
NavidromeSettings = {
  "url": "http://nas:4533", "username": "melodex", "has_password": true,   // null, null, false bez połączenia
  "state": {"syncing": false, "processed": 621, "total": 621, "genres": 24, "matched": 610, "tracks": 621, "similar": {"linked": 610}, "last_sync": "2026-12-26T10:00:00Z", "error": null}
}
```

Szczegóły dopasowania i przechowywania hasła: `KONTA.md`. `similar` jest `null`, gdy Navidrome nie ma wtyczki porównującej brzmienie;
`linked` to liczba utworów rozpoznanych w Navidrome.

### Podobnie brzmiące (AudioMuse-AI)

Działa, gdy połączone Navidrome ma włączoną wtyczkę [AudioMuse-AI](https://github.com/NeptuneHub/AudioMuse-AI-NV-plugin) i ogłasza rozszerzenie
OpenSubsonic `sonicSimilarity` (Navidrome 0.62 lub nowsze, wtyczka 8 lub nowsza). Wtedy `features` zawiera `similar`. Po włączeniu wtyczki trzeba pobrać dane jeszcze raz
(`POST /api/settings/navidrome/sync` albo następny skan). Melodex nie łączy się z AudioMuse-AI bezpośrednio.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/tracks/{id}/similar?limit=12` | `{"items": [Track + "similarity": 0.87]}`, `limit` 1–50, najbliższe pierwsze: tylko utwory z tej biblioteki, po jednej wersji. Pusta lista: brak wtyczki albo Navidrome nie zna utworu. `404` nieznany utwór, `503` Navidrome chwilowo nie odpowiada |
| GET | `/api/tracks/{id}/path?to=<id>&count=25` | „Droga do…”, wymaga konta (`401`): `{"items": [Track], "total": 25}`, `count` 10–50. Utwory po kolei, od `{id}` do `to`, każdy bliższy brzmieniem celowi. `total` to długość drogi w Navidrome; `items` bywa krótsze, bo pomija utwory spoza tej biblioteki. `409` droga nieznana (utworu nie ma w Navidrome albo nie jest zanalizowany), `422` ten sam utwór, `404`, `503` jak wyżej |

`GET /api/me/recommended` podaje wtedy także powód `{"kind": "similar", "name": "<tytuł lubianego utworu>"}`. Odpowiedzi Navidrome są pamiętane przez 7 dni.

### Duplikaty i jakość plików

Żaden z tych endpointów nie zmienia ani nie usuwa plików muzyki. `limit` 1–100 (domyślnie 20), `offset` od 0.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/quality?below=192` | `{"duplicates": {groups, files, bytes, identical}, "merged": 2, "low": 14, "check": QualityCheck}`; `bytes` = rozmiar kopii poza najlepszą, `identical` = grupy z samych identycznych plików, `merged` = utwory ze scalonymi kopiami |
| GET 🔒 | `/api/settings/quality/duplicates?limit=&offset=` | `{total, items: [{match, bytes, files: [{track, path, best}]}]}`, pliki od najlepszego. `match`: `content` (identyczne pliki) albo `tags` (to samo nagranie) |
| GET 🔒 | `/api/settings/quality/damaged?limit=&offset=` | `{total, items: [{track, path, problem, detail}]}`, `problem`: `unreadable`, `truncated`, `errors`, `header`; `detail` to gotowy opis po polsku |
| GET 🔒 | `/api/settings/quality/low?below=192&limit=&offset=` | `{total, below, items: [{track, path}]}`: pliki stratne poniżej progu (32–512 kb/s), od najniższego |
| GET 🔒 | `/api/settings/quality/csv?kind=duplicates\|damaged\|low&below=192` | cała lista jako CSV (UTF-8 z BOM, średniki). Komórki zaczynające się od `=`, `+`, `-`, `@` dostają apostrof, więc arkusz ich nie wykona |
| GET 🔒 | `/api/settings/quality/check` | QualityCheck; w trakcie odpytuj co 2 s |
| POST 🔒 | `/api/settings/quality/check` | body `{"full": false}` → `202` QualityCheck. Bez `full` pomija pliki już sprawdzone i niezmienione; `409`, gdy to sprawdzanie już trwa. Gdy trwa szukanie podobnych nagrań albo fałszywej jakości, czeka na swoją kolej |
| DELETE 🔒 | `/api/settings/quality/check` | zatrzymuje, wyniki zostają; `204`, także gdy nic nie trwa |

```json
QualityCheck = {
  "waiting": false, // true: czeka, aż skończy się inne sprawdzanie plików
  "running": true, "done": 120, "total": 4980,       // bieżący przebieg
  "checked": 140, "tracks": 5000, "damaged": 3,      // ile plików ma aktualny wynik i ile jest na liście uszkodzonych
  "last": {"finished": "2026-12-26T10:00:00Z", "reason": "done", "done": 5000, "skipped": 1}   // done | stopped | error; null = nigdy
}
```

- Duplikat: ten sam wykonawca i tytuł bez wielkości liter, znaków diakrytycznych i interpunkcji oraz długości w granicach 2 s, albo identyczna
  zawartość (rozmiar i skrót początku, środka i końca pliku). Dopisek wersji (remix, live, radio edit, remaster…) i różni goście „feat.” znaczą inne nagranie.
  Utwory bez wykonawcy łączy tylko identyczna zawartość. To co innego niż `song_key`, które celowo łączy różne wersje.
- `best`: bezstratny przed stratnym, potem częstotliwość i głębia albo bitrate; plik uszkodzony przegrywa. Gdy wszystkie są równe, nikt nie ma `best`.
- Bez sprawdzania widać tylko pliki puste i takie, których długości nie odczytał skaner (`header`). Sprawdzanie dekoduje pliki przez ffmpeg:
  jeden wątek, najniższy priorytet, tylko na polecenie. Po restarcie usługi trzeba je wznowić, ale wyniki zostają (`sprawdzone-pliki.json` w folderze danych).
- MP3 bez nagłówka z długością i surowe AAC mają długość tylko szacowaną, więc przy nich nie zgłaszamy ucięcia. Uszkodzeń w WAV, które nie skracają pliku, nie da się wykryć.

### Podobne nagrania i fałszywa jakość

Dwie zakładki karty „Duplikaty i jakość”. **Podobne nagrania** to powtórki, których nie widać w „Powtórzonych”, bo mają inną pisownię albo długość: poznaje je porównanie dźwięku.
**Fałszywa jakość** to pliki FLAC, WAV, ALAC i MP3 320, które wyglądają na zrobione ze słabszych. Obie listy są tylko do sprawdzenia: nic się samo nie łączy, a pliki muzyki zostają nietknięte.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/sound` | `{"similar": {on, total, skipped, check}, "fake": {on, total, skipped, check}}`; `skipped` = ile decyzji zapamiętano, `check` = SoundCheck |
| PUT 🔒 | `/api/settings/sound` | `{"similar": false}`, `{"fake": true}` albo oba; odpowiedź jak wyżej. Domyślnie obie są włączone. Wyłączenie zatrzymuje sprawdzanie tego rodzaju, także czekające |
| GET 🔒 | `/api/settings/sound/similar?limit=&offset=` | `{total, items: [{match, share, files: [{track, path}, {track, path}]}]}`, pierwszy plik jest lepszy. `share` = zgodna część krótszego nagrania (0–1) |
| GET 🔒 | `/api/settings/sound/fake?limit=&offset=` | `{total, items: [{track, path, hz, source}]}`; `hz` = gdzie nagle kończy się dźwięk, `source` = jaki plik tak wygląda, np. `"MP3 128 kb/s"` |
| GET 🔒 | `/api/settings/sound/csv?kind=similar\|fake` | cała lista jako CSV, w tym samym układzie co przy duplikatach |
| GET 🔒 | `/api/settings/sound/check?kind=similar\|fake` | SoundCheck = QualityCheck bez `damaged`; w trakcie odpytuj co 2 s. Przy `fake` `tracks` to tylko pliki, które obiecują najlepszą jakość |
| POST 🔒 | `/api/settings/sound/check` | `{"kind": "similar", "full": false}` → `202` SoundCheck. Każdy rodzaj sprawdza się osobno. Gdy trwa drugi albo sprawdzanie uszkodzeń, nowe czeka na swoją kolej (`waiting: true`) i rusza samo. `409`, gdy to samo już trwa lub czeka albo gdy ta funkcja jest wyłączona |
| DELETE 🔒 | `/api/settings/sound/check?kind=similar\|fake` | zatrzymuje albo odwołuje czekające, wyniki zostają; `204` |
| POST 🔒 | `/api/settings/sound/skips` | `{"kind": "similar", "ids": [5, 9]}`: to różne nagrania, `{"kind": "fake", "ids": [5]}`: plik jest dobry. `204`, `422` |
| DELETE 🔒 | `/api/settings/sound/skips?kind=similar&ids=5&ids=9` | cofa decyzję, a bez `ids` wszystkie tego rodzaju; `204` |

- `match`: `same` (prawdopodobnie to samo nagranie), `version` (w tytule albo nazwie pliku jest inna wersja lub inny gość) albo `part` (wspólny jest tylko fragment lub długość różni się o ponad 20 s).
  Remiks, wersja na żywo, cover, „radio edit” itp. nigdy nie dostają `same`, jeśli wynika to z opisu. Scalanie idzie zwykłą drogą: `POST /api/settings/merges`.
- Kopie z „Powtórzonych” liczą się tu jako jeden utwór, pokazywany najlepszym plikiem. Para scalona albo odrzucona znika, podmieniony plik też, do następnego sprawdzenia.
  Decyzja „to różne nagrania” dotyczy pary utworów, a „plik jest dobry” tego jednego pliku: po podmianie ocenia się go od nowa.
- Przebieg: na polecenie, po jednym utworze, z najniższym priorytetem i na jednym rdzeniu procesora razem z ffmpeg; po zatrzymaniu i po restarcie rusza od miejsca, w którym skończył. Liczy się najwyżej 20 pierwszych minut pliku.
  Wyniki leżą w `brzmienie.db` w folderze danych (około 22 KB na utwór), i w `falszywa-jakosc.json`, poza kopiami zapasowymi, bo zawsze da się je policzyć od nowa. Decyzje są w bazie (`sound_skips`).
- Odcisk dźwięku liczy ffmpeg (Chromaprint) zainstalowany w systemie. Nic nie wychodzi do internetu.

**Zmierzona trafność** (nagrania na wolnych licencjach z archive.org: elektronika i rock, koncerty, klasyka, płyty z lat 1920–1950; przerobione kopie zrobione przez ffmpeg)

Podobne nagrania, 27 wycinków po 2,5 minuty, każdy w 15 odmianach:

| Przerobiona kopia | Znalezione |
|---|---|
| MP3 128 i 64 kb/s, Opus 96 kb/s, mono, głośniej, inny początek, dodana cisza, tylko pierwsza minuta | 27 z 27 w każdej odmianie |
| Wycięte 25 s ze środka | 27 z 27, w tym 26 jako `part` |
| Mocna korekcja i kompresja, jak w radiu | 23 z 27 |
| Tempo zmienione o 3% bez zmiany tonacji | 27 z 27, wszystkie jako `part` |
| Szybciej o 1% (razem z tonacją) | 17 z 27, wszystkie jako `part` |
| Szybciej o 3%, tonacja o pół tonu wyżej, wycięty wokal | 0 z 27: tego ta funkcja nie znajdzie |

Różne nagrania: 27 par remiks i oryginał oraz 45 par tego samego utworu z różnych koncertów: żadna nie trafiła na listę. Wśród 15 853 par pozostałych nagrań znalazły się dwie:
jedna to prawdziwa powtórka z dwóch wydań tej samej płyty, druga (wspólna pętla, 60% zgodności) byłaby pokazana jako `part`. Coverów osobno nie zmierzono, a instrumental z wyciętym wokalem nie jest uznawany za to samo.

Fałszywa jakość, 31 nagrań po około minucie (17 elektronika i rock, 11 klasyka, 3 koncerty); przy pozycjach z gwiazdką 20:

| Plik | Zgłoszony |
|---|---|
| Oryginał w pełnej jakości | 1 z 31 (ma ostry uskok już w źródle, więc nie wiadomo, czy nie jest przerobiony) |
| Oryginał ściszony o 30 dB; oryginał z obciętą łagodnie górą, jak stare nagranie | 0 z 31 i 0 z 31 |
| Uczciwe MP3 320 z oryginału | 2 z 31 |
| FLAC z MP3 64*, 96*, 128, 192, 256 kb/s | 80%, 80%, 74%, 68%, 61% |
| FLAC z AAC 128 kb/s | 71% |
| MP3 320 z MP3 128 i 192 kb/s, z AAC 128 kb/s | 81%, 74%, 77% |
| FLAC z MP3 128 kb/s zrobionego z nagrania ściszonego, z nagrania bez góry | 26%, 6% |
| FLAC z Opusa 128 kb/s* | 0%: Opus nie zostawia takiego śladu |

Brak na liście nie znaczy więc, że plik jest dobry: najczęściej umykają nagrania, które i tak nie mają wysokich dźwięków. `source` to przybliżenie, bo przy ciemnych nagraniach uskok wypada niżej.
Progi dobrano na tych samych nagraniach, a prawdziwych cyfrowych kopii starych płyt w tej części nie było, więc na innej bibliotece wynik może być gorszy.
Czas na jednym rdzeniu: około sekundy na czterominutowy utwór przy każdym z dwóch sprawdzań, na słabszym procesorze i przy muzyce na dysku sieciowym kilka razy dłużej.

### Etykiety

Własne oznaczenia sklepu, np. „wesele” albo „kolęda”. Układa je i nadaje administrator, a klienci widzą kafelek na stronie głównej (`kind: "label"` w `/api/categories`), etykiety na stronie utworu (`labels` w `GET /api/tracks/{id}`),
filtr `etykieta:wesele` i kategorię w listach, które same się uzupełniają. Pliki się nie zmieniają. Po wyłączeniu funkcji `labels` (Ustawienia → Funkcje) widzi je tylko administrator, a zapisane etykiety zostają.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/labels` | `{items: [{id, name, track_count}], max}` po kolei |
| POST 🔒 | `/api/settings/labels` | `{"name": "Wesele"}` → `201 {id, items, max}`; do 40 znaków i 100 etykiet, `422` z opisem, także gdy taka już jest (bez względu na wielkość liter i polskie znaki). Cudzysłowy znikają |
| PATCH 🔒 | `/api/settings/labels/{id}` | nowa nazwa; adres kategorii się nie zmienia. `404`, `422` |
| DELETE 🔒 | `/api/settings/labels/{id}` | usuwa etykietę, utwory zostają. `204`, `404` |
| PUT 🔒 | `/api/settings/labels/order` | `{"ids": [2, 1]}`: wszystkie etykiety w nowej kolejności, `409` gdy lista jest nieaktualna |
| POST 🔒 | `/api/labels/of` | `{"ids": [1, 2]}` → `{total, items: [{id, name, used}]}`; `used`: ile z tych utworów ma etykietę |
| POST 🔒 | `/api/labels/tracks` | `{"changes": [{"label_id": 1, "add": [5], "remove": [7]}]}` → `{changes}` tylko z tym, co się zmieniło; zamiana `add` z `remove` to cofnięcie. `409`, gdy etykiety albo utworu już nie ma |

Etykiety scalonej kopii przechodzą na utwór, który zostaje, a po rozdzieleniu wracają. Plik, który zniknął i wrócił, odzyskuje swoje.

### Podgląd jako klient

Administrator ogląda sklep tak, jak widzi go wybrany rodzaj klienta. Wybór zapisuje się przy jego sesji, więc działa we wszystkich kartach tej przeglądarki i obejmuje też dźwięk, okładki i pobieranie; inne jego urządzenia się nie zmieniają.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/preview` | `{preview, groups}`: `preview` jak w `/api/auth/me` albo `null`, `groups` jak w `/api/settings/groups`. Działa też w trakcie podglądu |
| PUT 🔒 | `/api/preview` | `{"kind": "guest" \| "demo" \| "full" \| "group", "group_id": 3}`; `group_id` tylko przy `group`. `204`, `404`, gdy grupy już nie ma, `422`. W trakcie podglądu zmienia rodzaj klienta |
| DELETE 🔒 | `/api/preview` | koniec podglądu, `204` |

- Klient jest zmyślony i nie ma go w bazie: `id` −1, bez list, ulubionych i historii. Prawdziwego konta nie da się wybrać, bo pokazałoby cudze dane. Grupa daje dostęp, termin i limit, jakie dostałby dziś nowy członek.
- `GET /api/auth/me` ma wtedy `preview: {kind, group: {id, name} | null}`, a pozostałe pola opisują zmyślonego klienta. Endpointy administratora dają `401` albo `403`, jak u klienta.
- Zmiany kończą się `403` z wyjaśnieniem. Wyjątki to zlecenia, po których zostaje tylko wspólny plik (demo, tonacja, separacja, miks), ZIP i wylogowanie. Odtworzenia, pobrania i wyszukiwania bez wyników się nie liczą.
- Podgląd trwa do zakończenia albo wylogowania. Odebranie roli administratora też go kończy.

### Scalanie utworów

To samo nagranie w kilku plikach może być w sklepie jednym utworem. Zmienia się tylko baza, a scalenie zawsze da się cofnąć.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/merges?limit=&offset=` | `{total, items: [{track, path, copies: [{id, title, artist, format, bitrate, size, duration, path, merged_at}]}]}`, ostatnio scalone pierwsze. `track` to utwór, który został |
| POST 🔒 | `/api/settings/merges` | body `{"keep": 5, "copies": [6, 7]}` (1–100) → `{"merged": 2}`, ile kopii przybyło. `404`, gdy któregoś utworu nie ma w bibliotece, `409`, gdy `keep` sam jest kopią |
| POST 🔒 | `/api/settings/merges/identical` | scala wszystkie grupy `match: "content"` z listy duplikatów → `{"merged": n}`; wszystko albo nic |
| DELETE 🔒 | `/api/settings/merges/{id kopii}` | znowu osobny utwór; `204`, `404`, gdy nie jest scalony |

- Kopii nie widzi nikt, także administrator: nie ma jej w wyszukiwarce, na listach ani w liczbach. Skaner dalej zna jej plik.
- `GET /api/tracks/{id kopii}` i `/u/{id kopii}` oddają utwór, który został, więc stare linki działają. Inne adresy kopii zwracają `404`.
- Na utwór, który zostaje, przechodzą: ulubione, pozycje na listach i w paczkach, oceny, „Moja tonacja”, historia, komentarze, zgłoszenia, rozmowy z obsługą, liczniki i statystyki dzienne.
  Kto ma już oba utwory, zostaje przy głównym. Rozdzielenie oddaje dokładnie to, co przeszło i dalej istnieje; wyczyszczone statystyki nie wracają.
- Przy kopii zostają jej poprawki opisu, tekst, oznaczenie treści, tempo oraz gotowe pliki tonacji i separacji. Wracają po rozdzieleniu.
- Gdy plik głównego utworu zniknie, kopia sama wraca do sklepu, a gdy plik wróci, znowu się chowa.

### Łączenie wykonawców

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/artist-merges` | `{items: [{key, name, into, tracks}]}`: `name` to nazwa, która zniknęła, `tracks`: ile utworów ma ją w pliku |
| POST 🔒 | `/api/settings/artist-merges` | body `{"name": "2Pac", "into": "Tupac"}` → `{changed, items}`. `409` z opisem, gdy nie ma takiego wykonawcy albo to już ten sam |
| DELETE 🔒 | `/api/settings/artist-merges?key=2pac` | rozdziela i oddaje obserwujących; `{items}`, `404`, gdy nie są połączeni |

Dotyczy też utworów dodanych później. Obserwujący przechodzą razem z nazwą, a `?artist=` ze starą nazwą dalej działa. Pobierany plik dostaje wspólną nazwę, plik na dysku się nie zmienia.
Pisownie różniące się tylko znakami diakrytycznymi i wielkością liter łączą się same.

### Czyszczenie statystyk

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/stats` | StatsSettings |
| POST 🔒 | `/api/settings/stats/reset` | body `{"password":"…","plays":true,"downloads":true}` → StatsSettings. Hasło zalogowanego administratora. Zeruje wybrane liczniki (`plays`, `downloads`) wszystkich utworów i zapisuje kopię do cofnięcia. `403` złe hasło, `422` nic nie wybrano lub złe dane, `429` wspólnie z logowaniem |
| POST 🔒 | `/api/settings/stats/undo` | → StatsSettings. Dodaje liczby z kopii do bieżących i kasuje kopię; bez hasła. `409`, gdy nie ma czego cofnąć |

```json
StatsSettings = {
  "plays": 12, "downloads": 5,        // sumy w całej bibliotece
  "undo": {"at": "2026-12-24T10:00:00Z", "plays": 340, "downloads": 81}   // ostatnie czyszczenie; null, gdy nie ma czego cofnąć
}
```

Kopia jest jedna: kolejne czyszczenie ją zastępuje, chyba że wybrane liczniki są już zerowe (wtedy nic się nie zmienia).
Obejmuje tylko wyczyszczone liczniki, a utwory usunięte z biblioteki z niej znikają.
Czyszczenie i cofnięcie obejmują też statystyki w czasie (niżej). Liczby kont zostają.

### Statystyki w czasie

Dzienne liczniki całego sklepu, bez powiązania z kontem. Dzień liczy się w strefie serwera.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/trends?period=7\|30\|90\|12m\|RRRR-MM` | Trends, domyślnie `30`. `2026-11` to jeden miesiąc kalendarzowy; miesiąc z przyszłości: `422` |
| GET 🔒 | `/api/settings/trends/csv?kind=days\|tracks&period=…` | plik CSV: dzień po dniu albo wszystkie utwory z okresu |
| GET 🔒 | `/api/settings/trends/settings` | `{"enabled": true, "keep_months": 24}` |
| PUT 🔒 | `/api/settings/trends/settings` | pominięte pola zostają; `keep_months`: 12, 24, 60 albo null (bez końca). Skrócenie od razu usuwa starsze dni |

```json
Trends = {
  "period": "30", "from": "2026-11-28", "to": "2026-12-27", "enabled": true,
  "since": "2026-10-01",                      // pierwszy dzień z danymi; null = nic jeszcze nie zebrano
  "months": ["2026-12", "2026-11", "2026-10"],// miesiące, z których są dane, od najnowszego
  "days": 30, "days_with_data": 30,
  "cleared": null,                            // {"at", "day", "plays": bool, "downloads": bool}, gdy czyszczenie wypada w tym okresie
  "series": [{"from": "2026-11-28", "to": "2026-11-28", "days_with_data": 1, "plays": 12, "demos": 9, "downloads": 1, "new_accounts": 0, "active_accounts": 4}],
  "totals": {"plays": {"value": 340, "previous": 280}},                 // te same klucze co w series
  "tracks": {"plays": [{"id": 5, "available": true, "title": "…", "artist": "…", "plays": 9, "demos": 4, "downloads": 1}], "downloads": []},
  "artists": {"plays": [{"name": "…", "count": 30, "available": true}], "downloads": []}
}
```

- `null` w liczbach znaczy brak danych (zbieranie wyłączone, serwer nie działał albo statystyki wyczyszczono), a nie zero.
- `demos` to część `plays`. `active_accounts` to liczba kont z danego dnia, a w miesiącu i w `totals` średnia dzienna.
- `12m` to miesiące kalendarzowe razem z bieżącym, porównane z tymi samymi dniami rok wcześniej. Wybrany miesiąc jest porównany z poprzednim,
  a trwający z tymi samymi dniami poprzedniego. `previous` jest null, gdy któryś z okresów
  ma dane z mniej niż 90% dni.
- `available: false`: utworu nie ma już w bibliotece.

### Metronom

`GET /api/tracks/{id}/beats` (pełny dostęp, funkcja `metronome`; administrator zawsze) → `{"status": "ready", "beats": [[0.42, 1], [0.91, 2], …]}`: sekunda uderzenia i jego miejsce w takcie, od 1.

- Pierwsze zapytanie zleca pracę i odpowiada `processing` (do minuty jednego rdzenia na utwór), potem wynik jest w bazie do zmiany pliku. `error`: pliku nie udało się przeanalizować, następna próba po godzinie.
- `beats: null` przy `ready`: nie słychać równego rytmu albo wyraźnych taktów, albo nagranie jest dłuższe niż 15 minut.
- Krótkie przerwy w rytmie są uzupełnione. Gdy administrator poprawił tempo dwa razy w górę albo w dół, lista idzie za poprawką.
- Pomiar na 124 fragmentach GTZAN, których sieć nie widziała w nauce: wynik dostaje 84%, uderzenia F1 0,93, początki taktów F1 0,87. Disco, pop i hip-hop powyżej 0,99, najsłabiej jazz, reggae i klasyka.
- Strona stuka przez Web Audio w tym samym kontekście co odtwarzacz. Odliczanie to jeden takt przed najbliższym początkiem taktu; przesunięcie taktu wybrane przez słuchacza zostaje w jego przeglądarce.

### Zapisane fragmenty

Pętla z nazwą i tempem, zapisana na koncie. Widzi ją tylko właściciel. Zapis wymaga funkcji `tempo` i `loops` (administrator ma je zawsze); `loops` w `/api/auth/me` dostają konta z pełnym dostępem.
Odczyt i usuwanie działają też po wyłączeniu funkcji. Po zniknięciu pliku fragmenty zostają i wracają razem z nim, a przy scalaniu utworów przechodzą na główny.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 👤 | `/api/me/loops/{track_id}` | `{"items":[Loop]}` w kolejności z utworu |
| POST 👤 | `/api/me/loops/{track_id}` | `{"name","start","end","tempo"}` → `201` Loop; `409` po 50 fragmentach w utworze albo 5000 na koncie |
| PUT 👤 | `/api/me/loops/{track_id}/{id}` | te same pola → Loop; `404`, gdy fragmentu już nie ma |
| DELETE 👤 | `/api/me/loops/{track_id}/{id}` | `204`, także gdy go nie było |

`Loop = {"id": 7, "name": "Refren", "start": 62.4, "end": 91.0, "tempo": 80}`: `start` i `end` w sekundach (przynajmniej pół sekundy), `tempo` w procentach od 50 do 150, bez podania 100. Nazwa do 60 znaków.

### Własny układ utworu

Utwór złożony z wybranych części: bez zwrotki, z krótszym wstępem albo powtórzonym refrenem. Działa, gdy serwer zgłosi `"arrange"` w `features`; przygotowanie i odsłuch wymagają pełnego dostępu.

| Metoda | Ścieżka | Opis |
|---|---|---|
| POST | `/api/tracks/{id}/arranged` | `{parts: [[od, do]], ending?: bool, semitones?: -12..12}` -> `Arranged`. Części w sekundach oryginału, w kolejności grania, mogą się powtarzać: 1–60, każda od 0,5 s, razem do 30 min, a oryginał do 20 min. `ending`: łagodne wyciszenie na końcu. `422`: złe części albo cały utwór bez zmian, `429`: zajęta kolejka |
| GET | `/api/tracks/{id}/arranged/{name}` | `Arranged`; `404`, gdy pliku już nie ma i trzeba go przygotować ponownie |
| GET | `/api/tracks/{id}/arranged/{name}/stream` | odsłuch |
| GET | `/api/tracks/{id}/arranged/{name}/file` | pobranie; liczy się do limitu konta |
| GET, POST | `/api/me/arrangements/{track_id}` | zapisane układy tego konta: `{items: [{id, name, parts, ending, semitones}]}`; najwyżej 20 na utwór |
| PUT, DELETE | `/api/me/arrangements/{track_id}/{item_id}` | zmiana i usunięcie; usunąć można także po wyłączeniu funkcji |

`Arranged = {name, label, status: "queued"|"processing"|"ready"|"error", progress, error, stream_url, download_url}`.

Tam, gdzie części nie idą po sobie, serwer dosuwa początek następnej o najwyżej 45 ms, żeby uderzenia trafiły w to samo miejsce, i łączy brzegi przejściem 30 ms tuż przed cięciem. Strona domyślnie tnie na początku taktu (`GET /api/tracks/{id}/beats`). Pomiar na 12 piosenkach i 36 cięciach co 4 lub 8 taktów: zmiana dźwięku na szwie mieści się w tym, co słychać na zwykłych początkach taktów tej samej piosenki (3 z 36 ponad 95. centylem), a takty liczą się dalej równo w 35 z 36. To pomiar, nie ocena na słuch: cięcie w środku śpiewanego słowa będzie słychać. Gotowe pliki dzielą miejsce i limit z plikami zmienionych tonacji.

### Najlepsza kolejność listy

| Metoda | Ścieżka | Opis |
|---|---|---|
| POST | `/api/lists/{id}/smart-order` | `{pace?: "even"\|"rising"\|"falling", keep_first?: bool}` -> `{items: [{item_id, key, bpm, sure}], before, after, of, unknown, waiting, changed}` |

Działa, gdy serwer zgłosi `"smart_order"` w `features`: dla każdego konta, na własnej i współtworzonej liście do 500 utworów. To sama propozycja, zapisuje ją dopiero `PUT /api/lists/{id}/order`. `before` i `after`: ile z `of` przejść pasuje teraz i po zmianie; przejście pasuje, gdy zgadza się i tonacja, i tempo, według tych samych zasad co w „Co pasuje do tego utworu”; gdy jednej z tych cech nie znamy, liczy się druga. `waiting`: ile tonacji serwer dopiero rozpoznaje (zleca to samo zapytanie); dopóki nie jest zerem, warto zapytać ponownie. `unknown`: ile utworów stoi na końcu, bo nie znamy ich tempa (przy `even`: ani tempa, ani tonacji). `sure: false`: tonacja albo tempo są niepewne. Tonacje ustawione na liście na występ nie są brane pod uwagę. `409`: wyłączone jest tempo utworów potrzebne do wybranego przebiegu albo i tempo, i tonacje.

### Utwór w innym tempie

| Metoda | Ścieżka | Opis |
|---|---|---|
| POST | `/api/tracks/{id}/retimed` | `{speed: 50–150, semitones?: -12..12}` -> `Retimed`. `speed` to procent zwykłego tempa, z dokładnością do 0,1; `422` przy 100, `429`: zajęta kolejka |
| GET | `/api/tracks/{id}/retimed/{name}` | `Retimed`; `404`, gdy pliku już nie ma i trzeba go przygotować ponownie |
| GET | `/api/tracks/{id}/retimed/{name}/stream` | odsłuch |
| GET | `/api/tracks/{id}/retimed/{name}/file` | pobranie; liczy się do limitu konta |

`Retimed = {name, label, speed, semitones, status: "queued"|"processing"|"ready"|"error", progress, error, stream_url, download_url}`. Działa, gdy serwer zgłosi `"retempo"` w `features` (razem z `"tempo"`), i wymaga pełnego dostępu. Wysokość dźwięku zostaje bez zmian. Wpis o tempie w pliku zmienia się razem z tempem, a tekst z czasami wersów znika z niego, bo czasy by się nie zgadzały. Gotowe pliki dzielą miejsce i limit z plikami zmienionych tonacji.

### Zgłaszanie pomyłek

Zalogowany klient zgłasza na stronie utworu, co się nie zgadza. Sprawdza to administrator, samo zgłoszenie niczego w utworze nie zmienia. Klient ma wtedy w `features` (`GET /api/auth/me`) `track-reports`.

- `POST /api/tracks/{id}/reports` (zalogowani) `{"kind": "mute", "at": 65.2, "note": "…"}` → `204`. `kind`: `mute` (wyciszanie), `lyrics`, `key`, `tempo`, `tags` (tytuł, wykonawca, okładka) albo `other`.
  `at` to sekunda w całym utworze, tylko przy `mute` i `lyrics`, poza nimi pomijana. `note` do 500 znaków, przy `other` wymagana.
  Ponowne zgłoszenie tego samego rodzaju i miejsca zastępuje poprzednie niezałatwione. `409`: wyłączone, wyłączona funkcja, której dotyczy (`mute` bez `clean`, `key` bez `pitch`, `tempo` bez `bpm`), konto administratora albo 20 zgłoszeń w ciągu doby.
- `GET /api/settings/reports?limit=20&offset=0` 🔒 → `{"on": true, "total": 2, "items": [{"track": Track, "name": "Wykonawca – Tytuł", "reports": [{"id": 1, "kind": "mute", "at": 65.2, "note": "", "created_at": "…", "user": {"id", "name", "email"}}]}]}`.
  Tylko niezałatwione, po utworach; `total` i `offset` liczą utwory. Najpierw te, które zgłosiło najwięcej osób. `track: null`: utworu nie ma już w bibliotece.
- `PUT /api/settings/reports` 🔒 `{"on": false}` wyłącza zgłaszanie, zebrane zostają. `POST /api/settings/reports/done` 🔒 `{"ids": [1, 2], "done": true}` → `204`; `done: false` cofa.
- Zgłoszenia znikają z kontem, które je wysłało, a załatwione po 30 dniach.

### Czego szukają klienci

Wyszukiwania, które nic nie znalazły. W bazie jest tylko fraza, dzień i liczba, bez konta, adresu IP, sesji i godziny.

- `POST /api/search/missing` `{"q": "…"}` → zawsze `204`. Strona wysyła to po 2 s bez pisania przy pustym wyniku, gdy `/api/auth/me` ma w `features` `missing-searches`.
  Serwer sam sprawdza, że wyników nie ma. Pomija: administratora, frazy krótsze niż 2 i dłuższe niż 80 znaków, bez liter, z adresem e-mail, linkiem lub numerem od 7 cyfr oraz zapytania z filtrami (`rok:1999`, `-słowo`).
  Najwyżej 40 zgłoszeń na godzinę z jednego adresu (licznik tylko w pamięci), 300 nowych fraz dziennie i 5000 wierszy.
- `GET /api/settings/missing?period=30&limit=25&offset=0` 🔒 → `{"enabled": true, "period": "30", "total": 3, "items": [{"phrase": "bohemian rhapsody", "count": 4, "last": "2026-12-27", "found": 0}]}`.
  `period`: `7`, `30`, `90` albo `365` dni. `found`: ile utworów ta fraza znajduje dziś.
- `PUT /api/settings/missing` 🔒 `{"enabled": false}`: nic się nie zapisuje, a dotychczasowe frazy zostają. `POST /api/settings/missing/delete` 🔒 `{"phrase": "…"}` usuwa jedną, `DELETE /api/settings/missing` 🔒 wszystkie.
- Wpisy starsze niż rok znikają same.

## Demo z refrenem

Fragment utworu z refrenem (domyślnie 30 s, MP3 192 kb/s). Osobny plik bez metadanych i okładki źródła.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/tracks/{id}/demo?semitones=0` | `200`/`206` audio, Range jak w `/stream`; `202` `{"status":"processing"}`, gdy dopiero powstaje (zwykle kilka sekund). `semitones` −12…12 i `variant` wymagają konta, zob. „Inne wersje dema”. `404`, `422` zła tonacja lub nieczytelny plik, `429` kolejka pełna |
| GET | `/api/tracks/{id}/demo/info?semitones=0` | DemoInfo; niczego nie zleca, więc nadaje się do odpytywania po `202` |
| PUT 🔒 | `/api/tracks/{id}/demo` | `{"start":62.4,"duration":30}` → DemoInfo. Poprawka wygrywa z automatem i zostaje po ponownym skanie. Bez `duration` obowiązuje długość z ustawień |
| DELETE 🔒 | `/api/tracks/{id}/demo` | powrót do automatu → DemoInfo |
| GET 🔒 | `/api/settings/demo` | DemoSettings |
| PUT 🔒 | `/api/settings/demo` | dowolny podzbiór `{"duration":30,"limit_mb":2048}` → DemoSettings; mniejszy limit od razu usuwa nadmiar |

```json
DemoInfo = {
  "status": "ready",           // none | processing | ready | error
  "start": 62.4, "duration": 30,   // null, dopóki utwór nie był analizowany; długość bywa inna o kilka sekund, żeby nie uciąć linijki
  "source": "lyrics",          // manual | lyrics (refren z tekstu) | audio (z samego dźwięku) | null
  "confidence": 0.82           // 0–1; niska = warto sprawdzić początek; ręczna poprawka = 1
}
DemoSettings = {
  "duration": 30, "min_duration": 15, "max_duration": 60,
  "state": {"running": true, "total": 621, "ready": 210, "to_analyze": 400, "to_render": 11, "failed": 0},
  "files": 230, "used_bytes": 166000000, "limit_mb": 1024, "min_limit_mb": 100, "max_limit_mb": 1048576, "free_bytes": 6600000000
}
```

Nowy lub zmieniony tekst utworu unieważnia wynik automatyczny. Odsłuch dema utworu bez tekstu zleca w tle rozpoznanie tekstu
(ustawienie `auto` w `/api/settings/lyrics`): słuchacz od razu dostaje refren wykryty z dźwięku, a po rozpoznaniu demo samo powstaje od nowa.
Wyłączona funkcja dem: `403`. `limit_mb` (bez zapisanego ustawienia: `MELODEX_DEMO_CACHE_MB`, domyślnie 1024) ogranicza miejsce; po zapełnieniu nowe dema
zastępują najdawniej używane, a te powstają ponownie na żądanie. Przebieg całej biblioteki zapisuje pliki tylko do 80% limitu, przebieg nowych utworów zawsze.

### Inne wersje dema

Ten sam fragment w innej tonacji, bez wokalu (`instrumental`) albo sam wokal (`vocals`). Tylko dla zalogowanych: gość dostaje `401`, konto bez zgody `403`,
a wyłączona zmiana tonacji lub separacja to `404`. Dźwięk oddaje zwykłe `GET /api/tracks/{id}/demo?semitones=2&variant=instrumental`, bez pobierania jako plik.

| Metoda | Ścieżka | Opis |
|---|---|---|
| POST (konto) | `/api/tracks/{id}/demo` | body `{"semitones":2,"variant":"instrumental"}` (co najmniej jedno). `200` gotowe, `202` w toku (DemoInfo ze statusem także `queued`); `422` zła wersja albo kilka błędów z rzędu, `429` limit konta lub pełna kolejka, `503` kontener separacji nie działa |
| GET (konto) | `/api/tracks/{id}/demo/variants` | DemoVersions; odpytuj co 2 s, dopóki coś jest w toku |
| GET, PUT 🔒 | `/api/settings/demo/variants` | DemoVersionSettings; PUT przyjmuje dowolny podzbiór pięciu pierwszych pól |

```json
DemoVersions = {
  "keys": true, "variants": ["instrumental"],        // co wolno temu kontu
  "available": true,                                 // kontener separacji odpowiada
  "left": {"keys": 100, "instrumental": 9},          // ile nowych wersji można jeszcze dziś zlecić; null = bez limitu
  "items": [{"semitones": 2, "variant": "", "status": "ready", "error": null}]   // queued | processing | ready | error
}
DemoVersionSettings = {
  "keys": "all", "instrumental": "all",              // off | full (tylko pełny dostęp) | all (każde zalogowane konto)
  "vocals": false,                                   // także sam wokal; obowiązuje poziom z instrumental
  "daily_keys": 100, "daily_instrumental": 10,       // na konto, 1–1000; null = bez limitu
  "max_daily": 1000, "features": {"demo": true, "pitch": true, "stems": true}, "stems_online": true
}
```

- `GET` z `variant` niczego nie zleca: brak pliku to `409`. `GET` z samymi `semitones` zleca jak zwykłe demo i liczy się do limitu.
- Limit obejmuje tylko nowe zlecenia. Gotowe wersje i dołączenie do trwającego zadania są bezpłatne, a instrumental utworu liczy się raz dziennie, także w kilku tonacjach.
  Limitów nie ma administrator, a limitu tonacji także konto z pełnym dostępem. Naraz konto przygotowuje najwyżej 3 tonacje i 2 instrumentale.
- Do kontenera separacji trafia sam fragment z 3 s zapasu po bokach, pod osobnym kluczem. Gdy cały utwór jest już rozdzielony, fragment wycina się z gotowej ścieżki.
- Pliki leżą w pamięci dem i podlegają jej `limit_mb`.

## Separacja wokal / podkład — v1.2

Działa, gdy jest zainstalowany osobny kontener **Melodex Stems** (`melodex-stems.sh`). Odsłuch, pobieranie i zlecanie
wymagają pełnego dostępu (`403`); zlecać może administrator albo każdy, kto ma taki dostęp (ustawienie `access`).

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/stems` | `{"available":true,"can_order":false,"max_minutes":15}`. `available=false` → UI nie pokazuje sekcji |
| POST | `/api/tracks/{id}/stems` | zleca separację. Administrator może dodać `{"model":"duality","again":true}`: inny model niż w ustawieniach i rozdzielenie gotowego utworu od nowa (dotychczasowe ścieżki zostają do końca pracy). `200` gotowe z cache, `202` przyjęte/w toku, `401` tylko dla administratora, `422` za długi, `429` kolejka pełna, `503` kontener niedostępny lub model niepobrany, `507` brak miejsca |
| GET | `/api/tracks/{id}/stems` | StemsJob (`status:"none"`, gdy nikt jeszcze nie zlecił); podczas rozdzielania od nowa `stems` i adresy miksera dotyczą nadal dotychczasowych ścieżek; `404` funkcja wyłączona, `503` |
| DELETE 🔒 | `/api/tracks/{id}/stems` | przerywa zadanie lub usuwa gotowy wynik, `204` |
| GET | `/api/tracks/{id}/stems/{vocals\|instrumental\|instrumental_level}/stream` | audio, Range jak w `/stream`; `404`, gdy niegotowe |
| GET | `/api/tracks/{id}/stems/mix/stream` | wokal i podkład w jednym pliku FLAC z 4 kanałami (0–1 wokal, 2–3 podkład), Range jak w `/stream`. Pierwsze użycie trwa kilka sekund. `403`, gdy `mixer` i `karaoke` są wyłączone |
| GET | `/api/tracks/{id}/karaoke` | `{"lines":[{"start":12.0,"end":15.5,"text":"…"}]}`, puste bez tekstu z czasami, a z `duet`, gdy pytający podzielił piosenkę („Podział na głosy”); `403`, gdy `karaoke` jest wyłączone |
| GET | `/api/tracks/{id}/stems/mix_level/stream` | to samo z wyrównanym podkładem; adres jest w `mix_level_url` (`null`, gdy utwór go nie ma) |
| POST | `/api/tracks/{id}/mixes` | Z `"levelled": true` w miksie jest wyrównany podkład, a `name` ma na końcu `w` (`409`, gdy utwór go nie ma). `{"semitones": 2}` = plik miksera w innej tonacji (FLAC, 4 kanały); `{"semitones": 0, "vocals": 30, "instrumental": 100}` = gotowy miks do pobrania (0–100, co 5; format jak przy zmianie tonacji). `200` gotowe, `202` w toku: `{"name":"0v30i100","label":"wokal 30%, podkład 100%","status":"none\|queued\|processing\|ready\|error","progress":0.4,"error":null,"url":null}`. `409` bez rozdzielonych ścieżek, `422` zła wartość, `429` pełna kolejka, `403`, gdy funkcja (`mixer`/`karaoke` albo `mixdown`) jest wyłączona, `404` przy wyłączonej separacji lub, dla innej tonacji, wyłączonej zmianie tonacji |
| GET | `/api/tracks/{id}/mixes/{name}` | stan; `none`, gdy nikt go nie zamówił. Miks bez niepożądanych treści może mieć też `clean` albo `unchecked`, gdy nie ma już czego wyciszać. Każdy stan poza `queued` i `processing` kończy odpytywanie |
| GET | `/api/tracks/{id}/mixes/{name}/file` | plik z Range; miks z głośnościami jako załącznik, liczony do pobrań. `409`, gdy nie jest gotowy |
| GET | `/api/tracks/{id}/stems/{vocals\|instrumental\|instrumental_level}/download` | załącznik „Wykonawca - Tytuł (podkład).flac” (lub `.mp3`), zwiększa `downloads` |

```json
StemsJob = {
  "status": "processing",      // none | queued | processing | ready | error
  "progress": 0.42, "error": null,
  "queue_position": 0,         // 1 = następny w kolejce; 0 = w trakcie / gotowe
  "model": null, "model_id": null,   // czym rozdzielono gotowy utwór
  "mix_url": null,             // plik miksera, gdy gotowe i kontener separacji go obsługuje
  "stems": [                   // puste, dopóki status != ready
    {"id":"vocals","label":"Wokal","size":26000000,"format":"flac","stream_url":"…","download_url":"…"},
    {"id":"instrumental","label":"Podkład","size":26000000,"format":"flac","stream_url":"…","download_url":"…"},
    {"id":"instrumental_level","label":"Podkład wyrównany", …}]   // tylko z ustawieniem `level`: podgłośnione miejsca, w których muzyka cichnie pod wokalem
}
```
Separacja trwa **minuty**, nie sekundy (na 4 rdzeniach ok. 3,5 × długość utworu, czyli ok. 14 min dla 4-minutowego): odpytuj co 3–5 s i nie blokuj strony. Zadanie działa dalej po jej zamknięciu.

### Bez perkusji i bez basu
Dodatek z własnym włącznikiem `instruments` (`PUT /api/settings/processing`), **domyślnie wyłączony**; włączony daje `"instruments"` w `features` osobom z pełnym dostępem.
Włączenie zleca kontenerowi pobranie modelu `scformer` (40 MB, MIT). Rozdzielanie na wokal i podkład nie zależy od niego i działa bez zmian.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/tracks/{id}/instruments` | InstrumentsJob; `404` funkcja wyłączona, `403` bez pełnego dostępu |
| POST | `/api/tracks/{id}/instruments` | zleca obie wersje naraz; mogą to te same osoby co separację. `200` gotowe, `202` w toku, `403`, `409` stary kontener, `422` za długi, `429` kolejka pełna, `503` brak kontenera lub modelu |
| GET | `/api/tracks/{id}/instruments/{no_drums\|no_bass}/stream` | audio, Range jak w `/stream` |
| GET | `/api/tracks/{id}/instruments/{no_drums\|no_bass}/download` | załącznik „Wykonawca - Tytuł (bez basu).flac” (lub `.mp3`), liczony do pobrań |

`InstrumentsJob = {status, progress, error, queue_position, can_order, max_minutes, versions: [{id, label, size, format, stream_url, download_url}], worker: {"state": "ready"|"offline"|"outdated"|"model"|"downloading", "download"?, "error"?}}`;
`worker` ma znaczenie tylko przy `status` `none` i `error`. Praca trwa mniej więcej tyle co utwór (4 rdzenie). Zadania są w tej samej kolejce, z `kind: "instruments"`, a pliki w limicie miejsca kontenera. Usunięcie gotowych ścieżek utworu usuwa też te wersje.

### Ustawienia separacji 🔒

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/stems` | StemsSettings |
| PUT 🔒 | `/api/settings/stems` | dowolny podzbiór: `{"enabled":true,"access":"admin","max_minutes":15,"worker":{"threads":0,"output":"flac","cache_mb":8192,"max_queue":4}}` → StemsSettings. `422`, `503` (tylko gdy wysłano `worker`) |
| DELETE 🔒 | `/api/settings/stems/cache` | usuwa wszystkie gotowe ścieżki, `{"removed":3}` |
| POST 🔒 | `/api/settings/stems/models/{id}` | pobiera model do kontenera, `202` `{"models":[Model]}`; postęp jest w StemsSettings. `409` podstawowy, nieznany albo stary kontener, `507` brak miejsca |
| DELETE 🔒 | `/api/settings/stems/models/{id}` | przerywa pobieranie albo usuwa model; `409`, gdy jest podstawowy, wybrany albo potrzebny zadaniom w kolejce |
| GET 🔒 | `/api/settings/stems/results?q=&limit=25&offset=0` | gotowe ścieżki od ostatnio używanych → StemsResults; bez działającego kontenera też `200`, z innym `state` |
| POST 🔒 | `/api/settings/stems/results/batch` | `{"action":"remove"\|"again","keys":["17_123456"],"model":null}` → `{"done":1,"skipped":0,"message":null}`; najwyżej 200 naraz. `again` rozdziela od nowa, `model` bez wartości = z ustawień |
| GET 🔒 | `/api/settings/stems/service/log` | `{"text":"…"}`: ostatnie wpisy od startu usługi |
| POST 🔒 | `/api/settings/stems/service/restart` | uruchamia usługę ponownie, `202`; zlecone rozdzielenia przepadają, teksty Melodex zleci sam |
| GET 🔒 | `/api/settings/stems/queue` | StemsQueue; bez działającego kontenera też `200`, z innym `state` i pustą listą |
| PUT 🔒 | `/api/settings/stems/queue` | `{"paused":true}` → StemsQueue; `503` kontener nie odpowiada, `409` wymaga aktualizacji (tak samo poniżej). Bieżący utwór zostaje dokończony; wstrzymanie przetrwa restart |
| POST 🔒 | `/api/settings/stems/queue/{kind}/{key}/first` | zadanie staje się następne → StemsQueue; `409` już nie czeka albo kolejka kontenera pełna |
| DELETE 🔒 | `/api/settings/stems/queue/{kind}/{key}` | usuwa albo przerywa zadanie → StemsQueue. Gotowe ścieżki i teksty zostają |
| DELETE 🔒 | `/api/settings/stems/queue` | usuwa wszystko, co czeka lub się nie udało, także teksty przygotowywane na zapas (kończy tę część przebiegu) → StemsQueue |
| GET 🔒 | `/api/settings/stems/queue/view?kind=all\|stems\|lyrics&q=&limit=25&offset=0` | QueueView, dla strony Ustawienia → Kolejka; `q` szuka po tytule i wykonawcy, `limit` do 100. Zawsze `200`, jak `/queue` |
| POST 🔒 | `/api/settings/stems/queue/batch` | `{"action":"first"\|"remove"\|"retry","items":[{"kind","key"}]}` (do 500) albo `{"action":"remove"\|"retry","failed":true}` dla wszystkich nieudanych → `{"done":2,"skipped":1,"message":"…"}`; `message` mówi, dlaczego coś pominięto |

```json
StemsSettings = {
  "enabled": true, "access": "admin",      // admin | everyone
  "max_minutes": 15,                        // 1–60
  "state": "online",                        // online | offline | not_installed (dla dwóch ostatnich worker=null)
  "worker": {
    "version": "1.0.0",
    "config": {"threads":0,"output":"flac","cache_mb":8192,"max_queue":4,"level":true},
                                            // level: twórz też ścieżkę instrumental_level (brak pola = starszy kontener); threads 0 = wszystkie; output: flac|mp3_320; cache_mb ≥ 512; max_queue 1–50
    "model": {"name":"Mel-Band RoFormer","author":"Kimberley Jensen","license":"MIT","source_url":"https://huggingface.co/KimberleyJSN/melbandroformer","ready":true},
                                            // ready=false: model niepobrany, naprawia go `bash melodex-stems.sh repair`
    "system": {"cpus":4,"memory":{"total":8589934592,"available":8000000000},"disk":{"total":21474836480,"free":18000000000}},
    "jobs": {"active":null,"queued":0,"cache_bytes":0,"cache_items":0}
  }
}
```
```json
StemsQueue = {
  "state": "online",                         // online | offline | not_installed | outdated
  "paused": false, "total": 2,               // items: najwyżej 200, w kolejności wykonania, nieudane na końcu
  "items": [{"kind":"stems","key":"17_123456",  // kind: stems | lyrics | instruments
    "track_id":17,"title":"…","artist":"…",  // track_id null: utworu nie ma już w bibliotece
    "part":false,                            // true: fragment (demo), nie cały utwór
    "status":"processing","progress":0.4,     // queued | processing | error
    "error":null,"background":false,"duration":212.4}]   // background: przygotowywanie na zapas, ustępuje pozostałym
}
```
```json
// w StemsSettings.worker (starszy kontener nie ma `models`)
"config": {…, "separation_model": "kim"},     // kim | duality; zmiana przez PUT, 409 gdy model niepobrany
"models": [{"id":"duality","kind":"stems","name":"…","author":"…","license":"Apache-2.0","source_url":"…","size":913043907,   // kind: stems | lyrics
            "ready":false,"required":false,"download":{"active":true,"progress":0.4,"error":null}}]    // download null: nic się nie dzieje
// GET /api/stems podaje administratorowi dodatkowo "models":[{"id","name"}] (pobrane modele separacji) i "model" z ustawień
StemsResults = {"state":"online","total":30,"matched":30,"size":1440000000,"offset":0,
  "items":[{"key":"17_123456","track_id":17,"title":"…","artist":"…","cover_url":null,"part":false,"current":true,   // current false: fragment dema, zmieniony plik albo utwór usunięty
            "duration":212,"size":48000000,"model":"Mel-Band RoFormer","model_id":"kim","level":true,"created":"…Z","used":"…Z"}]}
```
```json
QueueView = {
  "state": "online", "paused": false,        // jak w StemsQueue; przy "outdated" jest tylko worker
  "now": [{"kind","key","track_id","title","artist","cover_url","part","duration","background",
           "progress":0.4,"elapsed":310.5,"left":465}],     // sekundy; null: jeszcze nie wiadomo (elapsed także przy starszym kontenerze)
  "waiting": {"total":3000,"matched":120,"offset":0,        // matched: ile pasuje do filtra i szukania
    "items": [{…, "background":true,"position":7,           // position: miejsce w całej kolejce, od 1
               "starts_in":5400,"takes":780}]},             // starts_in null także, gdy kolejka jest wstrzymana albo skończy się nocne okno
  "failed": {"total":2,"items":[{…,"error":"…","retry":true}]},   // najnowsze 100; retry false: nie ma czego ponowić
  "recent": [{…,"seconds":780,"finished":"…Z"}],            // do 20, najnowsze pierwsze; null: kontener jeszcze tego nie pamięta
  "seconds": 98000,                                         // praca do końca całej kolejki, bez przerw; null: jeszcze nie wiadomo
  "pace": {"stems":3.5,"lyrics":0.66},                      // sekundy pracy na sekundę nagrania
  "library": 2980, "until": "2026-12-28T06:00",             // ile z czekających to przebieg biblioteki i kiedy się skończy (czas serwera)
  "worker": {"version","cpus","threads","cpu","memory","disk","active","queued"}   // null, gdy kontener nie odpowiada
}
```
Czasy pochodzą wyłącznie z ostatnio ukończonych zadań tego samego rodzaju (separacja, fragment, tekst), a najnowsze ważą najwięcej. Kto zlecił zadanie, nie jest nigdzie podawane.
Liczbę rdzeni, RAM i dysk samego kontenera zmienia skrypt hosta (`bash melodex-stems.sh`): kontener celowo nie ma władzy nad hostem.
Najstarsze wyniki znikają po przekroczeniu `cache_mb` oraz wtedy, gdy na dysku kontenera zostaje mało wolnego miejsca.

## Bez niepożądanych treści

Na czas niechcianych słów cichnie sam wokal, a podkład gra bez zmian. Znika samo słowo albo wyrażenie (z zapasem 0,25 s przed i 0,05 s po), a cały wers tylko wtedy, gdy nie wiadomo, w którym jego miejscu ono pada.
Miejsca pochodzą ze słów rozpoznanych w nagraniu i z tekstu utworu ułożonego obok nich; tekst z pliku zostaje nietknięty. Wynik nigdy nie jest obietnicą, że utwór jest czysty: `unplaced` mówi, ile znalezionych treści nie dało się umiejscowić (więc je słychać), a automat mógł coś przeoczyć.
Potrzebny jest kontener Melodex Stems, który podaje czasy słów (`lyrics_words` w jego stanie). Ze starszym wystarczą czasy wersów, a bez nich odpowiedź prosi o aktualizację kontenera. Kontener bez `mix` w stanie nie umie zrobić pliku, więc prosimy o jego aktualizację, zanim zacznie rozdzielać.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/tracks/{id}/clean?kinds=vulgar&kinds=sex&semitones=0&mixer=false&levelled=false` | Clean. Dla każdego, bez cytatów; adresy plików tylko z pełnym dostępem. `403`, gdy funkcja jest wyłączona |
| POST | `/api/tracks/{id}/clean` | `{"kinds":["vulgar"],"semitones":0,"mixer":false,"levelled":false}`; `levelled`: plik miksera z wyrównanym podkładem. Jedno zlecenie robi po kolei to, czego brakuje: czasy słów, rozdzielenie, plik. Gdy rozpoznanie nic nie znajdzie, kończy się bez rozdzielania. `200` gotowe, `202` w toku, `403` bez prawa do separacji (sam brakujący plik może zlecić każdy z pełnym dostępem), `409` z powodem, `429`. Czasy słów i rozdzielenie są wspólne dla utworu: gdy trwają dla innych rodzajów, każdy dostaje `202` z ich postępem |
| GET 🔒 | `/api/tracks/{id}/clean/places` | `{"checked":true,"timed":true,"length":212.4,"places":[Place],"skipped":[Place],"unplaced":[{"kind":"vulgar","text":"…"}],"edits":Edits}`; Place = `{start, end, kind, text, source: "word"\|"line"\|"manual"}`. Milknie samo słowo albo wyrażenie (`word`), a cały wers (`line`) tylko wtedy, gdy nie wiadomo, kiedy ono w nim pada. `length`: ile trwa nagranie według tagów, rozpoznania i analizy dema (najdłuższe z nich, bo tagi bywają zaniżone); `0` = nie wiadomo |
| GET 🔒 | `/api/settings/clean/review?kind=vulgar&after=…&limit=30` | `{"items":[{"track":Track,"places":[Place]}],"next":"12-345","untimed":40}`: wyciszenia automatu, których nikt nie sprawdził, od najczęściej słuchanych utworów. `next` podaj jako `after`; strona bywa krótsza niż `limit` albo pusta, koniec to `next: null`. `untimed`: utwory bez czasów słów |
| POST 🔒 | `/api/settings/clean/review` | `{"track_id":7,"place":{"start":12.3,"end":12.8,"kind":"vulgar"},"verdict":"keep"}`; `keep` zostaje i nie wraca na listę, `remove` pomija miejsce, `undo` cofa. `204` |
| PUT 🔒 | `/api/tracks/{id}/clean/places` | Edits: `{"add":[{"start":12.3,"end":12.8,"kind":"vulgar"}],"skip":[…],"done":[{"kind":"vulgar","text":"…"}]}`, zawsze całość. Zostają po ponownym rozpoznaniu, a przestają obowiązywać po podmianie nagrania. `422`, gdy dodane miejsce zaczyna się po `length` |
| GET | `/api/tracks/{id}/mixes/{name}/stream` | odtwarzanie gotowej wersji z Range; nie liczy się do pobrań |

```json
// Clean
{"status": "none",          // unchecked (nie wiemy, co jest w tekście) | clean (nic nie znaleziono: gra oryginał) | none | queued | processing | ready | error
 "step": null,              // w toku: words | stems | mix
 "progress": 0, "queue_position": 0,
 "found": ["vulgar"],        // z wybranych rodzajów
 "present": ["vulgar", "violence"],   // wszystkie rodzaje, które są w tym utworze; bez pola, gdy oznaczenia treści są wyłączone (administrator ma je zawsze)
 "muted": 12, "unplaced": 1,
 "missing": ["words", "stems"], "can_order": true, "message": "…",
 "name": "0v100i100c1", "label": "wyciszone: wulgaryzmy",
 "url": null, "download_url": null}   // download_url tylko przy włączonym cleanmix; pobranie liczy się do limitu
```

`POST /api/tracks/{id}/mixes` przyjmuje też `"remove": ["vulgar"]` i łączy wyciszenia z głośnością i tonacją; `409`, gdy brakuje czasów słów lub ścieżek, także w trakcie ich przygotowywania. Nazwa pliku ma wtedy końcówkę `c<rodzaje>`, a pierwsza odpowiedź mówi, ile treści nie dało się umiejscowić (`unplaced`).
`name` i `label` wymieniają tylko rodzaje, które mają w utworze swoje miejsce: zaznaczenie pozostałych niczego nie wycisza i nie robi osobnego pliku.
Nieudany krok wspólny (`error`) widzi przy każdym wyborze rodzajów ten, kto może go ponowić. Nieudane zlecenie rusza też samo, gdy administrator zleci rozdzielenie w panelu ścieżek albo ponowi nieudaną pracę w kolejce. Nowe rozpoznanie tekstu tylko zdejmuje stary błąd.
Zlecenie, które czeka na coś innego niż swoja kolej, zostaje w `queued` i ma w `message` powód: wstrzymana kolejka kontenera, brak miejsca albo modelu, kontener wyłączony. Powody inne niż wstrzymanie kolejki po 30 minutach kończą zlecenie błędem z tą samą treścią. Sam plik serwer próbuje zrobić 3 razy, co minutę. Po odmowie przyjęcia utworu do rozdzielenia następne wysyła dopiero po 20 s.
Gdy kontener zgubi rozdzielanie (np. po restarcie), Melodex wysyła utwór jeszcze raz, razem najwyżej 3 razy. Usunięcie z kolejki, „Wyczyść kolejkę” i `DELETE /api/tracks/{id}/stems` kończą też zlecenia, które na to czekały, więc usunięta praca nie wraca. Usunięcie starego błędu z listy „Nieudane” ich nie rusza. Gdy ktoś usunie ścieżki, zanim powstał plik, zlecenie kończy się błędem z tym powodem.
Po zleceniu z drogimi krokami powstaje przy okazji wersja bez wszystkich znalezionych rodzajów: o nią prosi odtwarzacz, dopóki ktoś nie wybierze inaczej. Gotowy plik wystarcza do zrobienia innej tonacji, gdy kontener nie ma już ścieżek. Po ponownym rozdzieleniu pliki i dema z wyciszeniami powstają z nowych ścieżek; do końca pracy grają poprzednie. Zamówione przez słuchaczy dema podkładu i wokalu serwer robi wtedy od nowa sam, a pierwsze rozdzielenie ich nie rusza.
Demo: `/demo?clean=true&kinds=vulgar&kinds=sex` i tak samo `/demo/info`; bez `kinds` chodzi o wulgaryzmy. Info ma dodatkowo `muted` i `unplaced` (dla samego fragmentu i całego utworu), `version` (zmienia się razem z wyciszeniami fragmentu, więc nadaje się do adresu), `message`, `present` jak wyżej i status `refused`, gdy nie wiadomo, co wyciszyć, albo brakuje czasów słów lub ścieżek (`409` przy pliku).
Powstaje sam fragment, więc dowolny wybór rodzajów u gości nie zajmuje kolejki ani miejsca pełnych plików. Leży w pamięci dem i liczy się do jej limitu, a gdy w toku jest już 8 takich fragmentów, odpowiedź to `429`. Wybory różniące się dopiero poza fragmentem mają wspólny plik.
Włączniki: `clean` (odtwarzanie bez dowolnych rodzajów, także dla gości; nie wymaga pobierania) i `cleanmix` (pobieranie, konta z pełnym dostępem); administrator ma oba zawsze. Gość nie dostaje `clean` w `features`, gdy sekcja `clean` jest ukryta na stronie utworu: tylko tam mógłby to wyłączyć.
`clean_smooth` („Wygładzanie”, domyślnie wyłączone) wydłuża ściszenie i powrót wokalu z 0,03 do 0,25 s w plikach i demach dla wszystkich. Wyciszone miejsca się nie zmieniają. Po przełączeniu nowa wersja powstaje przy pierwszym odtworzeniu, o ile są ścieżki; bez nich dalej gra poprzednia, a przebieg na zapas gotowych plików nie robi od nowa.

## Funkcje i przygotowywanie na zapas 🔒

Domyślnie nic nie jest liczone z góry: demo, tonacja i tekst powstają, gdy ktoś sięgnie po utwór. Przebieg biblioteki pomija to, co gotowe.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/processing` | Processing |
| PUT 🔒 | `/api/settings/processing` | `{"features":{"demo":false}}` i/lub `{"schedule":{…}}` → Processing; `422` zły termin |
| POST 🔒 | `/api/settings/processing/run` | `{"tasks":["lyrics","key","demo","clean"]}` cała biblioteka od razu (bez `tasks` pierwsze trzy), `202` Processing; `409` już trwa albo funkcje wyłączone, `503` same teksty lub wersje bez niepożądanych treści, gdy kontener separacji nie może ich zrobić |
| DELETE 🔒 | `/api/settings/processing/run` | zatrzymuje przebieg, `204`. Zaczęta wersja bez niepożądanych treści skończy się mimo to |

Praca `clean` robi po kolei wersje bez niepożądanych treści (`0v100i100c127`) wszystkich utworów, które mają je w tekście, od najczęściej słuchanych. Gdy w utworze są same wulgaryzmy, to ten sam plik co `0v100i100c1`. `scope` jej nie dotyczy, bo zawsze obejmuje całą bibliotekę.
Wymaga funkcji `stems` i `lyrics` oraz `clean` albo `cleanmix`. Następny utwór zaczyna dopiero, gdy nikt nie czeka na swoją wersję, więc słuchacze mają pierwszeństwo. Restart usługi i kontenera separacji jej nie szkodzi.
Kończy się, gdy zajęte jest 95% `kept_limit_mb` albo na dysku zostaje mniej niż 1 GB (`reason: "space"`). Nieudane utwory wracają po kliknięciu „Przygotuj całą bibliotekę teraz”, a te, którym przeszkodził wyłączony kontener albo odłączony dysk, w następnym przebiegu. Usunięte z kolejki nie wracają.

```json
Processing = {
  "features": {"demo": true, "pitch": true, "stems": true, "lyrics": true, "content": true, "bpm": true, "mixer": true, "karaoke": false, "tempo": true, "metronome": true,
               "mixdown": true, "stage": true, "stage_text": false, "clean": true, "cleanmix": true, "clean_smooth": false, "matching": true, "voice": true, "labels": true, "tv": true, "duet": true, "loops": true},
               // demo, pitch i bpm są też w `features` z /api/auth/me; `tempo` to zmiana szybkości, a `bpm` rozpoznane tempo utworu. mixer, karaoke, tempo, mixdown, stage_text i cleanmix dotyczą użytkowników z pełnym dostępem, stage każdego konta, a clean, matching, voice i labels także gości
               // (administrator ma je zawsze, a voice, gdy działa pitch); /api/auth/me podaje te, które ma pytający
  "schedule": {"when": "daily",      // off | scan (po każdym skanowaniu) | daily | weekly | once
               "at": "01:00", "until": "06:00", "day": 0, "date": null,   // czas serwera; day: 0 = poniedziałek; until: null = do skutku
               "scope": "new",       // new = dodane od włączenia harmonogramu lub od ostatniego ukończonego przebiegu | all
               "tasks": ["lyrics", "key", "demo"]},
  "now": "2026-12-26T14:05", "next": "2026-12-27T01:00",
  "run": {"source": "manual", "started": "…Z", "until": null, "scanning": false, "scope": "all", "left": {"lyrics": 12, "key": 0, "demo": 4},
          "progress": {"lyrics": {"done": 40, "failed": 1, "left": 12, "average": 268.4, "seconds": 3100}, …},   // average: sekundy na utwór, seconds: do końca
          "seconds": 3100, "finish": "2026-12-26T14:57"},   // całość (prace idą równolegle), czas serwera; null, dopóki nie wiadomo
  "last": {"started": "…Z", "finished": "…Z", "source": "schedule", "reason": "done", "done": {"lyrics": 52}, "failed": {"lyrics": 1}},   // done | stopped | time | offline | space; albo null
  "library": {"total": 621, "lyrics_ready": true, "left": {"lyrics": 31, "key": 40, "demo": 22, "clean": 12}, "lyrics_seconds": 9400, "lyrics_pace": 1.4, "matchable": 480, "voiced": 35,
              "clean_ready": true, "clean_space": {"files": 9, "used_bytes": 74000000, "limit_bytes": 4294967296, "needs_bytes": 96000000},   // clean_ready: kontener umie zrobić wersje bez niepożądanych treści; needs_bytes: ile mniej więcej zajmie reszta
              // matchable: utwory z pewną tonacją i pewnym tempem; voiced: utwory ze znaną skalą melodii
              "estimate": {"lyrics": {"average": 268.4, "seconds": 13160}, "key": {…}, "demo": {"average": null, "seconds": null}}}   // null: jeszcze nie zmierzono
}
```

## Karaoke na telewizorze

Ekran (`/tv` przekierowuje na `/#/tv`) działa bez konta. Pokazuje 6-cyfrowy kod, a kod wpisuje zalogowana osoba w telefonie, który staje się pilotem.
Ekran działa na prawach tego logowania i serwer sprawdza je przy każdym żądaniu: po wylogowaniu, utracie dostępu, zablokowaniu konta albo wyłączeniu funkcji ekran wraca do kodu.
Wymaga pełnego dostępu oraz funkcji `karaoke` i `tv` (administrator ma ją zawsze). Stan jest tylko w pamięci, więc po restarcie usługi trzeba połączyć ekran ponownie. Konto steruje jednym ekranem naraz.

| Metoda | Ścieżka | Opis |
|---|---|---|
| POST | `/api/tv` | nowy ekran albo dalszy ciąg tego samego (ciasteczko `melodex_tv`): `{"paired":false,"code":"123456"}` lub `{"paired":true}`. `429` przy zbyt wielu nowych. Kod jest ważny 10 minut i działa raz |
| POST | `/api/tv/sync` | ekran zgłasza `{"rev","state":"idle\|loading\|playing\|paused\|ended\|blocked\|error","position","duration"}` i dostaje `{"paired":true,"who","rev","track","url","semitones","want","progress","vocals","playing","seek":{"n","to"},"position"}`. `url: null`, gdy utwór czeka na plik w tonacji `want`. `401`: serwer nie zna już tego ekranu |
| GET | `/api/tv/lines?track_id=` | tekst z czasami wybranego utworu i `duet` osoby, która steruje ekranem; `409`, gdy wybrany jest inny |
| GET | `/api/tv/audio/{id}/{półtony}` | plik miksera wybranego utworu, z Range; innego utworu ekran nie dostanie (`409`) |
| DELETE | `/api/tv` | zamyka ekran |
| GET 👤 | `/api/me/tv` | `{"paired":false}` albo stan ekranu: `online`, `track`, `semitones`, `want`, `progress`, `error`, `vocals`, `playing`, `state`, `position`, `duration` |
| POST 👤 | `/api/me/tv` | `{"code":"123 456"}` łączy; `404` zły kod, `429` po 10 złych próbach w 10 minut |
| PUT 👤 | `/api/me/tv` | `{"track_id","semitones","vocals","playing","seek"}`, każde pole osobno; `409` bez ekranu, bez wybranego utworu albo gdy utwór nie jest gotowy do karaoke |
| DELETE 👤 | `/api/me/tv` | rozłącza |
| GET 👤 | `/api/me/tv/tracks?q=&limit=&offset=` | utwory rozdzielone i z tekstem z czasami: `{"state":"online\|offline\|off","total","offset","items":[Track]}` |

## Podział na głosy

Kto śpiewa który wers w karaoke. Podział należy do konta i nikt inny go nie widzi; ekran telewizora pokazuje podział osoby, która nim steruje. Działa, gdy serwer zgłosi `"duet"` w `features` (razem z `"karaoke"`), i wymaga pełnego dostępu.

| Metoda | Ścieżka | Opis |
|---|---|---|
| PUT 👤 | `/api/me/duets/{track_id}` | `{"names": ["Ola", "Tomek"], "parts": [1, 2, 0, 3]}` → `{"duet": {"names", "parts"}}`. `parts` ma tyle pozycji, ile wersów: 0 nikt, 1 i 2 osoby, 3 razem. Same zera usuwają podział (`duet: null`). Imię do 30 znaków, może być puste. `409`: tekst ma teraz inną liczbę wersów |
| DELETE 👤 | `/api/me/duets/{track_id}` | `204`; działa także po wyłączeniu funkcji |

Podział przychodzi razem z tekstem (`GET /api/tracks/{id}/karaoke` i `GET /api/tv/lines`). Po poprawce tekstu zostaje przy wersach, które się nie zmieniły, a zmienione i nowe są bez podpisu.

## Teksty piosenek 🔒

Pełny tekst widzi tylko administrator, a po włączeniu `karaoke` lub `stage_text` także konta z pełnym dostępem; na zewnątrz wychodzi najwyżej krótki fragment w wynikach wyszukiwania. Pierwszeństwo:
ręczna poprawka (`manual`), potem plik (`file`), potem rozpoznanie (`asr`). Rozpoznaje kontener Melodex Stems, jeśli ma pobrany model.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/tracks/{id}/lyrics` | LyricsJob |
| POST 🔒 | `/api/tracks/{id}/lyrics` | zleca rozpoznanie, `202`; `?model=` identyfikator z `models` ustawień (domyślnie `cohere`), ponowne zlecenie innym modelem zastępuje trwające; `409` wyłączone albo utwór ma tekst z pliku lub poprawkę, `422` za długi albo nieznany model, `503` kontener lub model niedostępny |
| PUT 🔒 | `/api/tracks/{id}/lyrics` | `{"lines":[{"start":1.0,"end":2.5,"text":"…"}]}` zapisuje poprawkę w całości albo `{"text":"…"}`: cały tekst, zwykły lub LRC (ze znacznikami `[mm:ss.xx]` powstają czasy wersów); działa też dla utworu bez tekstu. `409` w trakcie rozpoznawania, `422` pusty tekst, za krótki albo za długi (2000 wersów po 500 znaków) |
| DELETE 🔒 | `/api/tracks/{id}/lyrics` | przerywa zadanie; bez zadania usuwa poprawkę (od razu wraca tekst z pliku albo wcześniejsze rozpoznanie) lub rozpoznany tekst. `?only=job` tylko przerywa. `204`, `404` |
| GET, PUT 🔒 | `/api/settings/lyrics` | `{"enabled":true,"auto":"demo","max_minutes":15,"ready":true,"models":[{"id":"cohere","name":"…","ready":true,"languages":["pl"]}],"waiting":0,"errors":0,"recognized":0,"left":621,"left_seconds":187374,"pace":1.4}`; zmieniać można trzy pierwsze pola. `auto`: kiedy rozpoznawać bez administratora, `off`, `demo` (ktoś słucha dema) albo `listen` (także całego utworu), zawsze modelem `cohere`; `pace` to zmierzony czas pracy podzielony przez długość nagrania; puste `languages` = około 100 języków |

`LyricsJob = {status: "none"|"queued"|"processing"|"error", progress, queue_position, lyrics: null | {source, text, lines: [{start, end, text, unsure?}], model, updated_at}}`;
`unsure` to numery niepewnych słów w linijce.
Gdy folder biblioteki zniknie w całości (np. odłączony udział sieciowy), utwory czekają na jego powrót, zamiast trafić do nieudanych.
