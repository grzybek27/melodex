"""Oznaczanie kontrowersyjnych treści: sprawdza teksty z tabeli `lyrics` w tle, lokalnie. Zasady i słownik: content_rules.py.

Do sprawdzenia jest każdy utwór z tekstem, który nie ma wyniku tej wersji słownika, więc po restarcie praca idzie dalej sama.
Zmianę tekstu widzi wyzwalacz w db.py. Wynik jest automatyczny i niepewny; poprawka administratora ma pierwszeństwo i nic jej nie kasuje.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path

from . import content_rules as rules, db
from .scanner import utcnow

log = logging.getLogger(__name__)

OWN = "content_words"   # ustawienie: {"mute": [{"text", "kind"}], "skip": ["…"]}, wpisy tak, jak podał je administrator
OWN_MAX = 300            # wpisów na każdej z dwóch list
SAMPLES = 5
POLL = 30.0              # tak często pytamy, czy przybyły teksty
REST = 2                 # przerwa po utworze: krotność czasu pracy, czyli najwyżej 1/3 rdzenia
QUOTES = 8               # tyle linijek na rodzaj widzi administrator

_PENDING = ("FROM tracks t JOIN lyrics l ON l.track_id = t.id LEFT JOIN track_content c ON c.track_id = t.id "
            f"WHERE t.has_lyrics = 1 AND (c.track_id IS NULL OR c.version <> {rules.RULES_VERSION})")


def names(mask: int) -> list[str]:
    return [kind for kind, bit in rules.BITS.items() if mask & bit]


def mask(kinds: list[str]) -> int:
    return sum(rules.BITS[k] for k in set(kinds))


def public(r: sqlite3.Row) -> dict:
    """Stan dla słuchaczy, bez cytatów. `reason`: czemu nie sprawdzono (no_text | waiting | language)."""
    value = r["content"]
    if value is None or value < 0:
        return {"checked": False, "reason": "no_text" if not r["has_lyrics"] else "waiting" if value is None else "language"}
    return {"checked": True, "kinds": names(value), "source": "manual" if value & rules.MANUAL else "auto"}


def describe(conn: sqlite3.Connection, track_id: int) -> dict | None:
    """Dla administratora: stan, wynik automatyczny obok poprawki i linijki, z których wynika."""
    track = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
    if track is None:
        return None
    auto = conn.execute("SELECT * FROM track_content WHERE track_id = ?", (track_id,)).fetchone()
    manual = conn.execute("SELECT * FROM content_manual WHERE track_id = ?", (track_id,)).fetchone()
    row = conn.execute("SELECT text FROM lyrics WHERE track_id = ?", (track_id,)).fetchone()
    return {**public(track), "automatic": auto and {"kinds": names(auto["found"]) if auto["found"] > 0 else [], "language": auto["found"] >= 0, "at": auto["at"]},
            "manual": manual and {"kinds": names(manual["kinds"]), "at": manual["at"]}, "hits": quotes(row["text"]) if row else []}


def quotes(text: str) -> list[dict]:
    """[{kind, enough, lines: [{line, text, marks: [[od, do]]}], more}] według rodzaju; powtórzona linijka (refren) raz."""
    hits, lines, out = rules.find(text), text.split("\n"), []
    decided = rules.kinds(text, hits)
    for kind in rules.KINDS:
        mine = [h for h in hits if h.kind == kind]
        if kind in decided and any(h.strong for h in mine):
            mine = [h for h in mine if h.strong]
        found: dict[str, dict] = {}
        for h in mine:
            item = found.setdefault(lines[h.line], {"line": h.line + 1, "text": lines[h.line], "marks": []})
            if item["line"] == h.line + 1:
                item["marks"].append([h.start, h.end])
        if found:
            for item in found.values():
                item["marks"].sort()
            out.append({"kind": kind, "enough": kind in decided, "lines": list(found.values())[:QUOTES], "more": max(0, len(found) - QUOTES)})
    return out


def set_manual(conn: sqlite3.Connection, track_id: int, kinds: list[str] | None) -> bool:
    """Poprawka administratora; None przywraca wynik automatyczny. False: nie ma takiego utworu."""
    with db.transaction(conn):
        if conn.execute("SELECT 1 FROM tracks WHERE id = ?", (track_id,)).fetchone() is None:
            return False
        if kinds is None:
            conn.execute("DELETE FROM content_manual WHERE track_id = ?", (track_id,))
        else:
            conn.execute("INSERT OR REPLACE INTO content_manual(track_id, kinds, at) VALUES(?, ?, ?)", (track_id, mask(kinds), utcnow()))
        _apply(conn, track_id)
    return True


def _apply(conn: sqlite3.Connection, track_id: int) -> None:
    conn.execute(f"UPDATE main.tracks SET content = COALESCE((SELECT kinds | {rules.MANUAL} FROM content_manual WHERE track_id = tracks.id), "
                 "(SELECT found FROM track_content WHERE track_id = tracks.id)) WHERE id = ?", (track_id,))


def own_words(conn: sqlite3.Connection) -> dict:
    return {"mute": [], "skip": [], **db.get_setting(conn, OWN, {})}


def _use(words: dict) -> None:
    rules.use([(rules.entry(w["text"]), w["kind"]) for w in words["mute"]], [rules.entry(w) for w in words["skip"]])


def checked_words(words: dict) -> dict:
    """Bez powtórzeń i zbędnych spacji. ValueError, gdy wpis jest zły albo to samo słowo jest na obu listach."""
    mute, skip = {}, {}
    for w in words["mute"]:
        mute[rules.entry(w["text"])] = {"text": " ".join(w["text"].split()), "kind": w["kind"]}
    for w in words["skip"]:
        key = rules.entry(w)
        if key in mute:
            raise ValueError(f"„{mute[key]['text']}” jest na obu listach")
        skip[key] = " ".join(w.split())
    order = lambda text: rules.fold(text)  # noqa: E731
    return {"mute": sorted(mute.values(), key=lambda w: order(w["text"])), "skip": sorted(skip.values(), key=order)}


def where(conn: sqlite3.Connection, word: str) -> dict:
    """W ilu utworach jest to słowo i kilka linijek na przykład, zanim administrator je doda. Bez liter udających cyfry."""
    pattern, tracks, samples = rules.pattern(word), 0, {}
    for row in conn.execute("SELECT t.id, t.title, t.artist, l.text FROM lyrics l JOIN tracks t ON t.id = l.track_id ORDER BY t.plays DESC, t.id"):
        # Najpierw cały tekst, bo to szybkie; wyrażenie rozbite na dwie linijki się nie liczy.
        line = next((x.strip() for x in row["text"].split("\n") if pattern.search(rules.fold(x))), None) if pattern.search(rules.fold(row["text"])) else None
        if line is None:
            continue
        tracks += 1
        if len(samples) < SAMPLES:
            samples.setdefault(line, {"track_id": row["id"], "title": row["title"], "artist": row["artist"], "line": line})
    return {"tracks": tracks, "samples": list(samples.values())}


class ContentService:
    """Jeden wątek, jeden utwór naraz."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._wake, self._stop = threading.Event(), threading.Event()
        self._saving = threading.Lock()

    def load(self) -> None:
        """Własny słownik z bazy, raz przy starcie."""
        try:
            with db.closing(db.connect(self.db_path)) as conn:
                _use(own_words(conn))
        except (KeyError, TypeError, ValueError):       # np. kopia bazy z nowszej wersji
            log.exception("Nie udało się wczytać własnego słownika")
            rules.use([], [])

    def save_words(self, conn: sqlite3.Connection, words: dict) -> dict:
        """Zapisuje cały słownik i sprawdza bibliotekę od nowa. ValueError z powodem dla ludzi."""
        words = checked_words(words)
        with self._saving:
            before = own_words(conn)
            if words != before:
                _use(words)         # przed zapisem: utwór sprawdzany w tej chwili nie zapisze już wyniku starego słownika
                try:
                    with db.transaction(conn):
                        db.set_setting(conn, OWN, words)
                        conn.execute("UPDATE track_content SET version = 0")
                except BaseException:
                    _use(before)
                    raise
                self._wake.set()
        return words

    def start(self) -> None:
        threading.Thread(target=self._loop, name="melodex-content", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def again(self, conn: sqlite3.Connection) -> None:
        """Cała biblioteka od nowa. Dotychczasowe wyniki obowiązują, dopóki nie zastąpią ich nowe."""
        conn.execute("UPDATE track_content SET version = 0")
        self._wake.set()

    def step(self, conn: sqlite3.Connection) -> bool:
        """Sprawdza jeden utwór; False, gdy nie ma nic do zrobienia."""
        row = conn.execute(f"SELECT t.id, l.text, l.language {_PENDING} LIMIT 1").fetchone()
        if row is None:
            return False
        own = rules.revision()
        found = rules.check(row["text"], row["language"])
        with db.transaction(conn):
            if rules.revision() != own:     # słownik zmienił się w trakcie
                return True
            # Tekst mógł się zmienić w trakcie: wtedy utwór zostaje w kolejce.
            saved = conn.execute("INSERT OR REPLACE INTO track_content(track_id, version, found, at) SELECT track_id, ?, ?, ? FROM lyrics WHERE track_id = ? AND text = ?",
                                 (rules.RULES_VERSION, found, utcnow(), row["id"], row["text"])).rowcount
            if saved:
                _apply(conn, row["id"])
        return True

    def summary(self, conn: sqlite3.Connection) -> dict:
        one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
        bits = ", ".join(f"COALESCE(SUM(content & {bit} <> 0), 0)" for bit in rules.BITS.values())
        found = conn.execute(f"SELECT COUNT(*), COALESCE(SUM(content & {rules.ALL} = 0), 0), COALESCE(SUM(content >= {rules.MANUAL}), 0), {bits} "
                             "FROM tracks WHERE content >= 0").fetchone()
        return {"tracks": one("SELECT COUNT(*) FROM tracks"), "checked": found[0], "clean": found[1], "manual": found[2],
                "found": dict(zip(rules.KINDS, found[3:])), "waiting": one(f"SELECT COUNT(*) {_PENDING}"),
                "no_text": one("SELECT COUNT(*) FROM tracks WHERE content IS NULL AND has_lyrics = 0"),
                "language": one("SELECT COUNT(*) FROM tracks WHERE content = -1")}

    def _loop(self) -> None:
        while not self._stop.is_set():
            wait = POLL
            try:
                with db.closing(db.connect(self.db_path)) as conn:
                    while not self._stop.is_set():
                        begun = time.monotonic()
                        if not self.step(conn):
                            break
                        self._stop.wait(REST * (time.monotonic() - begun))
            except sqlite3.Error as exc:  # np. zajęta baza
                log.warning("Oznaczanie treści przerwane: %s", exc)
            except Exception:
                log.exception("Oznaczanie treści: błąd pętli")
                wait = 10 * POLL
            self._wake.wait(wait)
            self._wake.clear()
