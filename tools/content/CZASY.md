# Czasy słów i zapas wokół wyciszanego miejsca

Pomiar z 2026-12-27 na prawdziwych nagraniach: cztery utwory, dwa po polsku i dwa po angielsku, głównie rap. Czasy słów podaje model Cohere z kontenera separacji.

**Czy słowo znika.** W 75-sekundowych fragmentach (razem 857 słów) wyciszone zostało co któreś słowo, a fragment był rozpoznany jeszcze raz.
Zniknęły 52 z 56 wyciszonych słów, po polsku 25 z 25. Część z czterech pozostałych model zgaduje z sąsiednich słów, bo „słyszy” je także w zupełnej ciszy.
W szybkim rapie zapas często przycina sąsiednie słowa: rozpoznawalna zostaje mniej niż połowa z nich.

**Skąd zapas 0,25 s przed słowem i 0,15 s po nim.**

- Na rozdzielonym wokalu jednego utworu (15 pauz) głos zaczynał się typowo 0,09 s wcześniej, niż podaje model, a w co czwartym miejscu 0,24 s lub więcej.
- Drugi model (Whisper large-v3) także stawia te same słowa wcześniej: typowo o około 0,1 s w każdym z czterech utworów (742 wspólne słowa).
- Koniec głosu był zbyt niejednoznaczny (12 pauz, długie wybrzmienia), żeby skracać zapas po słowie.

To mała próba. Miejsca, które słychać mimo wyciszenia, administrator poprawia na stronie utworu przyciskiem „Przesuń”.
