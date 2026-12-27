"""Poprawianie opisów: tylko w bazie, trwałe po skanie, zgodne z wyszukiwarką, listami i Navidrome. Okładki i migracja."""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import sqlite3
import struct
import time
import zlib
from concurrent.futures import ThreadPoolExecutor

import pytest
from PIL import Image

from melodex import db, edits, matching
from test_accounts import admin, make_user, other, query  # noqa: F401 — fixtures
from test_api import by_title, client, ffmpeg, library, tracks  # noqa: F401 — fixtures
from test_navidrome import connect, linked, nav, song, sync, wait  # noqa: F401 — fixtures

ANNA, PEJA, FLAC = "Boten Anna", "Życie Nie Rozpieszcza", "01 Utwór bezimienny"


def patch(c, track_id, **body):
    r = c.patch(f"/api/tracks/{track_id}/edits", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def get(c, track_id):
    return c.get(f"/api/tracks/{track_id}").json()


def scan(c):
    c.app.state.scanner.scan_blocking()
    st = c.app.state.scanner.state.snapshot()
    assert st["errors"] == 0 and not st["last_error"], st
    return st["added"], st["updated"], st["removed"]


def found(c, q, **params):
    return [t["id"] for t in tracks(c, q=q, **params)["items"]]


def rows(c):
    return {r["field"]: (r["value"], r["file_value"]) for r in query(c, "SELECT * FROM track_edits")}


def image(kind="PNG", size=(800, 500), color=(0, 200, 0), mode="RGB", **save):
    out = io.BytesIO()
    Image.new(mode, size, color).save(out, kind, **save)
    return out.getvalue()


def put_cover(c, track_id, data):
    return c.put(f"/api/tracks/{track_id}/cover", content=data, headers={"Content-Type": "image/png"})


def pixel(data):
    im = Image.open(io.BytesIO(data)).convert("RGB")
    return im.getpixel((im.width // 2, im.height // 2))


def near(a, b):
    return all(abs(x - y) < 25 for x, y in zip(a, b))


def covers(c):
    folder = c.app_settings.cover_edits
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


@pytest.fixture()
def peja(admin):
    admin.track = by_title(admin, PEJA)
    admin.file = admin.app_settings.default_music_dir / "peja.mp3"
    return admin


# --- zapis i powrót ------------------------------------------------------------------

def test_edit_changes_everything_at_once_and_reverts(peja):
    tid, before = peja.track["id"], get(peja, peja.track["id"])
    digest = hashlib.sha256(peja.file.read_bytes()).hexdigest()
    out = patch(peja, tid, title="  Nowy   Tytuł (Remix) ", artist="Zespół Próbny ft. Ktoś", album="Płyta", year=1994, genre="Rap")
    assert out["fields"]["title"] == {"value": "Nowy Tytuł (Remix)", "file": PEJA, "edited": True}
    assert out["fields"]["year"] == {"value": 1994, "file": 2012, "edited": True} and out["genre_source"] == "file"
    assert out["cover"]["edited"] is False and out["cover"]["file"] is True
    t = get(peja, tid)
    assert (t["title"], t["artist"], t["main_artist"], t["album"], t["year"], t["genre"]) == \
        ("Nowy Tytuł (Remix)", "Zespół Próbny ft. Ktoś", "Zespół Próbny", "Płyta", 1994, "Rap")
    assert found(peja, "tytuł:nowy wykonawca:probny album:plyta gatunek:rap rok:1994") == [tid] and found(peja, "rozpieszcza") == []
    assert [a["name"] for a in peja.get("/api/artists").json()["items"] if a["name"].startswith(("Zesp", "Peja"))] == ["Zespół Próbny"]
    assert tid in [t["id"] for t in tracks(peja, category="remix")["items"]] and tracks(peja, genre="Rap")["total"] == 1
    assert tid in [t["id"] for t in tracks(peja, category="decade:1990")["items"]]
    disposition = peja.get(f"/api/tracks/{tid}/download").headers["content-disposition"]
    assert "Nowy%20Tytu%C5%82%20%28Remix%29.mp3" in disposition
    assert set(rows(peja)) == {"title", "artist", "album", "year", "genre"}

    # Jedno pole wraca samo, gdy wpiszemy wartość z pliku, drugie przez reset; reszta zostaje.
    out = patch(peja, tid, title=PEJA, reset=["year"])
    assert not out["fields"]["title"]["edited"] and not out["fields"]["year"]["edited"] and out["fields"]["album"]["edited"]
    assert set(rows(peja)) == {"artist", "album", "genre"}
    assert peja.delete(f"/api/tracks/{tid}/edits").status_code == 200
    keep = lambda t: {k: v for k, v in t.items() if k != "downloads"}  # noqa: E731
    assert keep(get(peja, tid)) == keep(before) and rows(peja) == {} and found(peja, "rozpieszcza slon") == [tid]
    assert hashlib.sha256(peja.file.read_bytes()).hexdigest() == digest


def test_only_real_changes_are_remembered(peja):
    tid = peja.track["id"]
    patch(peja, tid, title=PEJA, artist="Peja,  Słoń", album="Testowy", year=2012, genre="Hip-Hop")
    assert rows(peja) == {}
    patch(peja, tid, album="")  # celowo puste to też poprawka
    assert rows(peja) == {"album": (None, "Testowy")} and get(peja, tid)["album"] is None
    scan(peja)
    assert get(peja, tid)["album"] is None
    anna = by_title(peja, ANNA)["id"]
    patch(peja, anna, album=None, year=None)  # w pliku też ich nie ma
    assert set(rows(peja)) == {"album"} and peja.get(f"/api/tracks/{anna}/edits").json()["fields"]["album"]["edited"] is False


@pytest.mark.parametrize("body", [
    {"title": "  "}, {"artist": None}, {"title": "a\u202eb"}, {"title": "x" * 301}, {"genre": "x" * 101}, {"album": "x" * 5000}, {"year": 99}, {"year": 3000},
    {"year": "1994"}, {"year": 1994.5}, {"reset": ["path"]}, {"title": 5}])
def test_bad_values(peja, body):
    r = peja.patch(f"/api/tracks/{peja.track['id']}/edits", json={"album": "Dobry", **body})
    assert r.status_code == 422 and rows(peja) == {}
    assert get(peja, peja.track["id"])["title"] == PEJA


def test_only_admin(peja):
    tid = peja.track["id"]
    patch(peja, tid, title="Poprawiony")
    for who, code in ((other(peja), 401), (make_user(peja, can_download=True), 403)):
        for method, path in (("GET", "edits"), ("PATCH", "edits"), ("DELETE", "edits"), ("GET", "edits/cover"), ("PUT", "cover"), ("DELETE", "cover")):
            assert who.request(method, f"/api/tracks/{tid}/{path}", content=b"{}").status_code == code, (method, path)
        assert who.get("/api/settings/edits").status_code == code
    assert get(peja, tid)["title"] == "Poprawiony"
    assert peja.get("/api/tracks/9999/edits").status_code == 404 and peja.delete("/api/tracks/9999/edits").status_code == 404
    assert peja.patch("/api/tracks/9999/edits", json={"title": "x"}).status_code == 404
    assert put_cover(peja, 9999, image()).status_code == 404 and covers(peja) == []


# --- skan ------------------------------------------------------------------------------

def retag(c, **tags):
    """Podmienia plik na taki sam z innymi tagami."""
    new = c.file.with_name("nowy.mp3")
    ffmpeg("-i", str(c.file), "-map", "0", "-c", "copy", "-id3v2_version", "3", *(x for k, v in tags.items() for x in ("-metadata", f"{k}={v}")), str(new))
    os.replace(new, c.file)
    os.utime(c.file, (time.time() + 60, time.time() + 60))


def test_edit_survives_changed_file(peja):
    tid = peja.track["id"]
    patch(peja, tid, title="Mój tytuł", genre="Rap")
    assert put_cover(peja, tid, image()).status_code == 200
    retag(peja, title="Z pliku", album="Inny album", genre="Pop")
    assert scan(peja) == (0, 1, 0)
    t = get(peja, tid)
    assert (t["title"], t["genre"], t["album"]) == ("Mój tytuł", "Rap", "Inny album")  # niepoprawione pole idzie za plikiem
    out = peja.get(f"/api/tracks/{tid}/edits").json()
    assert out["fields"]["title"]["file"] == "Z pliku" and out["fields"]["genre"]["file"] == "Pop" and out["cover"]["edited"]
    assert found(peja, "tytuł:moj") == [tid] and found(peja, "tytuł:pliku") == [] and near(pixel(peja.get(t["cover_url"]).content), (0, 200, 0))
    with db.closing(db.connect(peja.app_settings.db_path)) as conn:
        db.set_setting(conn, "parser_version", 0)  # ponowny odczyt wszystkich plików
    scan(peja)
    assert get(peja, tid)["title"] == "Mój tytuł"
    peja.delete(f"/api/tracks/{tid}/edits")
    assert (get(peja, tid)["title"], get(peja, tid)["genre"]) == ("Z pliku", "Pop") and found(peja, "tytuł:pliku") == [tid]


def test_edit_survives_move_and_return(peja):
    tid = peja.track["id"]
    patch(peja, tid, title="Mój tytuł", artist="Ktoś Inny")
    moved = peja.file.with_name("przeniesiony.mp3")
    peja.file.rename(moved)
    assert scan(peja) == (0, 1, 0) and get(peja, tid)["title"] == "Mój tytuł"
    away = peja.app_settings.data_dir / "schowany.mp3"
    shutil.move(moved, away)
    assert scan(peja) == (0, 0, 1) and peja.get("/api/settings/edits").json() == {"total": 0, "last_bulk": None, "items": []}
    peja.file = away
    retag(peja, comment="inna treść")  # skrót już się nie zgadza, id wraca po ścieżce, tytule i wykonawcy z pliku
    shutil.move(away, moved)
    assert scan(peja) == (1, 0, 0)
    t = get(peja, tid)
    assert (t["title"], t["artist"]) == ("Mój tytuł", "Ktoś Inny") and rows(peja)["title"] == ("Mój tytuł", PEJA)
    assert found(peja, "tytuł:moj") == [tid]


# --- listy, wersje, obserwowani -----------------------------------------------------------

def test_user_data_follows_the_track(peja):
    tid, ola = peja.track["id"], make_user(peja)
    lst = ola.post("/api/lists", json={"name": "Moja"}).json()["id"]
    ola.post(f"/api/lists/{lst}/items", json={"track_ids": [tid]})
    ola.put(f"/api/me/favorites/{tid}"); ola.put(f"/api/tracks/{tid}/rating", json={"value": 5}); ola.post(f"/api/tracks/{tid}/play")  # noqa: E702
    anna = by_title(peja, ANNA)["id"]
    patch(peja, tid, title="Boten Anna (Wersja)", artist="Basshunter")
    item = ola.get(f"/api/lists/{lst}").json()["items"][0]
    assert item["title"] == item["track"]["title"] == "Boten Anna (Wersja)" and item["track"]["rating"]["count"] == 1
    assert ola.get("/api/me/favorites").json()["items"][0]["artist"] == "Basshunter"
    assert ola.get("/api/me/history").json()["items"][0]["title"] == "Boten Anna (Wersja)"
    assert [(v["id"], v["same_artist"]) for v in ola.get(f"/api/tracks/{anna}/versions").json()["items"]] == [(tid, True)]
    peja.file.unlink()
    scan(peja)
    gone = ola.get(f"/api/lists/{lst}").json()["items"][0]
    assert gone["track"] is None and gone["title"] == "Boten Anna (Wersja)"


def test_followers_get_the_corrected_name(peja):
    tid, ola = peja.track["id"], make_user(peja)
    follow = lambda a: ola.put("/api/me/following", params={"artist": a})  # noqa: E731
    names = lambda: {i["artist"] for i in ola.get("/api/me/following").json()["items"]}  # noqa: E731
    assert follow("Peja, Słoń").status_code == 204
    patch(peja, tid, artist="Peja & Słoń")
    assert names() == {"Peja, Słoń", "Peja & Słoń"} == set(ola.get("/api/me/library").json()["following"])
    peja.delete(f"/api/tracks/{tid}/edits")
    assert "Peja, Słoń" in names()
    # Dopóki pod starą nazwą coś zostało, nikt nie zaczyna obserwować nowej.
    anna = by_title(peja, ANNA)["id"]
    patch(peja, tid, artist="Basshunter")
    assert follow("Basshunter").status_code == 204
    patch(peja, anna, artist="Zupełnie Kto Inny")
    assert "Zupełnie Kto Inny" not in names()


def test_import_matches_both_names(peja):
    tid = peja.track["id"]
    patch(peja, tid, title="Nowa Nazwa", artist="Nowy Zespół")
    entries = [("", "Nowy Zespół", "Nowa Nazwa"), ("", "Peja, Słoń", PEJA), ("", "", "Nowa Nazwa"), ("", "Nikt", "Nic")]
    with db.closing(db.connect(peja.app_settings.db_path)) as conn:
        assert matching.match_entries(conn, entries) == [tid, tid, tid, None]
        only_file = matching.Library(conn, corrected=False)
        assert only_file.by_tags("Peja, Słoń", PEJA) == [tid] and only_file.by_tags("Nowy Zespół", "Nowa Nazwa") == []


# --- Navidrome -----------------------------------------------------------------------------

def test_navidrome_matches_file_tags_and_keeps_edited_genre(linked, nav):
    peja, anna = by_title(linked, PEJA)["id"], by_title(linked, ANNA)["id"]
    nav_id = lambda i: query(linked, "SELECT nav_id FROM tracks WHERE id = ?", i)[0][0]  # noqa: E731
    out = patch(linked, peja, title="Nieznany", artist="Obcy", genre="Poezja śpiewana")  # tak nazywa się inny utwór w Navidrome
    assert out["fields"]["genre"] == {"value": "Poezja śpiewana", "file": "Rap", "edited": True} and out["genre_source"] == "navidrome"
    sync(linked)
    assert nav_id(peja) == "s2" and get(linked, peja)["genre"] == "Poezja śpiewana"
    nav.songs[1] = song(2, "Peja, Słoń", PEJA, "Hip-hop uliczny")
    sync(linked)
    assert get(linked, peja)["genre"] == "Poezja śpiewana" and found(linked, "gatunek:poezja") == [peja]
    out = patch(linked, peja, reset=["genre"])
    assert out["fields"]["genre"] == {"value": "Hip-hop uliczny", "file": "Hip-hop uliczny", "edited": False}
    patch(linked, peja, genre="Moje")
    linked.delete("/api/settings/navidrome")
    assert get(linked, peja)["genre"] == "Moje" and get(linked, anna)["genre"] is None
    assert patch(linked, peja, reset=["genre"])["fields"]["genre"]["value"] == "Hip-Hop"  # bez Navidrome znowu z pliku


# --- okładka -------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["PNG", "JPEG", "WEBP"])
def test_cover_upload(admin, kind):
    anna = by_title(admin, ANNA)
    assert anna["cover_url"] is None
    out = put_cover(admin, anna["id"], image(kind, (2000, 1200))).json()
    assert out["cover"] == {"edited": True, "file": False, "file_url": None}
    t = get(admin, anna["id"])
    assert t["has_cover"] and found(admin, "ma:okładka boten") == [anna["id"]]
    r = admin.get(f"{t['cover_url']}&size=128")
    assert r.status_code == 200 and Image.open(io.BytesIO(r.content)).size == (128, 128) and near(pixel(r.content), (0, 200, 0))
    stored = Image.open(io.BytesIO((admin.app_settings.cover_edits / covers(admin)[0]).read_bytes()))
    assert stored.format == "JPEG" and stored.size == (1400, 840)
    assert admin.get(f"/api/tracks/{anna['id']}/edits/cover").status_code == 404
    assert admin.delete(f"/api/tracks/{anna['id']}/cover").json()["cover"]["edited"] is False
    assert get(admin, anna["id"])["cover_url"] is None and covers(admin) == [] and admin.get(t["cover_url"]).status_code == 404


def test_cover_replace_refreshes_cache_and_cleans_up(peja):
    tid, s = peja.track["id"], peja.app_settings
    plain = f"/api/tracks/{tid}/cover"
    old_url, file_cover = peja.track["cover_url"], peja.get(plain)
    assert near(pixel(file_cover.content), (200, 30, 90)) and "86400" in peja.get(old_url).headers["cache-control"]
    tag = file_cover.headers["etag"]
    assert peja.get(plain, headers={"If-None-Match": tag}).status_code == 304
    put_cover(peja, tid, image(color=(0, 200, 0)))
    first = get(peja, tid)["cover_url"]
    r = peja.get(plain, headers={"If-None-Match": tag})
    assert r.status_code == 200 and near(pixel(r.content), (0, 200, 0)) and first != old_url
    assert peja.get(old_url).headers["cache-control"] == "no-cache"  # stary adres nie zapamięta nowej okładki
    put_cover(peja, tid, image(color=(0, 0, 220)))
    assert get(peja, tid)["cover_url"] != first and near(pixel(peja.get(plain).content), (0, 0, 220))
    assert len(covers(peja)) == 1 and not [p for p in s.cover_cache.glob("*_e*") if covers(peja)[0][:-4] not in p.name]
    assert near(pixel(peja.get(peja.get(f"/api/tracks/{tid}/edits").json()["cover"]["file_url"]).content), (200, 30, 90))
    # Brak pliku okładki (np. baza z kopii zapasowej): zostaje ta z utworu.
    for p in (*s.cover_edits.iterdir(), *s.cover_cache.glob("*_e*")):
        p.unlink()
    assert near(pixel(peja.get(plain).content), (200, 30, 90))
    peja.delete(f"{plain}")
    assert get(peja, tid)["cover_url"] == old_url and rows(peja) == {}


def png_header(width, height):
    """Kilkadziesiąt bajtów, które udają ogromny obraz."""
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))  # noqa: E731
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(b"\0" * 1000)) + chunk(b"IEND", b"")


def test_bad_covers(peja, monkeypatch):
    tid = peja.track["id"]
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    for data in (b"", b"to nie obraz", svg, image("GIF"), image()[:200], png_header(60000, 60000), png_header(5000, 5000)):
        r = put_cover(peja, tid, data)
        assert r.status_code == 422 and "JPG, PNG albo WebP" in r.json()["detail"]
    monkeypatch.setattr(edits, "COVER_BYTES", 1000)
    assert put_cover(peja, tid, b"x" * 1001).status_code == 413
    assert covers(peja) == [] and rows(peja) == {} and get(peja, tid)["cover_url"] == peja.track["cover_url"]


def test_cover_is_reencoded():
    exif = Image.Exif()
    exif[0x0112], exif[0x010E] = 6, "tajny opis"  # obrócone o 90 stopni
    out = edits.make_cover(image("JPEG", (400, 200), exif=exif) + b"<script>ogon</script>")
    im = Image.open(io.BytesIO(out))
    assert im.size == (200, 400) and not im.getexif() and b"tajny" not in out and b"ogon" not in out
    assert near(pixel(edits.make_cover(image("PNG", mode="RGBA", color=(0, 0, 0, 0)))), (255, 255, 255))
    assert near(pixel(edits.make_cover(image("PNG", mode="P", color=0))), (0, 0, 0)) and edits.make_cover(image("PNG", mode="L", color=9))


def test_sweep_removes_only_unused(peja):
    s, tid = peja.app_settings, peja.track["id"]
    put_cover(peja, tid, image())
    peja.get(f"/api/tracks/{tid}/cover")
    used, old = covers(peja)[0], time.time() - 2 * edits.UNUSED_AFTER
    orphan, fresh = s.cover_edits / "7-stara.jpg", s.cover_edits / "8-nowa.jpg"
    variant, plain = s.cover_cache / "7_e7-stara_300.jpg", s.cover_cache / "7_123_300.jpg"
    for p in (orphan, fresh, variant, plain):
        p.write_bytes(b"x")
    for p in (orphan, variant, plain, s.cover_edits / used, *s.cover_cache.glob(f"*_e{used[:-4]}_*")):
        os.utime(p, (old, old))
    scan(peja)
    assert covers(peja) == sorted([used, fresh.name]) and not variant.exists() and plain.exists()
    assert len(list(s.cover_cache.glob(f"*_e{used[:-4]}_*"))) == 1


# --- lista w Ustawieniach -----------------------------------------------------------------------

def test_settings_list(peja):
    tid, anna = peja.track["id"], by_title(peja, ANNA)["id"]
    patch(peja, tid, album="Płyta")
    put_cover(peja, tid, image())
    patch(peja, anna, title="Bot")
    with db.closing(db.connect(peja.app_settings.db_path)) as conn:
        conn.execute("UPDATE track_edits SET at = '2020-01-01T00:00:00Z' WHERE track_id = ?", (tid,))
    out = peja.get("/api/settings/edits").json()
    assert out["total"] == 2 and [i["track"]["id"] for i in out["items"]] == [anna, tid]
    assert out["items"][0]["fields"] == [{"field": "title", "value": "Bot", "file": ANNA}] and out["items"][0]["track"]["title"] == "Bot"
    assert out["items"][1]["fields"] == [{"field": "album", "value": "Płyta", "file": "Testowy"}, {"field": "cover", "value": True, "file": True}]
    assert [i["track"]["id"] for i in peja.get("/api/settings/edits", params={"limit": 1, "offset": 1}).json()["items"]] == [tid]
    peja.delete(f"/api/tracks/{tid}/edits")
    assert peja.get("/api/settings/edits").json()["total"] == 1 and covers(peja) == []


# --- migracja -----------------------------------------------------------------------------------

OLD = {12: "DROP TABLE account_log; ALTER TABLE users DROP COLUMN last_active;",
       13: "INSERT INTO account_log(at, actor, action, target) VALUES('2026-12-01T00:00:00Z', 'Szef', 'created', 'Ola');"}


@pytest.mark.parametrize("version", [12, 13])
def test_migration(peja, version):
    """Baza v12 dostaje to, co z v13 i v14, a v13 tylko nowe rzeczy. Powtórzenie i równoległy start są bezpieczne."""
    path = peja.app_settings.db_path
    dump = lambda conn: {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in ("settings", "lyrics", "gone_tracks")  # noqa: E731
                         + (("account_log",) if version == 13 else ())} | {"users": conn.execute("SELECT id, email, name, role FROM users").fetchall(),
                                                                         "tracks": conn.execute("SELECT id, path, title, genre, plays FROM tracks ORDER BY id").fetchall()}
    with db.closing(sqlite3.connect(path)) as conn:
        conn.executescript("DROP TABLE track_edits; ALTER TABLE tracks DROP COLUMN cover_edit;" + OLD[version]
                           + f"PRAGMA user_version = {version};")
        before = dump(conn)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda _: db.init(path), range(3)))
    with db.closing(sqlite3.connect(path)) as conn:
        assert dump(conn) == before and conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION >= 14
        assert conn.execute("SELECT last_active FROM users").fetchone()[0]
        conn.execute("SELECT actor FROM account_log")
    patch(peja, peja.track["id"], title="Po migracji")
    db.init(path)
    assert rows(peja) == {"title": ("Po migracji", PEJA)} and get(peja, peja.track["id"])["title"] == "Po migracji"


def test_migration_does_not_trust_the_version_number(peja):
    """Gałęzie scalają się w dowolnej kolejności, więc baza z numerem 14 też musi dostać to, czego jej brakuje."""
    path = peja.app_settings.db_path
    with db.closing(sqlite3.connect(path)) as conn:
        conn.executescript("DROP TABLE track_edits; ALTER TABLE tracks DROP COLUMN cover_edit; ALTER TABLE users DROP COLUMN avatar;")
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    db.init(path)
    patch(peja, peja.track["id"], title="Działa")
    assert query(peja, "SELECT avatar FROM users")[0][0] is None
