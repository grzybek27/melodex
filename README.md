# Melodex

Sklep z muzyką w kontenerze LXC na Proxmox VE: kafle kategorii i utworów, odsłuch pojedynczego utworu i pobieranie
na urządzenie (pojedynczo lub jako ZIP). Na stronie utworu są waveform, wizualizer na żywo, inne wersje
tego samego utworu i zmiana tonacji (±6 półtonów, bez zmiany tempa) z pobraniem wyniku. Melodex sam rozpoznaje tonację utworu, więc nową wybierasz po nazwie, np. „h-moll (Bm)”; pomyłkę można poprawić. Gotowe tonacje czekają na liście; limit miejsca i folder zapisu ustawisz w Ustawieniach.

- Debian 13, unprivileged LXC, ~70 MB RAM, port **8080**
- Formaty: MP3, FLAC, M4A/AAC, OGG/Opus, WAV
- Folder z muzyką montowany **tylko do odczytu**: Melodex nigdy nie zmienia Twoich plików
- Wyszukiwanie bez polskich znaków (`zycie` znajdzie „Życie”), z filtrami i po słowach piosenki (z tagów albo z pliku `.lrc`/`.txt` obok utworu)
- Metadane z tagów lub z nazwy pliku („Wykonawca - Tytuł (Official Video).mp3” → czyste dane)

## Instalacja

W powłoce **hosta Proxmox VE** (8 lub 9) jako root:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/grzybek27/melodex/main/ct/melodex.sh)"
```

Kreator zapyta o:
1. ustawienia domyślne (2 CPU, 1 GiB RAM, 8 GiB dysku, DHCP) albo zaawansowane (ID, IP statyczne, mostek…),
2. magazyn na dysk kontenera,
3. **folder z muzyką na hoście**: przeglądarka folderów z licznikiem plików audio albo wpisanie ścieżki,
4. montowanie tylko do odczytu (zalecane).

Na końcu dostajesz adres, np. `http://192.168.1.50:8080`. Otwórz go od razu i w Ustawieniach ustaw **hasło administratora**:
do tego czasu może to zrobić każdy w Twojej sieci lokalnej.

Instalacja bez pytań (automatyzacja):

```bash
MELODEX_NONINTERACTIVE=1 MELODEX_HOST_MUSIC=/tank/muzyka bash -c "$(curl -fsSL https://raw.githubusercontent.com/grzybek27/melodex/main/ct/melodex.sh)"
# opcjonalnie: MELODEX_ADMIN_PASSWORD='…' (bez niego hasło ustawia się na stronie) MELODEX_CTID MELODEX_STORAGE MELODEX_IP=192.168.1.50/24 MELODEX_GW=192.168.1.1 MELODEX_CORES MELODEX_RAM MELODEX_DISK
```

## Utrzymanie

Uruchom polecenie instalacji ponownie. Gdy istnieje kontener Melodex, pojawi się menu:

| Opcja | Co robi |
|---|---|
| Aktualizuj aplikację | podmienia kod, zachowuje bazę, liczniki i ustawienia (bez pytań: polecenie instalacji z dopiskiem ` -- update <CTID>`; w konsoli kontenera: `update`, samo sprawdzenie: `update --check`) |
| Zmień folder biblioteki | zmienia folder hosta zamontowany jako `/music` (krótki restart CT) |
| Dodaj kolejny folder | montuje następny folder hosta jako `/mnt/<nazwa>`; potem dodaj go w UI: Ustawienia → Dodaj folder |
| Dodaj folder na pliki tonacji | montuje folder hosta z zapisem jako `/mnt/<nazwa>` i tworzy w nim podfolder `melodex-tonacje` (praw Twojego folderu nie zmienia); potem wybierz go w UI: Ustawienia → Dźwięk → Pliki zmienionych tonacji |
| Zresetuj hasło administratora | ustawia nowe hasło i wylogowuje wszystkie sesje |

W panelu **Ustawienia** (po zalogowaniu) wybierasz, które z zamontowanych folderów tworzą bibliotekę,
ustawiasz automatyczne skanowanie (wyłączone / 15 min … 24 h) i uruchamiasz skan ręcznie.

W kontenerze: `melodex-cli info | scan | set-password | set-library /music [/mnt/…]`, logi: `journalctl -u melodex`.

## Wokal i podkład (opcjonalnie)

Osobny dodatek [Melodex Stems](https://github.com/grzybek27/melodex-stems) rozdziela utwory na wokal i podkład. Ma własny kontener i skrypt instalacyjny,
a steruje się nim w Ustawieniach Melodexa. Bez niego Melodex działa jak dotąd.

## Bezpieczeństwo

- Katalog, odsłuch i pobieranie są dostępne **bez logowania**, tak jak sklep w sieci lokalnej.
  Ustawienia, skanowanie i przeglądanie folderów wymagają hasła administratora.
- Wystawiając Melodex do internetu, użyj reverse proxy z HTTPS (np. Nginx Proxy Manager) i rozważ ograniczenie dostępu.
- Pliki są serwowane tylko z folderów biblioteki (symlinki poza bibliotekę są blokowane), a usługa działa jako
  nieuprzywilejowany użytkownik i zapisuje tylko w `/opt/melodex/data` oraz w folderze na pliki tonacji, jeśli go wybierzesz.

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
Instalator zawsze pobiera najnowsze wydanie.
