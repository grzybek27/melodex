// Kategorie Ustawień i indeks wyszukiwarki. Nowe ustawienie = jedna pozycja w SETTINGS.
import { fold } from './artists.js';
import { session } from '../session.js';

export const CATEGORIES = [
  { id: 'pulpit', name: 'Pulpit', icon: 'home' },
  { id: 'biblioteka', name: 'Biblioteka', icon: 'folder' },
  { id: 'dzwiek', name: 'Dźwięk', icon: 'wave' },
  { id: 'separacja', name: 'Kontener separacji', icon: 'mic' },
  { id: 'kolejka', name: 'Kolejka', icon: 'queue' },
  { id: 'tonacje', name: 'Niepewne tonacje', icon: 'note' },
  { id: 'statystyki', name: 'Statystyki', icon: 'chart' },
  { id: 'zgloszenia', name: 'Zgłoszenia', icon: 'listAdd' },
  { id: 'wiadomosci', name: 'Wiadomości', icon: 'message' },
  { id: 'uzytkownicy', name: 'Użytkownicy', icon: 'user' },
  { id: 'sklep', name: 'Wygląd sklepu', icon: 'star' },
  { id: 'klienci', name: 'Dla klientów', icon: 'heart' },
  { id: 'system', name: 'System', icon: 'refresh' },
  { id: 'konto', name: 'Konto', icon: 'lock' },
];

/** `section` i `target` to testid karty i kontrolki, `words` to synonimy i etykiety, których nie ma w tytule ani opisie. */
export const SETTINGS = [
  { cat: 'pulpit', section: 'settings-dashboard', title: 'Pulpit', text: 'Co wymaga działania i co dzieje się teraz.', words: 'dashboard przegląd sprawy zrobienia' },
  { cat: 'pulpit', section: 'settings-dashboard', target: 'first-steps-on', title: 'Pierwsze kroki', text: 'Krótka lista rzeczy do ustawienia w nowym sklepie, na górze Pulpitu.', words: 'start początek instalacja kreator konfiguracja przewodnik włącz wyłącz ukryj przywróć' },

  { cat: 'biblioteka', section: 'settings-library', target: 'add-folder', title: 'Foldery biblioteki', text: 'Skąd Melodex bierze muzykę.', words: 'katalog ścieżka dodaj usuń folder pliki utwory montowanie' },
  { cat: 'biblioteka', section: 'settings-upload', target: 'upload-choose', title: 'Wgrywanie utworów', text: 'Dodawanie plików z przeglądarki, także z telefonu, i usuwanie wgranych.', words: 'wgraj upload dodaj dodawanie prześlij przesyłanie wyślij wysyłanie wrzuć nowe piosenki pliki mp3 flac upuść przeciągnij usuń skasuj' },
  { cat: 'biblioteka', section: 'settings-upload', target: 'upload-change', title: 'Folder na wgrane utwory', text: 'Gdzie zapisują się pliki dodane przez stronę i ile się jeszcze zmieści.', words: 'katalog ścieżka lokalizacja dysk miejsce wolne zmień wgrywanie włącz wyłącz' },
  { cat: 'biblioteka', section: 'settings-scan', target: 'scan-interval', title: 'Automatyczne skanowanie', text: 'Jak często szukać nowych, zmienionych i usuniętych plików.', words: 'interwał harmonogram godzina minut odświeżanie wykrywanie' },
  { cat: 'biblioteka', section: 'settings-scan', target: 'scan-now', title: 'Skanuj teraz', text: 'Sprawdza foldery od razu i pokazuje wynik ostatniego skanowania.', words: 'skanowanie odśwież aktualizuj ręcznie postęp' },
  { cat: 'biblioteka', section: 'settings-scan', target: 'lyrics-note', title: 'Teksty piosenek', text: 'Skąd biorą się słowa do wyszukiwania i ile utworów je ma.', words: 'lyrics lrc txt słowa napisy szukaj wyszukiwarka tekst' },
  { cat: 'biblioteka', section: 'settings-navidrome', target: 'navidrome-url', needs: 'navidrome', title: 'Navidrome', text: 'Adres i konto serwera, gatunki i podobne utwory.', words: 'subsonic gatunki gatunek audiomuse podobne miks połączenie serwer logowanie synchronizacja' },
  { cat: 'biblioteka', section: 'settings-quality', target: 'quality-duplicates', title: 'Duplikaty i jakość', text: 'Powtórzone nagrania i który z plików jest najlepszy.', words: 'duplikat powtórzone podwójne kopie takie same porównaj csv eksport' },
  { cat: 'biblioteka', section: 'settings-quality', target: 'quality-damaged', title: 'Uszkodzone pliki', text: 'Pliki ucięte, z błędami albo takie, które się nie odtwarzają.', words: 'uszkodzenia zepsute nieczytelne błędy trzaski sprawdź sprawdzanie jakość integralność' },
  { cat: 'biblioteka', section: 'settings-quality', target: 'quality-low', title: 'Niski bitrate', text: 'Pliki stratne poniżej wybranego progu.', words: 'jakość kb/s kbps mp3 słaba próg kompresja' },
  { cat: 'biblioteka', section: 'settings-edits', target: 'edits-count', title: 'Poprawione opisy', text: 'Utwory z poprawionym opisem albo okładką, powrót do wartości z pliku i cofnięcie zmiany wielu naraz.', words: 'popraw edycja tytuł wykonawca album rok gatunek okładka tagi metadane przywróć cofnij wiele naraz pobrany plik' },

  { cat: 'dzwiek', section: 'settings-features', target: 'stems-enabled', title: 'Separacja wokalu i podkładu', text: 'Włącza rozdzielanie utworów na wokal i podkład.', words: 'uvr karaoke instrumental stems roformer model włączona wyłączona włącz wyłącz funkcje' },
  { cat: 'dzwiek', section: 'settings-features', target: 'demo-enabled', title: 'Odsłuch dem', text: 'Włącza krótkie fragmenty dla gości i kont bez pełnego dostępu.', words: 'refren próbka włącz wyłącz funkcje' },
  { cat: 'dzwiek', section: 'settings-features', target: 'pitch-enabled', title: 'Zmiana tonacji', text: 'Włącza zamawianie utworów w innej tonacji i rozpoznawanie tonacji.', words: 'pitch transpozycja półtony włącz wyłącz funkcje' },
  { cat: 'dzwiek', section: 'settings-features', target: 'tempo-enabled', title: 'Pętla i tempo dla użytkowników', text: 'Powtarzanie fragmentu i zmiana szybkości bez zmiany tonacji.', words: 'loop wolniej szybciej prędkość ćwiczenie włącz wyłącz funkcje' },
  { cat: 'dzwiek', section: 'settings-features', target: 'bpm-enabled', title: 'Tempo utworów (BPM)', text: 'Rozpoznawanie uderzeń na minutę, pole i filtr w wyszukiwarce.', words: 'bpm rytm szybkość uderzenia metronom taniec dj włącz wyłącz funkcje' },
  { cat: 'dzwiek', section: 'settings-bpm', needs: 'bpm', title: 'Postęp rozpoznawania tempa', text: 'Ile utworów ma już policzone BPM i które warto sprawdzić.', words: 'bpm rytm niepewne uderzenia metronom postęp' },
  { cat: 'dzwiek', section: 'settings-features', target: 'matching-enabled', needs: 'matching', title: 'Co pasuje do tego utworu', text: 'Podpowiedzi, co zagrać następne: zgodna tonacja i podobne tempo.', words: 'dj wodzirej następny kolejny pasujące podpowiedź miksowanie harmonia bpm włącz wyłącz funkcje' },
  { cat: 'dzwiek', section: 'settings-features', target: 'mixer-enabled', title: 'Mikser dla użytkowników', text: 'Jeden suwak: od samego wokalu, przez całość, do samego podkładu.', words: 'głośność wokal podkład suwaki włącz wyłącz funkcje' },
  { cat: 'dzwiek', section: 'settings-features', target: 'karaoke-enabled', title: 'Karaoke dla użytkowników', text: 'Podkład i duży tekst na ekranie.', words: 'śpiewanie tekst słowa włącz wyłącz funkcje' },
  { cat: 'dzwiek', section: 'settings-features', target: 'mixdown-enabled', title: 'Pobieranie własnego miksu', text: 'Plik z głośnością i tonacją ustawionymi w mikserze.', words: 'mikser wokal podkład eksport instrumental włącz wyłącz funkcje' },
  { cat: 'dzwiek', section: 'settings-features', target: 'clean-enabled', needs: 'clean', title: 'Odtwarzanie bez wybranych treści', text: 'Wokal cichnie na czas wulgaryzmów albo innych wybranych treści, a muzyka gra dalej.', words: 'cenzura wycisz przekleństwa wulgaryzmy seks przemoc narkotyki alkohol nienawiść samobójstwo czysta wersja dzieci explicit odsłuch włącz wyłącz funkcje' },
  { cat: 'dzwiek', section: 'settings-features', target: 'cleanmix-enabled', needs: 'cleanmix', title: 'Pobieranie bez wybranych treści', text: 'Plik z wyciszonymi miejscami wybranych rodzajów.', words: 'cenzura wycisz przekleństwa wulgaryzmy seks przemoc narkotyki alkohol nienawiść samobójstwo miks eksport czysta wersja włącz wyłącz funkcje' },
  { cat: 'dzwiek', section: 'settings-features', target: 'stage-enabled', title: 'Lista na występ', text: 'Widok listy na scenę z tonacją i notatką oraz wydruk.', words: 'występ koncert scena setlista granie na żywo notatki drukuj pedał włącz wyłącz funkcje' },
  { cat: 'dzwiek', section: 'settings-features', target: 'stage_text-enabled', title: 'Teksty na liście na występ', text: 'Pełne teksty piosenek w widoku na scenę.', words: 'występ koncert scena słowa prawo autorskie włącz wyłącz funkcje' },
  { cat: 'dzwiek', section: 'settings-features', target: 'lyrics-enabled', title: 'Rozpoznawanie tekstu piosenek', text: 'Zamienia śpiew na tekst, po którym można szukać utworów.', words: 'słowa lyrics whisper transkrypcja wokal włącz wyłącz funkcje' },
  { cat: 'dzwiek', section: 'settings-features', target: 'content-enabled', needs: 'content', title: 'Oznaczanie treści dla słuchaczy', text: 'Znak „E”, opis treści i filtry na stronie.', words: 'explicit wulgaryzmy przekleństwa dzieci cenzura włącz wyłącz funkcje' },
  { cat: 'dzwiek', section: 'settings-content', target: 'content-check', needs: 'content', title: 'Sprawdzanie treści', text: 'Postęp, wyniki i ponowne sprawdzenie wszystkich tekstów.', words: 'explicit wulgaryzmy przekleństwa seks przemoc narkotyki alkohol nienawiść samobójstwo sprawdź teraz' },
  { cat: 'dzwiek', section: 'settings-prepare', target: 'prepare-now', title: 'Przygotuj całą bibliotekę', text: 'Teksty, tonacje i dema wszystkich utworów od razu.', words: 'przetwarzanie skan skanuj wszystko tło zapas wszystkie kolejka' },
  { cat: 'dzwiek', section: 'settings-prepare', target: 'prepare-when', title: 'Harmonogram przygotowywania', text: 'Okresowe sprawdzanie nowych utworów w wybranym czasie.', words: 'plan zaplanuj noc godzina codziennie co tydzień nowe automatycznie oszczędny' },
  { cat: 'dzwiek', section: 'settings-demo', target: 'demo-length', title: 'Długość dema', text: 'Ile sekund utworu słyszą goście i konta bez pełnego dostępu.', words: 'refren fragment próbka odsłuch czas sekundy' },
  { cat: 'dzwiek', section: 'settings-demo', target: 'demo-limit', title: 'Limit miejsca na dema', text: 'Ile miejsca na dysku mogą zająć gotowe dema.', words: 'cache bufor rozmiar gb najstarsze najdawniej używane czyszczenie refren' },
  { cat: 'dzwiek', section: 'settings-pitch', target: 'pitch-limit', title: 'Limit plików tonacji', text: 'Ile miejsca na dysku mogą zająć gotowe pliki zmienionych tonacji.', words: 'cache bufor pamięć rozmiar gb pitch transpozycja najdawniej używane' },
  { cat: 'dzwiek', section: 'settings-pitch', target: 'pitch-choose', title: 'Folder plików tonacji', text: 'Gdzie zapisywać gotowe pliki zmienionych tonacji.', words: 'katalog ścieżka lokalizacja dysk przenieś domyślny pitch transpozycja cache' },
  { cat: 'tonacje', section: 'settings-keys', target: 'keys-list', title: 'Niepewne tonacje', text: 'Utwory, których tonację warto sprawdzić na ucho.', words: 'tonacja akord sprawdź popraw dur moll pewność rozpoznawanie lista' },
  { cat: 'dzwiek', section: 'settings-demo-versions', target: 'demo-keys-access', title: 'Demo w innej tonacji', text: 'Które konta mogą posłuchać dema wyżej lub niżej.', words: 'pitch transpozycja półtony użytkownicy uprawnienia dostęp przetwarzanie' },
  { cat: 'dzwiek', section: 'settings-demo-versions', target: 'demo-instrumental-access', title: 'Demo bez wokalu', text: 'Które konta mogą zamówić instrumental fragmentu demo.', words: 'instrumental karaoke podkład separacja użytkownicy uprawnienia dostęp przetwarzanie' },
  { cat: 'dzwiek', section: 'settings-demo-versions', target: 'demo-vocals', title: 'Sam wokal w demie', text: 'Pozwala posłuchać fragmentu demo bez muzyki.', words: 'śpiew głos acapella separacja' },
  { cat: 'dzwiek', section: 'settings-demo-versions', target: 'demo-instrumental-daily', title: 'Dzienny limit instrumentali', text: 'Ile nowych instrumentali jedno konto przygotuje dziennie.', words: 'ograniczenie obciążenie użytkownicy demo' },
  { cat: 'dzwiek', section: 'settings-demo-versions', target: 'demo-keys-daily', title: 'Dzienny limit nowych tonacji', text: 'Ile nowych tonacji dema jedno konto przygotuje dziennie.', words: 'ograniczenie obciążenie użytkownicy pitch' },
  { cat: 'dzwiek', section: 'settings-lyrics', target: 'lyrics-auto', title: 'Rozpoznawanie tekstu przy odsłuchu', text: 'Kiedy tekst ma powstawać bez Twojego udziału.', words: 'słowa lyrics automatycznie na żądanie demo oszczędny' },
  { cat: 'dzwiek', section: 'settings-lyrics', target: 'lyrics-minutes', title: 'Najdłuższy utwór do rozpoznawania tekstu', text: 'Limit długości w minutach.', words: 'czas maksymalny słowa' },

  { cat: 'separacja', section: 'settings-stems-control', target: 'stems-pause', title: 'Kontener separacji', text: 'Stan, obciążenie, wersja i wstrzymanie pracy.', words: 'melodex stems separacja status procesor pamięć ram dysk wznów pauza działa' },
  { cat: 'separacja', section: 'settings-stems-control', target: 'stems-restart', title: 'Restart usługi separacji', text: 'Uruchamia usługę ponownie, gdy przestanie odpowiadać.', words: 'zrestartuj uruchom ponownie zawiesiła stems' },
  { cat: 'separacja', section: 'settings-stems-control', target: 'stems-log-toggle', title: 'Dziennik usługi separacji', text: 'Ostatnie wpisy i błędy kontenera.', words: 'log logi błędy journalctl stems' },
  { cat: 'separacja', section: 'settings-stems-models', target: 'stems-choice-kim', title: 'Model separacji', text: 'Czym rozdzielać wokal i podkład.', words: 'modele roformer duality jakość uvr wybór stems instrumental' },
  { cat: 'separacja', section: 'settings-stems-models', target: 'stems-models', title: 'Pobieranie i usuwanie modeli', text: 'Dodatkowe modele separacji i rozpoznawania tekstu.', words: 'whisper cohere pobierz usuń miejsce dysk licencja' },
  { cat: 'separacja', section: 'settings-stems', target: 'stems-access', title: 'Kto może zlecać separację', text: 'Tylko administrator albo każdy użytkownik.', words: 'dostęp uprawnienia goście' },
  { cat: 'separacja', section: 'settings-stems', target: 'stems-minutes', title: 'Najdłuższy utwór do separacji', text: 'Limit długości w minutach.', words: 'czas maksymalny' },
  { cat: 'separacja', section: 'settings-stems', target: 'stems-threads', title: 'Rdzenie procesora', text: 'Ile rdzeni kontenera może zająć separacja.', words: 'cpu wątki wydajność obciążenie' },
  { cat: 'separacja', section: 'settings-stems', target: 'stems-output', title: 'Format wyniku separacji', text: 'FLAC albo MP3.', words: 'jakość bezstratny ścieżki' },
  { cat: 'separacja', section: 'settings-stems', target: 'stems-level', title: 'Wyrównywanie podkładu', text: 'Podgłaśnia miejsca, w których muzyka cichnie pod wokalem.', words: 'ściszenia instrumental głośność falowanie zniekształcenia separacja jakość' },
  { cat: 'separacja', section: 'settings-stems', target: 'stems-cache', title: 'Limit miejsca na gotowe ścieżki', text: 'Ile miejsca mogą zająć wyniki separacji.', words: 'cache bufor dysk rozmiar gb' },
  { cat: 'separacja', section: 'settings-stems', target: 'stems-queue', title: 'Długość kolejki separacji', text: 'Ile utworów może czekać na rozdzielenie.', words: 'zadania oczekujące limit' },
  { cat: 'separacja', section: 'settings-stems-results', target: 'stems-clear', title: 'Usuń gotowe ścieżki', text: 'Zwalnia miejsce zajęte przez wyniki separacji.', words: 'wyczyść czyszczenie kasuj cache dysk' },
  { cat: 'separacja', section: 'settings-stems-results', target: 'results-search', title: 'Gotowe ścieżki', text: 'Rozdzielone utwory: rozmiar, model, usuwanie i rozdzielanie od nowa.', words: 'wokal podkład wyniki lista pliki stems ponownie' },

  { cat: 'kolejka', section: 'settings-queue', target: 'queue-pause', title: 'Kolejka', text: 'Co kontener separacji liczy teraz, ile to potrwa, i wstrzymanie pracy.', words: 'melodex stems separacja teksty zadania wstrzymaj wznów pauza przerwij anuluj wyczyść postęp podgląd przetwarzanie tempo czas procesor pamięć dysk' },
  { cat: 'kolejka', section: 'settings-queue-waiting', target: 'queue-search', title: 'Co czeka w kolejce', text: 'Kolejność zadań, czas startu, przesuwanie na początek i usuwanie.', words: 'oczekujące następny kolejność szukaj filtr separacja teksty zaznacz melodex stems' },
  { cat: 'kolejka', section: 'settings-queue-failed', target: 'queue-retry-all', title: 'Nieudane zadania', text: 'Dlaczego separacja lub tekst się nie udały i ponowna próba.', words: 'błąd błędy ponów spróbuj ponownie powód kolejka' },
  { cat: 'kolejka', section: 'settings-queue-recent', title: 'Ostatnio ukończone zadania', text: 'Kiedy się skończyły i ile trwały.', words: 'historia gotowe czas trwania kolejka separacja teksty' },

  { cat: 'statystyki', section: 'settings-trends', title: 'Ruch w sklepie', text: 'Odsłuchy, pobrania i konta dzień po dniu, z porównaniem do poprzedniego okresu.', words: 'statystyki w czasie wykres trend tydzień miesiąc rok aktywne nowe konta popularne najpopularniejsze porównanie' },
  { cat: 'statystyki', section: 'settings-trends', target: 'trends-month', title: 'Raport z miesiąca', text: 'Odsłuchy, pobrania i najpopularniejsze utwory z wybranego miesiąca.', words: 'miesięczny kalendarzowy styczeń luty marzec kwiecień maj czerwiec lipiec sierpień wrzesień październik listopad grudzień' },
  { cat: 'statystyki', section: 'settings-trends', target: 'trends-csv-days', title: 'Eksport statystyk', text: 'Liczby dzień po dniu albo według utworów, do arkusza.', words: 'csv arkusz pobierz raport' },
  { cat: 'statystyki', section: 'settings-overview', title: 'Statystyki biblioteki', text: 'Rozmiar biblioteki, jakość plików i rankingi utworów.', words: 'wykresy podsumowanie odsłuchy pobrania liczniki najczęściej' },
  { cat: 'statystyki', section: 'settings-stats', target: 'stats-clear', title: 'Wyczyść statystyki', text: 'Zeruje liczniki odsłuchów i pobrań.', words: 'reset resetuj zerowanie wyzeruj czyszczenie kasuj usuń ranking historia' },
  { cat: 'statystyki', section: 'settings-trends-options', target: 'trends-keep', title: 'Zbieranie statystyk', text: 'Czy zapisywać dzienne liczby i jak długo je trzymać.', words: 'włącz wyłącz przechowywanie okres prywatność dni lata usuwanie' },
  { cat: 'statystyki', section: 'settings-missing', target: 'missing-enabled', title: 'Czego szukają klienci', text: 'Wyszukiwania, które nic nie znalazły, bez informacji, kto szukał.', words: 'brakujące utwory brakuje frazy zapytania nie znaleziono bez wyników wyszukiwarka prywatność włącz wyłącz' },
  { cat: 'statystyki', section: 'settings-stats', target: 'stats-undo', title: 'Cofnij czyszczenie statystyk', text: 'Przywraca liczniki sprzed ostatniego czyszczenia.', words: 'odzyskaj kopia' },

  { cat: 'zgloszenia', section: 'settings-requests', target: 'requests-enabled', needs: 'ratings', title: 'Zgłaszanie brakujących utworów', text: 'Czy użytkownicy mogą zgłaszać utwory, których nie znaleźli.', words: 'prośby życzenia zamówienia propozycje wyłącz' },
  { cat: 'zgloszenia', section: 'settings-requests', target: 'request-links', needs: 'ratings', title: 'Linki do Spotify w zgłoszeniach', text: 'Pole na link i sprawdzanie, czy utwór istnieje.', words: 'spotify link adres sprawdzanie włącz wyłącz' },
  { cat: 'zgloszenia', section: 'settings-requests-list', target: 'requests-search', needs: 'ratings', title: 'Zgłoszone utwory', text: 'Na co i na jakich wykonawców czeka najwięcej osób.', words: 'brakujące głosy popyt status odrzuć połącz duplikaty rozmowy' },

  { cat: 'uzytkownicy', section: 'settings-users', target: 'users-search', title: 'Użytkownicy', text: 'Konta, role, blokowanie i dostęp do pełnych utworów.', words: 'konto użytkownik rejestracja administrator rola zablokuj usuń hasło reset link demo pobieranie urządzenia wyloguj' },
  { cat: 'uzytkownicy', section: 'settings-users-summary', target: 'accounts-registration', title: 'Zakładanie kont', text: 'Czy każdy może sam założyć konto.', words: 'rejestracja nowe konto użytkownik włącz wyłącz ile kont liczba aktywne' },
  { cat: 'uzytkownicy', section: 'settings-users-defaults', target: 'defaults-full', title: 'Dostęp nowych kont', text: 'Czy nowe konto od razu ma pełny dostęp, na ile dni i z jakim limitem pobrań.', words: 'domyślny domyślne okres próbny termin data limit rejestracja demo pobieranie' },
  { cat: 'uzytkownicy', section: 'settings-users', target: 'users-search', title: 'Dostęp na czas i limit pobrań', text: 'Do kiedy konto ma pełny dostęp i ile utworów może pobrać; ustawisz przy koncie albo dla zaznaczonych.', words: 'termin data koniec wygasa ważność dziennie miesięcznie ograniczenie abonament sprzedaż' },
  { cat: 'uzytkownicy', section: 'settings-access-requests', target: 'access-requests', title: 'Prośby o dostęp', text: 'Kto prosi o pełne utwory; włącznik i odpowiedzi.', words: 'prośba zgoda klient czeka akceptacja odmowa wniosek włącz wyłącz' },
  { cat: 'uzytkownicy', section: 'settings-ending', target: 'ending-list', title: 'Kończące się dostępy', text: 'Komu niedługo minie pełny dostęp i przedłużanie wielu osób naraz.', words: 'przedłuż przedłużenie termin koniec wygasa wygasł minął odnów przypomnienie abonament' },
  { cat: 'uzytkownicy', section: 'settings-codes', target: 'code-add', title: 'Kody dostępu', text: 'Kod na pełny dostęp do wpisania przez klienta.', words: 'kod promocja voucher kupon rabat sprzedaż aktywacja link abonament' },
  { cat: 'uzytkownicy', section: 'settings-groups', target: 'group-add', title: 'Grupy kont', text: 'Jeden dostęp, termin i limit pobrań dla wielu kont naraz.', words: 'grupa klienci członkowie role abonament pakiet zasady uprawnienia zbiorczo' },
  { cat: 'uzytkownicy', section: 'settings-helpers', target: 'helper-add', title: 'Pomocnicy', text: 'Kto odpowiada klientom za Ciebie i czym się zajmuje.', words: 'pomocnik moderator obsługa pracownik rola uprawnienia wiadomości zgłoszenia prośby komentarze włącz wyłącz' },
  { cat: 'uzytkownicy', section: 'settings-helpers', target: 'helpers-emails', title: 'Adresy e-mail dla pomocników', text: 'Czy pomocnik widzi adresy klientów, czy tylko nazwy kont.', words: 'pomocnik prywatność rodo dane mail' },
  { cat: 'uzytkownicy', section: 'settings-users', target: 'user-create', title: 'Dodaj konto', text: 'Zakłada konto komuś innemu; hasło ustawia on sam linkiem.', words: 'nowy użytkownik utwórz zaproś zaproszenie' },
  { cat: 'uzytkownicy', section: 'settings-users', target: 'users-export', title: 'Eksport kont do CSV', text: 'Lista kont jako plik do arkusza.', words: 'excel pobierz użytkownicy kopia' },
  { cat: 'uzytkownicy', section: 'settings-users-log', title: 'Dziennik zmian', text: 'Kto komu zmienił rolę lub dostęp, zablokował konto albo usunął komentarz.', words: 'historia log administrator pomocnik zdarzenia użytkownicy zmiany na kontach' },

  { cat: 'sklep', section: 'settings-brand', target: 'brand-name', title: 'Nazwa sklepu', text: 'Widać ją na pasku, w karcie przeglądarki, przy logowaniu i w e-mailach.', words: 'marka tytuł firma własna branding' },
  { cat: 'wiadomosci', section: 'settings-support', target: 'support-threads', title: 'Wiadomości od klientów', text: 'Rozmowy z klientami: czytaj, odpowiadaj i zamykaj.', words: 'kontakt pomoc obsługa support pytania problem napisz odpowiedź czat skrzynka' },
  { cat: 'wiadomosci', section: 'settings-support', target: 'support-on', title: 'Pisanie do obsługi', text: 'Czy klienci mogą wysyłać wiadomości do obsługi.', words: 'kontakt formularz włącz wyłącz' },
  { cat: 'wiadomosci', section: 'settings-broadcast', target: 'broadcast-title', title: 'Wiadomość do klientów', text: 'Napisz raz, a zobaczą ją wszyscy albo wybrana grupa pod dzwonkiem.', words: 'powiadomienie masowe wyślij wszyscy grupa mailing informacja komunikat cofnij wysłane' },
  { cat: 'wiadomosci', section: 'settings-broadcast', target: 'broadcast-on', title: 'Wysyłanie wiadomości do klientów', text: 'Włącza i wyłącza wiadomości od sklepu.', words: 'włącz wyłącz' },

  { cat: 'sklep', section: 'settings-brand', target: 'brand-logo-pick', title: 'Logo', text: 'Własny obrazek na pasku, przy logowaniu i na karcie przeglądarki.', words: 'marka ikona favicon obraz grafika znak wgraj png jpeg webp' },
  { cat: 'sklep', section: 'settings-brand', target: 'brand-color', title: 'Kolor sklepu', text: 'Kolor przycisków i wyróżnień dla wszystkich odwiedzających.', words: 'marka barwa przewodni odcień motyw akcent' },
  { cat: 'sklep', section: 'settings-brand', target: 'brand-title', title: 'Powitanie na stronie głównej', text: 'Tytuł i krótki opis nad kategoriami.', words: 'tekst powitalny opis baner witaj' },
  { cat: 'sklep', section: 'settings-brand', target: 'brand-reset', title: 'Domyślny wygląd sklepu', text: 'Usuwa własną nazwę, logo, kolor i powitanie.', words: 'przywróć marka' },
  { cat: 'sklep', section: 'settings-home', target: 'home-save', title: 'Układ strony głównej', text: 'Kolejność sekcji i te, których nie chcesz pokazywać.', words: 'główna sekcje kolejność ukryj przeciągnij półka nowości polecane popularne gatunki dekady kolekcje' },
  { cat: 'sklep', section: 'settings-home', target: 'home-picked', title: 'Wybrane przez sklep', text: 'Półka na stronie głównej z utworami z Twojej listy.', words: 'polecane lista własna promowane wyróżnione główna' },
  { cat: 'sklep', section: 'settings-notice', target: 'notice-text', title: 'Ogłoszenie', text: 'Pasek na górze sklepu z informacją dla odwiedzających.', words: 'komunikat promocja baner informacja przerwa wiadomość powiadomienie' },
  { cat: 'sklep', section: 'settings-link-preview', target: 'link-preview-on', title: 'Podgląd linku do utworu', text: 'Okładka, tytuł i wykonawca przy linku wysłanym w Messengerze albo WhatsAppie.', words: 'udostępnij udostępnianie wyślij komunikator telegram facebook miniatura obrazek adres włącz wyłącz' },
  { cat: 'sklep', section: 'settings-track-page', target: 'track-order-save', title: 'Układ strony utworu', text: 'Kolejność sekcji na stronie utworu i te, których nie chcesz pokazywać.', words: 'panel piosenka produkt sekcje przeciągnij przenieś ukryj schowaj odsłuch tonacja komentarze podobne wersje kolekcja' },
  { cat: 'sklep', section: 'settings-packs', target: 'packs-new', title: 'Paczki utworów', text: 'Gotowe zestawy z okładką i opisem, które układasz dla klientów.', words: 'zestaw składanka kolekcja pakiet album playlista kolejność szkic' },
  { cat: 'sklep', section: 'settings-packs', target: 'packs-on', title: 'Paczki w sklepie', text: 'Czy klienci widzą paczki.', words: 'włącz wyłącz ukryj zestaw pakiet' },
  { cat: 'sklep', section: 'settings-pages', target: 'page-new', title: 'Własne podstrony', text: 'Regulamin, kontakt i inne strony z Twoim tekstem, w stopce sklepu.', words: 'polityka prywatności o nas strona stopka rodo informacje treść szkic link' },
  { cat: 'sklep', section: 'settings-pages', target: 'pages-on', title: 'Podstrony w sklepie', text: 'Czy klienci widzą własne podstrony i stopkę.', words: 'włącz wyłącz ukryj stopka regulamin' },

  { cat: 'klienci', section: 'settings-personal', target: 'personal-on', title: 'Personalizacja', text: 'Czy klienci mogą dopasować sklep do siebie.', words: 'dostosowanie własny widok użytkownicy zachęta kafle strona startowa włącz wyłącz' },
  { cat: 'klienci', section: 'settings-personal', target: 'personal-layout', title: 'Własny układ strony klienta', text: 'Kolejność i ukrywanie sekcji na własnej stronie głównej.', words: 'personalizacja sekcje użytkownik obserwowani' },
  { cat: 'klienci', section: 'settings-personal', target: 'personal-genres', title: 'Ulubione gatunki klientów', text: 'Półka „Twoje gatunki” i trafniejsze „Dla Ciebie”.', words: 'personalizacja polecane rekomendacje gust' },
  { cat: 'klienci', section: 'settings-live-lists', target: 'live-on', title: 'Listy, które same się uzupełniają', text: 'Czy klienci mogą zapisać warunki zamiast ręcznej listy.', words: 'playlista inteligentna automatyczna smart warunki filtry włącz wyłącz' },
  { cat: 'klienci', section: 'settings-live-lists', target: 'live-per-user', title: 'Limit list z warunkami', text: 'Ile takich list może mieć jedno konto.', words: 'playlista automatyczna najwięcej ile konto użytkownik' },
  { cat: 'klienci', section: 'settings-list-trash', target: 'list-trash-on', title: 'Kosz na usunięte listy', text: 'Czy klienci mogą przez 30 dni przywrócić usuniętą listę.', words: 'playlista przywracanie odzyskaj cofnij skasowana usuwanie włącz wyłącz' },
  { cat: 'klienci', section: 'settings-watches', target: 'watches-on', title: 'Obserwowanie gatunków i wyszukiwań', text: 'Czy klienci mogą dostawać znać o nowych utworach w gatunku, kolekcji albo wyszukiwaniu.', words: 'obserwuj obserwowane śledź nowości powiadomienie dzwonek alert włącz wyłącz' },
  { cat: 'klienci', section: 'settings-watches', target: 'watches-per-user', title: 'Limit obserwowanych', text: 'Ile gatunków, kolekcji i wyszukiwań może obserwować jedno konto.', words: 'obserwuj najwięcej ile konto użytkownik gatunek' },

  { cat: 'system', section: 'settings-status', title: 'Stan serwera', text: 'Czy wszystko działa: miejsce, pamięć, foldery, kontener separacji i ostatnie błędy.', words: 'problem błąd błędy ostrzeżenia procesor cpu ram dysk wolne miejsce zajęte baza diagnostyka monitoring zdrowie działa awaria' },
  { cat: 'system', section: 'settings-notices', target: 'notices-enabled', needs: 'mail', title: 'Powiadomienia e-mail', text: 'Wiadomość, gdy kończy się miejsce, znika folder z muzyką albo nie uda się aktualizacja.', words: 'alert powiadom mail poczta problem awaria błąd adres odbiorca próbna administrator' },
  { cat: 'system', section: 'settings-update', target: 'update-enabled', title: 'Automatyczne aktualizacje', text: 'Melodex i kontener separacji same instalują nowe zmiany o wybranej godzinie.', words: 'aktualizacja aktualizuj automatycznie wersja update stems kontener włącz wyłącz' },
  { cat: 'system', section: 'settings-update', target: 'update-time', title: 'Godzina aktualizacji', text: 'O której instalują się automatyczne aktualizacje.', words: 'godzina czas pora kiedy o której noc harmonogram aktualizacja automatyczne update' },
  { cat: 'system', section: 'settings-update', target: 'update-run', title: 'Aktualizuj teraz', text: 'Od razu instaluje nowe zmiany w obu kontenerach.', words: 'aktualizacja wersja update nowa ręcznie sprawdź' },
  { cat: 'system', section: 'settings-update', target: 'update-log-toggle', title: 'Przebieg aktualizacji', text: 'Podgląd tego, co robi aktualizacja, i komunikaty błędów.', words: 'konsola dziennik log logi błąd update aktualizacja podgląd' },
  { cat: 'system', section: 'settings-backup', target: 'backup-create', title: 'Kopia zapasowa', text: 'Konta, listy i ustawienia w jednym pliku, który możesz pobrać i przywrócić.', words: 'backup archiwum utwórz pobierz przywróć przywracanie odzyskaj usuń baza dane zapis eksport' },
  { cat: 'system', section: 'settings-backup', target: 'backup-upload', title: 'Przywróć kopię z pliku', text: 'Wczytuje kopię zapisaną wcześniej na komputerze.', words: 'backup przywracanie odzyskaj wgraj import przeniesienie nowy serwer awaria' },
  { cat: 'system', section: 'settings-backup', target: 'backup-enabled', title: 'Kopia zapasowa co noc', text: 'Czy i o której godzinie kopia ma powstawać sama.', words: 'backup nocna automatycznie automatyczna harmonogram włącz wyłącz codziennie' },
  { cat: 'system', section: 'settings-backup', target: 'backup-keep', title: 'Ile nocnych kopii trzymać', text: 'Starsze nocne kopie znikają same.', words: 'backup liczba rotacja zapasowa stare miejsce dysk' },

  { cat: 'konto', section: 'settings-comments', target: 'comments-enabled', needs: 'ratings', title: 'Komentarze', text: 'Włączanie komentarzy i przegląd zgłoszonych.', words: 'zgłoszenia moderacja opinie usuń spam wyłącz' },
  { cat: 'konto', section: 'settings-mail', target: 'mail-host', needs: 'mail', title: 'Poczta (SMTP)', text: 'Serwer poczty do odzyskiwania haseł i powiadomień.', words: 'email e-mail smtp wiadomości reset hasło nadawca serwer próbna' },
  { cat: 'konto', section: 'settings-inbox', target: 'inbox-on', needs: 'mail', title: 'Powiadomienia pod dzwonkiem', text: 'O czym dzwonek na górze strony mówi klientom.', words: 'dzwonek powiadom klienci użytkownicy obserwowani zgłoszenia koniec dostępu włącz wyłącz ikona' },
  { cat: 'konto', section: 'settings-digest', target: 'digest-enabled', needs: 'mail', title: 'E-mail z nowościami', text: 'Nowe utwory raz w tygodniu albo w miesiącu, tylko dla zapisanych.', words: 'newsletter biuletyn mailing email wiadomości nowe utwory tydzień miesiąc klienci subskrypcja włącz wyłącz' },
  { cat: 'konto', section: 'settings-digest', target: 'digest-weekday', needs: 'mail', title: 'Kiedy wysyłać nowości', text: 'Dzień i godzina, liczba utworów i własny wstęp.', words: 'newsletter termin harmonogram godzina dzień wstęp próbna podgląd' },
  { cat: 'konto', section: 'settings-account', target: 'logout', title: 'Wyloguj', text: 'Kończy sesję administratora w tej przeglądarce.', words: 'wylogowanie konto' },
  { cat: 'konto', section: 'settings-account', title: 'Wersja serwera', text: 'Numer zainstalowanej wersji Melodexa.', words: 'aktualizacja informacje program' },
];

const tokens = (s) => fold(s).split(/[^\p{L}\p{N}]+/u).filter(Boolean);
const index = SETTINGS.map((s) => ({ s, title: tokens(s.title), all: tokens(`${s.title} ${s.text} ${s.words}`) }));
/** Dłuższe słowa pasują też bez ostatniej litery, bo polskie końcówki się zmieniają („tonacja” → „tonacji”). */
const hits = (words, t) => words.some((w) => w.startsWith(t) || (t.length > 4 && w.startsWith(t.slice(0, -1))));

/** Każde słowo zapytania musi pasować; trafienia w tytule są pierwsze. */
export function searchSettings(q) {
  const ts = tokens(q);
  if (!ts.length) return [];
  const rank = (x) => ts.filter((t) => hits(x.title, t)).length;
  return index.filter((x) => (!x.s.needs || session.features.has(x.s.needs)) && ts.every((t) => hits(x.all, t))).sort((a, b) => rank(b) - rank(a)).map((x) => x.s);
}
