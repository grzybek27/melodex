"""Wyszukiwarka: składnia, kolejność, fragmenty tekstu i odporność na dowolny wpis."""
from __future__ import annotations

import random

import pytest

from melodex import db, lyrics, search
from test_api import by_title, client, library, sine, tracks  # noqa: F401 — fixture'y

NOW = "2026-01-01T00:00:00Z"
# tytuł, wykonawca, album, gatunek, rok, czas, bitrate, format, okładka, tekst
SONGS = [
    ("Dancing Queen", "ABBA", "Arrival", "Pop", 1976, 231, 320, "mp3", 1, None),
    ("Queen", "Kapela", None, "Rock", 1999, 180, 192, "mp3", 0, None),
    ("Noc", "Queen", "Greatest", "Rock", 1981, 300, 900, "flac", 1, None),
    ("Cisza", "Solo", "Queen of the Night", "Pop", 2006, 240, 128, "mp3", 0, None),
    ("Ballada", "Bard", None, None, None, None, None, "ogg", 0, "Królowa nocy\nqueen of my heart próbny wers\nostatnia linijka utworu testowego"),
    ("Re:Union", "Zespół", None, "Hip-Hop", 1990, 239.9, 256, "mp3", 0, "Zażółć gęślą jaźń, Straße w deszczu"),
    ("Życie", "Peja, Słoń", "LUB", "Hip-Hop", 2012, 1500, 320, "mp3", 1, None),
]


@pytest.fixture()
def shop(client):  # noqa: F811
    """Zamiast plików audio: wpisane do bazy utwory z tekstami."""
    with db.closing(db.connect(client.app_settings.db_path)) as conn:
        conn.execute("DELETE FROM tracks")
        search.rebuild(conn)
        for title, artist, album, genre, year, duration, bitrate, fmt, cover, text in SONGS:
            tid = conn.execute(
                "INSERT INTO tracks(path,mtime,size,title,artist,main_artist,album,genre,year,duration,bitrate,format,has_cover,"
                "sort_title,sort_artist,added_at) VALUES(?,1,1,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"/x/{artist} - {title} (Official).{fmt}", title, artist, artist, album, genre, year, duration, bitrate, fmt, cover,
                 search.fold(title), search.fold(artist), NOW)).lastrowid
            search.index_track(conn, tid)
            if text:
                lyrics.save(conn, tid, text, source="file")
    return client


def titles(c, q, **kw):
    return [t["title"] for t in tracks(c, q=q, **kw)["items"]]


@pytest.mark.parametrize("q, expected", [
    ("abba dancing", {"Dancing Queen"}),                     # słowa w różnych polach
    ("abba krolowa", set()),
    ("bard KRÓLOWA", {"Ballada"}),                            # wykonawca + tekst piosenki
    ('"queen of my"', {"Ballada"}),
    ('"queen of"', {"Ballada", "Cisza"}),
    ('"queen o"', set()),                                    # fraza jest dokładna
    ('"queen my', {"Ballada"}),                             # niedomknięta: jeszcze zwykłe słowa
    ("„queen of my”", {"Ballada"}),
    ("queen -abba", {"Queen", "Noc", "Cisza", "Ballada"}),
    ("queen -tekst:krolowa -kapela", {"Dancing Queen", "Noc", "Cisza"}),
    ('-queen', {"Re:Union", "Życie"}),
    ('-"dancing queen" gatunek:pop', {"Cisza"}),
    ("abba LUB kapela", {"Dancing Queen", "Queen"}),
    ("queen abba OR kapela", {"Dancing Queen", "Queen"}),
    ("hip-hop LUB rock", {"Re:Union", "Życie", "Queen", "Noc"}),
    ("lub", {"Życie"}), ("LUB", {"Życie"}),                  # samo „LUB” to słowo
    ("tytuł:queen", {"Dancing Queen", "Queen"}), ("tytul:queen", {"Dancing Queen", "Queen"}), ("TITLE:queen", {"Dancing Queen", "Queen"}),
    ('tytuł:"dancing qu"', {"Dancing Queen"}), ('tekst:"queen o"', set()), ("wykonawca:queen", {"Noc"}), ("artist: queen", {"Noc"}),
    ("album:queen", {"Cisza"}), ("tekst:queen", {"Ballada"}), ("lyrics:queen", {"Ballada"}),
    ("gatunek:hip-hop", {"Re:Union", "Życie"}), ('genre:"Hip-Hop"', {"Re:Union", "Życie"}),
    ("plik:official wykonawca:abba", {"Dancing Queen"}), ("file:abba", {"Dancing Queen"}),
    ("Re:Union", {"Re:Union"}), ("re:un", {"Re:Union"}), ("coś:queen", set()),
    ("rok:1999", {"Queen"}), ("rok:1990-1999", {"Queen", "Re:Union"}), ("rok:1999–1990", {"Queen", "Re:Union"}),
    ("rok:>2005", {"Cisza", "Życie"}), ("rok:>=2012", {"Życie"}), ("rok:<=1981", {"Dancing Queen", "Noc"}), ("rok:2006-", {"Cisza", "Życie"}),
    ("rok:-1976", {"Dancing Queen"}), ("-rok:1990-2030", {"Dancing Queen", "Noc", "Ballada"}),
    ("czas:<4:00", {"Dancing Queen", "Queen", "Re:Union"}), ("czas:3-5", {"Dancing Queen", "Queen", "Noc", "Cisza", "Re:Union"}),
    ("czas:3", {"Dancing Queen", "Queen", "Re:Union"}), ("czas:>=4 czas:<10", {"Noc", "Cisza"}), ("time:3:51", {"Dancing Queen"}),
    ("czas:>20min", {"Życie"}), ("czas:3,5-4", {"Dancing Queen", "Cisza", "Re:Union"}),
    ("bitrate:>=256", {"Dancing Queen", "Noc", "Re:Union", "Życie"}), ("bitrate:320kbps", {"Dancing Queen", "Życie"}),
    ("format:flac", {"Noc"}), ("format:.OGG,flac", {"Noc", "Ballada"}),
    ("ma:tekst", {"Ballada", "Re:Union"}), ("-ma:tekst queen", {"Dancing Queen", "Queen", "Noc", "Cisza"}),
    ("ma:okładka", {"Dancing Queen", "Noc", "Życie"}), ("has:cover rok:>2000", {"Życie"}),
    ("rok:1976 LUB format:ogg", {"Dancing Queen", "Ballada"}), ("abba LUB rok:1999 LUB -queen", {"Dancing Queen", "Queen", "Re:Union", "Życie"}),
    ("strasse", {"Re:Union"}), ("zazolc jazn", {"Re:Union"}),
    ("abba -", {"Dancing Queen"}), ("peja - zycie", {"Życie"}), ("LUB abba", {"Dancing Queen"}), ("abba LUB", {"Dancing Queen"}),
])
def test_syntax(shop, q, expected):
    r = tracks(shop, q=q)
    assert {t["title"] for t in r["items"]} == expected and r["total"] == len(expected)
    assert r["query"]["notes"] == []


@pytest.mark.parametrize("q, word", [
    ("rok:abc", "1990-1999"), ("rok:>", "rok"), ("rok:99999999999999999999999", "rok"), ("czas:długi", "minutach"), ("bitrate:-", "kb/s"),
    ("format:exe", "flac"), ("ma:psa", "okładka"), ("tytuł:!!!", "brak słów"), ("rok:>1990-1999", "rok"), (" ".join("abcdefghijklmnopqrstu"), "za długie"),
])
def test_bad_values_give_a_note(shop, q, word):
    r = tracks(shop, q=q)
    assert len(r["query"]["notes"]) == 1 and word in r["query"]["notes"][0], r["query"]
    if q.count(" ") == 0:
        assert r["total"] == len(SONGS)  # pominięty warunek niczego nie zawęża
        assert titles(shop, f"abba {q}") == ["Dancing Queen"]


def test_incomplete_field_does_not_flash_empty_results(shop):
    for q in ("rok:", "tytuł: ", "-gatunek:", "tytuł: rok:"):
        r = tracks(shop, q=q)
        assert r["total"] == len(SONGS) and r["query"]["notes"] == [], q
    assert tracks(shop, q="-- !!")["total"] == 0


def test_query_echo(shop):
    out = tracks(shop, q='abba rok:1970-1980 -tytuł:"noc cicha" -kapela "dancing queen"')["query"]
    assert out == {"notes": [], "filters": [
        {"field": "year", "label": "Rok", "text": "rok:1970-1980", "negated": False},
        {"field": "title", "label": "Tytuł", "text": '-tytuł:"noc cicha"', "negated": True},
        {"field": None, "label": "Bez słowa", "text": "-kapela", "negated": True}]}
    assert "query" not in tracks(shop)


# --- kolejność ---------------------------------------------------------------------

def test_relevance_order(shop):
    order = ["Queen", "Dancing Queen", "Noc", "Cisza", "Ballada"]  # cały tytuł, słowo w tytule, wykonawca, album, tekst
    assert titles(shop, "queen") == titles(shop, "queen", sort="relevance") == titles(shop, "QUEEN", sort="relevance", order="desc") == order
    assert titles(shop, "queen", sort="title") == ["Ballada", "Cisza", "Dancing Queen", "Noc", "Queen"]
    assert titles(shop, "queen", sort="duration", order="desc")[0] == "Noc"
    assert titles(shop, "queen -bard") == order[:-1]
    assert titles(shop, "re:union")[0] == "Re:Union"
    # Bez słów do wyszukania trafność znaczy zwykłą kolejność
    assert titles(shop, "rok:>1980", sort="relevance") == titles(shop, "rok:>1980") == ["Cisza", "Noc", "Queen", "Re:Union", "Życie"]
    assert tracks(shop, sort="relevance")["total"] == len(SONGS)


@pytest.mark.parametrize("bm25_max", [search.BM25_MAX, 0])
@pytest.mark.parametrize("q", ["queen", "e", "tekst:o", "queen -abba", "a LUB o", "rok:>1980 e"])
def test_pages_do_not_repeat_or_lose(shop, monkeypatch, q, bm25_max):
    monkeypatch.setattr(search, "BM25_MAX", bm25_max)
    every = titles(shop, q)
    paged = [t for offset in range(len(every) + 1) for t in titles(shop, q, limit=1, offset=offset)]
    assert paged == every and len(set(every)) == len(every) == tracks(shop, q=q, limit=1)["total"]


def test_filters_combine_with_query(shop):
    assert titles(shop, "queen", genre="Rock") == ["Queen", "Noc"]
    assert titles(shop, "queen", artist="ABBA") == ["Dancing Queen"]
    assert titles(shop, "queen", category="decade:1970") == ["Dancing Queen"]
    assert set(titles(shop, "-queen", category="hifi")) == {"Re:Union", "Życie"}
    assert titles(shop, "cisza", category="hifi") == []


def test_quick_filters_keep_category_order(shop):
    """Zapytania z web/js/components/quick-filters.js: same pola, więc zostaje domyślna kolejność („Nowości”: od ostatnio dodanych)."""
    assert titles(shop, "rok:1990-2019", category="new") == ["Życie", "Re:Union", "Cisza", "Queen"]
    good = "bitrate:>=256 LUB format:flac,wav"
    assert titles(shop, good, category="new") == ["Życie", "Re:Union", "Noc", "Dancing Queen"]
    assert titles(shop, "format:flac,wav", category="new") == ["Noc"]
    assert titles(shop, f"rok:1990-2019 {good} ma:tekst", category="new") == ["Re:Union"]
    assert titles(shop, f"rok:1990-2019 {good}", category="new", sort="title", order="asc") == ["Re:Union", "Życie"]
    page = tracks(shop, q="rok:1990-2019", category="new", limit=2, offset=2)
    assert page["total"] == 4 and [t["title"] for t in page["items"]] == ["Cisza", "Queen"]


# --- fragment tekstu ------------------------------------------------------------------

def test_snippet_only_for_lyrics_hits(shop):
    items = {t["title"]: t for t in tracks(shop, q="queen")["items"]}
    assert [k for k, t in items.items() if "match" in t] == ["Ballada"]
    m = items["Ballada"]["match"]
    assert m["field"] == "lyrics" and [p["t"] for p in m["snippet"] if p["hit"]] == ["queen"]
    text = "".join(p["t"] for p in m["snippet"])
    assert text == "Królowa nocy / queen of my heart próbny wers / ostatnia linijka utworu testowego"
    hits = lambda q: [p["t"] for t in tracks(shop, q=q)["items"] for p in t.get("match", {}).get("snippet", []) if p["hit"]]  # noqa: E731
    assert hits('tekst:"of my heart"') == ["of my heart"]
    assert hits("zazol") == ["Zażółć"]           # całe słowo, w oryginalnej pisowni
    assert hits("deszczu strasse") == ["Straße", "deszczu"]
    assert hits("ballada") == hits("ballada wykonawca:bard") == []


def test_snippet_never_shows_much(shop):
    long = " ".join(f"slowo{i}" for i in range(500)) + " <b>&amp; koniec"
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        lyrics.save(conn, by_title(shop, "Noc")["id"], long, source="file")
    for q in ("slowo250", "slowo", "slowo0 slowo499", '"slowo10 slowo11 slowo12 slowo13 slowo14 slowo15 slowo16 slowo17 slowo18 slowo19 slowo20 slowo21 slowo22 slowo23"'):
        parts = tracks(shop, q=q)["items"][0]["match"]["snippet"]
        text = "".join(p["t"] for p in parts)
        assert 0 < len(text.replace("…", "").split()) <= search.SNIPPET_WORDS and any(p["hit"] for p in parts), q
    body = shop.get("/api/tracks", params={"q": "slowo250"}).text + shop.get(f"/api/tracks/{by_title(shop, 'Noc')['id']}").text
    assert "slowo300" not in body


# --- odporność ------------------------------------------------------------------------

def test_hostile_and_random_queries(shop):
    pieces = ['"', "'", "*", "(", ")", "-", "--", ":", "^", "{title}", "+", "NEAR(", "AND", "NOT", "OR", "LUB", "lub", "rok:", "tytuł:", "tekst:", "czas:", "ma:",
              "bitrate:", "format:", "-rok:", ">", "<=", "1999", "1990-", "..", "9" * 30, "٣", "½", "queen", "abba", "ß", "ŁÓDŹ", "\x00", "\u200b", "\u0301", "🎵", "𞤀", "漢字",
              "; DROP TABLE tracks", "' OR 1=1 --", "search_fts", "rowid:1", " ", "  ", "\n", "„", "”", "%", "\\", ",", "_", "a", "ﷺ"]
    rng = random.Random(31)
    for n in range(700):
        q = "".join(rng.choice(pieces) + rng.choice(["", " "]) for _ in range(rng.randint(1, 9)))[:500]
        if n % 5 == 0:
            q = "".join(chr(rng.choice([rng.randint(0, 0x2FF), rng.randint(0x2000, 0x2BFF), rng.randint(0xE000, 0x1FFFF)])) for _ in range(20))
        r = shop.get("/api/tracks", params={"q": q, "sort": rng.choice([None, "relevance", "title", "random"]) or "relevance", "limit": 5})
        assert r.status_code == 200, (q, r.text)
        assert len(r.json()["items"]) == min(5, r.json()["total"]), q
    assert shop.get("/api/health").json()["tracks"] == len(SONGS)
    assert shop.get("/api/tracks", params={"q": "a" * 501}).status_code == 422
    assert shop.get("/api/tracks", params={"q": '-"' + "a " * 240}).status_code == 200
