"""Dowolny utwór do kosza, podmiana pliku na lepszy i porównywanie kopii: utwór zachowuje wszystko, co ma, a każdą zmianę da się cofnąć."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TIT2, TPE1, USLT

from melodex import fileswap, filetrash, uploads
from test_accounts import admin, make_user, me, query  # noqa: F401 — fixtures
from test_api import client, ffmpeg, library, sine  # noqa: F401 — fixtures
from test_edits import patch, scan
from test_filetrash import job, trash
from test_filewrites import URL, row, wait
from test_merges import dump, seen, shop as copies_shop  # noqa: F401 — fixtures

WORDS = "pierwszy wers piosenki\ndrugi wers zaraz potem\na trzeci na końcu"


@pytest.fixture()
def shop(copies_shop, monkeypatch):  # noqa: F811
    monkeypatch.setattr(uploads, "RESERVE", 0)
    copies_shop.put(URL, json={"on": True, "asr": False})
    return copies_shop


@pytest.fixture()
def better(tmp_path):
    """To samo nagranie w lepszej jakości, ale z byle jakim opisem."""
    def make(name="lepszy.flac", seconds=3, **tags):
        raw = tmp_path / f"x-{name}"
        sine(raw, seconds, 440, ("-b:a", "320k") if name.endswith(".mp3") else ())
        out = tmp_path / name
        ffmpeg("-y", "-i", str(raw), "-c", "copy", *(x for k, v in {"title": "track01", "artist": "???", **tags}.items() for x in ("-metadata", f"{k}={v}")), str(out))
        return out
    return make


def send(c, tid, path, name=None):
    data = Path(path).read_bytes()
    r = c.post(f"{URL}/replace", json={"track_id": tid, "name": name or Path(path).name, "size": len(data)})
    assert r.status_code == 201, r.text
    url = f"{URL}/replace/{r.json()['id']}"
    half = len(data) // 2
    for at, part in ((0, data[:half]), (half, data[half:])):
        r = c.put(url, params={"offset": at}, content=part)
        assert r.status_code == 200, r.text
    return url


def swap(c, tid, path):
    url = send(c, tid, path)
    assert c.post(f"{url}/check").status_code == 200
    r = c.post(url, json={"track_id": tid})
    assert r.status_code == 202, r.text
    return wait(c)


def leftovers(c):
    music, waiting = c.app_settings.default_music_dir, c.app_settings.data_dir / fileswap.WAITING
    return [p.name for p in music.rglob(".melodex-zapis-*")] + [p.name for p in waiting.glob("*")]


# --- dowolny utwór do kosza --------------------------------------------------------------------

def test_any_track_goes_and_comes_back_whole(shop):
    other = make_user(shop)
    a = shop.ids[0]
    path, raw = Path(row(shop, a)["path"]), Path(row(shop, a)["path"]).read_bytes()
    other.put(f"/api/me/favorites/{a}")
    other.put(f"/api/tracks/{a}/rating", json={"stars": 5})
    shop.post(f"/api/tracks/{a}/play")
    shop.put(f"/api/tracks/{a}/lyrics", json={"text": WORDS})
    patch(shop, a, title="Nowy tytuł")
    before, state = row(shop, a), dump(shop)
    words = [tuple(r) for r in query(shop, "SELECT * FROM lyrics WHERE track_id = ?", a)]
    assert words and before["plays"] >= 1
    assert job(shop, "trash/tracks", tracks=[a])["done"] == 1
    item = trash(shop)["items"][0]
    assert not path.exists() and a not in seen(shop) and item["kind"] == "track" and item["kept"] is None and scan(shop) == (0, 0, 0)
    assert job(shop, "trash/restore", ids=[item["id"]])["done"] == 1
    assert path.read_bytes() == raw and row(shop, a) == before and dump(shop) == state and a in seen(shop)
    assert [tuple(r) for r in query(shop, "SELECT * FROM lyrics WHERE track_id = ?", a)] == words and scan(shop) == (0, 0, 0)


def test_cleared_statistics_do_not_return(shop):
    a = shop.ids[0]
    shop.post(f"/api/tracks/{a}/play")
    job(shop, "trash/tracks", tracks=[a])
    with_old = trash(shop)["items"][0]["id"]
    query(shop, "SELECT 1")
    from melodex import db
    with db.closing(db.connect(shop.app_settings.db_path)) as conn, db.transaction(conn):
        conn.execute("INSERT INTO stats_backup(track_id, plays, downloads, at) VALUES(?, 0, 0, '2999-01-01T00:00:00Z')", (shop.ids[1],))
    job(shop, "trash/restore", ids=[with_old])
    assert row(shop, a)["plays"] == 0


def test_last_file_disappears_only_after_confirmation(shop):
    a = shop.ids[0]
    job(shop, "trash/tracks", tracks=[a])
    item = trash(shop)["items"][0]
    assert shop.post(f"{URL}/trash/delete", json={"ids": [item["id"]]}).status_code == 422 and Path(item["file"]).exists()
    assert job(shop, "trash/delete", ids=[item["id"]], confirm="na zawsze")["done"] == 1
    assert not Path(item["file"]).exists() and trash(shop)["total"] == 0


def test_switches(shop):
    a = shop.ids[0]
    assert "file_tools" in me(shop)["features"]
    assert shop.put(URL, json={"on": True, "asr": False, "tools": False}).json()["tools"] is False
    assert "file_tools" not in me(shop)["features"]
    assert shop.put(URL, json={"on": True, "asr": False}).json()["tools"] is False      # pominięte zostaje bez zmian
    assert shop.post(f"{URL}/trash/tracks", json={"tracks": [a]}).status_code == 409
    assert shop.post(f"{URL}/replace", json={"track_id": a, "name": "a.mp3", "size": 5}).status_code == 409
    shop.put(URL, json={"on": False, "asr": False, "tools": True})
    assert shop.post(f"{URL}/trash/tracks", json={"tracks": [a]}).status_code == 409 and Path(row(shop, a)["path"]).exists()
    shop.put(URL, json={"on": True, "asr": False})
    assert shop.post(f"{URL}/trash/tracks", json={"tracks": [999999]}).status_code == 409


# --- podmiana ---------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["lepszy.flac", "lepszy.mp3"])
def test_replace_keeps_the_track(shop, better, name):
    other = make_user(shop)
    a = shop.ids[0]
    old = row(shop, a)
    path, raw = Path(old["path"]), Path(old["path"]).read_bytes()
    other.put(f"/api/me/favorites/{a}")
    shop.post(f"/api/tracks/{a}/play")
    old, state = row(shop, a), dump(shop)
    url = send(shop, a, better(name))
    seen_ = shop.post(f"{url}/check").json()
    assert seen_["old"]["format"] == "mp3" and seen_["new"]["format"] == name[-4:].strip(".") and seen_["new"]["title"] == "track01"
    shop.post(url, json={"track_id": a})
    assert wait(shop)["errors"] == []
    now = row(shop, a)
    target = path.with_suffix(name[-5:] if name.endswith("flac") else ".mp3")
    assert now["path"] == str(target) and now["format"] == target.suffix[1:]
    for k in ("title", "artist", "album", "year", "genre", "added_at", "plays", "downloads"):
        assert now[k] == old[k], k
    assert dump(shop) == state and leftovers(shop) == [] and scan(shop) == (0, 0, 0) and a in seen(shop)
    item = trash(shop)["items"][0]
    assert item["kind"] == "swap" and item["kept"]["id"] == a and Path(item["file"]).read_bytes() == raw
    # Cofnięcie: dawny plik wraca, a lepszy czeka w koszu.
    fresh = target.read_bytes()
    assert job(shop, "trash/restore", ids=[item["id"]])["errors"] == []
    assert path.read_bytes() == raw and row(shop, a)["path"] == str(path) and dump(shop) == state and scan(shop) == (0, 0, 0)
    back = trash(shop)
    assert back["total"] == 1 and back["items"][0]["kind"] == "swap" and Path(back["items"][0]["file"]).read_bytes() == fresh
    assert job(shop, "trash/delete", ids=[back["items"][0]["id"]], confirm="na zawsze")["done"] == 1 and path.exists()


def test_cover_and_lyrics_from_the_old_file_stay(shop, better):
    a = shop.ids[0]
    path = Path(row(shop, a)["path"])
    from test_edits import image
    from mutagen.id3 import APIC
    tags = ID3(path)
    tags.add(USLT(encoding=3, lang="pol", desc="", text=WORDS))
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="", data=image()))
    tags.save()
    scan(shop)
    assert row(shop, a)["has_lyrics"] == 1 and row(shop, a)["has_cover"] == 1
    assert swap(shop, a, better())["errors"] == []
    now = row(shop, a)
    assert now["cover_edit"] and now["has_lyrics"] == 1 and query(shop, "SELECT text FROM lyrics WHERE track_id = ?", a)[0]["text"] == WORDS


def test_warnings_and_bad_files(shop, better, tmp_path):
    a, b, _ = shop.ids
    url = send(shop, a, better("dlugi.mp3", seconds=9))
    assert "length" in shop.post(f"{url}/check").json()["warnings"]
    assert shop.post(f"{URL}/replace/{url.rsplit('/', 1)[1]}", json={"track_id": b}).status_code == 409      # inny utwór niż sprawdzony
    assert shop.delete(url).status_code == 204 and shop.post(f"{url}/check").status_code == 404 and leftovers(shop) == []
    same = send(shop, a, row(shop, a)["path"])
    assert "ten sam plik" in shop.post(f"{same}/check").json()["detail"]
    assert shop.post(same, json={"track_id": a}).status_code == 409                      # bez udanego sprawdzenia nie ma podmiany
    junk = tmp_path / "zly.mp3"
    junk.write_bytes(b"nie jestem nagraniem" * 500)
    assert shop.post(f"{send(shop, a, junk)}/check").status_code == 422
    assert shop.post(f"{URL}/replace", json={"track_id": a, "name": "a.exe", "size": 5}).status_code == 422


def test_taken_name(shop, better):
    a = shop.ids[0]
    path = Path(row(shop, a)["path"])
    path.with_suffix(".flac").write_bytes(b"cudzy")
    out = swap(shop, a, better())
    assert "jest już plik" in out["errors"][0]["message"] and path.exists() and path.with_suffix(".flac").read_bytes() == b"cudzy" and trash(shop)["total"] == 0


@pytest.mark.parametrize("after", [0, 1, 2])
@pytest.mark.parametrize("name", ["lepszy.flac", "lepszy.mp3"])
def test_power_loss(shop, better, monkeypatch, after, name):
    """Prąd znika przed pierwszą, między pierwszą a drugą i po drugiej zmianie nazwy."""
    class Dead(BaseException):
        pass
    a = shop.ids[0]
    old = row(shop, a)
    path, raw = Path(old["path"]), Path(old["path"]).read_bytes()
    source = better(name)
    left, real = [after], os.rename

    def rename(*args):
        if not left[0]:
            raise Dead
        left[0] -= 1
        real(*args)
    S = shop.app.state.file_swap
    with monkeypatch.context() as m, S.files.connect() as conn:
        m.setattr(fileswap.os, "rename", rename)
        if after == 2:
            m.setattr(fileswap, "_sync", lambda p: (_ for _ in ()).throw(Dead()))
        with pytest.raises(Dead):
            S.replace(conn, a, source)
    S.files.recover()
    now = row(shop, a)
    assert Path(now["path"]).is_file() and now["title"] == old["title"] and a in seen(shop)
    if after == 0:
        assert path.read_bytes() == raw and trash(shop)["total"] == 0
    else:
        assert Path(now["path"]).read_bytes() == source.read_bytes() and trash(shop)["total"] == 1
        assert Path(trash(shop)["items"][0]["file"]).read_bytes() == raw
    assert scan(shop) == (0, 0, 0) and not query(shop, "SELECT 1 FROM file_trash WHERE state != 'trashed'")


def test_disk_error_leaves_everything(shop, better, monkeypatch):
    a = shop.ids[0]
    path, raw = Path(row(shop, a)["path"]), Path(row(shop, a)["path"]).read_bytes()
    with monkeypatch.context() as m:
        m.setattr(filetrash.os, "rename", lambda *x: (_ for _ in ()).throw(OSError(13, "x")))
        out = swap(shop, a, better())
    assert out["failed"] == 1 and path.read_bytes() == raw and trash(shop)["total"] == 0 and scan(shop) == (0, 0, 0)


# --- porównywanie kopii -------------------------------------------------------------------------

def groups(c):
    return c.get("/api/settings/quality/duplicates").json()["items"]


def decide(c, keep, drop=()):
    r = c.post("/api/settings/merges/decide", json={"keep": list(keep), "drop": list(drop)})
    assert r.status_code == 200, r.text
    return wait(c) if r.json()["job"] else None


def test_decide_what_stays(shop):
    other = make_user(shop)
    a, b, c = shop.ids
    other.put(f"/api/me/favorites/{c}")
    assert [{f["track"]["id"] for f in g["files"]} for g in groups(shop) if a in {f["track"]["id"] for f in g["files"]}] == [{a, b, c}]
    out = decide(shop, [a, b], [c])
    assert out["done"] == 1 and trash(shop)["items"][0]["kept"]["id"] == a and query(shop, "SELECT track_id FROM favorites")[0]["track_id"] == a
    assert {a, b} <= seen(shop) and c not in seen(shop)
    assert not [g for g in groups(shop) if a in {f["track"]["id"] for f in g["files"]}]          # zostały dwa i Melodex już o nie nie pyta
    assert shop.get("/api/settings/quality").json()["duplicates"]["kept"] == 1
    assert shop.delete("/api/settings/quality/kept").status_code == 204
    assert [g for g in groups(shop) if a in {f["track"]["id"] for f in g["files"]}]


def test_keep_all_without_writing(shop):
    a, b, c = shop.ids
    shop.put(URL, json={"on": False, "asr": False})
    assert shop.post("/api/settings/merges/decide", json={"keep": [a], "drop": [b]}).status_code == 409 and b in seen(shop)
    decide(shop, [a, b, c])
    assert {a, b, c} <= seen(shop) and not [g for g in groups(shop) if a in {f["track"]["id"] for f in g["files"]}]
    assert shop.post("/api/settings/merges/decide", json={"keep": [a], "drop": [a]}).status_code == 422
