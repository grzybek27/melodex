"""Wyszukiwarka: składnia zapytań, indeks FTS5 i kolejność wyników. Decyzja D31 w docs/DECYZJE.md.

Wpis użytkownika nigdy nie trafia do SQL ani do składni FTS5: słowa przechodzą przez `_WORD` (tylko litery i cyfry)
i stoją w cudzysłowie, a liczby i nazwy pól pochodzą z własnych tabel. Ten sam podział na człony robi web/js/query.js.
"""
from __future__ import annotations

import difflib
import os
import re
import sqlite3
from dataclasses import dataclass, field
from itertools import islice, takewhile
from pathlib import Path
from typing import Iterator

from .config import AUDIO_EXTENSIONS
from .content_rules import ALL, BITS
from .text import fold

META = ("title", "artist", "album", "filename", "genre")
LYRICS = "lyrics"

# Oba indeksy bez kopii treści. `tracks_fts` (same opisy, mały) ustala kolejność, `search_fts` (opisy i tekst piosenki)
# mówi, co pasuje: słowa zapytania mogą być w różnych polach.
_OPTIONS = "content='', contentless_delete=1, tokenize='unicode61 remove_diacritics 2', prefix='1 2 3'"
SCHEMA = f"""
CREATE VIRTUAL TABLE IF NOT EXISTS tracks_fts USING fts5({', '.join(META)}, {_OPTIONS});
CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5({', '.join(META)}, {LYRICS}, {_OPTIONS});
"""

MAX_TERMS = 16
BM25_MAX = 10_000      # większe grupy trafień idą w kolejności dodania: bm25 czyta dane każdego trafienia
SNIPPET_WORDS = 12     # publicznie tylko krótki fragment tekstu
_WEIGHTS = "10, 5, 3, 2, 1"
# Grupy trafności: wszystkie słowa w tytule, potem w tytule lub wykonawcy, potem w dowolnym opisie, na końcu w tekście.
_TIERS = (("title",), ("title", "artist"), META)

_WORD = re.compile(r"[^\W_]+")
_FIELD = re.compile(r"([^\W\d_]{2,20}):")
_QUOTES = str.maketrans({c: '"' for c in "„”“«»‟"})
_OPERATORS = ("LUB", "OR")

# pole -> (etykieta, nazwy po fold)
FIELDS = {
    "title": ("Tytuł", ("tytul", "title")),
    "artist": ("Wykonawca", ("wykonawca", "artist")),
    "album": ("Album", ("album",)),
    "genre": ("Gatunek", ("gatunek", "genre")),
    "lyrics": ("Tekst", ("tekst", "lyrics")),
    "filename": ("Plik", ("plik", "file")),
    "year": ("Rok", ("rok", "year")),
    "duration": ("Czas", ("czas", "time")),
    "bitrate": ("Bitrate", ("bitrate",)),
    "format": ("Format", ("format",)),
    "has": ("Ma", ("ma", "has")),
    "content": ("Treść", ("tresc", "content")),
    "bpm": ("Tempo", ("bpm", "tempo")),
    "label": ("Etykieta", ("etykieta", "label")),
}
_ALIASES = {name: key for key, (_, names) in FIELDS.items() for name in names}


# --- indeks ---------------------------------------------------------------------

def index_track(conn: sqlite3.Connection, track_id: int) -> None:
    """Zapisuje wpis utworu w obu indeksach od nowa (opisy z `tracks`, tekst z `lyrics`)."""
    r = conn.execute("SELECT t.title, t.artist, t.album, t.path, t.genre, l.text FROM tracks t "
                     "LEFT JOIN lyrics l ON l.track_id = t.id WHERE t.id = ?", (track_id,)).fetchone()
    unindex(conn, track_id)
    if r is None:
        return
    meta = [fold(r["title"]), fold(r["artist"]), fold(r["album"]), fold(Path(r["path"]).stem), fold(r["genre"])]
    cols = ", ".join(META)
    conn.execute(f"INSERT INTO tracks_fts(rowid, {cols}) VALUES(?,?,?,?,?,?)", (track_id, *meta))
    conn.execute(f"INSERT INTO search_fts(rowid, {cols}, {LYRICS}) VALUES(?,?,?,?,?,?,?)",
                 (track_id, *meta, fold(r["text"])))


def unindex(conn: sqlite3.Connection, track_id: int) -> None:
    conn.execute("DELETE FROM tracks_fts WHERE rowid = ?", (track_id,))
    conn.execute("DELETE FROM search_fts WHERE rowid = ?", (track_id,))


def rebuild(conn: sqlite3.Connection) -> None:
    conn.execute("DROP TABLE IF EXISTS tracks_fts")
    conn.execute("DROP TABLE IF EXISTS search_fts")
    for statement in SCHEMA.split(";"):  # nie executescript(): zatwierdziłby trwającą transakcję
        conn.execute(statement)
    for (track_id,) in conn.execute("SELECT id FROM tracks").fetchall():
        index_track(conn, track_id)


# --- składnia -------------------------------------------------------------------

@dataclass
class Token:
    raw: str
    value: str
    field: str | None = None
    neg: bool = False
    quoted: bool = False

    @property
    def is_operator(self) -> bool:
        return self.value in _OPERATORS and not (self.field or self.neg or self.quoted)


@dataclass
class Term:
    neg: bool
    field: str | None = None          # None = wszędzie
    words: tuple[str, ...] = ()       # puste = warunek SQL
    prefix: bool = False              # ostatnie słowo może być początkiem dłuższego
    sql: str = ""
    params: tuple = ()

    @property
    def fts(self) -> str:
        return f'"{" ".join(self.words)}"' + ("*" if self.prefix else "")

    def match(self, columns: tuple[str, ...] | None = None) -> str:
        cols = (self.field,) if self.field else columns
        return f"{{{' '.join(cols)}}} : {self.fts}" if cols else self.fts


@dataclass
class Query:
    groups: list[list[Term]] = field(default_factory=list)  # grupy łączy „i”, człony grupy „lub”
    filters: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    titles: tuple[str, ...] = ()      # zapytanie jako cały tytuł: słowa i dosłowny zapis
    incomplete: bool = False          # pole bez wartości: ktoś jest w trakcie wpisywania

    @property
    def matches_nothing(self) -> bool:
        """Wpisano coś, ale nie ma czego szukać (same znaki przestankowe)."""
        return not (self.groups or self.notes or self.incomplete)

    def out(self) -> dict:
        return {"filters": self.filters, "notes": self.notes}


def tokenize(q: str) -> list[Token]:
    s = q.translate(_QUOTES)
    out, i, n = [], 0, len(s)

    def known_field(at: int) -> re.Match | None:
        m = _FIELD.match(s, at)
        return m if m and fold(m[1]) in _ALIASES else None

    while True:
        while i < n and s[i].isspace():
            i += 1
        if i >= n:
            return out
        start, key = i, None
        neg = s[i] == "-" and i + 1 < n and not s[i + 1].isspace()
        i += neg
        if m := known_field(i):
            key, i = _ALIASES[fold(m[1])], m.end()
            j = i
            while j < n and s[j].isspace():
                j += 1
            # „tytuł: abba” to też pole; „tytuł: rok:1999” to pole jeszcze bez wartości.
            if i < j < n and not known_field(j + (s[j] == "-")) and s[j:].split(None, 1)[0] not in _OPERATORS:
                i = j
        end = s.find('"', i + 1) if i < n and s[i] == '"' else -1
        if end > 0:
            out.append(Token(q[start:end + 1], q[i + 1:end], key, neg, True))
            i = end + 1
            continue
        if i < n and s[i] == '"':  # niedomknięty cudzysłów: zwykły tekst
            i += 1
        value = i
        while i < n and not s[i].isspace() and s[i] != '"':
            i += 1
        out.append(Token(q[start:i], q[value:i], key, neg))


def parse(q: str, content: bool = True, bpm: bool = True) -> Query:
    """`content=False` i `bpm=False`: funkcja jest wyłączona, więc jej pole nic nie zdradza."""
    query = Query()
    tokens = tokenize(q)
    if tokens and all(t.is_operator for t in tokens):  # samo „LUB” to zwykłe słowo
        for t in tokens:
            t.value = t.value.lower()
    plain: list[str] = []
    count, either = 0, False
    for i, tok in enumerate(tokens):
        if tok.field == "content" and not content:
            query.notes.append(f"Pominięto „{tok.raw}”: oznaczanie treści jest wyłączone")
            continue
        if tok.field == "bpm" and not bpm:
            query.notes.append(f"Pominięto „{tok.raw}”: tempo utworów jest wyłączone")
            continue
        if tok.is_operator:
            either = bool(query.groups)
            continue
        joined = either or (i + 1 < len(tokens) and tokens[i + 1].is_operator)
        terms = _terms(tok, query, joined)
        if not terms:
            continue
        if count == MAX_TERMS or len(terms) > MAX_TERMS - count:
            query.notes.append(f"Zapytanie jest za długie: uwzględniono pierwsze {MAX_TERMS} słów i filtrów")
            terms = terms[:MAX_TERMS - count]
        if not terms:
            break
        count += len(terms)
        if either:
            query.groups[-1] += terms
        else:
            query.groups += [[t] for t in terms]
        either = False
        if tok.field or tok.neg:
            label = FIELDS[tok.field][0] if tok.field else "Bez słowa"
            query.filters.append({"field": tok.field, "label": label, "text": tok.raw, "negated": tok.neg})
        else:
            plain += [w for t in terms for w in t.words]
    query.titles = (" ".join(plain), fold(q).strip())
    return query


def _terms(tok: Token, query: Query, joined: bool) -> list[Term]:
    if tok.field in _CONDITIONS:
        value = fold(tok.value).strip()
        if not value:
            query.incomplete = True
            return []
        found = _CONDITIONS[tok.field](value)
        if found is None:
            query.notes.append(f"Pominięto „{tok.raw}”: {_HINTS[tok.field]}")
            return []
        return [Term(tok.neg, sql=found[0], params=tuple(found[1:]))]
    words = tuple(_WORD.findall(fold(tok.value)))
    if not words:
        if tok.field and tok.value.strip():
            query.notes.append(f"Pominięto „{tok.raw}”: brak słów do wyszukania")
        elif tok.field:
            query.incomplete = True
        return []
    if tok.quoted or tok.field or tok.neg or joined:
        # Cudzysłów znaczy „dokładnie”, a przy nazwach tylko łączy słowa: „wykonawca:"dawid pod"” już działa w trakcie pisania.
        prefix = not tok.quoted or tok.field in ("title", "artist", "album", "filename")
        return [Term(tok.neg, tok.field, words, prefix)]
    return [Term(False, None, (w,), True) for w in words]  # „hip-hop” jak dotąd: oba słowa, w dowolnym miejscu


# Warunki SQL: funkcja dostaje wartość po fold, zwraca (sql, *parametry) albo None.
_NUM = r"\d{1,6}"
_CMP = re.compile(r"(<=|>=|<|>|=)?\s*(.+)", re.DOTALL)
_RANGE = re.compile(r"(.*?)\s*(?:\.\.|[-–—])\s*(.*)", re.DOTALL)


def _numeric(column: str, value: str, read) -> tuple | None:
    """`read` zwraca (od, do) dla jednej wartości: „4” w czasie to cała czwarta minuta."""
    m = _CMP.fullmatch(value)
    op, rest = m[1], m[2]
    if op in (None, "=") and (r := _RANGE.fullmatch(rest)):
        lo, hi = (read(x) if x else None for x in r.groups())
        if (r[1] and lo is None) or (r[2] and hi is None) or not (lo or hi):
            return None
        if lo and hi:
            lo, hi = sorted((lo, hi))
            return f"{column} BETWEEN ? AND ?", lo[0], hi[0]
        return (f"{column} >= ?", lo[0]) if lo else (f"{column} <= ?", hi[0])
    pair = read(rest)
    if pair is None:
        return None
    if op in (None, "="):
        return f"{column} >= ? AND {column} < ?", *pair
    return f"{column} {op} ?", pair[0]


def _whole(value: str) -> tuple | None:
    return (int(value), int(value) + 1) if re.fullmatch(_NUM, value, re.ASCII) else None


def _bitrate(value: str) -> tuple | None:
    return _whole(re.sub(r"\s*(?:kbps|kb/s|kb|k)$", "", value))


def _minutes(value: str) -> tuple | None:
    if re.fullmatch(r"\d{1,3}(?::[0-5]?\d){1,2}", value, re.ASCII):
        seconds = 0
        for part in value.split(":"):
            seconds = seconds * 60 + int(part)
        return seconds, seconds + 1
    if m := re.fullmatch(r"(\d{1,4})(?:[.,](\d{1,2}))?\s*(?:min|m)?", value, re.ASCII):
        if m[2]:
            seconds = float(f"{m[1]}.{m[2]}") * 60
            return seconds, seconds + 1
        return int(m[1]) * 60, int(m[1]) * 60 + 60
    return None


def _formats(value: str) -> tuple | None:
    names = [x.strip().lstrip(".") for x in value.split(",") if x.strip()]
    if not names or any(f".{x}" not in AUDIO_EXTENSIONS for x in names):
        return None
    return f"t.format IN ({', '.join('?' * len(names))})", *names


_HAS = {"tekst": "t.has_lyrics = 1", "lyrics": "t.has_lyrics = 1", "okladka": "t.has_cover = 1", "cover": "t.has_cover = 1"}
# „bez-…” obejmuje tylko sprawdzone utwory. Samo wykluczenie, np. „-treść:seks”, zostawia też niesprawdzone.
_CHECKED = "t.content >= 0"
_KINDS = {"wulgaryzmy": "vulgar", "seks": "sex", "przemoc": "violence", "narkotyki": "drugs", "alkohol": "alcohol", "nienawisc": "hate", "samobojstwo": "selfharm"}
_CONTENT = {
    **dict.fromkeys(("sprawdzona", "sprawdzone", "checked"), _CHECKED),
    **dict.fromkeys(("niesprawdzona", "niesprawdzone", "unchecked"), f"NOT COALESCE({_CHECKED}, 0)"),
    **dict.fromkeys(("czysta", "czyste", "clean"), f"{_CHECKED} AND t.content & {ALL} = 0"),
    **{name: f"{_CHECKED} AND t.content & {BITS[kind]} <> 0" for name, kind in [*_KINDS.items(), *((k, k) for k in BITS)]},
    **{f"bez-{name}": f"{_CHECKED} AND t.content & {BITS[kind]} = 0" for name, kind in [*_KINDS.items(), ("wulgaryzmow", "vulgar")]},
}
_BPM = {"pewne": "t.bpm_state > 0", "niepewne": "t.bpm IS NOT NULL AND t.bpm_state = 0", "brak": "t.bpm IS NULL"}
_LABELLED = "t.id IN (SELECT x.track_id FROM track_labels x JOIN labels l ON l.id = x.label_id WHERE l.key = ?)"
_CONDITIONS = {
    "label": lambda v: (_LABELLED, " ".join(v.split())),
    "year": lambda v: _numeric("t.year", v, _whole),
    "duration": lambda v: _numeric("t.duration", v, _minutes),
    "bitrate": lambda v: _numeric("t.bitrate", v, _bitrate),
    "format": _formats,
    "has": lambda v: (_HAS[v],) if v in _HAS else None,
    "content": lambda v: (_CONTENT[v],) if v in _CONTENT else None,
    "bpm": lambda v: (_BPM[v],) if v in _BPM else _numeric("ROUND(t.bpm)", re.sub(r"\s*bpm$", "", v), _whole),
}
_HINTS = {
    "year": "rok podaj jako 1999, 1990-1999 albo >2005",
    "duration": "czas podaj w minutach, np. <4:00 albo 3-5",
    "bitrate": "bitrate podaj w kb/s, np. >=256",
    "format": "znane formaty to " + ", ".join(sorted(e[1:] for e in AUDIO_EXTENSIONS)),
    "has": "możliwe wartości to „tekst” i „okładka”",
    "content": "możliwe wartości to „bez-wulgaryzmów”, „sprawdzona”, „niesprawdzona”, „czysta” albo rodzaj, np. „przemoc”",
    "bpm": "tempo podaj jako 120, 120-130 albo >=140; możliwe są też „pewne”, „niepewne” i „brak”",
}


# --- wykonanie --------------------------------------------------------------------

def _limited(conn: sqlite3.Connection) -> bool:
    """Czy przed tym połączeniem coś jest ukryte (visibility.py)."""
    return bool(conn.execute("SELECT EXISTS (SELECT 1 FROM unseen)").fetchone()[0])


class Search:
    """Zapytanie rozłożone na wyrażenie FTS5 (co pasuje) i warunki SQL na tabeli `t`."""

    def __init__(self, query: Query, where: list[str], params: list):
        self.query, self.where, self.params = query, list(where), list(params)
        self.positive: list[list[Term]] = []
        self.negative: list[Term] = []
        self.limited = False    # indeks nie wie, które utwory są ukryte, więc słuchaczowi trafienia trzeba sprawdzić w `tracks`
        for group in query.groups:
            if all(t.words and not t.neg for t in group):
                self.positive.append(group)
            elif len(group) == 1 and group[0].words:
                self.negative.append(group[0])
            else:
                parts = [self._condition(t) for t in group]
                self.where.append("(" + " OR ".join(sql for sql, _ in parts) + ")")
                self.params += [p for _, ps in parts for p in ps]
        if self.negative and not self.positive:  # FTS5 nie umie samego wykluczenia
            self.where.append("t.id NOT IN (SELECT rowid FROM search_fts WHERE search_fts MATCH ?)")
            self.params.append(self._exclusion())

    @staticmethod
    def _condition(t: Term) -> tuple[str, tuple]:
        if t.words:
            return f"t.id {'NOT ' if t.neg else ''}IN (SELECT rowid FROM search_fts WHERE search_fts MATCH ?)", (t.match(),)
        return (f"NOT COALESCE({t.sql}, 0)" if t.neg else f"({t.sql})"), t.params

    def _exclusion(self) -> str:
        return " OR ".join(t.match() for t in self.negative)

    def expression(self, columns: tuple[str, ...] | None = None) -> str:
        expr = " AND ".join("(" + " OR ".join(t.match(columns) for t in g) + ")" for g in self.positive)
        return f"(({expr}) NOT ({self._exclusion()}))" if self.negative else f"({expr})"

    @property
    def ranked(self) -> bool:
        return bool(self.positive)

    # Zapytania o jedną grupę trafień: tabela FTS, wyrażenie MATCH i ewentualne warunki na `tracks`.
    def _from(self, table: str, skip: list[int] = [], join: bool = False) -> str:  # noqa: B006 — tylko odczyt
        clause = " AND ".join([f"{table} MATCH ?", *self.where])
        if skip:
            clause += f" AND {table}.rowid NOT IN ({', '.join(map(str, skip))})"
        # CROSS JOIN ustala kolejność: najpierw indeks, potem wiersz utworu.
        join = f"{table} CROSS JOIN tracks t ON t.id = {table}.rowid" if self.where or join or self.limited else table
        return f"FROM {join} WHERE {clause}"

    def _count(self, conn, table: str, expr: str, skip: list[int] = []) -> int:  # noqa: B006 — tylko odczyt
        return conn.execute(f"SELECT COUNT(*) {self._from(table, skip)}", [expr, *self.params]).fetchone()[0]

    def total(self, conn: sqlite3.Connection) -> int:
        self.limited = _limited(conn)
        if self.positive:
            return self._count(conn, "search_fts", self.expression())
        clause = "WHERE " + " AND ".join(self.where) if self.where else ""
        return conn.execute(f"SELECT COUNT(*) FROM tracks t {clause}", self.params).fetchone()[0]

    def by_relevance(self, conn, total: int, limit: int, offset: int) -> list[int]:
        self.limited = _limited(conn)
        full = self.expression()
        # Kto szuka w tekście albo coś wyklucza, potrzebuje pełnego indeksu także do ustalania kolejności.
        needs_lyrics = self.negative or any(t.field == LYRICS for g in self.positive for t in g)
        table = "search_fts" if needs_lyrics else "tracks_fts"
        tiers: list[tuple[str, str]] = []
        exact: list[int] = []
        if any(t.field is None for g in self.positive for t in g):
            exact = self._exact_titles(conn, full)
            tiers = [(table, self.expression(cols)) for cols in _TIERS]
        tiers.append(("search_fts", full))

        ids = exact[offset:offset + limit]
        seen, previous = len(exact), None
        for n, (table, expr) in enumerate(tiers):
            if len(ids) == limit or seen >= total:
                break
            last = n == len(tiers) - 1
            rest = f"{expr} NOT {previous}" if previous else expr
            previous = expr
            size = total - seen if last else self._count(conn, table, rest, exact)
            start = max(0, offset - seen)
            if start < size:
                order = f"bm25({table}, {_WEIGHTS}{', 0.5' if table == 'search_fts' else ''}), {table}.rowid" \
                    if size <= BM25_MAX else f"{table}.rowid"
                ids += [r[0] for r in conn.execute(
                    f"SELECT {table}.rowid {self._from(table, exact)} ORDER BY {order} LIMIT ? OFFSET ?",
                    [rest, *self.params, limit - len(ids), start])]
            seen += size
        return ids

    def _exact_titles(self, conn, full: str) -> list[int]:
        found = conn.execute("SELECT id FROM tracks WHERE sort_title IN (?, ?) ORDER BY id LIMIT 50", self.query.titles).fetchall()
        return [i for (i,) in found if conn.execute(
            f"SELECT 1 {self._from('search_fts')} AND search_fts.rowid = ?", [full, *self.params, i]).fetchone()]

    def by_column(self, conn, order_by: str, limit: int, offset: int) -> list[int]:
        if self.positive:
            source, params = self._from("search_fts", join=True), [self.expression(), *self.params]
        else:
            source = "FROM tracks t" + (" WHERE " + " AND ".join(self.where) if self.where else "")
            params = self.params
        return [r[0] for r in conn.execute(f"SELECT t.id {source} ORDER BY {order_by} LIMIT ? OFFSET ?",
                                           [*params, limit, offset])]


def load_rows(conn: sqlite3.Connection, ids: list[int]) -> list[sqlite3.Row]:
    rows = {r["id"]: r for r in conn.execute(f"SELECT * FROM tracks WHERE id IN ({', '.join('?' * len(ids))})", ids)}
    return [rows[i] for i in ids if i in rows]


# --- fragment tekstu piosenki --------------------------------------------------------

class _Finder:
    """Miejsca członu w tekście po fold. str.find() zamiast samego regexa: kilkanaście razy szybsze na całych tekstach."""

    def __init__(self, t: Term):
        self.first = t.words[0]
        self.rest = re.compile(r"[\W_]+".join(t.words) + (r"[^\W_]*" if t.prefix else r"(?![^\W_])"))

    def spans(self, text: str, start: int = 0) -> Iterator[tuple[int, int]]:
        at = text.find(self.first, start)
        while at >= 0:
            if (at == 0 or not text[at - 1].isalnum()) and (m := self.rest.match(text, at)):
                yield m.span()
            at = text.find(self.first, at + 1)

    def found(self, text: str) -> bool:
        return next(self.spans(text), None) is not None


class Snippets:
    """Fragment dla utworów, w których trafienie jest w tekście. Czyta teksty tylko zwracanych wierszy."""

    def __init__(self, query: Query):
        self.groups = [[t for t in g] for g in query.groups if all(t.words and not t.neg for t in g)]
        terms = [t for g in self.groups for t in g if t.field in (None, LYRICS)]
        self.terms = [_Finder(t) for t in terms]
        self.finders = {id(t): f for t, f in zip(terms, self.terms)}

    def _found_in_meta(self, group: list[Term], meta: list[str]) -> bool:
        return any(t.field != LYRICS and (t.field or any(self.finders[id(t)].found(m) for m in meta)) for t in group)

    def add(self, conn: sqlite3.Connection, rows: list[sqlite3.Row], items: list[dict]) -> None:
        if not self.terms:
            return
        wanted = {}
        for r, item in zip(rows, items):
            if r["has_lyrics"]:
                meta = [fold(x) for x in (r["title"], r["artist"], r["album"], os.path.splitext(os.path.basename(r["path"]))[0], r["genre"])]
                if not all(self._found_in_meta(g, meta) for g in self.groups):
                    wanted[r["id"]] = item
        if not wanted:
            return
        for tid, text in conn.execute(
                f"SELECT track_id, text FROM lyrics WHERE track_id IN ({', '.join('?' * len(wanted))})", list(wanted)):
            if parts := snippet(text, self.terms):
                wanted[tid]["match"] = {"field": LYRICS, "snippet": parts}


def _aligned(text: str) -> tuple[str, range | list[int]]:
    """Tekst po fold i miejsca jego znaków w oryginale („ß” zmienia się w dwa znaki)."""
    folded = fold(text)
    if len(folded) == len(text):
        return folded, range(len(text) + 1)
    parts = [fold(c) for c in text]
    return "".join(parts), [i for i, p in enumerate(parts) for _ in p] + [len(text)]


def snippet(text: str, terms: list[_Finder]) -> list[dict] | None:
    folded, origin = _aligned(text)
    hits = [(at, n) for n, term in enumerate(terms) for at, _ in islice(term.spans(folded), 12)]
    if not hits:
        return None
    # Miejsce, w którym blisko siebie jest najwięcej różnych słów zapytania; przy remisie najwcześniejsze.
    first = max(hits, key=lambda h: (len({n for at, n in hits if h[0] <= at < h[0] + 60}), -h[0]))[0]
    lo = max(0, first - 60)
    words = list(islice(_WORD.finditer(folded, lo), 40))
    if lo and folded[lo - 1].isalnum() and words[0].start() == lo:
        del words[0]  # słowo ucięte w połowie
    at = next(i for i, w in enumerate(words) if w.end() > first)
    begin = max(0, min(at - 4, len(words) - SNIPPET_WORDS))
    chosen = words[begin:begin + SNIPPET_WORDS]
    start, end = chosen[0].start(), chosen[-1].end()

    parts: list[dict] = []

    def add(piece: str, hit: bool = False) -> None:
        piece = re.sub(r"[^\S\n]+", " ", re.sub(r"\s*\n\s*", " / ", piece))
        if piece:
            parts.append({"t": piece, "hit": hit})

    pos = start
    if _WORD.search(folded, 0, start):
        add("… ")
    spans = (span for term in terms for span in takewhile(lambda x: x[0] < end, term.spans(folded, start)))
    for a, b in sorted(spans):
        a, b = max(a, pos), min(b, end)
        if a < b:
            add(text[origin[pos]:origin[a]])
            add(text[origin[a]:origin[b]], True)
            pos = b
    add(text[origin[pos]:origin[end]])
    if _WORD.search(folded, end):
        add(" …")
    return parts


# --- „Czy chodziło Ci o…” ---------------------------------------------------------

_WORD = re.compile(r"\w+")


def suggest(conn: sqlite3.Connection, q: str) -> dict | None:
    """Poprawka literówek w zapytaniu bez wyników: {q, total}. Słownikiem są słowa z tytułów i nazw wykonawców.
    Gdy jakiegoś słowa nie da się poprawić, zostają same znane słowa, a bez nich nie zgadujemy."""
    words = _WORD.findall(q)[:8]
    if not words or any(t.field or t.neg or t.quoted for t in tokenize(q)):
        return None
    known: dict[str, str] = {}  # bez znaków diakrytycznych -> jak w katalogu
    for row in conn.execute("SELECT DISTINCT artist FROM tracks UNION SELECT DISTINCT title FROM tracks"):
        for word in _WORD.findall(row[0]):
            known.setdefault(fold(word), word.lower())
    fixed, sure = [], []
    for word in words:
        key = fold(word)
        if key in known or any(k.startswith(key) for k in known):
            fixed.append(word)
            if len(key) > 2:
                sure.append(word)
            continue
        near = difflib.get_close_matches(key, [k for k in known if abs(len(k) - len(key)) <= 2], n=1, cutoff=0.75) if len(key) > 3 else []
        fixed.append(known[near[0]] if near else None)
    out = fixed if None not in fixed else sure
    if not out or out == words:
        return None
    text = " ".join(out)
    total = Search(parse(text), [], []).total(conn)
    return {"q": text, "total": total} if total else None
