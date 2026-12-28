# Czasy słów i zapas wokół wyciszanego miejsca

Pomiar z 2026-12-27 na prawdziwych nagraniach: cztery utwory, dwa po polsku i dwa po angielsku, głównie rap. Czasy słów podaje model Cohere z kontenera separacji.

**Czy słowo znika.** W 75-sekundowych fragmentach (razem 857 słów) wyciszone zostało co któreś słowo, z zapasem 0,15 s na końcu, a fragment był rozpoznany jeszcze raz.
Zniknęły 52 z 56 wyciszonych słów, po polsku 25 z 25. Część z czterech pozostałych model zgaduje z sąsiednich słów, bo „słyszy” je także w zupełnej ciszy.
W szybkim rapie zapas często przycina sąsiednie słowa: rozpoznawalna zostaje mniej niż połowa z nich.

**Skąd zapas 0,25 s przed słowem.**

- Na rozdzielonym wokalu jednego utworu (15 pauz) głos zaczynał się typowo 0,09 s wcześniej, niż podaje model, a w co czwartym miejscu 0,24 s lub więcej.
- Drugi model (Whisper large-v3) także stawia te same słowa wcześniej: typowo o około 0,1 s w każdym z czterech utworów (742 wspólne słowa).
- Przesuwanie początku ciszy na najbliższą cichą chwilę było gorsze: początek słowa słychać było w 31% przypadków zamiast w 11%.

**Skąd zapas 0,05 s po słowie.** Pomiar z 2026-12-28: sześć nagrań, 145 wyciszonych słów i 290 słów stojących tuż obok nich, każdy fragment rozpoznany po wyciszeniu jeszcze raz.

| Zapas po słowie | Zniknęło wyciszonych słów | Zostało sąsiednich słów | Cisza razem |
| --- | --- | --- | --- |
| 0,15 s | 144 ze 145 | 23% | 119 s |
| **0,05 s** | 144 ze 145 | 43% | 105 s |
| 0 s | 142 ze 145 | 46% | 98 s |
| −0,05 s | 140 ze 145 | 45% | 90 s |

Przy 0,05 s znika tyle samo słów co przy 0,15 s, a sąsiednich zostaje prawie dwa razy więcej. Krótszy zapas już prawie nic nie daje.

To mała próba. Miejsca, które słychać mimo wyciszenia, administrator poprawia na stronie utworu przyciskiem „Przesuń”.
