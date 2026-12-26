"""Utwory przeżywają zmianę nazwy i folderu, a zwolnione id nie wraca do obiegu."""
from __future__ import annotations

import os
import shutil

import pytest

from melodex import db, lyrics, metadata, scanner
from test_accounts import query
from test_api import by_title, client, library, sine, tracks  # noqa: F401 — fixtures


@pytest.fixture()
def lib(client):
    """Biblioteka z kompletem danych przy „Boten Anna”: liczniki, tekst, tonacja, demo."""
    client.dir = client.app_settings.default_music_dir
    client.anna = client.dir / "Basshunter - Boten Anna (Official Video).mp3"
    t = client.track = by_title(client, "Boten Anna")
    with db.closing(db.connect(client.app_settings.db_path)) as conn:
        conn.execute("UPDATE tracks SET plays = 7, downloads = 3, added_at = '2020-01-01T00:00:00Z' WHERE id = ?", (t["id"],))
        lyrics.save(conn, t["id"], "jag känner en bot", source="asr", language="sv")
        conn.execute("INSERT INTO track_keys(track_id, manual_tonic, manual_mode) VALUES(?, 9, 'minor')", (t["id"],))
        conn.execute("INSERT INTO track_demos(track_id, manual_start, manual_duration) VALUES(?, 1, 1)", (t["id"],))
    return client


def scan(c):
    c.app.state.scanner.scan_blocking()
    st = c.app.state.scanner.state.snapshot()
    assert st["errors"] == 0, st
    return st["added"], st["updated"], st["removed"]


def path_of(c, track_id):
    rows = query(c, "SELECT path FROM tracks WHERE id = ?", track_id)
    return rows[0]["path"] if rows else None


def test_rename_and_move_keep_everything(lib):
    tid = lib.track["id"]
    folder = lib.dir / "Szwecja" / "2006"
    folder.mkdir(parents=True)
    lib.anna.rename(folder / "Basshunter - Boten Anna.mp3")
    assert scan(lib) == (0, 1, 0)
    r = query(lib, "SELECT * FROM tracks WHERE id = ?", tid)[0]
    assert r["path"] == str(folder / "Basshunter - Boten Anna.mp3") and r["folder"] == str(folder)
    assert (r["plays"], r["downloads"], r["added_at"], r["has_lyrics"]) == (7, 3, "2020-01-01T00:00:00Z", 1)
    assert query(lib, "SELECT manual_tonic FROM track_keys WHERE track_id = ?", tid)[0][0] == 9
    assert query(lib, "SELECT manual_start FROM track_demos WHERE track_id = ?", tid)[0][0] == 1
    assert [t["id"] for t in tracks(lib, q="kanner")["items"]] == [tid]  # indeks wyszukiwarki też
    assert lib.get(f"/api/tracks/{tid}/stream").status_code == 200
    assert scan(lib) == (0, 0, 0)


def test_whole_folder_with_copies(lib):
    """Zmiana nazwy folderu, w którym leżą dwie kopie tego samego pliku: rozróżnia je niezmieniona nazwa."""
    old = lib.dir / "Stary"
    old.mkdir()
    for name in ("a.mp3", "b.mp3"):
        shutil.copy2(lib.anna, old / name)
    assert scan(lib) == (2, 0, 0)
    before = {os.path.basename(r["path"]): r["id"] for r in query(lib, "SELECT id, path FROM tracks WHERE folder = ?", str(old))}
    old.rename(lib.dir / "Nowy")
    assert scan(lib) == (0, 2, 0)
    assert {os.path.basename(r["path"]): r["id"] for r in query(lib, "SELECT id, path FROM tracks WHERE folder = ?", str(lib.dir / "Nowy"))} == before


def test_ambiguous_copies_are_not_guessed(lib):
    copy = lib.dir / "kopia.mp3"
    shutil.copy2(lib.anna, copy)
    scan(lib)
    old = {r["id"] for r in query(lib, "SELECT id FROM tracks")}
    lib.anna.rename(lib.dir / "x.mp3")
    copy.rename(lib.dir / "y.mp3")
    assert scan(lib) == (2, 0, 2)
    new = {r["id"] for r in query(lib, "SELECT id FROM tracks WHERE path IN (?, ?)", str(lib.dir / "x.mp3"), str(lib.dir / "y.mp3"))}
    assert len(new) == 2 and not new & old


def test_copy_is_a_new_track(lib):
    shutil.copy2(lib.anna, lib.dir / "kopia.mp3")
    assert scan(lib) == (1, 0, 0) and path_of(lib, lib.track["id"]) == str(lib.anna)


def test_different_file_of_same_size_is_not_a_move(lib):
    data = bytearray(lib.anna.read_bytes())
    data[len(data) // 2] ^= 0xFF  # ten sam rozmiar, inny środek
    stt = lib.anna.stat()
    lib.anna.unlink()
    other = lib.dir / "Inny - Utwór.mp3"
    other.write_bytes(data)
    os.utime(other, (stt.st_atime, stt.st_mtime))
    assert scan(lib) == (1, 0, 1) and path_of(lib, lib.track["id"]) is None


def test_released_id_is_never_reused(lib):
    last = query(lib, "SELECT MAX(id) FROM tracks")[0][0]
    os.unlink(path_of(lib, last))
    assert scan(lib)[2] == 1
    sine(lib.dir / "Nowy - Utwór.mp3", 1)
    assert scan(lib) == (1, 0, 0)
    assert by_title(lib, "Utwór")["id"] == last + 1
    os.unlink(lib.dir / "Nowy - Utwór.mp3")
    scan(lib)
    sine(lib.dir / "Jeszcze - Nowszy.mp3", 2)
    scan(lib)
    assert by_title(lib, "Nowszy")["id"] == last + 2


def test_file_returns_after_removal(lib):
    tid, aside = lib.track["id"], lib.dir.parent / "obok.mp3"
    lib.anna.rename(aside)
    assert scan(lib) == (0, 0, 1)
    aside.rename(lib.dir / "Zupełnie inna nazwa.mp3")
    assert scan(lib) == (1, 0, 0)
    assert path_of(lib, tid) == str(lib.dir / "Zupełnie inna nazwa.mp3") and not query(lib, "SELECT 1 FROM gone_tracks WHERE id = ?", tid)
    assert query(lib, "SELECT plays FROM tracks WHERE id = ?", tid)[0][0] == 0  # liczniki sprzed usunięcia nie wracają


def test_returns_with_new_tags_only_if_same_song(lib):
    path = lib.dir / "peja.mp3"
    tid = query(lib, "SELECT id FROM tracks WHERE path = ?", str(path))[0][0]
    for title, same in (("Życie nie rozpieszcza", True), ("Coś innego", False)):
        path.unlink()
        assert scan(lib) == (0, 0, 1)
        sine(path, 5, 500, ("-metadata", f"title={title}", "-metadata", "artist=Peja, Słoń"))  # inna treść, ta sama ścieżka
        assert scan(lib) == (1, 0, 0)
        assert (path_of(lib, tid) == str(path)) is same


def test_unreadable_new_file_does_not_lose_the_track(lib, monkeypatch):
    lib.anna.rename(lib.dir / "nowa.mp3")
    real = metadata.read
    monkeypatch.setattr(metadata, "read", lambda p: (_ for _ in ()).throw(OSError("dysk")) if p.name == "nowa.mp3" else real(p))
    lib.app.state.scanner.scan_blocking()
    assert path_of(lib, lib.track["id"]) == str(lib.anna)
    monkeypatch.undo()
    assert scan(lib) == (0, 1, 0) and path_of(lib, lib.track["id"]) == str(lib.dir / "nowa.mp3")


def test_old_rows_get_fingerprints_without_rescan(lib):
    with db.closing(db.connect(lib.app_settings.db_path)) as conn:
        conn.execute("UPDATE tracks SET fingerprint = NULL")
    assert scan(lib) == (0, 0, 0)
    for r in query(lib, "SELECT path, size, fingerprint FROM tracks"):
        assert r["fingerprint"] == scanner.fingerprint(r["path"], r["size"])


def test_filling_yields_to_new_scan(lib):
    sc = lib.app.state.scanner
    with db.closing(db.connect(lib.app_settings.db_path)) as conn:
        conn.execute("UPDATE tracks SET fingerprint = NULL")
    with sc._run_lock:
        sc._fill_fingerprints()
    assert query(lib, "SELECT COUNT(*) FROM tracks WHERE fingerprint IS NULL")[0][0] == 4


def test_pair():
    assert scanner.pair({"n": "1"}, {"o": (5, "1"), "p": (6, "2")}) == {"n": 5}
    assert scanner.pair({"n": "1", "m": "1"}, {"o": (5, "1")}) == {}
    assert scanner.pair({"x/a": "1", "x/b": "1"}, {"y/a": (5, "1"), "y/b": (6, "1")}) == {"x/a": 5, "x/b": 6}
