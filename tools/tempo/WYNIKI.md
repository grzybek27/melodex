# Trafność rozpoznawania tempa

Pomiar z 2026-12-27: `backend/melodex/temponet.py` (Beat This! small0) i `bpm.tempo()`. Wynik jest trafiony, gdy różni się od oznaczenia najwyżej o 4%.
„Z dokładnością do wielokrotności” zalicza też tempo 2 lub 3 razy za szybkie albo za wolne.

| Zbiór | Utworów | Trafione | Z dokładnością do wielokrotności |
|---|---|---|---|
| GTZAN (różne gatunki, po 30 s; autorzy sieci odłożyli go do testów) | 993 | 83,1% | 96,1% |
| GiantSteps-tempo (muzyka klubowa, pierwsze 125 s nagrania; część zbioru z 664 utworów) | 232 | 88,4% | 96,6% |

Dla porównania własny algorytm bez sieci (autokorelacja siły ataków): 72,8% na połowie GTZAN, na której sieć ma 83,9%, oraz 30,6% na GiantSteps.

## Próg pewności

Pewny jest wynik, z którym zgadza się co najmniej 90% odstępów między uderzeniami (`bpm.SURE`).

| Zbiór | Udział wyników pewnych | Trafione wśród pewnych | Z dokładnością do wielokrotności |
|---|---|---|---|
| GTZAN | 78% | 90,9% | 99,9% |
| GiantSteps-tempo | 50% | 97,4% | 100% |

Prawie każda pomyłka wśród pewnych to tempo o wielokrotność za szybkie lub za wolne, stąd przyciski „×2” i „÷2” na stronie utworu.

Polska muzyka nie była mierzona osobno. W GTZAN sieć słyszała jeden wycinek 30 s; w Melodexie słucha do trzech.
