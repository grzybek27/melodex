# Melodex

Sklep z muzyką w kontenerze LXC na Proxmox VE: kafle kategorii i utworów, odsłuch pojedynczego utworu i pobieranie
na urządzenie (pojedynczo lub jako ZIP). Na stronie utworu są waveform, wizualizer na żywo, inne wersje
tego samego utworu i zmiana tonacji (±6 półtonów, bez zmiany tempa) z pobraniem wyniku. Melodex sam rozpoznaje tonację utworu, więc nową wybierasz po nazwie, np. „h-moll (Bm)”; pomyłkę można poprawić. Gotowe tonacje czekają na liście; limit miejsca i folder zapisu ustawisz w Ustawieniach.

- Debian 13, unprivileged LXC, ~100 MB RAM, port **8080**
- Formaty: MP3, FLAC, M4A/AAC, OGG/Opus, WAV
- Folder z muzyką montowany domyślnie **tylko do odczytu**. Melodex nie zmienia plików, dopóki administrator sam nie włączy [zapisywania w plikach](#zapisywanie-poprawek-w-plikach)
- Wyszukiwanie bez polskich znaków (`zycie` znajdzie „Życie”), z filtrami i po słowach piosenki (z tagów albo z pliku `.lrc`/`.txt` obok utworu)
- Konta: ulubione, własne listy (kolejność, udostępnianie linkiem, współtworzenie, import i eksport, widok na występ z tonacją i notatkami), listy z warunkami, które same się uzupełniają, kosz na usunięte listy (30 dni), role i zgoda na pełne utwory
- **Pomocnik**: osoba, która odpowiada klientom, załatwia zgłoszenia utworów, prośby o dostęp i zgłoszone komentarze, ale nie ma wstępu do ustawień serwera, kopii ani haseł
- **Obserwowanie** wykonawców, gatunków, kolekcji i wyszukiwań: klient dostaje znać pod dzwonkiem, gdy pojawi się coś nowego
- Goście słyszą **demo z refrenem**, który Melodex znajduje sam; administrator może wskazać inny fragment. Zalogowani mogą posłuchać dema w innej tonacji i bez wokalu
- **Podgląd linku**: adres z przycisku „Udostępnij” pokazuje w Messengerze albo WhatsAppie okładkę, tytuł i wykonawcę. Sklep musi być dostępny z internetu bez dodatkowego logowania
- Gatunki z tagów albo z serwera **Navidrome** (opcjonalnie, w Ustawieniach)
- **Duplikaty i jakość**: lista powtórzonych nagrań (także z inną pisownią, poznanych po dźwięku), plików uszkodzonych, o niskim bitrate i udających lepszą jakość, z eksportem CSV
- **Scalanie**: to samo nagranie w kilku plikach staje się w sklepie jednym utworem, a różne nazwy wykonawcy (np. „2Pac” i „Tupac”) jedną. Pliki na dysku się nie zmieniają i wszystko da się cofnąć
- **Tempo (BPM)** rozpoznawane samo, w tle: na stronie utworu, w wyszukiwarce (`bpm:120-130`) i na liście na występ; niepewny wynik jest oznaczony, a pomyłkę poprawisz przyciskiem „×2” lub „÷2”
- **Tonacja do mojego głosu**: podajesz najniższy i najwyższy dźwięk, który śpiewasz bez wysiłku (do mikrofonu albo z listy), a Melodex podpowiada, o ile zmienić tonację utworu. Skalę melodii liczy sam z rozdzielonego wokalu, więc wymaga kontenera Melodex Stems; mikrofon wymaga HTTPS
- **Co pasuje do tego utworu**: na stronie utworu podpowiedzi, co zagrać następne (zgodna tonacja i podobne tempo). Dla DJ-ów i wodzirejów
- **Oznaczanie treści** w tekstach (wulgaryzmy, seks, przemoc, narkotyki, alkohol, nienawiść, samobójstwo) po polsku i angielsku: automatyczne, lokalne, do poprawienia ręcznie; dobrze widzi wulgaryzmy, a treści opisane nie wprost często przeoczy
- **Odsłuch bez niepożądanych treści**: na czas wulgaryzmów, przemocy i innych zaznaczonych treści cichnie sam wokal, a muzyka gra dalej. Działa bez pobierania, także w demie, a gotową wersję można też zapisać. Wymaga kontenera Melodex Stems; automat może coś przeoczyć, więc miejsca da się poprawić ręcznie
- Metadane z tagów lub z nazwy pliku („Wykonawca - Tytuł (Official Video).mp3” → czyste dane)
- Tytuł, wykonawcę, album, rok, gatunek i okładkę administrator poprawi na stronie utworu albo wielu utworom naraz; pobrany plik ma poprawiony opis
- **Zapisywanie w plikach** (opcjonalnie): poprawione opisy, okładki i teksty trafiają do samych plików z muzyką, po podglądzie i zatwierdzeniu, z cofaniem. Zbędne kopie scalonych utworów można przenieść do kosza i przywrócić
- **Wgrywanie przez stronę** (opcjonalnie): administrator dodaje pliki z przeglądarki, bez kopiowania ich na serwer. Trafiają do osobnego folderu, a folder z muzyką zostaje nietknięty

## Instalacja

W powłoce **hosta Proxmox VE** (8 lub 9) jako root:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/grzybek27/melodex/main/ct/melodex.sh)"
```

Kreator zapyta o:
1. ustawienia domyślne (2 CPU, 1 GiB RAM, 8 GiB dysku, DHCP) albo zaawansowane (ID, IP statyczne, mostek…),
2. magazyn na dysk kontenera,
3. **folder z muzyką na hoście**: przeglądarka folderów z licznikiem plików audio albo wpisanie ścieżki,
4. montowanie tylko do odczytu (zalecane; „Nie” wybierz, gdy Melodex ma zapisywać poprawki w plikach).

Na końcu dostajesz adres, np. `http://192.168.1.50:8080`. Otwórz go od razu i załóż **konto administratora** (e-mail, nazwa, hasło):
do tego czasu może to zrobić każdy w Twojej sieci lokalnej. Potem otworzy się Pulpit z listą **pierwszych kroków**: folder z muzyką, nazwa i logo, poczta oraz to, kto może słuchać.
Lista zniknie, gdy wszystko będzie gotowe albo pominięte.

Instalacja bez pytań (automatyzacja):

```bash
MELODEX_NONINTERACTIVE=1 MELODEX_HOST_MUSIC=/tank/muzyka bash -c "$(curl -fsSL https://raw.githubusercontent.com/grzybek27/melodex/main/ct/melodex.sh)"
# opcjonalnie: MELODEX_ADMIN_PASSWORD='…' (bez niego konto administratora zakłada się na stronie) MELODEX_CTID MELODEX_STORAGE MELODEX_IP=192.168.1.50/24 MELODEX_GW=192.168.1.1 MELODEX_CORES MELODEX_RAM MELODEX_DISK
```

## Zapisywanie poprawek w plikach

Domyślnie wyłączone. Włącza je administrator w Ustawieniach → Biblioteka → „Zapisywanie w plikach”. Karta sama sprawdza każdy folder biblioteki
i mówi, czy da się w nim zapisywać, a jeśli nie, to dlaczego.

- Zmienia się tylko opis w pliku: tytuł, wykonawca, album, rok, gatunek, okładka i tekst piosenki. Dźwięk zostaje co do bajta ten sam, a pliki nie zmieniają folderów.
- Osobno, w karcie „Nazwy plików”, możesz nazwać pliki według opisu, „Wykonawca - Tytuł”. To też działa dopiero po włączeniu i zatwierdzeniu listy, a dawne nazwy da się przywrócić.
- Nowy plik powstaje obok starego i zajmuje jego miejsce dopiero po sprawdzeniu, więc przerwany zapis nie psuje utworu. Każdy zapis da się cofnąć do identycznego pliku.
- Kosz to domyślnie ukryty folder `.melodex-kosz` w folderze biblioteki, więc leży na tym samym udziale. W karcie możesz wybrać inne miejsce, na przykład bibliotekę w `/mnt/x/Muzyka`, a kosz w `/mnt/x/Kosz`. Musi to być ten sam dysk albo udział, podłączony do kontenera jako jeden folder (`/mnt/x`), bo Melodex nie kopiuje plików między dyskami. Na zawsze usuwasz z niego tylko Ty.
- „Porównaj” przy powtórzonych nagraniach puszcza każdy plik od tego samego miejsca i pozwala zdecydować, który zostaje, a który trafia do kosza.
- Przycisk „Plik” na stronie utworu zamienia plik na lepszy (listy, ulubione, oceny i opis zostają) albo przenosi utwór do kosza. Z kosza wszystko da się przywrócić, a na zawsze usuwa dopiero osobna, potwierdzona decyzja.
- Kopia zapasowa z panelu nie obejmuje muzyki. Przed pierwszym większym zapisem zrób kopię folderu z muzyką.

**Folder na dysku serwera.** W menu narzędzia wybierz „Zmień folder z muzyką” albo „Dodaj folder” i na pytanie „Tylko do odczytu?” odpowiedz „Nie”.
Użytkownik Melodexa z kontenera musi mieć prawo zapisu w tym folderze na hoście; jego numer podaje karta w Ustawieniach.

**Udział sieciowy (Samba, NAS).** Udział podłącza host Proxmox, a kontener widzi go jak zwykły folder:

```bash
apt install cifs-utils
printf 'username=UZYTKOWNIK\npassword=HASLO\n' > /root/.smb-muzyka && chmod 600 /root/.smb-muzyka
mkdir -p /mnt/muzyka-siec
# Numery użytkownika i grupy Melodexa w kontenerze (CTID to numer kontenera). W kontenerze nieuprzywilejowanym dodaj do nich 100000, np. 999 -> 100999.
pct exec CTID -- id melodex
echo '//192.0.2.10/muzyka /mnt/muzyka-siec cifs credentials=/root/.smb-muzyka,uid=100999,gid=100999,file_mode=0664,dir_mode=0775,iocharset=utf8,_netdev,nofail 0 0' >> /etc/fstab
systemctl daemon-reload && mount /mnt/muzyka-siec
```

Potem „Dodaj folder” w menu narzędzia (folder `/mnt/muzyka-siec`, tylko do odczytu: „Nie”) i w Melodexie Ustawienia → Biblioteka → „Dodaj folder”.
Konto w Sambie też musi mieć prawo zapisu. Udział powinien być podłączony, zanim ruszy kontener; jeśli serwer plików włączył się później, uruchom kontener ponownie.

Gdy muzyka jest już w Melodexie z innego miejsca, zmień to, co jest podłączone pod dotychczasową ścieżkę (np. `/music`), zamiast dodawać drugi folder. Utwory zachowają wtedy listy, oceny i liczniki.

## Utrzymanie

Uruchom polecenie instalacji ponownie. Gdy istnieje kontener Melodex, pojawi się menu:

| Opcja | Co robi |
|---|---|
| Aktualizuj aplikację | podmienia kod, zachowuje bazę, liczniki i ustawienia (bez pytań: polecenie instalacji z dopiskiem ` -- update <CTID>`; w konsoli kontenera: `update`, samo sprawdzenie: `update --check`). `update` zawsze sprawdza gałąź `main`, wypisuje nowe zmiany i instaluje je wszystkie, także te sprzed kolejnego wydania. Polecenie instalacji uruchomione w konsoli kontenera też aktualizuje Melodexa, również z wersji 1.0.0 |
| Zmień folder biblioteki | zmienia folder hosta zamontowany jako `/music` (krótki restart CT) |
| Dodaj kolejny folder | montuje następny folder hosta jako `/mnt/<nazwa>`; potem dodaj go w UI: Ustawienia → Dodaj folder |
| Dodaj folder na pliki tonacji | montuje folder hosta z zapisem jako `/mnt/<nazwa>` i tworzy w nim podfolder `melodex-tonacje` (praw Twojego folderu nie zmienia); potem wybierz go w UI: Ustawienia → Dźwięk → Pliki zmienionych tonacji |
| Dodaj folder na wgrane utwory | tworzy w wybranym folderze hosta podfolder `melodex-wgrane` i montuje sam ten podfolder, z zapisem, zwykle jako `/mnt/melodex-wgrane` (dokładną ścieżkę wypisze); potem wybierz go w UI: Ustawienia → Biblioteka → Wgrywanie utworów |
| Zresetuj hasło administratora | ustawia nowe hasło konta administratora i wylogowuje jego sesje |

W panelu **Ustawienia** (po zalogowaniu) wybierasz, które z zamontowanych folderów tworzą bibliotekę,
ustawiasz automatyczne skanowanie (wyłączone / 15 min … 24 h) i uruchamiasz skan ręcznie.

W kontenerze: `melodex-cli info | scan | set-password [e-mail] | admins | set-library /music [/mnt/…]`, logi: `journalctl -u melodex`.

### Wgrywanie utworów przez stronę

Ustawienia → Biblioteka → „Wgrywanie utworów”: wybierz folder na nowe pliki, a potem upuść je na stronie albo wskaż przyciskiem. Utwór jest w sklepie zaraz po wgraniu.
Folderem może być:

- **miejsce w kontenerze Melodexa** (`/opt/melodex/data/wgrane`): działa od razu, ale dzieli dysk kontenera z resztą danych,
- **folder na dysku hosta**: najpierw wybierz w menu powyżej „Dodaj folder na wgrane utwory”.

Folderu z muzyką użyć nie można, więc Twoje pliki zostają nietknięte. Na dysku zawsze zostaje 1 GB wolnego miejsca, a jeden plik może mieć do 2 GB.
Zerwane przesyłanie rusza dalej od miejsca, w którym stanęło. Kopia zapasowa z panelu nie obejmuje wgranych plików, więc zachowaj oryginały.

### Braki i albumy

Ustawienia → Biblioteka → „Lista braków” liczy utwory bez okładki, albumu, roku, gatunku albo tekstu i pozwala uzupełnić je po kolei, z podpowiedziami z samej biblioteki.
„Porządek w albumach” wyłapuje ten sam album pod kilkoma nazwami, różne okładki i złe numery utworów. Poprawki zatwierdza administrator, a każdą można cofnąć.

### Podpowiedzi gatunku

Ustawienia → Biblioteka → „Podpowiedzi gatunku”: Melodex słucha utworów bez gatunku i podpowiada dwa do wyboru. Domyślnie wyłączone.
Po włączeniu kontener raz pobiera model (258 MB, potrzebny dostęp do internetu i około 760 MB wolnego miejsca), a potem liczy w nocy, między 1:00 a 6:00. Utwory nie wychodzą poza kontener.

### Automatyczne aktualizacje

W Ustawieniach, w kategorii System, administrator włącza lub wyłącza codzienną aktualizację Melodexa i Melodex Stems (domyślnie około 4:00 w nocy, godzinę można zmienić)
albo uruchamia ją od razu przyciskiem „Aktualizuj teraz”. Domyślnie jest wyłączona. Instaluje to samo co `update`, czyli najnowszy kod z `main`.
Nieudana aktualizacja wraca do poprzedniej wersji i czeka na następną zmianę. Przebieg widać na żywo po kliknięciu „Pokaż przebieg”,
a w konsoli kontenera po wpisaniu `update --log`, także wtedy, gdy strona nie działa.

### Kopia zapasowa z panelu

Ustawienia → System → „Kopia zapasowa” zapisuje w jednym pliku ZIP konta, zdjęcia profilowe, listy, liczniki, teksty, poprawione opisy z okładkami i ustawienia.
Powstaje na żądanie i co noc o 3:00 (zostaje 7 ostatnich; godzinę i liczbę można zmienić), w `/opt/melodex/data/archives`.
Nie ma w niej muzyki (także wgranej przez stronę), dem, plików tonacji ani ścieżek z separacji. Przywrócenie sprawdza cały plik, zapisuje obecny stan jako osobną kopię
i uruchamia usługę od nowa; gdy coś się nie uda, wraca poprzedni stan. Potem logujesz się hasłem, które obowiązywało w dniu kopii.
Pobraną kopię trzymaj na innym urządzeniu i w bezpiecznym miejscu: zawiera skróty haseł i dane poczty.

### Kopie bazy przy aktualizacji

Każda aktualizacja zapisuje przed zmianami kopię bazy (konta, listy, liczniki, ustawienia) w `/opt/melodex/data/backups`; zostaje 10 najnowszych.
Gdy kopia się nie uda, aktualizacja się nie zacznie, a gdy nowa wersja nie wystartuje, wraca poprzednia razem z bazą.
Ręcznie: `update --restore` w konsoli kontenera pokazuje listę kopii i przywraca wybraną, a obecny stan zapisuje jako kolejną kopię.
Oba rodzaje kopii leżą w kontenerze, więc przed jego utratą chroni dopiero kopia pobrana z panelu albo kopia zapasowa Proxmoxa (Backup).

## Wokal i podkład (opcjonalnie)

Osobny dodatek [Melodex Stems](https://github.com/grzybek27/melodex-stems) rozdziela utwory na wokal i podkład. Ma własny kontener i skrypt instalacyjny,
a steruje się nim w Ustawieniach Melodexa. Bez niego Melodex działa jak dotąd.
Od wersji 1.1.0 dodatku Melodex może też rozpoznawać **tekst piosenki** ze śpiewu; administrator poprawia go na stronie utworu, a słowa trafiają do wyszukiwarki.

Dodatek potrafi też przygotować wersję **bez perkusji** i wersję **bez basu**. Ta funkcja jest domyślnie wyłączona: włącza się ją w Ustawieniach, w kategorii Dźwięk,
a model (SC-Former Small, ZFTurbo, MIT, 40 MB) pobiera się wtedy sam. Zwykłe rozdzielanie na wokal i podkład działa tak samo z nią i bez niej.

## Bezpieczeństwo

- Katalog jest dostępny bez logowania, ale goście i zwykłe konta słyszą tylko **demo z refrenem**. Pełne utwory i pobieranie ma administrator
  oraz konta, którym na to pozwoli, także tylko do wybranego dnia i z limitem pobrań na dzień lub miesiąc. Po aktualizacji z wersji 1.0 lub 1.1 ograniczenie włącza się, gdy w Ustawieniach przejmiesz konto administratora (dotychczasowym hasłem).
- Konto może założyć każdy; rejestrację wyłączysz w Ustawieniach. Ustawienia i zarządzanie kontami są tylko dla administratora.
- Wystawiając Melodex do internetu, użyj reverse proxy z HTTPS (np. Nginx Proxy Manager) i rozważ ograniczenie dostępu.
  Adres proxy wpisz w `/opt/melodex/melodex.env` jako `FORWARDED_ALLOW_IPS=192.168.1.10`: bez tego limit prób logowania jest wspólny dla wszystkich, a ciasteczko nie ma znacznika Secure.
- Pliki są serwowane tylko z folderów biblioteki (symlinki poza bibliotekę są blokowane), a usługa działa jako
  nieuprzywilejowany użytkownik i zapisuje tylko w `/opt/melodex/data` oraz w folderach na pliki tonacji i na wgrane utwory, jeśli je wybierzesz.

## Struktura repozytorium

```
ct/melodex.sh               skrypt hosta (kreator whiptail, aktualizacja, utrzymanie)
install/melodex-install.sh  instalacja wewnątrz kontenera
backend/melodex/            API (FastAPI + SQLite FTS5 + mutagen + ffmpeg)
backend/tests/              pytest + e2e.sh (testy HTTP na działającej instancji)
web/                        interfejs (vanilla JS, bez kroku budowania)
tools/                      package.sh, test_wizard.py (test kreatora), qa_ui.py (Playwright)
docs/API.md                 kontrakt API
.github/workflows/          wydanie z paczką po wypchnięciu tagu
```

Budowanie paczki: `bash tools/package.sh` → `dist/melodex.tar.gz` + `dist/melodex.sh`. Skrypt uruchomiony z `dist/` instaluje tę lokalną paczkę.

Nowe wydanie: podnieś `VERSION` w `backend/melodex/config.py`, potem `git tag vX.Y.Z && git push origin main vX.Y.Z`.
Nowa instalacja pobiera najnowsze wydanie, a `update` najnowszy kod z `main`. Dlatego na `main` trafia tylko sprawdzony kod.

## Licencja

Kod: [MIT](LICENSE). Tonację rozpoznaje sieć [drone-v2](https://github.com/lvndry/drone), także na licencji [MIT](backend/melodex/keynet.LICENSE), a uderzenia rytmu sieć [Beat This!](https://github.com/CPJKU/beat_this) na licencji [MIT](backend/melodex/temponet.LICENSE). Licencja nie obejmuje muzyki, którą dodasz do biblioteki. Podpowiedzi gatunku korzystają z modeli [CLAP2](https://huggingface.co/laion/clap2-medium-audioxl-s1B) (Apache 2.0) i [CLAP2-M Subgenre Classifier](https://huggingface.co/laion/clap2m-497-subgenre-classifier) (CC BY 4.0) stowarzyszenia LAION; [zmiany i licencje](backend/melodex/genrenet.LICENSE).
