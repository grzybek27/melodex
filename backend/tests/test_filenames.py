"""Nazwy plików z opisu: plik zmienia tylko nazwę, a utwór zostaje ten sam, także po braku prądu i w trakcie skanu."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from melodex import db, filenames, scanner, search
from test_accounts import admin, query  # noqa: F401 — fixtures
from test_api import client, ffmpeg, library, sine  # noqa: F401 — fixtures
from test_edits import found, patch, scan
from test_filewrites import URL as FILES, row, wait
from test_merges import merge

URL = "/api/settings/filenames"
WORDS = "pierwszy wers piosenki\ndrugi wers zaraz potem\na trzeci na końcu\n"


@pytest.fixture()
def shop(admin):  # noqa: F811
    """Trzy pliki z numerami zamiast nazw; pierwszy ma obok tekst."""
    music = admin.folder = admin.app_settings.default_music_dir / "Płyta"
    music.mkdir()
    raw = admin.app_settings.data_dir / "raw.mp3"
    admin.path = {}
    for n, title in ((1, "Żółta łódź"), (2, "Druga"), (3, "Trzecia")):
        sine(raw, 2 + n, 200 + 90 * n)
        admin.path[n] = music / f"0{n}.mp3"
        ffmpeg("-y", "-i", str(raw), "-c", "copy", "-metadata", f"title={title}", "-metadata", "artist=Zespół", str(admin.path[n]))
    (music / "01.lrc").write_text("[00:00.10]pierwszy wers piosenki\n[00:01.00]drugi wers zaraz potem\n", "utf-8")
    (music / "01.TXT").write_text(WORDS, "utf-8")
    scan(admin)
    admin.ids = {n: query(admin, "SELECT id FROM tracks WHERE path = ?", str(p))[0]["id"] for n, p in admin.path.items()}
    admin.put(FILES, json={"on": True, "asr": False})
    assert admin.put(URL, json={"on": True}).json()["on"] is True
    return admin


def pending(c, **params):
    r = c.get(f"{URL}/pending", params={"limit": 100, **params})
    assert r.status_code == 200, r.text
    return r.json()


def mine(c):
    return {i["track"]["id"]: i for i in pending(c)["items"]}


def rename(c, *ids):
    items = mine(c)
    r = c.post(f"{URL}/rename", json={"items": [{"id": i, "mark": items[i]["mark"]} for i in ids]})
    assert r.status_code == 202, r.text
    return wait(c)


def undo(c, *ids):
    r = c.post(f"{URL}/history/undo", json={"ids": list(ids)})
    assert r.status_code == 202, r.text
    return wait(c)


def history(c):
    return c.get(f"{URL}/history").json()


def here(c):
    return sorted(os.listdir(c.folder))


def test_rename_and_undo(shop):
    a = shop.ids[1]
    before, raw = row(shop, a), shop.path[1].read_bytes()
    assert mine(shop)[a]["old"] == "01.mp3" and mine(shop)[a]["new"] == "Zespół - Żółta łódź.mp3" and mine(shop)[a]["folder"] == str(shop.folder)
    assert rename(shop, a)["errors"] == []
    new = shop.folder / "Zespół - Żółta łódź.mp3"
    assert here(shop) == sorted(["02.mp3", "03.mp3", new.name, "Zespół - Żółta łódź.lrc", "Zespół - Żółta łódź.TXT"]) and new.read_bytes() == raw
    assert row(shop, a) == {**before, "path": str(new)} and scan(shop) == (0, 0, 0) and row(shop, a) == {**before, "path": str(new)}
    assert a not in mine(shop) and a in found(shop, "żółta łódź")
    item = history(shop)["items"][0]
    assert item["can_undo"] and (item["old"], item["new"], item["track_id"]) == ("01.mp3", new.name, a)
    assert undo(shop, item["id"])["errors"] == []
    assert here(shop) == ["01.TXT", "01.lrc", "01.mp3", "02.mp3", "03.mp3"] and row(shop, a) == before and scan(shop) == (0, 0, 0)
    assert history(shop)["total"] == 0 and a in mine(shop)


def test_whole_list(shop):
    listed = pending(shop)
    assert shop.post(f"{URL}/rename", json={"all": "inny"}).status_code == 409
    assert shop.post(f"{URL}/rename", json={"all": listed["mark"]}).status_code == 202
    out = wait(shop)
    assert out["done"] == listed["total"] and out["kind"] == "rename" and pending(shop)["total"] == 0 and scan(shop) == (0, 0, 0)
    assert shop.get(URL).json()["history"] == listed["total"]
    assert shop.delete(f"{URL}/history").json()["history"] == 0


def test_forbidden_characters_length_and_unknown(shop):
    a, b, c = shop.ids.values()
    patch(shop, a, artist="AC/DC", title='Co? "Tak": <1|2>*')
    patch(shop, b, title="ż" * 250)
    assert mine(shop)[a]["new"] == "AC-DC - Co Tak 1 2.mp3"
    assert rename(shop, a, b)["errors"] == []
    assert len(Path(row(shop, b)["path"]).name.encode()) < 200 and scan(shop) == (0, 0, 0)
    assert not {a, b} & set(mine(shop))
    with db.closing(db.connect(shop.app_settings.db_path)) as conn, db.transaction(conn):
        conn.execute("UPDATE tracks SET artist = ? WHERE id = ?", (filenames.UNKNOWN_ARTIST, c))
    assert c not in mine(shop)


def test_taken_names_get_a_number(shop):
    a, b, c = shop.ids.values()
    for i in (b, c):
        patch(shop, i, title="Ta sama")
    assert sorted(mine(shop)[i]["new"] for i in (b, c)) == ["Zespół - Ta sama (2).mp3", "Zespół - Ta sama.mp3"]
    (shop.folder / "zespół - TA SAMA.mp3").write_bytes(b"cudzy")        # nazwa różna tylko wielkością liter też jest zajęta
    assert rename(shop, b, c)["done"] == 2
    assert {"Zespół - Ta sama (2).mp3", "Zespół - Ta sama (3).mp3"} <= set(here(shop)) and (shop.folder / "zespół - TA SAMA.mp3").read_bytes() == b"cudzy"
    assert not {b, c} & set(mine(shop))                                  # nazwa z numerem już się zgadza
    (shop.folder / "Zespół - Żółta łódź.lrc").write_text("cudzy tekst", "utf-8")
    assert rename(shop, a)["done"] == 1 and Path(row(shop, a)["path"]).name == "Zespół - Żółta łódź (2).mp3"
    assert (shop.folder / "Zespół - Żółta łódź.lrc").read_text("utf-8") == "cudzy tekst"


def test_only_letter_case(shop):
    b = shop.ids[2]
    rename(shop, b)
    patch(shop, b, title="DRUGA")
    assert mine(shop)[b]["new"] == "Zespół - DRUGA.mp3"
    assert rename(shop, b)["errors"] == [] and "Zespół - DRUGA.mp3" in here(shop) and "Zespół - Druga.mp3" not in here(shop) and scan(shop) == (0, 0, 0)


def test_disk_that_keeps_the_old_case(shop, monkeypatch):
    """Dysk, który nie rozróżnia liter, potrafi przyjąć taką zmianę bez słowa i nic nie zrobić."""
    b = shop.ids[2]
    monkeypatch.setattr(filenames.os, "rename", lambda *a: None)
    out = rename(shop, b)
    assert "nie przyjął" in out["errors"][0]["message"] and row(shop, b)["path"] == str(shop.path[2]) and history(shop)["total"] == 0


def test_shared_text_is_not_taken_away(shop):
    a = shop.ids[1]
    shutil.copyfile(shop.path[2], shop.folder / "01.flac")
    assert "drugie nagranie" in rename(shop, a)["errors"][0]["message"] and {"01.mp3", "01.lrc"} <= set(here(shop))


def test_changed_file_link_and_copy_stay(shop):
    a, b, c = shop.ids.values()
    marks = mine(shop)
    patch(shop, a, title="Inny")
    assert shop.post(f"{URL}/rename", json={"items": [{"id": a, "mark": marks[a]["mark"]}]}).status_code == 409
    shop.path[2].write_bytes(shop.path[2].read_bytes() + b"\0")
    assert "zmienił się" in rename(shop, b)["errors"][0]["message"] and shop.path[2].exists()
    real = shop.folder.parent.parent / "gdzie-indziej.mp3"
    os.rename(shop.path[3], real)
    shop.path[3].symlink_to(real)
    assert rename(shop, c)["failed"] == 1 and shop.path[3].is_symlink()
    merge(shop, a, b)
    assert b not in mine(shop)


def test_undo_refuses_when_something_changed(shop):
    b, c = shop.ids[2], shop.ids[3]
    rename(shop, b, c)
    entry = {i["track_id"]: i["id"] for i in history(shop)["items"]}
    shop.path[2].write_bytes(b"inny")
    assert "inny plik" in undo(shop, entry[b])["errors"][0]["message"] and shop.path[2].read_bytes() == b"inny"
    patch(shop, c, title="Po raz drugi")
    rename(shop, c)
    old = next(i for i in history(shop)["items"] if i["id"] == entry[c])
    assert not old["can_undo"] and "inną nazwę" in undo(shop, entry[c])["errors"][0]["message"]
    newer = next(i["id"] for i in history(shop)["items"] if i["track_id"] == c and i["id"] != entry[c])
    assert undo(shop, newer, entry[c])["done"] == 2 and row(shop, c)["path"] == str(shop.path[3]) and scan(shop)[2] == 0


@pytest.mark.parametrize("after", [0, 1, 2])
@pytest.mark.parametrize("back", [False, True])
def test_power_loss(shop, monkeypatch, after, back):
    class Dead(BaseException):
        pass
    a, R = shop.ids[1], shop.app.state.file_names
    before = row(shop, a)
    if back:
        rename(shop, a)
    mark, entry = None if back else mine(shop)[a]["mark"], history(shop)["items"][0]["id"] if back else None
    left, real = [after], os.rename

    def fake(*args):
        if not left[0]:
            raise Dead
        left[0] -= 1
        real(*args)
    with monkeypatch.context() as m, R.files.connect() as conn:
        m.setattr(filenames.os, "rename", fake)
        with pytest.raises(Dead):
            R.undo(conn, entry) if back else R.rename(conn, a, mark)
    R.files.recover()
    now = row(shop, a)
    stem = Path(now["path"]).stem
    assert {f"{stem}.mp3", f"{stem}.lrc", f"{stem}.TXT"} <= set(here(shop)) and len(here(shop)) == 5
    assert (stem == "01") == (back == bool(after)) and {**now, "path": None} == {**before, "path": None}
    assert scan(shop) == (0, 0, 0) and not query(shop, "SELECT 1 FROM file_renames WHERE state != 'done'")


@pytest.mark.parametrize("known", [True, False])
def test_scan_at_the_same_time(shop, monkeypatch, known):
    """Skan ma już listę utworów, a pliki ogląda dopiero po zmianie nazwy."""
    b = shop.ids[2]
    if not known:
        with db.closing(db.connect(shop.app_settings.db_path)) as conn, db.transaction(conn):
            conn.execute("UPDATE tracks SET fingerprint = NULL WHERE id = ?", (b,))
    before, real = row(shop, b), scanner.iter_audio_files

    def listing(*args):
        monkeypatch.setattr(scanner, "iter_audio_files", real)
        rename(shop, b)
        return real(*args)
    monkeypatch.setattr(scanner, "iter_audio_files", listing)
    shop.app.state.scanner.scan_blocking()
    now = query(shop, "SELECT id, path, added_at FROM tracks WHERE folder = ? AND title = 'Druga'", str(shop.folder))
    assert [(r["id"], Path(r["path"]).name, r["added_at"]) for r in now] == [(b, "Zespół - Druga.mp3", before["added_at"])] and scan(shop) == (0, 0, 0)


def test_twin_from_a_running_scan_disappears(shop, monkeypatch):
    """Skan zdążył dodać plik pod nową nazwą jako nowy utwór, zanim katalog się o niej dowiedział."""
    b, R = shop.ids[2], shop.app.state.file_names
    mark, real = mine(shop)[b]["mark"], filenames._sync

    def add_twin(folder):
        with db.closing(db.connect(shop.app_settings.db_path)) as conn, db.transaction(conn):
            cols = [r["name"] for r in conn.execute("PRAGMA table_info(tracks)")]
            values = ", ".join({"id": "900001", "path": "?"}.get(k, k) for k in cols)
            conn.execute(f"INSERT INTO tracks({', '.join(cols)}) SELECT {values} FROM tracks WHERE id = ?", (str(folder / "Zespół - Druga.mp3"), b))
            search.index_track(conn, 900001)
        real(folder)
    monkeypatch.setattr(filenames, "_sync", add_twin)
    with R.files.connect() as conn:
        R.rename(conn, b, mark)
    assert [r["id"] for r in query(shop, "SELECT id FROM tracks WHERE title = 'Druga'")] == [b] and scan(shop) == (0, 0, 0)


def test_works_with_writes_and_trash(shop):
    b, c = shop.ids[2], shop.ids[3]
    raw = shop.path[2].read_bytes()
    patch(shop, b, title="Zapisany tytuł")
    shop.post(f"{FILES}/write", json={"all": shop.get(f"{FILES}/pending").json()["mark"]})
    assert wait(shop)["errors"] == []
    assert rename(shop, b)["errors"] == [] and scan(shop) == (0, 0, 0)
    entry = shop.get(f"{FILES}/history").json()["items"][0]["id"]
    shop.post(f"{FILES}/history/undo", json={"ids": [entry]})
    assert wait(shop)["errors"] == [] and Path(row(shop, b)["path"]).read_bytes() == raw and Path(row(shop, b)["path"]).name == "Zespół - Zapisany tytuł.mp3"
    rename(shop, c)
    kept = row(shop, c)
    shop.post(f"{FILES}/trash/tracks", json={"tracks": [c]})
    assert wait(shop)["errors"] == []
    assert not next(i for i in history(shop)["items"] if i["old"] == "03.mp3")["can_undo"]
    shop.post(f"{FILES}/trash/restore", json={"ids": [shop.get(f"{FILES}/trash").json()["items"][0]["id"]]})
    assert wait(shop)["errors"] == [] and row(shop, c) == kept
    assert undo(shop, next(i["id"] for i in history(shop)["items"] if i["old"] == "03.mp3"))["errors"] == [] and shop.path[3].exists()


def test_switches(shop):
    a = shop.ids[1]
    item = {"items": [{"id": a, "mark": mine(shop)[a]["mark"]}]}
    shop.put(URL, json={"on": False})
    assert shop.get(f"{URL}/pending").status_code == 409 and shop.post(f"{URL}/rename", json=item).status_code == 409 and shop.get(URL).json()["pending"] is None
    shop.put(URL, json={"on": True})
    shop.put(FILES, json={"on": False, "asr": False})
    assert shop.post(f"{URL}/rename", json=item).status_code == 409 and shop.get(URL).json()["files"] is False
    shop.put(URL, json={"on": False})
    assert shop.put(URL, json={"on": True}).status_code == 409 and shop.path[1].exists()


def test_off_by_default(admin):  # noqa: F811
    assert admin.get(URL).json() == {"on": False, "files": False, "job": None, "busy": False, "pending": None, "history": 0}
