"""Kosz na powtórki: tylko scalone kopie, nigdy ostatni plik nagrania, a przywrócony utwór jest taki sam jak przed usunięciem."""
from __future__ import annotations

import errno
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path

import pytest

from melodex import filetrash
from test_accounts import admin, query  # noqa: F401 — fixtures
from test_api import client, library  # noqa: F401 — fixtures
from test_edits import patch, scan
from test_filewrites import URL, row, wait
from test_merges import dump, merge, seen, shop as merged_shop  # noqa: F401 — fixtures


@pytest.fixture()
def shop(merged_shop):  # noqa: F811
    c = merged_shop
    c.put(URL, json={"on": True, "asr": False})
    merge(c, c.ids[0], *c.ids[1:])
    c.path = {i: Path(row(c, i)["path"]) for i in c.ids}
    return c


def job(c, path, **body):
    r = c.post(f"{URL}/{path}", json=body)
    assert r.status_code == 202, r.text
    return wait(c)


def trash(c):
    return c.get(f"{URL}/trash").json()


def copies(c):
    return c.get(f"{URL}/copies").json()


def test_move_and_restore(shop):
    a, b, c = shop.ids
    before, raw = row(shop, c), shop.path[c].read_bytes()
    state = dump(shop)
    assert {i["id"] for i in copies(shop)["items"]} == {b, c} and copies(shop)["items"][0]["kept"]["id"] == a
    assert job(shop, "trash", ids=[c])["done"] == 1
    assert not shop.path[c].exists() and shop.path[a].exists() and not query(shop, "SELECT 1 FROM tracks WHERE id = ?", c)
    item = trash(shop)["items"][0]
    assert item["kept"]["id"] == a and trash(shop)["bytes"] == len(raw) and {i["id"] for i in copies(shop)["items"]} == {b}
    hidden = list(shop.app_settings.default_music_dir.glob(f"{filetrash.FOLDER}/*"))
    assert len(hidden) == 1 and hidden[0].read_bytes() == raw
    assert scan(shop) == (0, 0, 0)                      # kosza skaner nie czyta
    assert job(shop, "trash/restore", ids=[item["id"]])["done"] == 1
    after = row(shop, c)
    assert shop.path[c].read_bytes() == raw and {**after, "added_at": None} == {**before, "added_at": None}
    assert dump(shop) == state and a in seen(shop) and c not in seen(shop) and trash(shop)["total"] == 0 and scan(shop) == (0, 0, 0)


def test_all_at_once_and_forever(shop):
    a, b, c = shop.ids
    mark = copies(shop)["mark"]
    assert shop.post(f"{URL}/trash", json={"all": "inny"}).status_code == 409
    assert job(shop, "trash", all=mark)["done"] == 2
    ids = [i["id"] for i in trash(shop)["items"]]
    # Dopóki nie ma pliku, który został w sklepie, z kosza nic nie znika na zawsze.
    hidden = shop.path[a].with_suffix(".bak")
    shop.path[a].rename(hidden)
    out = job(shop, "trash/delete", ids=ids, confirm="na zawsze")
    assert out["failed"] == 2 and "ostatniego pliku" in out["errors"][0]["message"] and trash(shop)["total"] == 2
    hidden.rename(shop.path[a])
    assert job(shop, "trash/delete", ids=ids, confirm="na zawsze")["done"] == 2
    assert not list(shop.app_settings.default_music_dir.glob(f"{filetrash.FOLDER}/*")) and trash(shop)["total"] == 0 and a in seen(shop)


def test_main_file_must_be_there(shop):
    a, b, c = shop.ids
    shop.path[a].unlink()
    out = job(shop, "trash", ids=[b, c])
    assert out["done"] == 0 and shop.path[b].exists() and shop.path[c].exists() and trash(shop)["total"] == 0


def test_same_file_twice_and_broken_main(shop, monkeypatch):
    a, b, c = shop.ids
    shop.path[b].unlink()
    os.link(shop.path[a], shop.path[b])
    scan(shop)
    assert "ten sam plik" in job(shop, "trash", ids=[b])["errors"][0]["message"] and shop.path[b].exists()
    monkeypatch.setattr(shop.app.state.file_trash, "broken", lambda conn: {a})
    assert "uszkodzony" in job(shop, "trash", ids=[c])["errors"][0]["message"] and shop.path[c].exists()


def test_only_merged_copies(shop):
    a, _, c = shop.ids
    assert shop.post(f"{URL}/trash", json={"ids": [a]}).status_code == 409
    shop.delete(f"/api/settings/merges/{c}")
    assert shop.post(f"{URL}/trash", json={"ids": [c]}).status_code == 409


def test_taken_place(shop):
    b = shop.ids[1]
    job(shop, "trash", ids=[b])
    shop.path[b].write_bytes(b"inny")
    out = job(shop, "trash/restore", ids=[trash(shop)["items"][0]["id"]])
    assert "inny plik" in out["errors"][0]["message"] and shop.path[b].read_bytes() == b"inny" and trash(shop)["total"] == 1


def test_written_copy_keeps_its_results(shop):
    """Kopia z poprawkami zapisanymi wcześniej w pliku wraca z tym samym opisem i tymi samymi wynikami."""
    b = shop.ids[1]
    shop.delete(f"/api/settings/merges/{b}")
    patch(shop, b, title="Poprawiona kopia")
    shop.post(f"{URL}/write", json={"all": shop.get(f"{URL}/pending").json()["mark"]})
    assert wait(shop)["done"] == 1
    merge(shop, shop.ids[0], b)
    before = row(shop, b)
    job(shop, "trash", ids=[b])
    job(shop, "trash/restore", ids=[trash(shop)["items"][0]["id"]])
    assert {**row(shop, b), "added_at": None} == {**before, "added_at": None}


@pytest.mark.parametrize("code", [errno.EIO, errno.EACCES])
def test_error_while_moving(shop, monkeypatch, code):
    b = shop.ids[1]
    with monkeypatch.context() as m:
        m.setattr(filetrash.os, "rename", lambda *a: (_ for _ in ()).throw(OSError(code, "x")))
        out = job(shop, "trash", ids=[b])
    assert out["failed"] == 1 and shop.path[b].exists() and query(shop, "SELECT 1 FROM tracks WHERE id = ?", b) and not query(shop, "SELECT 1 FROM file_trash")


@pytest.mark.parametrize("when", ["przed", "po"])
@pytest.mark.parametrize("kind", ["trash", "restore", "delete"])
def test_power_loss(shop, monkeypatch, kind, when):
    class Dead(BaseException):
        pass
    a, b, _ = shop.ids
    T, raw = shop.app.state.file_trash, shop.path[b].read_bytes()
    if kind != "trash":
        job(shop, "trash", ids=[b])
    item = query(shop, "SELECT id FROM file_trash")
    real_rename, real_unlink = os.rename, Path.unlink

    def die(real):
        def fake(*args, **k):
            if when == "po":
                real(*args, **k)
            raise Dead
        return fake
    with monkeypatch.context() as m, shop.app.state.files.connect() as conn:
        m.setattr(filetrash.os, "rename", die(real_rename))
        m.setattr(filetrash.Path, "unlink", die(real_unlink))
        m.setattr(T, "_back", lambda *a: None)
        with pytest.raises(Dead):
            T.move(conn, b) if kind == "trash" else (T.restore if kind == "restore" else T.delete)(conn, item[0]["id"])
    hidden = list(shop.app_settings.default_music_dir.glob(f"{filetrash.FOLDER}/*"))
    assert shop.path[b].exists() + len(hidden) == (0 if (kind, when) == ("delete", "po") else 1)
    shop.app.state.files.recover()
    scan(shop)
    here = shop.path[b].exists()
    assert trash(shop)["total"] == len(hidden) and bool(query(shop, "SELECT 1 FROM tracks WHERE id = ?", b)) == here and not query(shop, "SELECT 1 FROM file_trash WHERE state != 'trashed'")
    if here:
        assert shop.path[b].read_bytes() == raw and b not in seen(shop)
    assert shop.path[a].exists()


# --- miejsce kosza wybrane przez administratora -----------------------------------------------------

def put_place(c, folder):
    return c.put(f"{URL}/trash", json={"folder": None if folder is None else str(folder)})


def error(c, path, **body):
    out = job(c, path, **body)
    assert out["done"] == 0 and out["failed"] == 1, out
    return out["errors"][0]["message"]


@contextmanager
def mounted(what, where, *options):
    """Prawdziwe podłączenie, jak udziału do kontenera. Bez prawa do mount test się pomija."""
    where.mkdir(exist_ok=True)
    if subprocess.run(["mount", *options, str(what), str(where)], capture_output=True).returncode:
        pytest.skip("brak prawa do mount")
    state = {"on": True}

    def off():
        if state["on"]:
            subprocess.run(["umount", "-l", str(where)], check=True)
            state["on"] = False
    try:
        yield off
    finally:
        off()


@pytest.fixture()
def share(shop, tmp_path):
    """Jak na serwerze użytkownika: jeden udział, w nim osobno muzyka i kosz."""
    disk = tmp_path / "serwer"
    (disk / "Muzyka").mkdir(parents=True)
    (disk / "Kosz").mkdir()
    for i in shop.ids:
        (disk / "Muzyka" / shop.path[i].name).write_bytes(shop.path[i].read_bytes())
        shop.path[i].unlink()
    x = shop.app_settings.allowed_roots[1] / "x"
    with mounted(disk, x, "--bind") as off:
        assert shop.put("/api/settings", json={"library_dirs": [str(x / "Muzyka")], "scan_interval": 0}).status_code == 200
        scan(shop)
        ids = {Path(r["path"]).stem[-1]: r["id"] for r in query(shop, "SELECT id, path FROM tracks WHERE path LIKE ?", f"{x}%")}
        shop.ids = [ids[k] for k in "ABC"]
        shop.path = {i: Path(row(shop, i)["path"]) for i in shop.ids}
        if not query(shop, "SELECT 1 FROM track_merges"):
            merge(shop, shop.ids[0], *shop.ids[1:])
        yield shop, x, disk, off


def test_default_place_is_said_plainly(shop):
    t = shop.get(URL).json()["trash"]
    assert t["folder"] is None and t["places"] == [str(shop.app_settings.default_music_dir / ".melodex-kosz")] and t["problem"] is None and t["apart"] == []


def test_chosen_place(shop):
    a, b, c = shop.ids
    other = shop.app_settings.allowed_roots[1]
    (other / "Kosz").mkdir()
    job(shop, "trash", ids=[b])
    r = put_place(shop, other / "Kosz")
    assert r.status_code == 200 and r.json()["trash"]["folder"] == str(other / "Kosz") and r.json()["trash"]["places"] == [str(other / "Kosz/melodex-kosz")]
    assert r.json()["trash"]["apart"] == [] and [p.name for p in (other / "Kosz").rglob("*")] == ["melodex-kosz"]       # po próbie nic nie zostaje
    assert not list(shop.app_settings.default_music_dir.glob(".melodex-zapis-*"))
    raw = shop.path[c].read_bytes()
    job(shop, "trash", ids=[c])
    new, old = trash(shop)["items"]
    assert Path(new["file"]).parent == other / "Kosz/melodex-kosz" and Path(new["file"]).read_bytes() == raw and Path(old["file"]).parent.name == ".melodex-kosz" and Path(old["file"]).exists()
    # Zmiana miejsca niczego nie rusza: każdy plik wraca i znika stamtąd, gdzie leży.
    assert put_place(shop, None).json()["trash"]["folder"] is None and Path(new["file"]).exists()
    assert job(shop, "trash/restore", ids=[new["id"]])["done"] == 1 and shop.path[c].read_bytes() == raw
    put_place(shop, other / "Kosz")
    assert job(shop, "trash/delete", ids=[old["id"]], confirm="na zawsze")["done"] == 1 and not Path(old["file"]).exists() and trash(shop)["total"] == 0


def test_place_inside_the_library(shop):
    """Skaner pomija sam podfolder kosza, a resztę wybranego folderu czyta jak dotąd."""
    a, b, c = shop.ids
    music = shop.app_settings.default_music_dir
    (music / "Kosz").mkdir()
    (music / "Kosz" / "Zwykły.mp3").write_bytes(shop.path[c].read_bytes() + b"\0")
    assert put_place(shop, music / "Kosz").status_code == 200
    job(shop, "trash", ids=[b])
    added, _, _ = scan(shop)
    assert added == 1 and scan(shop) == (0, 0, 0) and not query(shop, "SELECT 1 FROM tracks WHERE path LIKE '%melodex-kosz%'")
    inner = music / "Kosz" / "melodex-kosz"
    for d in (inner, music / "Kosz", music / ".melodex-kosz"):
        d.mkdir(exist_ok=True)
        r = shop.put("/api/settings", json={"library_dirs": [str(music), str(d)], "scan_interval": 0})
        assert r.status_code == 422 and "kosz" in r.json()["detail"], d
        assert shop.put("/api/settings/uploads", json={"on": True, "folder": str(d)}).status_code == 422, d
    assert "melodex-kosz" not in [d["name"] for d in shop.get("/api/fs", params={"path": str(music / "Kosz")}).json()["dirs"]]


def test_places_that_are_refused(shop, tmp_path):
    music, other = shop.app_settings.allowed_roots
    (tmp_path / "poza").mkdir()
    (other / "link").symlink_to(tmp_path / "poza")
    (other / "Wgrane").mkdir()
    (other / "Wgrane" / "w").mkdir()
    (other / "melodex-tonacje").mkdir()
    (other / "plik").write_bytes(b"x")
    assert shop.put("/api/settings/uploads", json={"on": True, "folder": str(other / "Wgrane")}).status_code == 200
    for bad in (tmp_path / "poza", other / "link", other / "nie-ma", other / "plik", music, other / "Wgrane", other / "Wgrane" / "w", other / "melodex-tonacje", "Kosz", f"{music}/../poza", tmp_path / "data"):
        r = put_place(shop, bad)
        assert r.status_code == 422 and r.json()["detail"], bad
    assert shop.put(f"{URL}/trash", json={"folder": ""}).status_code == shop.put(f"{URL}/trash", json={}).status_code == 422
    assert shop.get(URL).json()["trash"]["folder"] is None and not list((tmp_path / "poza").iterdir())
    shop.put(URL, json={"on": False, "asr": False})
    assert put_place(shop, other).status_code == 409


def test_swapped_place_and_swapped_file(shop, tmp_path):
    a, b, c = shop.ids
    other = shop.app_settings.allowed_roots[1]
    (other / "Kosz").mkdir()
    put_place(shop, other / "Kosz")
    job(shop, "trash", ids=[b])
    item = trash(shop)["items"][0]
    file, raw = Path(item["file"]), Path(item["file"]).read_bytes()
    file.write_bytes(b"cudze" * 1000)
    assert "inny plik" in error(shop, "trash/delete", ids=[item["id"]], confirm="na zawsze") and file.exists()
    file.write_bytes(raw)
    (tmp_path / "poza").mkdir()
    (other / "Kosz").rename(other / "Dawny")
    (other / "Kosz").symlink_to(tmp_path / "poza")
    assert "inne miejsce" in error(shop, "trash", ids=[c]) and shop.path[c].exists() and not list((tmp_path / "poza").iterdir())
    assert "inne miejsce" in shop.get(URL).json()["trash"]["problem"]


def test_other_disk(shop):
    """Kosz na innym dysku: odmowa przy wyborze, a gdy dysk zmienił się później, także przy przenoszeniu."""
    b = shop.ids[1]
    kosz = shop.app_settings.allowed_roots[1] / "Kosz"
    with mounted("tmpfs", kosz, "-t", "tmpfs"):
        r = put_place(shop, kosz)
        assert r.status_code == 422 and "innym dysku" in r.json()["detail"]
    assert put_place(shop, kosz).status_code == 200
    with mounted("tmpfs", kosz, "-t", "tmpfs"):
        assert shop.get(URL).json()["trash"]["apart"] == [str(shop.app_settings.default_music_dir)]
        assert "innym dysku" in error(shop, "trash", ids=[b]) and shop.path[b].exists() and not list(kosz.iterdir())
    assert job(shop, "trash", ids=[b])["done"] == 1


def test_same_share_mounted_twice(share, tmp_path):
    """Numer urządzenia jest ten sam, a zmiana nazwy i tak się nie uda."""
    shop, x, disk, _ = share
    b = shop.ids[1]
    second = shop.app_settings.allowed_roots[1] / "drugi"
    with mounted(disk, second, "--bind"):
        assert os.stat(second).st_dev == os.stat(x).st_dev
        r = put_place(shop, second / "Kosz")
        assert r.status_code == 422 and "innym dysku" in r.json()["detail"]
    assert put_place(shop, x / "Kosz").status_code == 200 and job(shop, "trash", ids=[b])["done"] == 1


def test_rename_says_other_disk(shop, monkeypatch):
    b = shop.ids[1]
    with monkeypatch.context() as m:
        m.setattr(filetrash.os, "rename", lambda *a: (_ for _ in ()).throw(OSError(errno.EXDEV, "x")))
        assert "innym dysku" in error(shop, "trash", ids=[b])
    assert shop.path[b].exists() and not query(shop, "SELECT 1 FROM file_trash")
    job(shop, "trash", ids=[b])
    with monkeypatch.context() as m:
        m.setattr(filetrash.os, "rename", lambda *a: (_ for _ in ()).throw(OSError(errno.EXDEV, "x")))
        assert "różnych dyskach" in error(shop, "trash/restore", ids=[trash(shop)["items"][0]["id"]])
    assert trash(shop)["total"] == 1 and Path(trash(shop)["items"][0]["file"]).exists()


def test_share_goes_away_and_comes_back(share):
    shop, x, disk, off = share
    a, b, c = shop.ids
    assert put_place(shop, x / "Kosz").status_code == 200
    job(shop, "trash", ids=[b])
    item = trash(shop)["items"][0]
    with shop.app.state.files.connect() as conn:            # prąd zgasł tuż po przeniesieniu
        conn.execute("UPDATE file_trash SET state = 'moving'")
    off()
    shop.app.state.files.recover()
    assert query(shop, "SELECT state FROM file_trash")[0]["state"] == "moving"                                              # bez dysku niczego nie zgaduje
    assert "udział" in shop.get(URL).json()["trash"]["problem"]
    assert error(shop, "trash", ids=[c]) and query(shop, "SELECT 1 FROM tracks WHERE id = ?", c)
    assert list(x.iterdir()) == []                          # na dysku kontenera nic nie powstało
    with mounted(disk, x, "--bind"):
        shop.app.state.files.recover()
        assert trash(shop)["total"] == 1 and job(shop, "trash/restore", ids=[item["id"]])["done"] == 1 and shop.path[b].exists()


def test_only_the_trash_goes_away(shop, tmp_path):
    """Muzyka jest, a dysk z koszem zniknął: wpis zostaje, bo plik dalej istnieje."""
    b = shop.ids[1]
    other = shop.app_settings.allowed_roots[1]
    (other / "Kosz").mkdir()
    put_place(shop, other / "Kosz")
    job(shop, "trash", ids=[b])
    item = trash(shop)["items"][0]
    with mounted("tmpfs", other, "-t", "tmpfs"):
        for path, extra in (("trash/restore", {}), ("trash/delete", {"confirm": "na zawsze"})):
            assert "niedostępny" in error(shop, path, ids=[item["id"]], **extra)
        assert trash(shop)["total"] == 1
    assert job(shop, "trash/restore", ids=[item["id"]])["done"] == 1 and shop.path[b].exists()
