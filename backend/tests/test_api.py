"""Testy API na syntetycznej bibliotece (ffmpeg generuje prawdziwe pliki audio)."""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from melodex import auth, db
from melodex.config import Settings
from melodex.main import create_app

TRACK_KEYS = {
    "id", "title", "artist", "main_artist", "album", "genre", "year", "track_no", "duration", "bitrate",
    "sample_rate", "size", "format", "has_cover", "has_lyrics", "added_at", "plays", "downloads", "rating",
    "cover_url", "stream_url", "download_url", "demo", "content",
}
PASSWORD = "tajne-haslo-123"


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True)


def sine(path: Path, seconds: int = 3, freq: int = 440, extra: tuple[str, ...] = ()) -> None:
    ffmpeg("-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}", *extra, str(path))


@pytest.fixture(scope="session")
def library(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("lib")
    music = root / "music"
    music.mkdir()
    # 1) Bez tagów — metadane z nazwy pliku.
    sine(music / "Basshunter - Boten Anna (Official Video).mp3", 3, 440, ("-b:a", "192k"))
    # 2) Z tagami i wbudowaną okładką 640x360 (16:9, jak z YouTube).
    cover = root / "cover.png"
    Image.new("RGB", (640, 360), (200, 30, 90)).save(cover)
    raw = root / "raw.mp3"
    sine(raw, 4, 660, ("-b:a", "320k"))
    ffmpeg("-i", str(raw), "-i", str(cover), "-map", "0", "-map", "1", "-c", "copy",
           "-id3v2_version", "3", "-metadata", "title=Życie Nie Rozpieszcza",
           "-metadata", "artist=Peja, Słoń", "-metadata", "album=Testowy",
           "-metadata", "genre=Hip-Hop", "-metadata", "date=2012", "-metadata", "track=3/10",
           "-metadata:s:v", "title=Album cover", "-metadata:s:v", "comment=Cover (front)",
           str(music / "peja.mp3"))
    # 3) FLAC w podfolderze z cover.jpg obok.
    sub = music / "Album FLAC"
    sub.mkdir()
    sine(sub / "01 Utwór bezimienny.flac", 2, 330)
    Image.new("RGB", (500, 500), (10, 120, 200)).save(sub / "cover.jpg")
    # Śmieci, które skaner ma pominąć.
    (music / "notatki.txt").write_text("x")
    (music / ".ukryty.mp3").write_bytes(b"x")
    svi = music / "System Volume Information"
    svi.mkdir()
    sine(svi / "systemowy.mp3", 1)
    # Plik poza biblioteką + symlink do niego (próba wyjścia poza bibliotekę).
    outside = root / "outside"
    outside.mkdir()
    sine(outside / "sekret.mp3", 1)
    os.symlink(outside / "sekret.mp3", music / "zly-link.mp3")
    return root


@pytest.fixture()
def client(library, tmp_path):
    music = tmp_path / "music"
    shutil.copytree(library / "music", music, symlinks=True)
    other = tmp_path / "inne"
    other.mkdir()
    s = Settings(default_music_dir=music, allowed_roots=(music, other), data_dir=tmp_path / "data",
                 web_dir=tmp_path / "brak-web", default_scan_interval=0)
    s.cover_cache.mkdir(parents=True)
    s.waveform_cache.mkdir(parents=True)
    app = create_app(s, background=False)
    with db.closing(db.connect(s.db_path)) as conn:
        db.set_setting(conn, "admin_password", auth.hash_password(PASSWORD))
    app.state.scanner.scan_blocking()
    with TestClient(app) as c:
        c.app_settings = s
        yield c


def tracks(c, **params):
    r = c.get("/api/tracks", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def by_title(c, title):
    return next(t for t in tracks(c, limit=500)["items"] if t["title"] == title)


def login(c, password=PASSWORD):
    return c.post("/api/admin/login", json={"password": password})


# --- katalog ---------------------------------------------------------------------

def test_health_and_scan_skips_junk(client):
    # 3 prawdziwe utwory + symlink (zindeksowany, ale niedostępny do pobrania — patrz niżej)
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["tracks"] == 4
    names = {t["title"] for t in tracks(client, limit=500)["items"]}
    assert "systemowy" not in names and ".ukryty" not in names


def test_track_shape_matches_contract(client):
    data = tracks(client)
    assert set(data) == {"total", "limit", "offset", "items"}
    for t in data["items"]:
        assert set(t) == TRACK_KEYS


def test_metadata_from_filename_and_tags(client):
    b = by_title(client, "Boten Anna")
    assert b["artist"] == "Basshunter" and b["format"] == "mp3"
    assert b["has_cover"] is False and b["cover_url"] is None
    assert 2.5 < b["duration"] < 3.5 and abs(b["bitrate"] - 192) <= 5  # średnia z nagłówka Xing

    p = by_title(client, "Życie Nie Rozpieszcza")
    assert p["artist"] == "Peja, Słoń" and p["album"] == "Testowy" and p["genre"] == "Hip-Hop"
    assert p["year"] == 2012 and p["track_no"] == 3 and p["has_cover"] is True
    assert p["bitrate"] == 320

    f = by_title(client, "01 Utwór bezimienny")
    assert f["artist"] == "Nieznany wykonawca" and f["format"] == "flac" and f["has_cover"] is True


@pytest.mark.parametrize("q, expected", [
    ("zycie", "Życie Nie Rozpieszcza"),
    ("ŻYCIE", "Życie Nie Rozpieszcza"),
    ("slon", "Życie Nie Rozpieszcza"),
    ("rozpie", "Życie Nie Rozpieszcza"),   # prefiks
    ("bass anna", "Boten Anna"),           # AND wielu słów
    ("utwor", "01 Utwór bezimienny"),
    ("official", "Boten Anna"),            # nazwa pliku też jest indeksowana
])
def test_search(client, q, expected):
    assert [t["title"] for t in tracks(client, q=q)["items"]] == [expected]


@pytest.mark.parametrize("q", ['"', "NEAR(", "*", "a OR", "-- ;DROP TABLE tracks"])
def test_search_hostile_input(client, q):
    assert client.get("/api/tracks", params={"q": q}).status_code == 200
    assert client.get("/api/health").json()["tracks"] == 4


def test_sort_and_pagination(client):
    titles = [t["title"] for t in tracks(client, sort="title", limit=500)["items"]]
    assert titles == ["01 Utwór bezimienny", "Boten Anna", "zly-link", "Życie Nie Rozpieszcza"]  # Ż po fold -> z, „zl” < „zy”
    page1 = tracks(client, sort="title", limit=2, offset=0)
    page2 = tracks(client, sort="title", limit=2, offset=2)
    assert page1["total"] == page2["total"] == 4
    ids = [t["id"] for t in page1["items"] + page2["items"]]
    assert len(set(ids)) == 4
    desc = [t["title"] for t in tracks(client, sort="title", order="desc", limit=500)["items"]]
    assert desc == list(reversed(titles))


@pytest.mark.parametrize("params", [{"sort": "hack"}, {"order": "up"}, {"limit": 0}, {"limit": 501}, {"offset": -1}])
def test_invalid_list_params(client, params):
    assert client.get("/api/tracks", params=params).status_code == 422


def test_filter_artist_and_genre(client):
    assert [t["title"] for t in tracks(client, artist="Basshunter")["items"]] == ["Boten Anna"]
    assert [t["title"] for t in tracks(client, genre="Hip-Hop")["items"]] == ["Życie Nie Rozpieszcza"]


# --- strumień i pobieranie ----------------------------------------------------

def test_stream_full_and_ranges(client):
    t = by_title(client, "Boten Anna")
    full = client.get(t["stream_url"])
    assert full.status_code == 200 and full.headers["accept-ranges"] == "bytes"
    assert full.headers["content-type"] == "audio/mpeg"
    assert len(full.content) == t["size"] == int(full.headers["content-length"])

    part = client.get(t["stream_url"], headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.content == full.content[100:200]
    assert part.headers["content-range"] == f"bytes 100-199/{t['size']}"

    tail = client.get(t["stream_url"], headers={"Range": "bytes=-10"})
    assert tail.status_code == 206 and tail.content == full.content[-10:]

    open_end = client.get(t["stream_url"], headers={"Range": "bytes=50-"})
    assert open_end.content == full.content[50:]

    bad = client.get(t["stream_url"], headers={"Range": f"bytes={t['size']}-"})
    assert bad.status_code == 416 and bad.headers["content-range"] == f"bytes */{t['size']}"

    head = client.head(t["stream_url"])
    assert head.status_code == 200 and head.headers["content-length"] == str(t["size"])


def test_download_headers_and_counter(client):
    t = by_title(client, "Życie Nie Rozpieszcza")
    r = client.get(t["download_url"])
    assert r.status_code == 200 and len(r.content) == t["size"]
    cd = r.headers["content-disposition"]
    assert cd.startswith("attachment;")
    assert "filename*=UTF-8''Peja%2C%20S%C5%82o%C5%84%20-%20%C5%BBycie%20Nie%20Rozpieszcza.mp3" in cd
    assert 'filename="Peja, Slon - Zycie Nie Rozpieszcza.mp3"' in cd  # fallback ASCII z transliteracją
    client.get(t["download_url"], headers={"Range": "bytes=500-"})  # wznowienie — nie liczy się
    assert client.get(f"/api/tracks/{t['id']}").json()["downloads"] == 1


def test_symlink_outside_library_is_not_served(client):
    t = by_title(client, "zly-link")
    assert client.get(t["download_url"]).status_code == 404
    assert client.get(t["stream_url"]).status_code == 404


def test_unknown_track(client):
    for url in ("/api/tracks/9999", "/api/tracks/9999/stream", "/api/tracks/9999/download",
                "/api/tracks/9999/cover", "/api/tracks/9999/waveform"):
        assert client.get(url).status_code == 404, url
    assert client.post("/api/tracks/9999/play").status_code == 404
    assert client.get("/api/tracks/abc").status_code == 422


# --- okładki, waveform, odtworzenia ------------------------------------------------

def test_cover_embedded_is_square_jpeg(client):
    t = by_title(client, "Życie Nie Rozpieszcza")
    r = client.get(t["cover_url"], params={"size": 128})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    im = Image.open(io.BytesIO(r.content))
    assert im.size == (128, 128)
    assert client.get(t["cover_url"], params={"size": 5000}).status_code == 422
    # drugi raz z cache — identyczne bajty
    assert client.get(t["cover_url"], params={"size": 128}).content == r.content


def test_cover_from_folder_and_missing(client):
    f = by_title(client, "01 Utwór bezimienny")
    im = Image.open(io.BytesIO(client.get(f["cover_url"]).content))
    assert im.size == (300, 300)
    b = by_title(client, "Boten Anna")
    assert client.get(f"/api/tracks/{b['id']}/cover").status_code == 404


def test_waveform(client):
    t = by_title(client, "Boten Anna")
    w = client.get(f"/api/tracks/{t['id']}/waveform").json()
    assert len(w["peaks"]) == 200 and all(0 <= p <= 1 for p in w["peaks"]) and max(w["peaks"]) == 1
    assert abs(w["duration"] - t["duration"]) < 0.01
    assert client.get(f"/api/tracks/{t['id']}/waveform").json() == w  # z cache


def test_play_counter_and_stats(client):
    t = by_title(client, "Boten Anna")
    assert client.post(f"/api/tracks/{t['id']}/play").status_code == 204
    client.post(f"/api/tracks/{t['id']}/play")
    s = client.get("/api/stats").json()
    assert s["tracks"] == 4 and s["most_played"][0]["id"] == t["id"] and s["most_played"][0]["plays"] == 2
    assert {"name": "mp3", "count": 3} in s["formats"]
    assert sum(b["count"] for b in s["bitrates"]) == 4
    assert sum(d["count"] for d in s["durations"]) == 4
    assert all(a["name"] != "Nieznany wykonawca" for a in s["top_artists"])
    assert s["artists"] == 2  # Basshunter, Peja — bez „Nieznany wykonawca”
    for key in ("albums", "genres", "total_duration", "total_size", "top_genres", "years",
                "most_downloaded", "recently_added"):
        assert key in s


def test_artists_and_genres(client):
    items = client.get("/api/artists").json()["items"]
    names = [a["name"] for a in items]
    assert "Basshunter" in names and "Peja, Słoń" in names
    peja = next(a for a in items if a["name"] == "Peja, Słoń")
    assert peja["track_count"] == 1 and peja["cover_track_id"] is not None
    assert client.get("/api/genres").json()["items"] == [{"name": "Hip-Hop", "track_count": 1}]


# --- ZIP ---------------------------------------------------------------------

def test_zip_download(client):
    items = [t for t in tracks(client, limit=500)["items"] if t["title"] != "zly-link"]
    ids = [t["id"] for t in items]
    r = client.post("/api/download/zip", json={"ids": ids + ids[:1]})  # duplikat ignorowany
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert "melodex-3-utworow.zip" in r.headers["content-disposition"]
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    assert zf.testzip() is None
    assert sorted(zf.namelist()) == sorted([
        "Basshunter - Boten Anna.mp3", "Peja, Słoń - Życie Nie Rozpieszcza.mp3", "01 Utwór bezimienny.flac"])
    assert {i.file_size for i in zf.infolist()} == {t["size"] for t in items}


def test_zip_download_via_form(client):
    ids = [t["id"] for t in tracks(client, limit=500)["items"] if t["title"] != "zly-link"]
    r = client.post("/api/download/zip", data={"ids": ",".join(map(str, ids))})
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert len(zipfile.ZipFile(io.BytesIO(r.content)).namelist()) == 3
    assert client.post("/api/download/zip", data={"ids": "1,abc"}).status_code == 422
    assert client.post("/api/download/zip", data={"ids": ""}).status_code == 422


def test_zip_validation(client):
    assert client.post("/api/download/zip", json={"ids": []}).status_code == 422
    assert client.post("/api/download/zip", json={"ids": list(range(1, 202))}).status_code == 422
    assert client.post("/api/download/zip", json={"ids": [9999]}).status_code == 404


# --- administracja -------------------------------------------------------------

def test_admin_endpoints_require_login(client):
    for method, url in (("get", "/api/settings"), ("put", "/api/settings"), ("get", "/api/fs"),
                        ("post", "/api/scan")):
        assert getattr(client, method)(url).status_code == 401, url
    assert client.get("/api/admin/me").json() == {"authenticated": False, "setup_required": False}


def test_login_flow_and_rate_limit(client):
    for _ in range(5):
        assert login(client, "zle").status_code == 401
    assert login(client).status_code == 429  # zablokowane nawet poprawne hasło
    client.app.state.limiter.reset("testclient")
    r = login(client)
    assert r.status_code == 204
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert client.get("/api/admin/me").json() == {"authenticated": True, "setup_required": False}
    assert client.post("/api/admin/logout").status_code == 204
    client.cookies.clear()
    assert client.get("/api/settings").status_code == 401


def test_forged_cookie_rejected(client):
    client.cookies.set(auth.COOKIE, "9999999999.deadbeef")
    assert client.get("/api/settings").status_code == 401


def test_settings_validation_and_update(client):
    login(client)
    s = client.app_settings
    cur = client.get("/api/settings").json()
    assert cur["library_dirs"] == [str(s.default_music_dir)]
    put = lambda dirs, iv=60: client.put("/api/settings", json={"library_dirs": dirs, "scan_interval": iv})  # noqa
    assert put(["/etc"]).status_code == 422
    assert put([str(s.default_music_dir) + "/../../"]).status_code == 422  # traversal
    assert put(["wzgledna"]).status_code == 422
    assert put([str(s.allowed_roots[1] / "nie-ma")]).status_code == 422
    assert put([str(s.default_music_dir)], iv=7).status_code == 422
    ok = put([str(s.default_music_dir), str(s.allowed_roots[1])], iv=15)
    assert ok.status_code == 200 and ok.json()["scan_interval"] == 15
    assert len(ok.json()["library_dirs"]) == 2


def test_fs_browser(client):
    login(client)
    s = client.app_settings
    roots = client.get("/api/fs").json()
    assert {d["path"] for d in roots["dirs"]} == {str(r) for r in s.allowed_roots}
    listing = client.get("/api/fs", params={"path": str(s.default_music_dir)}).json()
    assert [d["name"] for d in listing["dirs"]] == ["Album FLAC", "System Volume Information"]
    assert listing["parent"] is None  # nie wychodzimy ponad root
    inner = client.get("/api/fs", params={"path": str(s.default_music_dir / "Album FLAC")}).json()
    assert inner["parent"] == str(s.default_music_dir)
    assert client.get("/api/fs", params={"path": "/etc"}).status_code == 422
    assert client.get("/api/fs", params={"path": str(s.default_music_dir / "..")}).status_code == 422


# --- ponowne skanowanie -----------------------------------------------------------

def test_rescan_keeps_ids_and_counters(client):
    s = client.app_settings
    t = by_title(client, "Boten Anna")
    client.post(f"/api/tracks/{t['id']}/play")
    path = s.default_music_dir / "Basshunter - Boten Anna (Official Video).mp3"
    os.utime(path, (1_700_000_000, 1_700_000_000))  # „zmieniony” plik
    (s.default_music_dir / "peja.mp3").unlink()
    sine(s.default_music_dir / "Nowy - Utwór.mp3", 1)
    client.app.state.scanner.scan_blocking()
    st = client.get("/api/scan").json()
    assert (st["added"], st["updated"], st["removed"], st["running"]) == (1, 1, 1, False)
    again = by_title(client, "Boten Anna")
    assert again["id"] == t["id"] and again["plays"] == 1
    assert tracks(client, q="zycie")["total"] == 0  # usunięty też z FTS
    assert tracks(client, q="nowy")["total"] == 1


def test_unavailable_folder_does_not_wipe_library(client):
    s = client.app_settings
    moved = s.default_music_dir.with_name("odmontowany")
    s.default_music_dir.rename(moved)
    try:
        client.app.state.scanner.scan_blocking()
        assert client.get("/api/health").json()["tracks"] == 4
        assert "Niedostępne" in client.get("/api/scan").json()["last_error"]
    finally:
        moved.rename(s.default_music_dir)


def test_scan_endpoint(client):
    login(client)
    r = client.post("/api/scan")
    assert r.status_code == 202
    client.app.state.scanner.scan_blocking()  # czeka na zwolnienie blokady
    assert client.get("/api/scan").json()["running"] is False


def test_parser_version_bump_reparses_everything(client):
    before = {t["id"]: t for t in tracks(client, limit=500)["items"]}
    client.post(f"/api/tracks/{next(iter(before))}/play")
    with db.closing(db.connect(client.app_settings.db_path)) as conn:
        db.set_setting(conn, "parser_version", 1)  # „stara” wersja
    client.app.state.scanner.scan_blocking()
    st = client.get("/api/scan").json()
    assert st["updated"] == 4 and st["added"] == 0 and st["removed"] == 0
    after = {t["id"]: t for t in tracks(client, limit=500)["items"]}
    assert after.keys() == before.keys() and after[next(iter(before))]["plays"] == 1
    client.app.state.scanner.scan_blocking()
    assert client.get("/api/scan").json()["updated"] == 0  # tylko raz


def test_concurrent_requests(client):
    """Regresja: połączenie SQLite tworzone w innym wątku niż endpoint -> 500 pod obciążeniem."""
    from concurrent.futures import ThreadPoolExecutor
    t = by_title(client, "Boten Anna")
    urls = ["/api/tracks?q=a&limit=100", "/api/stats", "/api/artists", f"/api/tracks/{t['id']}"] * 25
    with ThreadPoolExecutor(max_workers=32) as ex:
        codes = list(ex.map(lambda u: client.get(u).status_code, urls))
    assert codes.count(200) == len(urls), sorted(set(codes))


def test_featuring_grouping_and_album_spam(client):
    s = client.app_settings
    sine(s.default_music_dir / "Basshunter ft. Gość Specjalny - Druga Piosenka.mp3", 1,
         extra=("-metadata", "album=www.Cmp3.eu", "-metadata", "genre=Dance"))
    client.app.state.scanner.scan_blocking()
    t = by_title(client, "Druga Piosenka")
    assert t["artist"] == "Basshunter ft. Gość Specjalny" and t["main_artist"] == "Basshunter"
    assert t["album"] is None and t["genre"] == "Dance"  # spam z albumu usunięty
    bass = next(a for a in client.get("/api/artists").json()["items"] if a["name"] == "Basshunter")
    assert bass["track_count"] == 2  # „Boten Anna” + współpraca
    assert all(a["name"] != "Basshunter ft. Gość Specjalny" for a in client.get("/api/artists").json()["items"])
    assert {x["title"] for x in tracks(client, artist="Basshunter")["items"]} == {"Boten Anna", "Druga Piosenka"}
    assert [x["title"] for x in tracks(client, artist="Basshunter ft. Gość Specjalny")["items"]] == ["Druga Piosenka"]
    st = client.get("/api/stats").json()
    assert st["top_artists"][0] == {"name": "Basshunter", "count": 2}
    assert 100 < st["avg_bitrate"] < 400


def test_migration_from_schema_v1(tmp_path):
    """Baza z wersji 1.0 (bez main_artist) ma się zaktualizować bez utraty liczników."""
    import sqlite3
    p = tmp_path / "old.db"
    old = sqlite3.connect(p)
    old.executescript(db.SCHEMA.replace("CREATE INDEX IF NOT EXISTS ix_tracks_artist ON tracks(artist);", ""))
    old.execute("INSERT INTO tracks(path,mtime,size,title,artist,format,sort_title,sort_artist,added_at,plays,downloads)"
                " VALUES('/x.mp3',1,1,'T','A ft. B','mp3','t','a ft. b','2026-01-01T00:00:00Z',7,3)")
    old.commit(); old.close()
    db.init(p)
    db.init(p)  # idempotentne
    with db.closing(db.connect(p)) as conn:
        r = conn.execute("SELECT plays, downloads, main_artist FROM tracks").fetchone()
        assert (r["plays"], r["downloads"], r["main_artist"]) == (7, 3, None)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION


# --- kategorie (sklep) -------------------------------------------------------------

def titles_of(c, category):
    return [t["title"] for t in tracks(c, category=category)["items"]]


def test_categories(client):
    s = client.app_settings
    col = s.default_music_dir / "Top Hity 2012"
    col.mkdir()
    for i, title in enumerate(["Alpha (Club Remix)", "Beta (Extended Mix)", "Gamma"]):
        sine(col / f"DJ Test - {title}.mp3", 1, 300 + i * 50,
             ("-b:a", "320k", "-metadata", "genre=Dance", "-metadata", "date=2012"))
    # set > 20 min, mały plik (8 kb/s mono)
    sine(s.default_music_dir / "DJ Test - Wielki Set.mp3", 1201, 200, ("-ac", "1", "-ar", "8000", "-b:a", "8k"))
    client.app.state.scanner.scan_blocking()

    cats = {c["id"]: c for c in client.get("/api/categories").json()["items"]}
    for c in cats.values():
        assert set(c) == {"id", "kind", "name", "description", "track_count", "cover_ids"}
        assert c["track_count"] > 0 and len(c["cover_ids"]) <= 4
    assert cats["new"]["kind"] == "featured"
    assert cats["remix"]["track_count"] == 1 and cats["extended"]["track_count"] == 1
    assert cats["sets"]["track_count"] == 1
    assert "popular" not in cats  # nic jeszcze nie pobrano -> pusta kategoria ukryta
    col_id = next(k for k in cats if k.startswith("folder:"))  # dokładnie jedna: korzeń biblioteki to nie kolekcja
    assert len([k for k in cats if k.startswith("folder:")]) == 1
    assert cats[col_id]["kind"] == "collection" and cats[col_id]["name"] == "Top Hity 2012"
    assert cats[col_id]["track_count"] == 3
    assert "Hity" not in col_id and titles_of(client, f"folder:{col}") == titles_of(client, col_id)  # id bez ścieżki, stare linki działają
    assert cats["genre:Dance"]["track_count"] == 3
    assert "genre:Hip-Hop" not in cats  # 1 utwór < MIN_TRACKS
    assert cats["decade:2010"]["name"] == "Lata 2010." and cats["decade:2010"]["track_count"] == 4  # +peja.mp3 (2012)

    titles = lambda cat, **kw: [t["title"] for t in tracks(client, category=cat, **kw)["items"]]  # noqa: E731
    assert titles(col_id) == ["Alpha (Club Remix)", "Beta (Extended Mix)", "Gamma"]
    assert titles("remix") == ["Alpha (Club Remix)"]
    assert titles("sets") == ["Wielki Set"]
    assert titles("decade:2010", q="beta") == ["Beta (Extended Mix)"]  # kategoria + wyszukiwanie
    assert len(titles("hifi")) >= 3

    # domyślne sortowanie kategorii: popular = downloads desc
    gamma = by_title(client, "Gamma"); alpha = by_title(client, "Alpha (Club Remix)")
    client.get(gamma["download_url"]); client.get(gamma["download_url"]); client.get(alpha["download_url"])
    assert titles("popular") == ["Gamma", "Alpha (Club Remix)"]
    assert titles("popular", sort="title") == ["Alpha (Club Remix)", "Gamma"]  # jawny sort wygrywa
    assert titles("new")[0] in {"Alpha (Club Remix)", "Beta (Extended Mix)", "Gamma", "Wielki Set"}

    # strona produktu: link do kolekcji
    detail = client.get(f"/api/tracks/{gamma['id']}").json()
    assert detail["collection"] == {"id": col_id, "name": "Top Hity 2012", "track_count": 3}
    assert client.get(f"/api/tracks/{by_title(client, 'Boten Anna')['id']}").json()["collection"] is None

    for bad in ("nope", "folder:", "decade:abc", "genre"):
        assert client.get("/api/tracks", params={"category": bad}).status_code == 422, bad
    assert tracks(client, category="genre:NieMaTakiego")["total"] == 0


# --- inne wersje i transpozycja ---------------------------------------------------

def test_versions(client):
    d = client.app_settings.default_music_dir
    sine(d / "Basshunter - Boten Anna (Extended Mix).mp3", 1)
    sine(d / "Inny DJ - Boten Anna (Club Remix).mp3", 1)
    sine(d / "BASSHUNTER - Boten Anna (Radio Edit).mp3", 1)
    sine(d / "Ktoś - Zupełnie Inna Piosenka.mp3", 1)
    client.app.state.scanner.scan_blocking()
    orig = next(t for t in tracks(client, artist="Basshunter", limit=500)["items"] if t["title"] == "Boten Anna")
    v = client.get(f"/api/tracks/{orig['id']}/versions").json()["items"]
    # najpierw ten sam wykonawca (bez względu na wielkość liter), potem inne wykonania o tym samym tytule
    assert [(x["title"], x["same_artist"]) for x in v] == [
        ("Boten Anna (Extended Mix)", True), ("Boten Anna (Radio Edit)", True), ("Boten Anna (Club Remix)", False)]
    assert all(set(x) == TRACK_KEYS | {"same_artist"} for x in v)
    other = by_title(client, "Zupełnie Inna Piosenka")
    assert client.get(f"/api/tracks/{other['id']}/versions").json()["items"] == []
    assert client.get("/api/tracks/9999/versions").status_code == 404


def _dominant_freq(data: bytes, suffix: str) -> tuple[float, float]:
    """(częstotliwość z przejść przez zero, czas trwania) — dekodowanie ffmpeg do PCM mono 44,1 kHz."""
    import tempfile
    from array import array
    with tempfile.NamedTemporaryFile(suffix=suffix) as f:
        f.write(data); f.flush()
        pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", f.name, "-ac", "1", "-ar", "44100", "-f", "s16le", "-"],
                             capture_output=True, check=True).stdout
    s = array("h"); s.frombytes(pcm)
    core = s[len(s) // 4: 3 * len(s) // 4]  # środek — bez narastania/wybrzmienia
    crossings = sum(1 for a, b in zip(core, core[1:]) if (a < 0) != (b < 0))
    return crossings / 2 / (len(core) / 44100), len(s) / 44100


def _wait_ready(client, url, timeout=60):
    import time
    for _ in range(timeout * 4):
        st = client.get(url).json()
        if st["status"] in ("ready", "error"):
            return st
        time.sleep(0.25)
    raise AssertionError("transpozycja nie skończyła się na czas")


def test_pitch_shift_changes_key_not_tempo(client):
    t = by_title(client, "Boten Anna")  # sinus 440 Hz, 3 s
    r = client.post(f"/api/tracks/{t['id']}/pitch", json={"semitones": 12})
    assert r.status_code in (200, 202)
    st = r.json()
    assert st["label"] == "+12 półtonów" and st["semitones"] == 12
    st = _wait_ready(client, f"/api/tracks/{t['id']}/pitch/12")
    assert st["status"] == "ready" and st["progress"] == 1.0, st
    dl = client.get(st["download_url"])
    assert dl.status_code == 200 and "attachment" in dl.headers["content-disposition"]
    assert "%2B12%20p%C3%B3%C5%82ton%C3%B3w" in dl.headers["content-disposition"]  # „(+12 półtonów)”
    freq, dur = _dominant_freq(dl.content, ".mp3")
    base_freq, base_dur = _dominant_freq(client.get(t["stream_url"]).content, ".mp3")
    assert abs(base_freq - 440) < 440 * 0.03
    assert abs(freq - 880) < 880 * 0.03, f"oczekiwano ~880 Hz, jest {freq:.1f}"   # oktawa wyżej
    assert abs(dur - base_dur) < 0.25, f"tempo zmienione: {base_dur:.2f}s -> {dur:.2f}s"
    # odsłuch z Range
    part = client.get(st["stream_url"], headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100
    # drugi raz — z cache, od razu gotowe
    again = client.post(f"/api/tracks/{t['id']}/pitch", json={"semitones": 12})
    assert again.status_code == 200 and again.json()["status"] == "ready"
    assert client.get(f"/api/tracks/{t['id']}").json()["downloads"] == 1  # pobranie transpozycji się liczy


def test_pitch_down_and_validation(client):
    t = by_title(client, "Boten Anna")
    client.post(f"/api/tracks/{t['id']}/pitch", json={"semitones": -12})
    st = _wait_ready(client, f"/api/tracks/{t['id']}/pitch/-12")
    freq, _ = _dominant_freq(client.get(st["download_url"]).content, ".mp3")
    assert abs(freq - 220) < 220 * 0.03, f"oczekiwano ~220 Hz, jest {freq:.1f}"
    for bad in (0, 13, -13):
        assert client.post(f"/api/tracks/{t['id']}/pitch", json={"semitones": bad}).status_code == 422
    assert client.post(f"/api/tracks/{t['id']}/pitch", json={"semitones": "abc"}).status_code == 422
    assert client.get(f"/api/tracks/{t['id']}/pitch/5").status_code == 404        # nie zamówiono
    assert client.get(f"/api/tracks/{t['id']}/pitch/5/download").status_code == 409
    assert client.post("/api/tracks/9999/pitch", json={"semitones": 2}).status_code == 404


def test_pitch_flac_stays_lossless(client):
    f = by_title(client, "01 Utwór bezimienny")
    client.post(f"/api/tracks/{f['id']}/pitch", json={"semitones": 3})
    st = _wait_ready(client, f"/api/tracks/{f['id']}/pitch/3")
    dl = client.get(st["download_url"])
    assert dl.headers["content-type"] == "audio/flac" and dl.content[:4] == b"fLaC"
    assert ".flac" in dl.headers["content-disposition"]


def test_pitch_queue_limit(client, monkeypatch):
    from melodex import pitch as pitch_mod
    svc = client.app.state.pitch
    monkeypatch.setattr(svc, "_run", lambda job, track: None)  # zadania „wiszą” w kolejce
    t = by_title(client, "Boten Anna")
    codes = [client.post(f"/api/tracks/{t['id']}/pitch", json={"semitones": n}).status_code for n in (1, 2, 3, 4, 5)]
    assert codes[:pitch_mod.MAX_PENDING] == [202] * pitch_mod.MAX_PENDING and codes[-1] == 429


def test_genres_without_meaning_are_hidden(client):
    with db.closing(db.connect(client.app_settings.db_path)) as conn:
        conn.execute("UPDATE tracks SET genre = ' Other' WHERE title = 'Boten Anna'")
    assert [g["name"] for g in client.get("/api/genres").json()["items"]] == ["Hip-Hop"]


def test_category_track_count_is_inflected():
    from melodex.categories import _tracks
    assert [_tracks(n) for n in (1, 2, 5, 12, 22, 73, 112)] == ["1 utwór", "2 utwory", "5 utworów", "12 utworów", "22 utwory", "73 utwory", "112 utworów"]
