# Melodex: konta użytkowników i listy (projekt kontraktu)

Status: backend etapów 1 i 2 gotowy (dokładny opis endpointów w `API.md`), etapy 3 i 4 w budowie według kontraktu poniżej.

## Decyzje użytkownika (2026-12-25)

| Temat | Decyzja |
|---|---|
| Rejestracja | każdy może założyć konto; administrator może ją wyłączyć, blokować i usuwać konta |
| Dostęp do plików | gość i zwykłe konto słyszą tylko demo z refrenem; całość słyszy i pobiera administrator oraz konta, którym na to pozwoli (zmiana z 2026-12-25, zastępuje „gość słucha i pobiera bez konta”) |
| Listy | prywatne, udostępniane linkiem, publiczne i wspólne (kilku edytorów) |
| Administrator | zwykłe konto z rolą; pierwsza konfiguracja zakłada pierwsze konto administratora |
| Logowanie | e-mail i hasło; SMTP opcjonalny, domyślnie wyłączony |
| Panel | historia i statystyki, rozbudowane listy, profil i bezpieczeństwo, polecane i obserwowani |
| Dodatki | zapamiętana tonacja, oceny, komentarze, import i eksport list |

## Zasady

- **Utwór na liście przeżywa zmianę nazwy pliku.** Skaner rozpoznaje przeniesiony plik po rozmiarze i skrócie trzech fragmentów po 64 KB
  (początek, środek, koniec) i zachowuje jego `id`, tylko przy jednoznacznym dopasowaniu; kopie tego samego pliku rozróżnia niezmieniona nazwa.
  Utwór, który naprawdę zniknął, zostaje na liście jako niedostępny (`track: null` oraz `title`, `artist` z tabeli `gone_tracks`).
  Jego `id` nie wraca do obiegu, chyba że wróci ten sam plik: wtedy odzyskuje swoje `id`, a z nim miejsce na listach.
  Pomiar (600 plików, 2,3 GB, dysk lokalny, pliki w pamięci podręcznej): skan bez zmian 0,04 s jak wcześniej, pierwszy skan 1,2 s zamiast 1,0 s,
  jednorazowe dopełnienie skrótów starej biblioteki 0,3 s, przeniesienie wszystkich plików 1,2 s. Usługa dopełnia skróty już po skanie, w tle.
- **Sesje w bazie**, nie w samym podpisanym ciasteczku: tylko tak da się pokazać urządzenia i wylogować jedno z nich.
  W bazie leży skrót tokenu. Ciasteczko HttpOnly, SameSite=Strict.
- **E-mail nigdy nie jest publiczny.** Inni widzą wyłącznie nazwę wyświetlaną. Adres widzi właściciel i administrator, a pomocnik tylko za zgodą administratora.
- E-mail porównujemy bez rozróżniania wielkości liter. Bez SMTP adres jest niepotwierdzony, więc nie wolno go traktować jako dowodu tożsamości.
- Cudza lista prywatna daje `404`, nie `403`, żeby nie zdradzać jej istnienia.
- Limit prób obejmuje logowanie, rejestrację i reset hasła. Rejestracja ma osobny licznik na IP, żeby nie blokowała logowania.
- `409` przy rejestracji zdradza, że adres ma już konto. Bez SMTP nie da się tego uniknąć: to świadomy kompromis.
- Usunięcie konta kasuje jego listy, także te w koszu, i ulubione. Utwory dodane przez nie do cudzych list zostają, z `added_by: null`.
- Zawsze musi zostać co najmniej jeden aktywny administrator (`409` przy próbie usunięcia, blokady lub odebrania roli ostatniemu).
- Błędy jak dotąd: `{"detail": "opis po polsku"}`; 401 = brak sesji, 403 = brak uprawnień, 422 = błędne dane.

## Przejście z hasła administratora

- Świeża instalacja: `GET /api/auth/me` zwraca `setup: "new"`; ekran konfiguracji prosi o e-mail, nazwę i hasło.
- Działająca instalacja nie ma e-maila administratora: `setup: "claim"`. Ustawienia proszą wtedy o **obecne hasło** oraz e-mail i nazwę;
  powstaje konto administratora z tym samym hasłem. Sklep działa w tym czasie normalnie.
- `GET /api/scan` jest dla administratora od założenia jego konta; wcześniej odpowiada każdemu, jak dotąd.
- Do chwili przejęcia działa stare `POST /api/admin/login` (samo hasło). Potem logowanie samym hasłem zwraca `409`, a `/api/admin/me` i `/api/admin/logout` dotyczą sesji konta.
- `melodex-cli set-password [e-mail]` nadal ratuje dostęp: zmienia hasło konta administratora i zdejmuje blokadę. E-mail jest potrzebny, gdy administratorów jest kilku (`melodex-cli admins`).
- Ograniczenie do dema zaczyna obowiązywać razem z pierwszym kontem administratora; wcześniej `access` to `full` dla każdego.

## Etap 1: konta, ulubione, listy

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/auth/me` | `{"user": User\|null, "setup": null\|"new"\|"claim", "registration": true, "mail": false, "access": "full"\|"demo"}`; `access` także dla gościa (od etapu 2 także `features`) |
| POST | `/api/auth/setup` | `{email, name, password}`; dla `claim` hasło musi być obecne (`403` przy złym, limit prób jak przy logowaniu). `409`, gdy administrator już istnieje |
| POST | `/api/auth/register` | `{email, name, password}` -> `User` i sesja; `403` przy wyłączonej rejestracji, `409` przy zajętym adresie |
| POST | `/api/auth/login`, `/api/auth/logout` | `{email, password}`; `401`, `429`; zablokowane konto `403` |
| PUT | `/api/auth/password` | `{current_password, new_password}`; `403` przy złym obecnym; wylogowuje inne urządzenia |
| POST | `/api/auth/reset` | `{token, new_password}`; link jednorazowy, ważny 24 h |
| GET | `/api/me/library` | `{"favorites": [id], "lists": [ListSummary]}`: jednym zapytaniem stan serduszek i menu „Dodaj do listy” |
| GET | `/api/me/favorites` | `{"items": [...], "unavailable": 0}`: ten sam kształt pozycji co w liście, najnowsze pierwsze; `unavailable` to liczba utworów ukrytych teraz przez administratora |
| PUT, DELETE | `/api/me/favorites/{track_id}` | `204`, powtórzenie nie jest błędem |
| GET, POST | `/api/lists` | moje listy i te, które współtworzę; `{name, description}` |
| GET, PATCH, DELETE | `/api/lists/{id}` | `{...ListSummary, items: [{item_id, track, title, artist, added_by, added_at}]}`; DELETE przenosi listę do kosza, patrz „Kosz na usunięte listy” |
| POST | `/api/lists/{id}/items` | `{track_ids: [...]}` (do 500) -> `{added, skipped}`; duplikaty są pomijane |
| DELETE | `/api/lists/{id}/items` | `{item_ids: [...]}` |
| GET 🔒 | `/api/users` | konta dla administratora, z wyszukiwaniem i stronami |
| PATCH, DELETE 🔒 | `/api/users/{id}` | `{role, blocked, can_download, access_until, download_limit}` |
| POST 🔒 | `/api/users/{id}/reset-link` | `{token, path: "#/reset/<token>", expires_at}`; adres strony dokleja UI z `location.origin`. Użycie linku wylogowuje wszystkie sesje konta |
| GET, PUT 🔒 | `/api/settings/accounts` | `{"registration": true}` |

`GET /api/users?q=&limit=&offset=` -> `{total, items: [User + blocked]}`; pełny opis panelu użytkowników: [API.md](API.md), „Zarządzanie kontami”

`User = {id, name, email, role: "user"|"admin", helper, can_download, access_until, download_limit, avatar_url, created_at, clean, clean_kinds}`
`ListSummary = {id, name, description, visibility, role: "owner"|"editor"|"viewer", owner: {id, name}, track_count, total_duration, cover_track_ids: [do 4], updated_at}`

### Demo i pełny dostęp

- `can_download`: administrator zawsze `true`, nowe konto domyślnie `false`. Ogranicza serwer, UI tylko to pokazuje.
- Pełny dostęp może mieć ostatni dzień (`access_until`) i limit pobrań na dzień lub miesiąc (`download_limit`); zasady w [API.md](API.md), „Termin i limit pobrań”. O dostępie i limicie decyduje tylko `access.py`.
- Bez `can_download`: `/stream` oddaje wyłącznie demo, a `403` zwracają pobieranie, ZIP oraz zlecanie i pobieranie całych tonacji i ścieżek separacji. Demo w innej tonacji i instrumental dema są dla kont, jeśli pozwala na to administrator.
- `Track.demo`: `{"start": 62.4, "duration": 30, "source": "manual"|"lyrics"|"audio"}` albo `null` (jeszcze nieprzygotowane).
- `GET /api/tracks/{id}/demo?semitones=n`: demo dla każdego; inna tonacja i `variant` wymagają konta (`401`) i zgody (`403`), szczegóły w API.md; `202`, gdy dopiero powstaje.
- UI bez dostępu: odsłuch oznaczony „Demo”; zamiast „Pobierz” gość widzi napis „Tylko demo” (logowanie samo nie daje pobierania), a zalogowany „Poproś administratora o dostęp” (sama informacja, bez wysyłania próśb).
- UI z pełnym dostępem: na stronie utworu przełącznik „Cały utwór | Demo” (domyślnie cały), także dla wybranej tonacji, i fragment demo zaznaczony na przebiegu. Kafle mają jeden przycisk: gra całość albo demo, zależnie od dostępu.
- „Zmień fragment demo” widzi tylko administrator: `PUT 🔒 /api/tracks/{id}/demo` `{"start": s, "duration": d}` (`duration` opcjonalne) -> `Track.demo`, `422` poza długością utworu; `DELETE 🔒` wraca do automatu.

## Etap 2: rozbudowane listy

UI pokazuje funkcję dopiero, gdy serwer zgłosi ją w `GET /api/auth/me` (także gościowi):
`"features": ["list-order", "list-share", "list-import", "navidrome"]`.

| Funkcja | Metoda i ścieżka | Opis |
|---|---|---|
| list-order | PUT `/api/lists/{id}/order` | `{item_ids: [...]}` (do 5000) -> `204`; `409`, gdy zbiór pozycji jest inny niż na liście. Właściciel i współtwórca |
| list-share | GET `/api/lists/{id}/share` | `ListShare`; tylko właściciel (`403` dla współtwórcy), tak samo wszystkie zmiany poniżej. Każda zwraca nowy `ListShare` |
| | PATCH `/api/lists/{id}/share` | `{visibility}`; przy pierwszym wyjściu z `private` powstaje `share_token` |
| | POST `/api/lists/{id}/share/link` | nowy `share_token`, stary przestaje działać |
| | POST, DELETE `/api/lists/{id}/share/invite` | tworzy albo wyłącza `invite_token` |
| | DELETE `/api/lists/{id}/share/members/{user_id}` | usuwa współtwórcę |
| | DELETE `/api/lists/{id}/membership` | współtwórca opuszcza listę, `204`; właściciel `409` |
| | GET `/api/shared/{token}` | kształt jak `GET /api/lists/{id}`, także dla gościa; `404` dla `private`. `role` według pytającego, `added_by: null`; bez utworów, których plik zniknął |
| | GET `/api/shared?q=&limit=&offset=` | listy `public`: `{total, items: [ListSummary + share_token]}`, szukanie po nazwie listy i autorze; także dla gościa |
| | GET `/api/invites/{token}` | `{list: {name, owner: {id, name}}}`, także dla gościa; `404` |
| | POST `/api/invites/{token}` | dołącza jako `editor` -> `ListSummary`; `401` dla gościa, powtórzenie nie jest błędem |
| list-import | POST `/api/lists/match` | `{entries: [{path, artist, title}]}` (1–500, każde pole opcjonalne) -> `{track_ids: [id\|null]}` w tej samej kolejności; po ścieżce lub nazwie pliku, potem po wykonawcy i tytule |

`ListShare = {visibility: "private"|"link"|"public", share_token, invite_token, members: [{id, name}]}`

- `/api/me/library` i `/api/lists` zwracają też listy współtworzone (`role: "editor"`). Edytor zmienia pozycje; nazwę, usuwanie i udostępnianie ma właściciel.
- **Lista na występ** (`stage`, `docs/API.md`): notatka i tonacja należą do pozycji listy. Widzą je i zmieniają właściciel oraz współtwórcy; wygrywa późniejszy zapis.
  Link publiczny ich nie pokazuje, bo to robocze uwagi grających, a listy udostępnione wcześniej nie mogą zacząć ujawniać nowych danych. Kto ma je widzieć, dostaje zaproszenie.
  Bez własnej wartości pozycji każdy widzi swoją zapamiętaną tonację. Zmiana kolejności i zniknięcie pliku notatki nie ruszają, usunięcie pozycji ją kasuje,
  „Cofnij”, kopia listy oraz import CSV z eksportu (kolumny „Notatka” i „Półtony”) ją przenoszą, a zwykłe dodanie utworu zaczyna bez notatki.
- Pliki importu czyta i eksport (CSV, M3U8) tworzy przeglądarka, więc serwer ich nie dostaje.
- Demo i `can_download` obowiązują tak samo na listach udostępnionych.
- Tokeny są losowe (192 bity). Leżą w bazie jawnie, bo właściciel ma móc zobaczyć swój link ponownie. Nowy link, wyłączone zaproszenie i `private`
  działają od następnego żądania. Powrót z `private` do `link` przywraca ten sam link; kto chce odciąć dawnych odbiorców, tworzy nowy.
  Token jest częścią adresu zapytania, więc widać go w dzienniku usługi na serwerze.
- W widoku z linku i w `GET /api/shared` nie ma utworów, których plik zniknął (`track_count` ich nie liczy): gość widzi tylko to, co jest w sklepie.
  Właściciel i współtwórcy nadal widzą je na swojej liście.
- Zablokowane konto: jego listy znikają z linków, spisu publicznego i zaproszeń (`404`), ale współtwórcy pracują na nich dalej.
  Zablokowany współtwórca zostaje na liście `members` i po odblokowaniu odzyskuje dostęp.
- Usunięcie współtwórcy lub jego konta zostawia dodane przez niego utwory. Usunięcie konta właściciela kasuje listę także współtwórcom.
- `409` przy zmianie kolejności pilnuje zbioru pozycji. Gdy dwie osoby przestawią te same utwory naraz, zostaje późniejszy zapis.
- Limity: 100 współtwórców na listę i 200 współtworzonych list na konto (`422`).
- Import: decyduje nazwa pliku, a kopie o tej samej nazwie rozróżnia koniec ścieżki. Nazwy w rodzaju „01.mp3” same nie wystarczą.
  Wykonawca i tytuł są porównywane bez wielkości liter, polskich znaków, dopisków „(Official Video)” i gości „ft.”.
- Później: własna okładka listy i ZIP list dłuższych niż 200 utworów.

### Listy, które same się uzupełniają (`live-lists`)

Lista z warunkami w `lists.rule` (JSON, schemat 25) i bez wierszy w `list_items`. Endpointy: [API.md](API.md), „Listy, które same się uzupełniają”.

- Warunki to zapytanie wyszukiwarki, kategoria, kolejność i limit. Wyszukiwarka nie zna ulubionych ani ocen konkretnej osoby, więc wynik jest taki sam dla każdego i niczego o właścicielu nie zdradza. Same warunki widzi tylko właściciel, odbiorca linku dostaje `live: true` i utwory.
- Nie ma ręcznego dodawania, przestawiania ani współtwórców. „Zamień na zwykłą” zapisuje obecne utwory jako pozycje i kasuje warunki.
- Otwarcie listy liczy ją od nowa. Skrót w `/api/me/library` i na liście publicznych (liczba, czas, okładki) serwer pamięta do 60 s albo do zmiany liczby utworów w bibliotece.
- Kategoria, która zniknęła, zostaje w warunkach: lista jest pusta i wypełni się, gdy kategoria wróci.
- Administrator ma włącznik i limit na konto. Wyłączenie blokuje tworzenie i zmianę warunków; istniejące listy, linki i półka na stronie głównej działają dalej.

### Kosz na usunięte listy (`list_trash`)

Usuniętą listę właściciel może przywrócić przez 30 dni. Endpointy: [API.md](API.md), „Kosz na usunięte listy”.

- Usunięcie kasuje wiersz z `lists`, więc lista od razu znika wszędzie: z linku, ze spisu publicznego, u współtwórców, ze strony głównej i z limitu.
  W tej samej transakcji jej pełna migawka trafia do `deleted_lists`, a komentarze do `deleted_list_comments` (schemat 33). Tabela, która dostanie klucz do listy, musi wejść też do migawki; pilnuje tego test.
- Wraca wszystko: kolejność, notatki, tonacje, warunki, współtwórcy, komentarze ze zgłoszeniami, link, zaproszenie i półka „Wybrane przez sklep”, jeśli administrator nie wskazał w tym czasie innej listy.
  Lista odzyskuje dawne `id`, a gdy jest już zajęte, dostaje nowe. Konta usunięte w tym czasie są pomijane, a utwory, których już nie ma, są niedostępne jak na każdej liście.
- Przywrócenie pilnuje limitów: 200 list na konto, limitu list z warunkami i 200 list współtworzonych. Lista, która się nie mieści, zostaje w koszu, a odpowiedź mówi, co zrobić.
  Współtwórca z kompletem list nie blokuje powrotu: listę można przywrócić bez niego.
- Po 30 dniach lista znika na stałe: przy okazji porządków w statystykach i przy każdym otwarciu kosza.
- Kosz jednego konta mieści 200 list i 20 MB. Ponad to najstarsze znikają przed terminem; strona uprzedza o tym, gdy kosz jest prawie pełny.
- Kosz widzi tylko właściciel. Administrator ma sam włącznik, bez nazw i zawartości. Usunięcie konta kasuje jego kosz, a z cudzych koszy jego komentarze. Kopia zapasowa obejmuje kosz.
- Wyłączenie niczego nie kasuje: następne usunięcia są od razu na stałe, a listy z kosza można przywrócić do ich terminu.
  Gdy strona obiecała powrót (`promised=true`), a administrator wyłączył kosz chwilę wcześniej, serwer niczego nie usuwa i odpowiada `409`.

### Obserwowanie gatunków i wyszukiwań (`watches`)

Klient zapisuje gatunek, dekadę, kolekcję albo wyszukiwanie i dostaje znać pod dzwonkiem, gdy pojawi się coś nowego. Szuka ta sama wyszukiwarka co w katalogu. Wszystko poniżej wymaga sesji; `409`: administrator wyłączył funkcję.

| Metoda i ścieżka | Opis |
|---|---|
| GET `/api/me/watches` | `{items: [Watch], until}`, najpierw te, w których jest coś nowego, `no-store`. `until`: data najnowszego utworu w sklepie, do odesłania przy oznaczaniu wszystkich |
| POST `/api/me/watches` | `{q, category}` -> `201` Watch, a `200`, gdy to samo jest już obserwowane. `422`: limit na konto, niezrozumiałe albo puste warunki, kategoria inna niż gatunek, dekada i kolekcja |
| DELETE `/api/me/watches/{id}` | -> `{q, category, category_name, since, seen}`; to samo wysłane w `POST` cofa rezygnację, razem z tym, co było nowe. `404` także dla cudzego |
| GET `/api/me/watches/{id}/new?after=&limit=&offset=` | `{watch, total, items: [Track]}`: pasujące utwory dodane po `after` (bez niego: jeszcze nieobejrzane), najnowsze pierwsze, `no-store` |
| POST `/api/me/watches/seen` | `{id?, until?}` -> `204`; bez `id` wszystkie. `until`: data najnowszego obejrzanego utworu, dodane po niej dalej są nowe |

`Watch = {id, q, category, category_name, gone, total, new, since, seen}`; `q` i `category` jak w `Rule` ([API.md](API.md)), `total`: ile pasuje razem, `new`: ile jeszcze nieobejrzanych, `gone`: kategorii nie ma teraz w sklepie.

- Nowy jest utwór dodany później niż najnowszy, który ta osoba już widziała. To, co było w sklepie w chwili zapisu, nie jest nowe, a to, co trwający skan dopisze chwilę później, już tak.
- Kategoria, która zniknęła, zostaje pod zapamiętaną nazwą i działa dalej, gdy wróci.
- „Nowości” i innych list układanych przez sklep nie da się obserwować, bo zmieniają się same. Wielkość liter i polskie znaki nie robią z wyszukiwania drugiego obserwowania.
- Nic nie działa w tle. Wynik zostaje w tabeli `watches` razem ze stanem tego, co doszło, więc serwer szuka ponownie dopiero, gdy coś przybyło albo zniknęło. Póki jest coś nieobejrzanego, sprawdza też co 15 minut, bo gatunek z Navidrome, tempo i tekst utwór dostaje dopiero po dodaniu.
- Administrator ma włącznik i limit na konto, ale nie widzi, kto co obserwuje. Wyłączenie chowa przyciski i powiadomienia, a zapisane obserwowania czekają; po włączeniu każde ma najwyżej jedno powiadomienie z łączną liczbą nowych.

### Gatunki z Navidrome (`navidrome`)

Domyślnie gatunki pochodzą z tagów plików. Po połączeniu gatunek z Navidrome ma pierwszeństwo, a utwór bez dopasowania, bez gatunku w Navidrome
albo z nazwą bez treści („Other”) zachowuje ten z pliku.

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET 🔒 | `/api/settings/navidrome` | `NavidromeSettings` |
| PUT 🔒 | `/api/settings/navidrome` | `{url, username, password?}`; sprawdza połączenie, zapisuje i zaczyna pobieranie. `422` z opisem, gdy się nie łączy (nic nie zapisuje). `409`, gdy połączenie zmieniono w tej samej chwili gdzie indziej |
| DELETE 🔒 | `/api/settings/navidrome` | usuwa dane logowania i wraca do gatunków z plików -> `NavidromeSettings` |
| POST 🔒 | `/api/settings/navidrome/sync` | pobiera ponownie -> `NavidromeSettings`; `409` bez połączenia. Podczas trwającego pobierania nic nie dokłada |

`NavidromeSettings = {url, username, has_password, state: {syncing, processed, total, genres, matched, tracks, last_sync, error}}`

- `matched` i `genres` opisują stan biblioteki: utwory z gatunkiem z Navidrome i liczbę różnych takich gatunków. `total` bywa `0`, gdy serwer nie poda liczby utworów.
- Hasła API nie zwraca. Bez `password` obowiązuje zapisane, ale tylko przy tym samym `url` i `username`; inaczej `422`, żeby nie wysłać go na obcy serwer.
- Pobieranie rusza też po każdym skanowaniu. Skan nie nadpisuje gatunku z Navidrome, ale zapamiętuje ten z pliku (`tracks.file_genre`).
- Zapis następuje dopiero po pobraniu całości, więc błąd w trakcie albo pusta odpowiedź niczego nie zmienia. `error` opisuje ostatnią nieudaną próbę, `last_sync` ostatnią udaną.
- Dopasowanie: ten sam plik (nazwa i rozmiar albo koniec ścieżki), potem rozmiar i czas, potem wykonawca i tytuł. Sama ścieżka nie wystarcza,
  bo Navidrome domyślnie podaje ścieżkę ułożoną z tagów, a nie prawdziwą.
- **Hasło nie jest nigdzie zapisane.** Protokół Subsonic loguje się skrótem `md5(hasło + sól)`, więc w bazie leży tylko sól i ten skrót, a plik bazy ma prawa `600`.
  Chroni to samo hasło, gdyby było używane gdzie indziej. Nie chroni konta Navidrome: kto odczyta bazę lub jej kopię, zaloguje się tym skrótem do API Navidrome,
  a słabe hasło z niego odgadnie. Przez `http://` ten sam skrót widać w sieci. Dlatego warto użyć osobnego, zwykłego konta Navidrome.
- Serwer łączy się tylko przez `http` i `https`, bez przekierowań, z limitem 10 s na operację, 60 s na zapytanie i 16 MB na odpowiedź.
  Adres w sieci lokalnej jest dozwolony, bo tam zwykle stoi Navidrome; podaje go tylko administrator, a treść odpowiedzi nie trafia do komunikatów.
- `GET /api/genres` pomija te same nazwy bez treści co kategorie („Other”, „Unknown”). Główne kategorie („Elektroniczna i klubowa”) składa UI: `web/js/genre-groups.js`.

## Etap 3: panel użytkownika

UI pokazuje funkcję dopiero, gdy serwer zgłosi ją w `features`: `"history"`, `"profile"`, `"follow"`, `"recommend"`, `"track-key"`, `"voice"`.
Wszystko pod `/api/me` wymaga sesji (`401` dla gościa) i dotyczy wyłącznie własnego konta.

| Funkcja | Metoda i ścieżka | Opis |
|---|---|---|
| history | POST `/api/tracks/{id}/play` | jak dotąd; przy zalogowanym koncie z włączonym zapisem dopisuje też pozycję historii `play`. Pobranie pliku lub ZIP dopisuje `download` |
| | POST `/api/me/listened` | `{track_id, seconds}` -> `204`; dolicza czas do ostatniego `play` tego utworu z ostatnich 12 h, łącznie najwyżej 2 × długość utworu. Bez takiej pozycji nic nie robi |
| | GET `/api/me/history?kind=play\|download&limit=&offset=` | `{enabled, total, items: [HistoryItem]}`, najnowsze pierwsze |
| | DELETE `/api/me/history/{id}`, DELETE `/api/me/history` | jedna pozycja albo cała historia, `204` |
| | PUT `/api/me/history/settings` | `{enabled}` -> `{enabled}`; wyłączenie nie kasuje dotychczasowej |
| | GET `/api/me/stats?days=30\|365\|0` | `MyStats`; `0` = od początku |
| profile | PATCH `/api/me` | `{name}` albo `{clean, clean_kinds}` (odtwarzaj bez niepożądanych treści i których; same `clean_kinds` to `422`) -> `User`; pominięte pole zostaje bez zmian |
| | PUT `/api/me/email` | `{email, password}` -> `User`; `403` złe hasło, `409` zajęty |
| | PUT, DELETE `/api/me/avatar` | treść to plik JPEG, PNG albo WebP (do 512 KB; UI wysyła kwadrat 256 px) -> `User`; `422` dla innego pliku |
| | GET `/api/users/{id}/avatar?v=` | obraz, także dla gościa; `404` bez avatara. `avatar_url` zawiera `v`, więc wolno długo buforować |
| | GET `/api/me/sessions` | `{items: [{id, current, device, ip, created_at, last_seen}]}`; `device` to opis z User-Agent, np. „Chrome, Windows”. `id` nie jest tokenem ani jego skrótem |
| | DELETE `/api/me/sessions/{id}`, DELETE `/api/me/sessions` | wylogowuje jedno urządzenie albo wszystkie poza bieżącym, `204` |
| | DELETE `/api/me` | `{password}` -> `204` i koniec sesji; `403` złe hasło, `409` ostatni administrator |
| follow | GET `/api/me/following` | `{items: [{artist, track_count, new_count, cover_track_ids: [do 4]}]}`; `new_count`: utwory dodane od ostatniego `seen` |
| | PUT, DELETE `/api/me/following?artist=` | obserwuje albo przestaje, `204`, powtórzenie nie jest błędem. `artist` jak w `GET /api/artists` |
| | GET `/api/me/following/new?limit=&offset=` | `{total, items: [Track]}`: utwory obserwowanych dodane po rozpoczęciu obserwowania, najnowsze pierwsze |
| | POST `/api/me/following/seen` | zeruje `new_count`, `204` |
| recommend | GET `/api/me/recommended?limit=` | `{items: [{track, reason: {kind: "artist"\|"chosen"\|"genre"\|"popular", name}}]}`; liczone lokalnie z ulubionych, list, ocen, obserwowanych i historii. Bez utworów już ulubionych i niedawno słuchanych; najwyżej 3 jednego wykonawcy. Bez danych: `popular` |
| track-key | PUT, DELETE `/api/me/keys/{track_id}` | `{semitones}` (−12…12, bez 0; 0 działa jak DELETE), `204` |
| voice | GET, PUT, DELETE `/api/me/voice` | `{voice: {low, high} \| null}`: najniższy i najwyższy dźwięk, który ktoś śpiewa wygodnie, jako numery MIDI od 33 (A1) do 96 (C7). PUT przyjmuje `{low, high}`; `422`, gdy dzieli je mniej niż 5 półtonów, `404`, gdy funkcja jest wyłączona. DELETE działa zawsze, `204` |

- `GET /api/me/library` zwraca dodatkowo `following: [artist]`, `keys: {"<track_id>": semitones}`, `ratings: {"<track_id>": 1–5}`, `watches: [{id, q, category}]` (tylko dla włączonych funkcji) i `voice: {low, high}|null`.
- `HistoryItem = {id, kind, at, track: Track|null, title, artist}`; `track: null`, gdy plik zniknął.
- `MyStats = {plays, downloads, seconds, days: [{date: "2026-12-26", plays, seconds}], artists: [{name, plays}], tracks: [{track, plays}]}`: do 10 wykonawców i utworów;
  `days` bez luk dla `30`, a dla `365` i `0` pogrupowane po miesiącach (`date` = pierwszy dzień miesiąca). Dni liczone w strefie serwera.
- Historia jest prywatna: nie widzi jej administrator ani inni użytkownicy. Najwyżej 20 000 najnowszych pozycji na konto. Wyczyszczenie statystyk biblioteki jej nie rusza.
- `POST /play` powtórzony dla tego samego utworu i konta w ciągu 10 s nie tworzy drugiej pozycji historii.
- Nowy e-mail albo usunięcie konta wymaga hasła i podlega temu samemu limitowi prób co logowanie. Zmiana e-maila unieważnia linki do resetu.

### Personalizacja

Działa, gdy serwer zgłosi `"prefs"` w `features`. Co wolno zmieniać, ustawia administrator (API.md, „Personalizacja”), a pilnuje tego serwer. Wszystko poniżej wymaga sesji.

| Metoda i ścieżka | Opis |
|---|---|
| GET `/api/me/prefs` | `{options: {layout, genres, followed, tiles, start}, sections: [{id, on}], custom, picked_title, genres: [nazwa], tiles, start}`, `no-store`; `options` mówi, co wolno teraz zmienić |
| PUT `/api/me/prefs` | dowolny podzbiór `{sections, genres, tiles, start}` -> jak GET. `sections: null` = układ sklepu. `409`: choć jedna z tych rzeczy jest wyłączona, `422`: sekcja, której sklep nie udostępnia, powtórzenie, nieznany gatunek, ponad 20 gatunków; wtedy nie zmienia się nic |
| DELETE `/api/me/prefs` | wszystko jak w sklepie -> jak GET |
| POST `/api/me/prefs/hint` | zamyka zachętę na stałe, `204` |
| GET `/api/me/genres/new?limit=` | `{items: [Track]}`: najnowsze z wybranych gatunków, na zmianę z każdego |

- `tiles`: `small`, `normal`, `large`. `start`: `home`, `foryou`, `favorites`, `lists`, `new`, `genres`, `artists`. `GET /api/auth/me` ma je dla zalogowanego w `prefs`, żeby strona zastosowała je bez migania.
- Klient układa tylko sekcje włączone w sklepie oraz dwie osobiste: `mygenres` i `followed`. Sekcja włączona w sklepie później staje na końcu jego układu, a wyłączona znika z niego do czasu ponownego włączenia.
- Bez własnego układu półka `mygenres` pojawia się sama po wybraniu gatunku.
- Wybrane gatunki wpływają na `GET /api/me/recommended`, także na koncie bez historii; powód to wtedy `chosen`.
- Strona startowa działa przy wejściu na adres sklepu bez `#…` i po zalogowaniu. Motyw i kontrast zostają ustawieniem urządzenia.

### Powiadomienia

Dzwonek obok konta, gdy serwer zgłosi `"inbox"` w `features`. Które rodzaje istnieją, ustawia administrator (API.md, „Powiadomienia klientów”), a każdy wybiera z nich swoje. Wszystko poniżej wymaga sesji; `409`: administrator wyłączył dzwonek albo dany rodzaj.

| Metoda i ścieżka | Opis |
|---|---|
| GET `/api/me/inbox` | `{unread, kinds: [rodzaj], items: [{id, kind, at, read, data}]}`, najnowsze pierwsze, `no-store`; `kinds` = rodzaje, które ta osoba dostaje |
| POST `/api/me/inbox/read` | `{id}` albo `{}` = wszystkie -> jak GET |
| DELETE `/api/me/inbox/{id}`, DELETE `/api/me/inbox` | usuwa jedno albo wszystkie, `204`; to samo powiadomienie już nie wróci |
| GET, PUT `/api/me/inbox/settings` | `{followed, watched, request, access, access_reply, support_reply, broadcast}`: czego chce; tylko rodzaje, na które pozwala administrator. `PUT` przyjmuje podzbiór |

| `kind` | Kiedy | `data` |
|---|---|---|
| `followed` | nowe utwory obserwowanego wykonawcy; jeden wpis na wykonawcę | `{artist, count}` |
| `watched` | nowe utwory w obserwowanym gatunku, dekadzie, kolekcji albo wyszukiwaniu; jeden wpis na obserwowanie | `{id, q, category, category_name, count, after}`; `after`: do `GET /api/me/watches/{id}/new` |
| `request` | odpowiedź na zgłoszenie utworu; jeden wpis na zgłoszenie | `{id, title, artist, status, reply}` |
| `access` | 7 dni przed końcem pełnego dostępu i po nim (do 14 dni) | `{until: "RRRR-MM-DD", ended}` |
| `access_reply` | decyzja o prośbie o dostęp | `{ok, until?, text?}`; `until`: ostatni dzień dostępu, `text`: dopisek administratora |
| `support_reply` | odpowiedź obsługi; jeden wpis na rozmowę | `{id, subject, text}`; `text`: początek odpowiedzi |
| `broadcast` | wiadomość administratora do klientów | `{title, text, link?}` |

- `GET /api/auth/me` ma dla zalogowanego `inbox: {unread, kinds}`; pola nie ma, gdy dzwonek jest wyłączony.
- Stan „nowe” jest jeden. Przeczytanie wpisu `followed`, `watched`, `request` albo `support_reply` zmniejsza też `news`, a obejrzenie „Dla Ciebie”, nowych z obserwowania, „Zgłoszeń” lub rozmowy oznacza wpisy pod dzwonkiem. Licznik przy „Moja muzyka” pokazuje tylko to, czego nie liczy dzwonek.
- `followed`, `watched`, `request` i `access` powstają przy odczycie z tego, co jest w bazie. Inny rodzaj dodaje `inbox.add(conn, user_id, kind, data, key=None)` w transakcji miejsca, w którym coś się stało: `key` pilnuje, żeby to samo nie przyszło dwa razy, a wynik `False` znaczy, że wpisu nie dodano (wyłączony rodzaj albo powtórka). Wiadomości od obsługi zapisuje `inbox.post(conn, user_ids, kind, data, key)` niezależnie od włączników, więc pokażą się po włączeniu, a `inbox.withdraw(conn, key)` je zabiera.
- Wpisy znikają po 60 dniach; na koncie jest ich najwyżej 100, nie licząc nieprzeczytanych nowości.

### E-mail z nowościami

Działa, gdy serwer zgłosi `"digest"` w `features`: administrator włączył wysyłkę i poczta działa. Nikt nie jest zapisany, dopóki sam tego nie zrobi.

| Metoda i ścieżka | Opis |
|---|---|
| GET, PUT `/api/me/digest` | `{offered, every: null\|"week"\|"month", next}`; `PUT {every}`, `null` = wypisz (działa zawsze). `409`: wysyłka wyłączona. `next`: czas serwera bez strefy |
| POST `/api/digest/unsubscribe/{token}` | wypisuje bez logowania, `204`; `404`: nieznany token. Ten adres jest w nagłówkach `List-Unsubscribe` i `List-Unsubscribe-Post` |
| GET `/api/digest/unsubscribe/{token}` | nic nie zmienia, bo skanery poczty same otwierają linki: przekierowuje na stronę z przyciskiem (`#/unsubscribe/{token}`) |

- Wiadomość ma nowe utwory od obserwowanych, z ulubionych gatunków i pozostałe, dodane od poprzedniej wysyłki; każdy utwór jest w niej raz. Bez nowych utworów nic nie wychodzi. Zablokowane konta nie dostają nic.
- Treść jest w tekście i w HTML, bez obrazków i śledzenia otwarć. Bez adresu strony w ustawieniach poczty nie ma linków.
- Token pozwala tylko się wypisać i nie zmienia się po ponownym zapisie.

## Etap 4: społeczność i poczta

`features`: `"ratings"`, `"comments"` (tylko gdy administrator ich nie wyłączył), `"mail"` (obsługa SMTP, niezależnie od tego, czy jest włączony).

| Funkcja | Metoda i ścieżka | Opis |
|---|---|---|
| ratings | PUT, DELETE `/api/tracks/{id}/rating` | `{value: 1–5}` -> `{average, count}`; `401` dla gościa |
| | `Track.rating` | `{average, count}` albo `null` bez ocen; `sort=rating` (średnia z poprawką na małą liczbę głosów, potem liczba głosów) |
| comments | GET `/api/tracks/{id}/comments?limit=&offset=` | `{total, items: [Comment]}`, najnowsze pierwsze, także dla gościa |
| | POST `/api/tracks/{id}/comments` | `{text}` (1–1000 znaków po obcięciu spacji) -> `Comment`; `429` powyżej 5 na minutę |
| | GET, POST `/api/shared/{token}/comments` | to samo pod listą `public`; `404` dla innych |
| | GET `/api/lists/{id}` | dodatkowo `share_token` listy `public` (inaczej `null`), żeby właściciel i współtwórca widzieli jej komentarze |
| | DELETE `/api/comments/{id}` | autor swój, administrator i pomocnik z działem „komentarze” każdy; właściciel listy także pod swoją listą. `204` |
| | POST `/api/comments/{id}/report` | zgłasza raz na konto, `204`; komentarz zostaje widoczny |
| | GET 🔑 `/api/comments/reported?limit=&offset=` | `{total, items: [Comment + reports, target: {kind: "track"\|"list", id, name, share_token?}]}`. `name: null`: utwór jest ukryty, a pyta pomocnik |
| | POST 🔑 `/api/comments/{id}/dismiss` | odrzuca zgłoszenia, `204` |
| | GET, PUT 🔒 `/api/settings/accounts` | dodatkowo `comments: true\|false`; przy `PUT` każde pole jest opcjonalne |
| mail | GET, PUT 🔒 `/api/settings/mail` | `MailSettings`; `PUT` bez `password` zostawia zapisane tylko przy tym samym `host`, `port` i `username`, inaczej `422` |
| | DELETE 🔒 `/api/settings/mail` | wyłącza i usuwa dane -> `MailSettings` |
| | POST 🔒 `/api/settings/mail/test` | wysyła próbną wiadomość na adres zalogowanego administratora -> `{to}`; `422` z opisem błędu serwera poczty |
| | POST `/api/auth/forgot` | `{email}` -> zawsze `202`, w tym samym czasie dla istniejącego i nieistniejącego adresu; wysyła w tle. `409`, gdy poczta wyłączona, `429` po limicie |

- `Comment = {id, author: {id, name, avatar_url}, text, created_at, can_delete, reported}`; `reported`: czy zgłosił go pytający. Tekst jest zwykły, UI wstawia go jako tekst.
- `MailSettings = {enabled, host, port, security: "starttls"|"tls"|"none", username, has_password, from_address, site_url}`; hasło jest tylko do zapisu.
- `GET /api/auth/me` → `mail: true` tylko przy włączonej poczcie. UI pokazuje wtedy „Nie pamiętam hasła”.
- `site_url` to adres strony w wiadomościach; nigdy nie pochodzi z nagłówka `Host`. Link jak w `reset-link`, ważny 1 h.
- Komentarze zablokowanego konta są ukryte. Usunięcie konta usuwa jego komentarze, oceny, historię, wszystko, co obserwuje, tonacje i avatar.

## Pomocnik

Zwykłe konto, które dodatkowo załatwia sprawy klientów. Rolę nadaje i odbiera administrator (`helper` w `/api/users`), a działy włącza dla wszystkich pomocników naraz.
Ustawienia serwera, kopie, hasła i konta pozostają tylko dla administratora: serwer wpuszcza pomocnika wyłącznie do tras z oznaczeniem 🔑.

| Dział | Co wolno |
|---|---|
| `support` | czytać rozmowy, odpowiadać, zamykać i otwierać (usuwa tylko administrator) |
| `requests` | zmieniać status i opis zgłoszeń utworów, łączyć je i usuwać, włączać ich odsłuch przez nagłośnienie |
| `access` | zgadzać się na pełny dostęp i odmawiać; o własnej prośbie decyduje administrator (`409`) |
| `comments` | odrzucać zgłoszenia komentarzy i usuwać komentarze |

| Metoda i ścieżka | Opis |
|---|---|
| GET, PUT 🔒 `/api/settings/helpers` | `{on, support, requests, access, comments, emails}`; `PUT` przyjmuje podzbiór i zwraca całość. `emails`: czy pomocnicy widzą adresy klientów, domyślnie nie (wtedy `email: null`). `on: false` odbiera wszystko od razu, a role zostają |
| GET `/api/auth/me` | pomocnik dostaje `desk: {areas: [dział], waiting: {dział: liczba spraw}}`. Pola nie ma, gdy to nie pomocnik albo wszystkie działy są wyłączone |

- Wyłączony dział daje `403` przy następnym zapytaniu, bez wylogowania.
- Klient widzi zawsze „Obsługa sklepu”. Administrator widzi, kto odpisał (`author`), a w dzienniku kont: kto dał dostęp, usunął komentarz albo zgłoszenie.
- Pełne utwory, limity i to, co widać w katalogu, działają u pomocnika jak u każdego zwykłego konta. Ukrytych utworów też nie widzi; zna tylko prawdziwy stan zgłoszenia, które na taki utwór czeka.
