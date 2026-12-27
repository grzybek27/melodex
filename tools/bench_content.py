"""Trafność oznaczania treści. Tylko biblioteka standardowa.

  python bench_content.py [PLIK.tsv …]         zdania z etykietami (domyślnie content/): ile znaleziono i ile fałszywych alarmów
  python bench_content.py --lines PLIK …       zwykłe zdania (po jednym w wierszu, np. z Tatoeba): jak często i przez co słownik się odzywa
"""
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from melodex import content_rules as rules  # noqa: E402


DATA = ROOT / "tools" / "content"


def samples(path=DATA / "samples.tsv"):
    for line in Path(path).read_text("utf-8").splitlines():
        if line and not line.startswith("#"):
            lang, kinds, text = line.split("\t")
            yield lang, set() if kinds == "-" else set(kinds.split(",")), text


def score(rows, predict) -> None:
    """`predict(zdanie) -> zbiór rodzajów`; wspólne dla słownika i modeli."""
    n, wrong = defaultdict(Counter), []
    for lang, want, text in rows:
        got = predict(text)
        for kind in rules.KINDS:
            n[lang, kind]["tp" if kind in want and kind in got else "fn" if kind in want else "fp" if kind in got else "tn"] += 1
        n[lang, "czyste"]["fp" if got and not want else "tn"] += not want
        if got != want:
            wrong.append(f"  {lang} jest {','.join(sorted(want)) or '-'}, wykryto {','.join(sorted(got)) or '-'}: {text}")
    for (lang, kind), c in n.items():
        if kind == "czyste":
            print(f"{lang} zdania bez treści: fałszywe alarmy {c['fp']} z {c['fp'] + c['tn']}")
        else:
            print(f"{lang} {kind:9} znalezione {c['tp']:2} z {c['tp'] + c['fn']:2}   fałszywe {c['fp']}")
    tp, fn, fp = (sum(c[x] for (_, k), c in n.items() if k != "czyste") for x in ("tp", "fn", "fp"))
    print(f"razem: czułość {tp / (tp + fn):.1%}, precyzja {tp / max(1, tp + fp):.1%}")
    print("\n".join(wrong))


def by_rules(text: str) -> set[str]:
    return set(rules.kinds(text, rules.find(text)))


def ordinary(path: str) -> None:
    lines = Path(path).read_text("utf-8").splitlines()
    kinds, words = Counter(), defaultdict(Counter)
    for text in lines:
        hits = rules.find(text)
        kinds.update(rules.kinds(text, hits))
        for h in hits:
            if h.strong:
                words[h.kind][text[h.start:h.end].lower()] += 1
    print(path, len(lines), "zdań")
    for kind in rules.KINDS:
        print(f"  {kind:9} {kinds[kind] / len(lines):.3%}  " + ", ".join(f"{w} {n}" for w, n in words[kind].most_common(45)))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--lines"]:
        for name in sys.argv[2:]:
            ordinary(name)
    else:
        for name in sys.argv[1:] or sorted(map(str, DATA.glob("*.tsv"))):
            print("==", name)
            score(samples(name), by_rules)
