# Oznaczanie treści: pomiar i wybór metody (2026-12-27)

Decyzja: **sam słownik** (`backend/melodex/content_rules.py`). Dwa z trzech sprawdzonych modeli wypadły słabo. Trzeci (e5) nieźle widzi seks i nienawiść po angielsku, ale po polsku jest słaby i częściej się myli w zwykłych zdaniach.

Powtórzenie: `python tools/bench_content.py`. Zbiory w tym katalogu to wymyślone zdania, bez cytatów z piosenek.

## Słownik

| Zbiór | Znalezione oznaczenia | Trafne wśród oznaczonych | Fałszywe alarmy w czystych zdaniach |
|---|---|---|---|
| `blind.tsv`, 308 zdań kogoś, kto nie widział słownika, **pierwszy pomiar** | **41,3%** | 93,5% | PL 2 z 60, EN 4 z 60 |
| ten sam po poprawkach (zbiór przestał być niezależny) | 50,5% | 97,2% | PL 1 z 60, EN 2 z 60 |
| `samples.tsv`, zdania autora słownika (wynik zawyżony) | 100% | 96,8% | PL 1 z 45, EN 0 z 40 |

Najuczciwszy jest pierwszy wiersz. W rozbiciu na rodzaje, pierwszy pomiar `blind.tsv`:

| | wulgaryzmy | seks | przemoc | narkotyki | alkohol | nienawiść | samobójstwo |
|---|---|---|---|---|---|---|---|
| PL | 15 z 17 | 2 z 14 | 5 z 15 | 5 z 14 | 9 z 17 | 6 z 14 | 3 z 13 |
| EN | 16 z 17 | 1 z 14 | 4 z 15 | 6 z 15 | 8 z 16 | 1 z 14 | 5 z 13 |

Wulgaryzmy słownik widzi prawie zawsze (31 z 34). Tematy często przeoczy, bo zbiór ma celowo dużo zdań nie wprost („Całą noc skrzypiało łóżko”). Liczby dotyczą pojedynczych zdań; na prawdziwych tekstach piosenek trafności nie mierzono.

Zwykłe zdania z Tatoeby (CC BY 2.0, nie dołączamy), 40 000 polskich i 40 000 angielskich: słownik odzywa się w 0,005–0,32% zdań na rodzaj, a przejrzane trafienia to głównie prawdziwe wzmianki (piwo, morderstwo). Obie próby razem trwają 11 s na jednym rdzeniu.

## Język

Słownik zna polski i angielski. Tekst uznajemy za znany, gdy co najmniej 27% słów wygląda na jeden z nich. Dla sklejek po 10 zdań z Tatoeby (500 na język) najniższy wynik to 38% dla polskiego i 30% dla angielskiego. 95. percentyl innych: czeski 20%, słowacki 27%, litewski 20%, chorwacki 18%, niemiecki 11%, reszta niżej. Około 5% słowackich tekstów uchodzi więc za sprawdzone.

## Modele

Próg ustawiony tak, żeby fałszywy alarm zdarzał się w 0,1% zwykłych zdań. Piosenka ma ich około 30, więc to już około 3% piosenek na każdy rodzaj. Dla dwóch pierwszych modeli próg wyznacza tylko 1000 zdań (dla potion 6000), więc jest przybliżony. Zbiór: `samples.tsv` i `blind.tsv` razem.

| Model | Licencja | Wielkość | Wynik |
|---|---|---|---|
| MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli, bez uczenia | MIT | 428 MB | wykrywa 0–8% zależnie od rodzaju i języka; 64–102 ms na linijkę |
| intfloat/multilingual-e5-small + głowa uczona na zbiorze OpenAI | MIT (zbiór też) | 470 MB | EN: seks 38%, nienawiść 50%, samobójstwo 32%, przemoc 12%. PL: seks 23%, samobójstwo 4%, reszta 0%. Czyste zdania angielskie: do 7% fałszywych alarmów przy „seksie”. Bez wulgaryzmów, narkotyków i alkoholu; 15–23 ms na linijkę |
| minishlab/potion-multilingual-128M + głowa uczona na zbiorze OpenAI | MIT (zbiór też) | 512 MB | PL 0–8%, EN 4–18%; bez wulgaryzmów, narkotyków i alkoholu, bo zbiór ich nie ma |

Gdyby wracać do modelu: e5 z głową douczoną na własnych polskich i angielskich zdaniach, jako dodatek do słownika. Zużycia pamięci nie mierzono.

Niesprawdzone, choć obiecujące: **speakleash/Bielik-Guard-0.1B** (Apache-2.0, tylko polski, 498 MB). Pobranie wymaga konta i zgody na kontakt, a tę musi wyrazić właściciel projektu. Nie ma rodzajów „narkotyki” i „alkohol”.
Odrzucone: NASK HerBERT-PL-Guard (CC BY-NC-SA, zakaz sprzedaży), textdetox i unitary XLM-R (po 1,1 GB, za duże na kontener), citizenlab distilbert (brak licencji), granite-guardian-hap-38m (tylko angielski).

## Pochodzenie słownika

Wyrażenia napisano dla Melodexa, są na licencji projektu. Do porównania przejrzano listy z msx2/swear_jar (MIT); nic z nich nie skopiowano.
