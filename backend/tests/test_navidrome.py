"""Gatunki z Navidrome: połączenie, pobieranie, dopasowanie i powrót do gatunków z plików. Serwer to atrapa HTTP."""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest

from melodex import cli, db, matching, navidrome
from test_accounts import admin, make_user, other, query  # noqa: F401 — fixtures
from test_api import by_title, client, library, sine, tracks  # noqa: F401 — fixtures

URL = "/api/settings/navidrome"
SECRET = "Bardzo-Tajne-Ślimaki"
STATE = {"syncing", "processed", "total", "genres", "matched", "tracks", "similar", "last_sync", "error"}


class Fake:
    """Navidrome z listą utworów; `broken` podmienia odpowiedź: (endpoint, numer zapytania) -> bajty, status albo funkcja."""

    def __init__(self):
        self.songs, self.password, self.calls, self.lines, self.broken, self.page_limit = [], SECRET, [], [], None, 500
        self.sonic = None  # {id: [(id, podobieństwo)]}: Navidrome z wtyczką AudioMuse-AI
        self.paths = {}    # {(początek, koniec): [id]}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                q = {k: v[0] for k, v in parse_qs(body, keep_blank_values=True).items()}
                fake.lines.append(self.path)
                endpoint = self.path.rsplit("/", 1)[1]
                fake.calls.append((endpoint, q))
                status, headers, data = 200, {}, None
                if fake.broken and (custom := fake.broken(endpoint, q)) is not None:
                    status, headers, data = custom
                if callable(data):
                    return data(self)
                if data is None:
                    data = json.dumps({"subsonic-response": fake.answer(endpoint, q)}).encode()
                self.send_response(status)
                for k, v in {**headers, "Content-Length": str(len(data))}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def answer(self, endpoint, q):
        ok = {"status": "ok", "version": "1.16.1", "type": "navidrome"}
        if q["u"] != "ola" or q["t"] != hashlib.md5((self.password + q["s"]).encode()).hexdigest():
            return {**ok, "status": "failed", "error": {"code": 40, "message": f"Wrong username or password {q['u']}"}}
        if endpoint == "getScanStatus":
            return {**ok, "scanStatus": {"scanning": False, "count": len(self.songs)}}
        if endpoint == "search3":
            at = int(q["songOffset"])
            return {**ok, "searchResult3": {"song": self.songs[at:at + min(int(q["songCount"]), self.page_limit)]} if self.songs[at:] else {}}
        if endpoint == "getOpenSubsonicExtensions":
            return {**ok, "openSubsonicExtensions": [{"name": "formPost", "versions": [1]}] + [{"name": "sonicSimilarity", "versions": [1]}] * (self.sonic is not None)}
        if endpoint == "getSonicSimilarTracks":
            if q["id"] not in (self.sonic or {}):
                return {**ok, "status": "failed", "error": {"code": 0, "message": "brak analizy"}}
            return {**ok, "sonicMatch": [{"entry": {"id": i}, "similarity": s} for i, s in self.sonic[q["id"]]]}
        if endpoint == "findSonicPath":
            way = self.paths.get((q["startSongId"], q["endSongId"]))
            if way is None:
                return {**ok, "status": "failed", "error": {"code": 0, "message": "brak analizy"}}
            return {**ok, "sonicMatch": [{"entry": {"id": i}, "similarity": -1} for i in way[:int(q["count"])]]}
        return ok


@pytest.fixture()
def nav():
    fake = Fake()
    yield fake
    fake.http.shutdown()
    fake.http.server_close()


def song(n, artist, title, genre=None, **more):
    return {"id": f"s{n}", "artist": artist, "title": title, "path": f"{artist}/Album/01 - {title}.mp3", "size": 1, "duration": 1,
            **({"genre": genre} if genre else {}), **more}


def connect(c, nav, **changes):
    return c.put(URL, json={"url": nav.url, "username": "ola", "password": SECRET, **changes})


def wait(c):
    for _ in range(400):
        out = c.get(URL).json()
        if not out["state"]["syncing"]:
            return out
        time.sleep(0.02)
    raise AssertionError("pobieranie nie skończyło się")


def sync(c):
    assert c.post(URL + "/sync").status_code == 200
    return wait(c)["state"]


def genre(c, title):
    return by_title(c, title)["genre"]


@pytest.fixture()
def linked(admin, nav):
    nav.songs = [song(1, "Basshunter", "Boten Anna", "Eurodance"), song(2, "Peja, Słoń", "Życie Nie Rozpieszcza", "Rap"), song(3, "Obcy", "Nieznany", "Jazz")]
    r = connect(admin, nav)
    assert r.status_code == 200, r.text
    wait(admin)
    return admin


# --- cały przebieg -----------------------------------------------------------------------

def test_connect_use_and_disconnect(admin, nav, linked):
    out = admin.get(URL).json()
    assert set(out) == {"url", "username", "has_password", "state"} and set(out["state"]) == STATE
    assert (out["url"], out["username"], out["has_password"]) == (nav.url, "ola", True)
    st = out["state"]
    assert (st["processed"], st["total"], st["genres"], st["matched"], st["tracks"], st["error"]) == (3, 3, 2, 2, 4, None) and st["last_sync"]
    # Wszystko widzi gatunek obowiązujący: katalog, filtry, lista gatunków, statystyki i wyszukiwarka.
    assert genre(admin, "Życie Nie Rozpieszcza") == "Rap" and genre(admin, "Boten Anna") == "Eurodance"
    assert tracks(admin, genre="Rap")["total"] == 1 and tracks(admin, genre="Hip-Hop")["total"] == 0
    assert tracks(admin, category="genre:Eurodance")["total"] == 1
    assert {g["name"] for g in admin.get("/api/genres").json()["items"]} == {"Rap", "Eurodance"}
    stats = admin.get("/api/stats").json()
    assert stats["genres"] == 2 and {g["name"] for g in stats["top_genres"]} == {"Rap", "Eurodance"}
    assert tracks(admin, q="gatunek:rap")["total"] == 1 and tracks(admin, q="eurodance")["total"] == 1 and tracks(admin, q="gatunek:hip-hop")["total"] == 0

    r = admin.delete(URL)
    assert r.status_code == 200 and (r.json()["url"], r.json()["username"], r.json()["has_password"]) == (None, None, False)
    assert {k: v for k, v in r.json()["state"].items() if k != "tracks"} == \
        {"syncing": False, "processed": 0, "total": 0, "genres": 0, "matched": 0, "similar": None, "last_sync": None, "error": None}
    assert genre(admin, "Życie Nie Rozpieszcza") == "Hip-Hop" and genre(admin, "Boten Anna") is None
    assert tracks(admin, q="gatunek:hip-hop")["total"] == 1 and tracks(admin, q="eurodance")["total"] == 0
    assert not query(admin, "SELECT 1 FROM settings WHERE key LIKE 'navidrome%'") and admin.post(URL + "/sync").status_code == 409


def test_scan_keeps_navidrome_genre_and_remembers_the_file(linked, nav):
    """Zmieniony plik: obowiązuje dalej Navidrome, ale nowy gatunek z pliku jest zapamiętany."""
    peja = linked.app_settings.default_music_dir / "peja.mp3"
    nav.broken = lambda *a: (503, {}, b"")  # pobieranie po skanie się nie uda, więc widać sam wynik skanu
    sine(peja, 2, extra=("-metadata", "title=Życie Nie Rozpieszcza", "-metadata", "artist=Peja, Słoń", "-metadata", "genre=Polski Rap"))
    linked.app.state.scanner.scan_blocking()
    assert wait(linked)["state"]["error"] and linked.app.state.scanner.state.updated == 1
    assert genre(linked, "Życie Nie Rozpieszcza") == "Rap" and tracks(linked, q="gatunek:rap")["total"] == 1
    linked.delete(URL)
    assert genre(linked, "Życie Nie Rozpieszcza") == "Polski Rap" and tracks(linked, q='gatunek:"polski rap"')["total"] == 1


def test_sync_after_scan_covers_new_and_moved_files(linked, nav):
    folder = linked.app_settings.default_music_dir
    (folder / "nowe").mkdir()
    (folder / "peja.mp3").rename(folder / "nowe" / "peja.mp3")
    sine(folder / "ABBA - Waterloo.mp3", 1)
    nav.songs.append(song(4, "ABBA", "Waterloo", "Pop"))
    linked.app.state.scanner.scan_blocking()
    wait(linked)
    assert genre(linked, "Waterloo") == "Pop" and genre(linked, "Życie Nie Rozpieszcza") == "Rap"


def test_genre_removed_in_navidrome_returns_to_file(linked, nav):
    nav.songs = [song(1, "Basshunter", "Boten Anna", "Trance")]
    assert sync(linked)["matched"] == 1
    assert genre(linked, "Boten Anna") == "Trance" and genre(linked, "Życie Nie Rozpieszcza") == "Hip-Hop"
    nav.songs = [song(2, "Peja, Słoń", "Życie Nie Rozpieszcza", "Other")]  # nazwa bez treści nie zastępuje gatunku z pliku
    assert sync(linked)["matched"] == 0 and genre(linked, "Życie Nie Rozpieszcza") == "Hip-Hop"


# --- pobieranie --------------------------------------------------------------------------

@pytest.mark.parametrize("page_limit", [500, 100])
def test_pages(admin, nav, page_limit):
    """Także serwer, który oddaje mniejsze strony, niż prosiliśmy."""
    nav.page_limit = page_limit
    nav.songs = [song(n, "Ktoś", f"Utwór {n}", "Rock") for n in range(1203)] + [song(9999, "Basshunter", "Boten Anna", "Dance")]
    connect(admin, nav)
    st = wait(admin)["state"]
    assert (st["processed"], st["total"], st["matched"]) == (1204, 1204, 1) and genre(admin, "Boten Anna") == "Dance"
    assert all(q["u"] == "ola" and "p" not in q and q["f"] == "json" for _, q in nav.calls)


def fail_second_page(answer):
    return lambda endpoint, q: answer if endpoint == "search3" and q["songOffset"] != "0" else None


def slow(handler):
    handler.wfile.write(b"HTTP/1.0 200 OK\r\n\r\n")
    for _ in range(200):
        try:
            handler.wfile.write(b" ")
            handler.wfile.flush()
        except OSError:
            return
        time.sleep(0.05)


@pytest.mark.parametrize("answer", [
    (500, {}, b"x"), (200, {}, b"<html>"), (200, {}, b'{"subsonic-response": []}'), (200, {}, b"[" * 100_000), (302, {"Location": "/x"}, b""),
    (200, {}, b'{"subsonic-response":{"status":"failed","error":{"code":"x","message":"tajne"}}}'), (200, {}, lambda h: None), (200, {}, slow),
    (200, {}, b" " * 200_000),
], ids=["500", "html", "ksztalt", "zagniezdzenie", "przekierowanie", "blad", "rozlaczenie", "powolny", "za-duza"])
def test_partial_failure_changes_nothing(linked, nav, answer, monkeypatch):
    monkeypatch.setattr(navidrome, "REQUEST_SECONDS", 0.5)
    monkeypatch.setattr(navidrome, "MAX_RESPONSE", 150_000)
    before, last = tracks(linked)["items"], linked.get(URL).json()["state"]["last_sync"]
    nav.songs = [song(1, "Basshunter", "Boten Anna", "Zupełnie inny")] + [song(n, "X", str(n)) for n in range(2, 700)]
    nav.broken = fail_second_page(answer)
    started = time.monotonic()
    st = sync(linked)
    assert time.monotonic() - started < 5 and st["error"] and "tajne" not in st["error"] and st["last_sync"] == last
    assert tracks(linked)["items"] == before
    nav.broken = None
    st = sync(linked)
    assert st["error"] is None and genre(linked, "Boten Anna") == "Zupełnie inny"


def test_empty_library_changes_nothing(linked, nav):
    nav.songs = []
    assert "żadnych utworów" in sync(linked)["error"] and genre(linked, "Boten Anna") == "Eurodance"


def test_strange_values_are_harmless(admin, nav):
    odd = [None, 5, [], {"id": 1}, {"id": "a", "title": ["x"], "genre": {"a": 1}, "genres": [None, {"name": 5}], "size": "x", "duration": True, "path": 7},
           {"id": "b", "artist": "Basshunter", "title": "Boten Anna", "size": float("nan"), "duration": float("inf"), "genre": "\u202eRock"},
           {"id": "c", "artist": "Peja, Słoń", "title": "Życie Nie Rozpieszcza", "genre": "Unknown", "genres": [{"name": "Unknown"}, {"name": " Rap  Polski "}]}]
    nav.songs = odd
    connect(admin, nav)
    st = wait(admin)["state"]
    assert st["error"] is None and genre(admin, "Boten Anna") is None and genre(admin, "Życie Nie Rozpieszcza") == "Rap Polski"


def test_server_stays_responsive_while_syncing(linked, nav):
    """Navidrome nie odpowiada: katalog i zapisy działają, a stan mówi, że pobieranie trwa."""
    gate = threading.Event()
    nav.broken = lambda endpoint, q: gate.wait(10) and None
    t = by_title(linked, "Boten Anna")
    try:
        assert linked.post(URL + "/sync").json()["state"]["syncing"] is True
        started = time.monotonic()
        assert linked.post(f"/api/tracks/{t['id']}/play").status_code == 204 and tracks(linked)["total"] == 4
        assert linked.post(URL + "/sync").status_code == 200 and time.monotonic() - started < 2  # drugie kliknięcie niczego nie dokłada
        assert linked.delete(URL).json()["state"]["syncing"] is False and genre(linked, "Boten Anna") is None
    finally:
        gate.set()
    service = linked.app.state.navidrome
    for _ in range(200):
        if not service._running:
            break
        time.sleep(0.02)
    assert genre(linked, "Boten Anna") is None and not query(linked, "SELECT 1 FROM settings WHERE key LIKE 'navidrome%'")  # spóźniony wynik przepadł


def test_interrupted_disconnect_is_finished_after_scan(linked):
    with db.closing(db.connect(linked.app_settings.db_path)) as conn:
        conn.execute("DELETE FROM settings WHERE key = 'navidrome'")
    linked.app.state.scanner.scan_blocking()
    wait(linked)
    for _ in range(200):
        if genre(linked, "Boten Anna") is None:
            break
        time.sleep(0.02)
    assert genre(linked, "Boten Anna") is None and genre(linked, "Życie Nie Rozpieszcza") == "Hip-Hop"


def test_cli_scan_syncs_too(linked, nav, monkeypatch, capsys):
    nav.songs = [song(1, "Basshunter", "Boten Anna", "Z konsoli")]
    monkeypatch.setattr(cli, "load_settings", lambda: linked.app_settings)
    assert cli.main(["scan"]) == 0 and genre(linked, "Boten Anna") == "Z konsoli"
    nav.password = "inne"
    assert cli.main(["scan"]) == 0 and "odrzucił" in capsys.readouterr().err


# --- połączenie i hasło ------------------------------------------------------------------

def test_only_admin(admin, nav, linked):
    for c, code in ((other(admin), 401), (make_user(admin), 403)):
        for method, path in (("GET", URL), ("PUT", URL), ("DELETE", URL), ("POST", URL + "/sync")):
            assert c.request(method, path, json={}).status_code == code


def test_refused_connection_saves_nothing(admin, nav):
    for changes in ({"password": "złe"}, {"username": "ktoś"}, {"username": ""}, {"url": ""}, {"url": "ftp://x"}, {"url": "file:///etc/passwd"}, {"url": nav.url + "?a=1"},
                    {"url": nav.url.replace("//", "//ola:haslo@")}, {"url": "http://"}, {"url": "http://a b"}, {"url": "http://x:99999"}, {"url": "http://x\r\nHost: y"},
                    {"url": 5}, {"password": 5}, {"password": None}, {"password": "x" * 513}, {"url": "http://127.0.0.1:1"}):
        r = connect(admin, nav, **changes)
        assert r.status_code == 422 and isinstance(r.json()["detail"], str), changes
        assert SECRET not in r.text and admin.get(URL).json()["url"] is None
    assert admin.put(URL, json=[SECRET]).status_code == 422 and SECRET not in admin.put(URL, json=[SECRET]).text


def test_saved_password_only_for_the_same_server(linked, nav):
    evil = Fake()
    try:
        for changes in ({"url": evil.url}, {"username": "inna"}):
            for body in ({"url": nav.url, "username": "ola", **changes}, {"url": nav.url, "username": "ola", "password": "", **changes}):
                assert linked.put(URL, json=body).status_code == 422
        assert evil.calls == []
        assert linked.put(URL, json={"url": nav.url + "/", "username": " ola "}).status_code == 200  # ten sam adres i konto
        wait(linked)
        nav.password = "zmienione"
        assert linked.put(URL, json={"url": nav.url, "username": "ola"}).status_code == 422 and linked.get(URL).json()["has_password"] is True
    finally:
        evil.http.shutdown()
        evil.http.server_close()


def test_redirect_never_carries_credentials(admin, nav):
    evil = Fake()
    try:
        for status in (301, 302, 307, 308):
            nav.broken = lambda *a: (status, {"Location": evil.url + "/rest/ping"}, b"")  # noqa: B023 — użyte od razu
            r = connect(admin, nav)
            assert r.status_code == 422 and "przekierowuje" in r.json()["detail"] and evil.url not in r.text
        assert evil.calls == [] and evil.lines == []
    finally:
        evil.http.shutdown()
        evil.http.server_close()


def test_password_is_nowhere(linked, nav, caplog):
    """Ani hasło, ani token nie wychodzą przez API, logi i adresy zapytań, a hasła nie ma nawet w bazie."""
    caplog.set_level(logging.DEBUG)
    nav.password = "już inne"
    sync(linked)
    connect(linked, nav, password="błędne-hasło")
    cfg = json.loads(query(linked, "SELECT value FROM settings WHERE key = 'navidrome'")[0][0])
    assert set(cfg) == {"url", "username", "salt", "token", "id"} and cfg["token"] in {q["t"] for _, q in nav.calls}
    texts = [caplog.text, linked.get(URL).text, linked.post(URL + "/sync").text, linked.get("/api/settings").text, repr(navidrome.Server("http://x", "u", "sól", "token-x")),
             *nav.lines]
    wait(linked)
    for secret in (SECRET, "błędne-hasło", cfg["token"], cfg["salt"], "token-x"):
        assert not [t for t in texts if secret in t]
    raw = b"".join(p.read_bytes() for p in linked.app_settings.data_dir.glob("melodex.db*"))
    assert SECRET.encode() not in raw


@pytest.mark.parametrize("url, expected", [
    (" http://nas:4533/ ", "http://nas:4533"), ("HTTPS://Muzyka.Example.com/navidrome/", "https://muzyka.example.com/navidrome"), ("http://[::1]:4533", "http://[::1]:4533"),
    ("http://żółw.pl", "http://xn--w-uga1v8h.pl"), ("nas:4533", None), ("http:///x", None), ("http://a\\b", None), ("http://x/#a", None), ("javascript:alert(1)", None),
])
def test_normalize_url(url, expected):
    assert navidrome.normalize_url(url) == expected


# --- dopasowanie -------------------------------------------------------------------------

def test_matching(tmp_path):
    db.init(tmp_path / "m.db")
    with db.closing(db.connect(tmp_path / "m.db")) as conn:
        for path, artist, title, size, duration in (
                ("/music/Rock/Queen - Innuendo.mp3", "Queen", "Innuendo", 111, 390.4), ("/music/x.mp3", "Nieznany wykonawca", "x", 222, 200),
                ("/music/A/Płyta/01.mp3", "A", "Pierwszy", 333, 100), ("/music/B/Płyta/01.mp3", "B", "Drugi", 444, 100),
                ("/music/k1.mp3", "K", "Kopia", 555, 50), ("/music/k2.mp3", "K", "Kopia", 555, 50),
                ("/music/rozmiar1.mp3", "R", "Jeden", 666, 10), ("/music/rozmiar2.mp3", "R", "Dwa", 666, 90)):
            conn.execute("INSERT INTO tracks(path,mtime,size,title,artist,duration,format,sort_title,sort_artist,added_at) VALUES(?,1,?,?,?,?,'mp3','','','x')",
                         (path, size, title, artist, duration))
        lib = matching.Library(conn)
    S = lambda path, artist, title, size, duration, genre: navidrome.Song(path, artist, title, size, duration, genre)  # noqa: E731
    match = lambda *songs: navidrome.match_genres(lib, list(songs))  # noqa: E731
    assert match(S("Queen/Innuendo/01 - Innuendo.flac", "Queen", "Innuendo", 9, 391, "Rock")) == {1: "Rock"}
    assert match(S("Ktoś/Płyta/07 - Coś.mp3", "Ktoś", "Coś", 222, 201, "Folk")) == {2: "Folk"}  # rozmiar i czas
    assert match(S("Ktoś/Płyta/07 - Coś.mp3", "Ktoś", "Coś", 222, 260, "Folk")) == {}
    assert match(S("C/Płyta/01.mp3", "C", "Trzeci", 9, 100, "Folk")) == {}                       # „01.mp3” to nie dowód
    assert match(S("/nas/B/Płyta/01.mp3", "?", "?", 444, 100, "Folk")) == {4: "Folk"}
    assert match(S("", "K", "Kopia", 9, 50, "Dance")) == {5: "Dance", 6: "Dance"}
    assert match(S("", "?", "?", 666, 91, "Dance")) == {8: "Dance"}
    # Ten sam plik wygrywa z samym opisem, także gdy Navidrome nie zna jego gatunku.
    same, described = S("x/Queen - Innuendo.mp3", "", "", 111, 390, "Rock"), S("", "Queen", "Innuendo", 9, 390, "Pop")
    assert match(described, same) == match(same, described) == {1: "Rock"}
    assert match(described, S("x/Queen - Innuendo.mp3", "", "", 111, 390, None)) == {}
