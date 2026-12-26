# Melodex: konta użytkowników i listy (projekt kontraktu)

Status: backend etapu 1 gotowy (opis endpointów w `API.md`, decyzja D34), etapy 2–4 to propozycja. Po wdrożeniu etapu jego endpointy przechodzą do `API.md`.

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
- **E-mail nigdy nie jest publiczny.** Inni widzą wyłącznie nazwę wyświetlaną. Adres widzi właściciel i administrator.
- E-mail porównujemy bez rozróżniania wielkości liter. Bez SMTP adres jest niepotwierdzony, więc nie wolno go traktować jako dowodu tożsamości.
- Cudza lista prywatna daje `404`, nie `403`, żeby nie zdradzać jej istnienia.
- Limit prób obejmuje logowanie, rejestrację i reset hasła. Rejestracja ma osobny licznik na IP, żeby nie blokowała logowania.
- `409` przy rejestracji zdradza, że adres ma już konto. Bez SMTP nie da się tego uniknąć: to świadomy kompromis.
- Usunięcie konta kasuje jego listy i ulubione. Utwory dodane przez nie do cudzych list zostają, z `added_by: null`.
- Zawsze musi zostać co najmniej jeden aktywny administrator (`409` przy próbie usunięcia, blokady lub odebrania roli ostatniemu).
- Błędy jak dotąd: `{"detail": "opis po polsku"}`; 401 = brak sesji, 403 = brak uprawnień, 422 = błędne dane.

## Przejście z hasła administratora

- Świeża instalacja: `GET /api/auth/me` zwraca `setup: "new"`; ekran konfiguracji prosi o e-mail, nazwę i hasło.
- Działająca instalacja nie ma e-maila administratora: `setup: "claim"`. Ustawienia proszą wtedy o **obecne hasło** oraz e-mail i nazwę;
  powstaje konto administratora z tym samym hasłem. Sklep działa w tym czasie normalnie.
- Do chwili przejęcia działa stare `POST /api/admin/login` (samo hasło). Potem logowanie samym hasłem zwraca `409`, a `/api/admin/me` i `/api/admin/logout` dotyczą sesji konta.
- `melodex-cli set-password [e-mail]` nadal ratuje dostęp: zmienia hasło konta administratora i zdejmuje blokadę. E-mail jest potrzebny, gdy administratorów jest kilku (`melodex-cli admins`).
- Ograniczenie do dema zaczyna obowiązywać razem z pierwszym kontem administratora; wcześniej `access` to `full` dla każdego.

## Etap 1: konta, ulubione, listy

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/auth/me` | `{"user": User\|null, "setup": null\|"new"\|"claim", "registration": true, "mail": false, "access": "full"\|"demo"}`; `access` także dla gościa |
| POST | `/api/auth/setup` | `{email, name, password}`; dla `claim` hasło musi być obecne (`403` przy złym, limit prób jak przy logowaniu). `409`, gdy administrator już istnieje |
| POST | `/api/auth/register` | `{email, name, password}` -> `User` i sesja; `403` przy wyłączonej rejestracji, `409` przy zajętym adresie |
| POST | `/api/auth/login`, `/api/auth/logout` | `{email, password}`; `401`, `429`; zablokowane konto `403` |
| PUT | `/api/auth/password` | `{current_password, new_password}`; `403` przy złym obecnym; wylogowuje inne urządzenia |
| POST | `/api/auth/reset` | `{token, new_password}`; link jednorazowy, ważny 24 h |
| GET | `/api/me/library` | `{"favorites": [id], "lists": [ListSummary]}`: jednym zapytaniem stan serduszek i menu „Dodaj do listy” |
| GET | `/api/me/favorites` | `{"items": [...]}`: ten sam kształt pozycji co w liście, najnowsze pierwsze |
| PUT, DELETE | `/api/me/favorites/{track_id}` | `204`, powtórzenie nie jest błędem |
| GET, POST | `/api/lists` | moje listy i te, które współtworzę; `{name, description}` |
| GET, PATCH, DELETE | `/api/lists/{id}` | `{...ListSummary, items: [{item_id, track, title, artist, added_by, added_at}]}` |
| POST | `/api/lists/{id}/items` | `{track_ids: [...]}` (do 500) -> `{added, skipped}`; duplikaty są pomijane |
| DELETE | `/api/lists/{id}/items` | `{item_ids: [...]}` |
| GET 🔒 | `/api/users` | konta dla administratora, z wyszukiwaniem i stronami |
| PATCH, DELETE 🔒 | `/api/users/{id}` | `{role, blocked, can_download}` |
| POST 🔒 | `/api/users/{id}/reset-link` | `{token, path: "#/reset/<token>", expires_at}`; adres strony dokleja UI z `location.origin`. Użycie linku wylogowuje wszystkie sesje konta |
| GET, PUT 🔒 | `/api/settings/accounts` | `{"registration": true}` |

`GET /api/users?q=&limit=&offset=` -> `{total, items: [User + blocked]}`

`User = {id, name, email, role: "user"|"admin", can_download, avatar_url, created_at}`
`ListSummary = {id, name, description, visibility, role: "owner"|"editor"|"viewer", owner: {id, name}, track_count, total_duration, cover_track_ids: [do 4], updated_at}`

### Demo i pełny dostęp

- `can_download`: administrator zawsze `true`, nowe konto domyślnie `false`. Ogranicza serwer, UI tylko to pokazuje.
- Bez `can_download`: `/stream` oddaje wyłącznie demo, a `403` zwracają pobieranie, ZIP oraz zlecanie i pobieranie tonacji i ścieżek separacji.
- `Track.demo`: `{"start": 62.4, "duration": 30, "source": "manual"|"lyrics"|"audio"}` albo `null` (jeszcze nieprzygotowane).
- `GET /api/tracks/{id}/demo?semitones=n`: demo dla każdego, także w innej tonacji; `202`, gdy dopiero powstaje.
- UI bez dostępu: odsłuch oznaczony „Demo”; zamiast „Pobierz” gość widzi napis „Tylko demo” (logowanie samo nie daje pobierania), a zalogowany „Poproś administratora o dostęp” (sama informacja, bez wysyłania próśb).
- UI z pełnym dostępem: na stronie utworu przełącznik „Cały utwór | Demo” (domyślnie cały), także dla wybranej tonacji, i fragment demo zaznaczony na przebiegu. Kafle mają jeden przycisk: gra całość albo demo, zależnie od dostępu.
- „Zmień fragment demo” widzi tylko administrator: `PUT 🔒 /api/tracks/{id}/demo` `{"start": s, "duration": d}` (`duration` opcjonalne) -> `Track.demo`, `422` poza długością utworu; `DELETE 🔒` wraca do automatu.

## Etap 2: rozbudowane listy

- `PUT /api/lists/{id}/order` `{item_ids: [...]}`; `409`, gdy ktoś w tym czasie zmienił listę.
- `visibility`: `private` | `link` | `public`. Link ma losowy token (`GET /api/shared/{token}`), który można unieważnić.
- `GET /api/lists/public`; współtwórcy przez link z zaproszeniem (bez wyszukiwania ludzi po e-mailu).
- Własna okładka listy; ZIP całej listy (limit 200 utworów na archiwum, dłuższe listy w częściach).
- Eksport M3U i CSV; import dopasowuje po ścieżce, potem po wykonawcy i tytule, i zwraca listę niedopasowanych.

## Etap 3: panel użytkownika

- Historia słuchania i pobrań, czyszczenie i wyłączenie zapisu; ostatnio słuchane; moje statystyki (czas, wykonawcy, utwory).
- Profil: avatar i nazwa. Urządzenia: lista sesji i wylogowanie. Usunięcie konta z potwierdzeniem hasłem.
- Obserwowani wykonawcy i ich nowe utwory; polecane na podstawie ulubionych i historii, liczone lokalnie.
- Zapamiętana tonacja dla pary użytkownik i utwór.

## Etap 4: społeczność i poczta

- Oceny 1–5 (jedna na użytkownika), średnia i liczba głosów w `Track`, sortowanie po ocenie.
- Komentarze pod utworami i listami publicznymi; autor usuwa swoje, administrator każdy; zgłaszanie; przełącznik wyłączający komentarze.
- SMTP w Ustawieniach (domyślnie wyłączony) z testową wiadomością; po włączeniu „Nie pamiętam hasła” wysyła link.
  Adres strony do linków pochodzi z ustawienia, nigdy z nagłówka `Host`. Hasła SMTP API nie zwraca.
  Odpowiedź na prośbę o reset jest taka sama dla istniejącego i nieistniejącego adresu.
