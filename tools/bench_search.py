"""Pomiar szybkości wyszukiwania: czas całego żądania HTTP po stronie serwera (bez sieci).

  python bench_search.py --tracks 50000            własna, tymczasowa baza ze zmyślonymi utworami i tekstami (ok. 200 słów)
  python bench_search.py --url http://127.0.0.1:8080   działająca instancja (tylko odczyt)
Uruchamiać z PYTHONPATH=backend. Kod wyjścia 1, gdy p95 przekracza --limit (ms).
"""
from __future__ import annotations

import argparse
import http.client
import itertools
import json
import os
import random
import shutil
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

SYLLABLES = ("ka lo mi ne ra to za wie sta bo cha da fe go hu ja ke lu ma ni o pe ro sa ty u wa za a i e sza prze by ko li na po re se ta wo "
             "zy cie dzi ło ść ży ą świ mó").split()
RNG = random.Random(31)


def vocabulary(size: int) -> list[str]:
    words: dict[str, None] = {}
    while len(words) < size:
        words["".join(RNG.choice(SYLLABLES) for _ in range(RNG.choice((1, 2, 2, 3, 3, 3, 4))))] = None
    return list(words)


def build(path: Path, tracks: int) -> list[str]:
    """Rozkład słów Zipfa, jak w prawdziwym języku: kilka słów jest niemal w każdym tekście. Zwraca słownik od najczęstszych."""
    from melodex import db, search
    from melodex.text import fold
    vocab = vocabulary(30_000)
    weights = list(itertools.accumulate(1 / (i + 2.7) ** 1.05 for i in range(len(vocab))))
    words = lambda n: " ".join(RNG.choices(vocab, cum_weights=weights, k=n))  # noqa: E731
    artists = [words(2).title() for _ in range(max(1, tracks // 8))]
    db.init(path)
    with db.closing(db.connect(path)) as conn, db.transaction(conn):
        for i in range(1, tracks + 1):
            title, artist = words(RNG.randint(1, 5)).capitalize(), RNG.choice(artists)
            fmt = RNG.choice(("mp3", "mp3", "mp3", "flac"))
            conn.execute(
                "INSERT INTO tracks(id,path,mtime,size,title,artist,main_artist,album,genre,year,duration,bitrate,sample_rate,format,"
                "has_cover,has_lyrics,sort_title,sort_artist,added_at,folder,song_key) VALUES(?,?,1,1,?,?,?,?,?,?,?,?,44100,?,?,1,?,?,?,?,?)",
                (i, f"/music/{i % 300}/{artist} - {title} {i}.{fmt}", title, artist, artist, words(2) if i % 3 else None,
                 RNG.choice(("Pop", "Rock", "Dance", "Hip-Hop", None)), RNG.choice((None, RNG.randint(1960, 2025))), RNG.uniform(90, 420),
                 RNG.choice((128, 192, 256, 320)), fmt, i % 2, fold(title), fold(artist), f"2026-01-{i % 28 + 1:02}T00:00:00Z",
                 f"/music/{i % 300}", None))
            text = "\n".join(words(8) for _ in range(25))
            conn.execute("INSERT INTO lyrics(track_id, text, source, updated_at) VALUES(?, ?, 'file', '')", (i, text))
            search.index_track(conn, i)
    return vocab


def serve(data: Path) -> tuple[str, object]:
    import uvicorn

    from melodex.config import Settings
    from melodex.main import create_app
    settings = Settings(default_music_dir=data, allowed_roots=(data,), data_dir=data, web_dir=data / "brak", default_scan_interval=0)
    server = uvicorn.Server(uvicorn.Config(create_app(settings, background=False), host="127.0.0.1", port=0, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    return f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}", server


def cases(vocab: list[str]) -> dict[str, list[str]]:
    a, b, c = vocab[0], vocab[4], vocab[12]
    some = vocab[200:1000:160]
    return {
        "jedna litera": list("aekz"), "dwie litery": [w[:2] for w in some],
        "częste słowo": [a, b, c], "dwa częste słowa": [f"{a} {b}", f"{b} {c}"], "zwykłe słowo": some, "rzadkie słowo": vocab[9000:9005],
        "trzy słowa": [f"{some[0]} {b} {some[1]}", f"{a} {b} {c}"],
        "fraza": [f'"{a} {b}"', f'"{b} {c}"', f'"{some[0]} {a}"'],
        "pole": [f"tytuł:{b}", f"wykonawca:{some[0]}", f"tekst:{c}", "tytuł:a"],
        "wykluczenie": [f"{a} -{b}", f"-{a}", f"a -tekst:{c}"], "LUB": [f"{some[0]} LUB {some[1]}", f"{a} LUB {b}"],
        "zakresy": ["rok:1990-1999", "czas:<4:00 bitrate:>=256", "ma:tekst format:flac"],
        "słowo i zakres": [f"{b} rok:>2005", "a czas:3-5 format:mp3", f"{some[0]} ma:okładka"],
        "strona 5": [f"{b}&offset=240", "a&offset=240"], "sortowanie": [f"{b}&sort=title", "a&sort=duration&order=desc"],
    }


def words_of(url: str) -> list[str]:
    """Słownik z tytułów działającej biblioteki, od najczęstszych."""
    from collections import Counter

    from melodex.text import fold
    items = json.loads(fetch(url, "/api/tracks?limit=500")[1])["items"]
    counts = Counter(w for t in items for w in fold(f"{t['title']} {t['artist']}").split() if w.isalnum())
    words = [w for w, _ in counts.most_common()]
    return (words * (1 + 9100 // len(words))) if words else ["a"] * 9100


_local = threading.local()


def fetch(url: str, path: str) -> tuple[float, bytes]:
    if not hasattr(_local, "conn"):
        parts = urlsplit(url)
        _local.conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=60)
    start = time.perf_counter()
    _local.conn.request("GET", path)
    response = _local.conn.getresponse()
    body = response.read()
    elapsed = (time.perf_counter() - start) * 1000
    if response.status != 200:
        raise SystemExit(f"{response.status} {path}: {body[:200]!r}")
    return elapsed, body


def measure(url: str, vocab: list[str], repeats: int) -> list[float]:
    everything: list[float] = []
    print(f"{'zapytania':<20}{'wyników':>10}{'mediana':>10}{'p95':>9}{'max':>9}  ms")
    plan = cases(vocab)
    fetch(url, "/api/tracks?q=a&limit=60")  # rozgrzewka: pierwsze żądanie wczytuje moduły
    for name, queries in plan.items():
        times, total = [], 0
        for _ in range(repeats):
            for q in queries:
                q, _, extra = q.partition("&")
                elapsed, body = fetch(url, f"/api/tracks?q={quote(q)}&limit=60{'&' + extra if extra else ''}")
                times.append(elapsed)
                total = max(total, json.loads(body)["total"])
        everything += times
        print(f"{name:<20}{total:>10}{statistics.median(times):>10.1f}{p95(times):>9.1f}{max(times):>9.1f}")
    print(f"{'RAZEM':<20}{'':>10}{statistics.median(everything):>10.1f}{p95(everything):>9.1f}{max(everything):>9.1f}")
    return everything


def p95(values: list[float]) -> float:
    return sorted(values)[max(0, round(len(values) * 0.95) - 1)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tracks", type=int, default=50_000)
    ap.add_argument("--url")
    ap.add_argument("--repeats", type=int, default=10)
    ap.add_argument("--limit", type=float, default=50)
    ap.add_argument("--dir", help="gdzie utworzyć tymczasową bazę (domyślnie katalog tymczasowy systemu)")
    args = ap.parse_args()
    if args.url:
        times = measure(args.url, words_of(args.url), args.repeats)
        return int(p95(times) > args.limit)
    data = Path(tempfile.mkdtemp(prefix="melodex-bench-", dir=args.dir))
    server = None
    try:
        start = time.perf_counter()
        vocab = build(data / "melodex.db", args.tracks)
        size = sum(f.stat().st_size for f in data.iterdir() if f.is_file())
        print(f"Baza: {args.tracks} utworów, {size / 1e6:.0f} MB, zbudowana w {time.perf_counter() - start:.0f} s")
        url, server = serve(data)
        times = measure(url, vocab, args.repeats)
        return int(p95(times) > args.limit)
    finally:
        if server:
            server.should_exit = True
            time.sleep(0.5)
        shutil.rmtree(data, ignore_errors=True)


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUTF8", "1")
    sys.exit(main())
