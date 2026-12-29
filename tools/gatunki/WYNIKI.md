# Podpowiedzi gatunku: wyniki próby

258 utworów z testowego sklepu, 15 gatunków. Gatunki wzorcowe spisano przed uruchomieniem modeli, bez patrzenia na ich odpowiedzi.
„W dwóch” znaczy, że dobry gatunek był jedną z dwóch propozycji.

| Sposób | Trafne | W dwóch |
|---|---|---|
| sam klasyfikator podgatunków | 62% | 83% |
| same opisy słowne | 63% | 84% |
| **oba razem, na jednym przejściu dostrojonej sieci (`genres.rank`)** | **73%** | **88%** |

Uczenie na zatwierdzonych utworach (`CAUTION = 3`), średnio z sześciu losowań. Sprawdzane tylko na wykonawcach, których nie było wśród przykładów:

| Zatwierdzone | 0 | 8 | 30 | 60 | 120 | 230 |
|---|---|---|---|---|---|---|
| Trafne | 73% | 75% | 75% | 77% | 78% | 77% |
| W dwóch | 88% | 86% | 88% | 89% | 90% | 91% |

Gdy wykonawca był wśród przykładów, wynik po 230 utworach to 79% i 91%.

Nawet gdy klasyfikator i opisy słowne zgadzają się ze sobą, mylą się mniej więcej raz na pięć utworów. Dlatego nic nie zaznacza się samo.
Najczęściej mylą się pokrewne gatunki taneczne: eurodance, trance i house.

Wersja w numpy (`genrenet.py`) daje to samo co oryginał w PyTorch: zgodność opisów brzmienia 1,0000 na sześciu utworach.
Utwór zajmuje kilkanaście sekund jednego rdzenia i około 60 MB pamięci, a wagi czytane są wprost z dysku.
