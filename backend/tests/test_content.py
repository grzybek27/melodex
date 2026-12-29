"""Oznaczanie treści: słownik, sprawdzanie w tle, poprawki administratora, wyszukiwarka, prywatność cytatów i migracja."""
from __future__ import annotations

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from melodex import content, content_rules as rules, db, lyrics
from test_accounts import admin, make_user, other, query  # noqa: F401 — fixtures
from test_api import by_title, client, library, tracks  # noqa: F401 — fixtures

URL = "/api/settings/content"
CLEAN = "Idę powoli przez las i liczę wszystkie drzewa\nNad rzeką siedzi czapla, a woda płynie w dół\nWieczorem wrócę do domu i zaparzę herbatę\nJutro znowu pójdę tam gdzie rośnie stary dąb"
RUDE = CLEAN + "\nto wszystko kurwa nie ma sensu\nPolej wódki, mamy czas"
FOREIGN = "Ich gehe langsam durch den Wald und zähle alle Bäume\nAm Fluss sitzt ein Reiher und das Wasser fließt hinunter\nAbends komme ich nach Hause und koche mir einen Tee"


def found(text):
    return set(rules.kinds(text, rules.find(text)))


# --- słownik ------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("o k***a, znowu pada", {"vulgar"}), ("what the f**k", {"vulgar"}), ("kuuurwa", {"vulgar"}), ("S.H.I.T", set()), ("KURWĄ", {"vulgar"}),
    ("k0kaina na stole", {"drugs"}), ("polej wódki", {"alcohol"}), ("nic dwa razy się nie zdarza", set()), ("", set()), ("***", set()), ("5*5*5", set()),
    ("to moja sprawa ** i twoja", set()), ("nie chcę żyć bez ciebie", set()), ("Scunthorpe i dukaty", set()),
    ("here is my heart, take my life", set()), ("i don't want to live alone", set()), ("i don't want to live on my own", set()),   # wyznania miłości
    ("i don't want to live", {"selfharm"}), ("i don't want to live anymore", {"selfharm"}), ("she took her own life", {"selfharm"}), ("i want to end my life", {"selfharm"}),
])
def test_dictionary(text, expected):
    assert found(text) == expected


def test_vague_selfharm_words_do_not_mark_lines():
    text = "to kuzyn śmierci\npustka i ruiny\nzakładam sznur na szyję\nkrew"
    assert [(h.kind, h.line) for h in rules.find(text)] == [("selfharm", 2), ("violence", 3)] and found(text) == {"selfharm"}
    assert len(rules.find("pustka\nblizny\numieram")) == 3       # bez wyraźnego wyrażenia poszlaki liczą się razem


def test_weak_words_need_company():
    weak = [h for h in rules.find("krew") if h.kind == "violence"]
    assert weak and not weak[0].strong and found("krew") == set() and found("krew\n" * 20) == set()   # refren nie robi z jednego słowa trzech


def test_marks_point_at_the_original_text():
    text = "Zażółć gęślą\nEch, kuuurwa mać 😀 i k***a"
    marks = [text.split("\n")[h.line][h.start:h.end] for h in rules.find(text) if h.kind == "vulgar"]
    assert any("kuuurwa" in m for m in marks) and "k***a" in marks


def test_language():
    assert rules.check(CLEAN) == 0 and rules.check(FOREIGN) == -1 and rules.check(FOREIGN + "\nfuck") == rules.BITS["vulgar"]
    assert rules.check("la la la", "de") == -1 and rules.check("la la la", "pl") == rules.check("la la la") == 0


def test_long_and_odd_text_is_fast():
    begun = time.monotonic()
    for text in ("a" * 200_000, "* " * 100_000, "k*" * 100_000, "strzel " * 30_000, "f u c k " * 25_000):
        rules.check(text)
    assert time.monotonic() - begun < 20


# --- usługa i API -------------------------------------------------------------------------------

@pytest.fixture()
def shop(admin):  # noqa: F811
    admin.ids = [t["id"] for t in tracks(admin)["items"]]
    assert len(admin.ids) >= 3
    return admin


def write(c, track_id, text, **kw):
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        lyrics.save(conn, track_id, text, source="manual", **kw)


def work(c) -> int:
    n = 0
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        while c.app.state.content.step(conn):
            n += 1
    return n


def state(c, track_id):
    return c.get(f"/api/tracks/{track_id}").json()["content"]


def test_states(shop):
    a, b, c = shop.ids[:3]
    assert state(shop, a) == {"checked": False, "reason": "no_text"}
    write(shop, a, RUDE); write(shop, b, CLEAN); write(shop, c, FOREIGN)
    assert state(shop, a) == {"checked": False, "reason": "waiting"} and shop.get(URL).json()["waiting"] == 3
    assert work(shop) == 3 and work(shop) == 0
    assert state(shop, a) == {"checked": True, "kinds": ["vulgar", "alcohol"], "source": "auto"}
    assert state(shop, b) == {"checked": True, "kinds": [], "source": "auto"} and state(shop, c) == {"checked": False, "reason": "language"}
    s = shop.get(URL).json()
    assert (s["checked"], s["clean"], s["manual"], s["waiting"], s["language"]) == (2, 1, 0, 0, 1) and s["no_text"] == s["tracks"] - 3
    assert s["found"] == {**dict.fromkeys(rules.KINDS, 0), "vulgar": 1, "alcohol": 1}

    write(shop, a, CLEAN)                                     # stary wynik znika od razu
    assert state(shop, a) == {"checked": False, "reason": "waiting"} and work(shop) == 1 and state(shop, a)["kinds"] == []
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        lyrics.delete(conn, a, source="manual")
    assert state(shop, a) == {"checked": False, "reason": "no_text"}
    write(shop, a, "")                                       # „brak śpiewu” z rozpoznawania
    assert work(shop) == 0 and state(shop, a)["reason"] == "no_text"


def test_new_dictionary_checks_everything_again(shop):
    for i in shop.ids[:2]:
        write(shop, i, RUDE)
    work(shop)
    query(shop, "SELECT 1")
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        conn.execute("UPDATE track_content SET version = ? WHERE track_id = ?", (rules.RULES_VERSION - 1, shop.ids[0]))
    assert state(shop, shop.ids[0])["checked"] and work(shop) == 1      # do tego czasu widać poprzedni wynik
    r = shop.post(URL + "/check")
    assert r.status_code == 202 and r.json()["waiting"] == 2 and r.json()["checked"] == 2 and work(shop) == 2


def test_text_changed_while_checking(shop, monkeypatch):
    a, real = shop.ids[0], rules.check
    write(shop, a, RUDE)

    def slow(text, hint):
        monkeypatch.setattr(rules, "check", real)
        write(shop, a, CLEAN)
        return real(text, hint)
    monkeypatch.setattr(rules, "check", slow)
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        shop.app.state.content.step(conn)
    assert state(shop, a)["reason"] == "waiting" and work(shop) == 1 and state(shop, a)["kinds"] == []


def test_background_thread(shop):
    write(shop, shop.ids[0], RUDE)
    service = content.ContentService(shop.app_settings.db_path)
    service.start()
    try:
        for _ in range(100):
            if state(shop, shop.ids[0])["checked"]:
                break
            time.sleep(0.05)
        assert state(shop, shop.ids[0])["kinds"] == ["vulgar", "alcohol"]
    finally:
        service.stop()


def test_reasons(shop):
    a, url = shop.ids[0], f"/api/tracks/{shop.ids[0]}/content"
    assert shop.get(url).json() == {"checked": False, "reason": "no_text", "automatic": None, "manual": None, "hits": []}
    write(shop, a, RUDE + "\nto wszystko kurwa nie ma sensu"); work(shop)
    r = shop.get(url).json()
    assert r["automatic"]["kinds"] == ["vulgar", "alcohol"] and r["automatic"]["language"] is True and [h["kind"] for h in r["hits"]] == ["vulgar", "alcohol"]
    hit = r["hits"][0]
    assert hit["enough"] and hit["more"] == 0 and len(hit["lines"]) == 1 and hit["lines"][0]["line"] == 5
    (start, end), = hit["lines"][0]["marks"]
    assert hit["lines"][0]["text"][start:end] == "kurwa"
    assert shop.get("/api/tracks/999999/content").status_code == 404


def test_manual_correction_wins_and_survives(shop):
    a, url = shop.ids[0], f"/api/tracks/{shop.ids[0]}/content"
    write(shop, a, RUDE); work(shop)
    r = shop.put(url, json={"kinds": ["selfharm", "sex", "sex"]}).json()
    assert r["kinds"] == ["sex", "selfharm"] and r["source"] == "manual" and r["automatic"]["kinds"] == ["vulgar", "alcohol"]
    assert shop.put(url, json={"kinds": []}).json()["kinds"] == [] and state(shop, a) == {"checked": True, "kinds": [], "source": "manual"}
    shop.post(URL + "/check"); work(shop)
    assert state(shop, a)["source"] == "manual"
    write(shop, a, RUDE + "\nfuck")
    assert state(shop, a) == {"checked": True, "kinds": [], "source": "manual"} and work(shop) == 1 and state(shop, a)["source"] == "manual"
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:      # plik zniknął i wrócił pod tym samym id
        row = dict(conn.execute("SELECT * FROM tracks WHERE id = ?", (a,)).fetchone())
        conn.execute("DELETE FROM tracks WHERE id = ?", (a,))
        row.update(content=None, has_lyrics=0)
        conn.execute(f"INSERT INTO tracks({', '.join(row)}) VALUES({', '.join('?' * len(row))})", list(row.values()))
    assert state(shop, a) == {"checked": True, "kinds": [], "source": "manual"}
    assert shop.put(url, json={"kinds": None}).json()["reason"] == "no_text"
    for bad in ({}, {"kinds": ["nuda"]}, {"kinds": "sex"}, {"kinds": ["sex"] * 21}):
        assert shop.put(url, json=bad).status_code == 422, bad
    assert shop.put("/api/tracks/999999/content", json={"kinds": []}).status_code == 404


def test_manual_correction_without_text(shop):
    a = shop.ids[0]
    shop.put(f"/api/tracks/{a}/content", json={"kinds": ["hate"]})
    assert state(shop, a) == {"checked": True, "kinds": ["hate"], "source": "manual"}
    write(shop, a, CLEAN); work(shop)
    assert state(shop, a)["kinds"] == ["hate"]
    assert shop.put(f"/api/tracks/{a}/content", json={"kinds": None}).json()["kinds"] == []


# --- wyszukiwarka, wyłącznik, dostęp --------------------------------------------------------------

def test_search(shop):
    a, b, c = shop.ids[:3]
    write(shop, a, RUDE); write(shop, b, CLEAN); write(shop, c, FOREIGN)
    work(shop)
    every, rest = set(shop.ids), set(shop.ids) - {a, b}
    for q, want in {"treść:wulgaryzmy": {a}, "tresc:ALKOHOL": {a}, "content:vulgar": {a}, "treść:seks": set(), "treść:bez-wulgaryzmów": {b}, "treść:bez-seks": {a, b},
                    "treść:czysta": {b}, "treść:sprawdzona": {a, b}, "treść:niesprawdzona": rest, "-treść:wulgaryzmy": every - {a}, "-treść:sprawdzona": rest,
                    "treść:czysta LUB treść:alkohol": {a, b}}.items():
        r = tracks(shop, q=q)
        assert {t["id"] for t in r["items"]} == want and r["query"]["notes"] == [], q
    r = tracks(shop, q="treść:nuda")
    assert "bez-wulgaryzmów" in r["query"]["notes"][0]


def test_switch_and_listeners(shop):
    a, ola = shop.ids[0], make_user(shop)
    write(shop, a, RUDE); work(shop)
    assert "content" in ola.get("/api/auth/me").json()["features"] and state(ola, a)["kinds"] == ["vulgar", "alcohol"]
    for r in (ola.get(f"/api/tracks/{a}/content"), ola.put(f"/api/tracks/{a}/content", json={"kinds": []}), ola.get(URL), ola.post(URL + "/check")):
        assert r.status_code in (401, 403) and "kurwa" not in r.text
    assert "kurwa" not in ola.get(f"/api/tracks/{a}").text + ola.get("/api/tracks", params={"q": "treść:wulgaryzmy"}).text

    assert shop.put("/api/settings/processing", json={"features": {"content": False}}).json()["features"]["content"] is False
    assert "content" not in ola.get("/api/auth/me").json()["features"] and "content" in shop.get("/api/auth/me").json()["features"]
    assert "content" not in ola.get(f"/api/tracks/{a}").json() and "content" not in tracks(ola)["items"][0]
    r = tracks(ola, q="treść:wulgaryzmy")
    assert r["total"] == len(shop.ids) and "wyłączone" in r["query"]["notes"][0]
    assert tracks(shop, q="treść:wulgaryzmy")["total"] == 1 and shop.get(f"/api/tracks/{a}/content").json()["kinds"] == ["vulgar", "alcohol"]
    write(shop, shop.ids[1], RUDE)
    assert work(shop) == 1                                   # w tle sprawdza się dalej


# --- własny słownik -------------------------------------------------------------------------------

WORDS = URL + "/words"


@pytest.fixture(autouse=True)
def builtin_only():
    """Słownik jest wspólny dla procesu, więc nie może przejść do następnego testu."""
    rules.use([], [])
    yield
    rules.use([], [])


def own(mute=(), skip=()):
    rules.use([(rules.entry(w), k) for w, k in mute], [rules.entry(w) for w in skip])


def test_own_words_in_the_dictionary():
    own([("Bimb*", "alcohol"), ("zły  Duch", "hate")])
    text = "Mamy BIMBRU trochę\nto jest zły duch, bimber"
    marks = [(h.kind, text.split("\n")[h.line][h.start:h.end], h.strong) for h in rules.find(text)]
    assert sorted(marks) == [("alcohol", "BIMBRU", True), ("alcohol", "bimber", True), ("hate", "zły duch", True)] and found(text) == {"alcohol", "hate"}
    assert found("zły duchowny") == set() and found("nic") == set()                          # całe słowa, gdy nie ma gwiazdki
    own([("krew", "violence")])
    assert found("krew") == {"violence"}                                                    # słabe słowo słownika staje się mocne


def test_skipped_words_silence_only_themselves():
    text = "polej wódki\nto wszystko kurwa nie ma sensu"
    assert found(text) == {"alcohol", "vulgar"}
    own(skip=["wodki"])
    assert found(text) == {"vulgar"}
    own(skip=["kurw*"])
    assert found(text) == {"alcohol"} and found("o k***a") == {"vulgar"}
    own([("kurwa", "vulgar")], ["wszystko kurwa"])
    assert found(text) == {"alcohol", "vulgar"}                                             # dopisane przez administratora wygrywa


def test_own_words_have_a_stable_number():
    numbers = []
    for mute, skip in ((), ()), ([("a b", "sex"), ("xy", "vulgar")], ["qw"]), ([("xy", "vulgar"), ("a b", "sex")], ["qw"]), ([("xy", "sex"), ("a b", "sex")], ["qw"]):
        own(mute, skip)
        numbers.append(rules.revision())
    assert numbers[0] == 0 and numbers[1] == numbers[2] != numbers[3]


@pytest.mark.parametrize("bad", ["*", "ab*", "a", "k*rwa", "a|b", "(x)", "żółw_2", "слово", "!!!"])
def test_bad_entries(shop, bad):
    r = shop.put(WORDS, json={"mute": [{"text": bad, "kind": "vulgar"}], "skip": []})
    assert r.status_code == 422 and isinstance(r.json()["detail"], str) and shop.get(WORDS).json() == {"mute": [], "skip": []}
    assert shop.get(WORDS + "/where", params={"text": bad}).status_code == 422


def test_saving_checks_the_library_again(shop):
    a, b = shop.ids[:2]
    write(shop, a, RUDE); write(shop, b, CLEAN); work(shop)
    body = {"mute": [{"text": " Czapla ", "kind": "hate"}, {"text": "czapla", "kind": "violence"}], "skip": ["wódk*"]}
    r = shop.put(WORDS, json=body)
    assert r.json() == {"mute": [{"text": "czapla", "kind": "violence"}], "skip": ["wódk*"]} == shop.get(WORDS).json()      # powtórzenie: liczy się ostatnie
    assert shop.get(URL).json()["waiting"] == 2 and work(shop) == 2
    assert state(shop, a)["kinds"] == ["vulgar", "violence"] and state(shop, b)["kinds"] == ["violence"]
    assert shop.put(WORDS, json=r.json()).status_code == 200 and shop.get(URL).json()["waiting"] == 0      # bez zmian niczego nie sprawdza
    r = shop.put(WORDS, json={"mute": [{"text": "czapla", "kind": "hate"}], "skip": ["CZAPLA"]})
    assert r.status_code == 422 and "obu listach" in r.json()["detail"] and state(shop, b)["kinds"] == ["violence"]
    now = rules.revision()
    rules.use([], [])
    from melodex.main import create_app
    create_app(shop.app_settings, background=False)
    assert rules.revision() == now != 0                                                     # po restarcie ten sam słownik
    shop.put(WORDS, json={"mute": [], "skip": []}); work(shop)
    assert state(shop, a)["kinds"] == ["vulgar", "alcohol"] and state(shop, b)["kinds"] == [] and rules.revision() == 0


def test_change_during_a_check_is_not_lost(shop, monkeypatch):
    a, C = shop.ids[0], shop.app.state.content
    write(shop, a, CLEAN)
    check = rules.check

    def slow(text, hint=None):
        out = check(text, hint)
        monkeypatch.setattr(rules, "check", check)
        assert shop.put(WORDS, json={"mute": [{"text": "czapla", "kind": "hate"}], "skip": []}).status_code == 200
        return out

    monkeypatch.setattr(rules, "check", slow)
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        assert C.step(conn)
    work(shop)
    assert state(shop, a)["kinds"] == ["hate"]


def test_where_a_word_is(shop):
    a, b = shop.ids[:2]
    write(shop, a, RUDE + "\nkoniec\nmusi być"); write(shop, b, CLEAN)
    where = lambda text: shop.get(WORDS + "/where", params={"text": text}).json()  # noqa: E731
    r = where("CZAPL*")
    assert r["tracks"] == 2 and [s["line"] for s in r["samples"]] == ["Nad rzeką siedzi czapla, a woda płynie w dół"] and r["samples"][0]["track_id"] in (a, b)
    assert where("koniec musi") == {"tracks": 0, "samples": []} == where("czap")              # wyrażenie na dwie linijki się nie liczy


# --- migracja -----------------------------------------------------------------------------------

@pytest.mark.parametrize("version", [14, 13])
def test_migration(shop, version):
    path, a = shop.app_settings.db_path, shop.ids[0]
    write(shop, a, RUDE)
    dump = lambda conn: [conn.execute(f"SELECT {cols} FROM {t} ORDER BY 1").fetchall() for t, cols in  # noqa: E731
                         (("tracks", "id, path, title, plays, has_lyrics"), ("lyrics", "*"), ("users", "id, email"))]
    with db.closing(sqlite3.connect(path)) as conn:
        conn.executescript("DROP TRIGGER tr_content_changed; DROP TRIGGER tr_content_deleted; DROP TRIGGER tr_content_back; DROP TABLE track_content; DROP TABLE content_manual;"
                           "ALTER TABLE tracks DROP COLUMN content;" + ("DROP TABLE track_edits; ALTER TABLE tracks DROP COLUMN cover_edit;" if version == 13 else "")
                           + f"PRAGMA user_version = {version};")
        before = dump(conn)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda _: db.init(path), range(3)))
    with db.closing(sqlite3.connect(path)) as conn:
        assert dump(conn) == before and conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION >= 15
    assert state(shop, a) == {"checked": False, "reason": "waiting"} and work(shop) == 1 and state(shop, a)["kinds"] == ["vulgar", "alcohol"]
    db.init(path)
    assert state(shop, a)["checked"]
