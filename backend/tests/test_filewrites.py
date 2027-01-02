"""Zapis poprawek w plikach: ten sam dźwięk, te same wyniki w katalogu, a cofnięcie daje plik identyczny co do bajta. Błędy na każdym etapie."""
from __future__ import annotations

import errno
import hashlib
import os
import time
from pathlib import Path

import mutagen
import pytest
from mutagen import id3

from melodex import db, edits, filewrites, folderprobe, lyrics, metadata, scanner, tagcopy
from test_accounts import admin, make_user, other, query  # noqa: F401 — fixtures
from test_api import client, library  # noqa: F401 — fixtures
from test_edits import image, patch, put_cover, scan
from test_tagcopy import CODECS, audio, make_file

URL = "/api/settings/files"
NEW = {"title": "Zażółć gęślą", "artist": "Nowy Wykonawca", "album": "Nowa płyta", "year": 1994, "genre": "Pop", "track_no": 12}
LINES = [{"start": 0.5, "end": 1.2, "text": "Pierwszy wers piosenki"}, {"start": 1.2, "end": 1.9, "text": "drugi jest zaraz potem"},
         {"start": 4.25, "end": 6.0, "text": "a trzeci dopiero po przerwie"}]
TEXT = "\n".join(x["text"] for x in LINES)


def sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def row(c, tid):
    return dict(query(c, "SELECT * FROM tracks WHERE id = ?", tid)[0])


def wait(c, seconds=30):
    end = time.monotonic() + seconds
    while c.app.state.files.running:
        assert time.monotonic() < end, "zadanie nie skończyło się na czas"
        time.sleep(0.02)
    return c.app.state.files.job.out()


def pending(c, **params):
    r = c.get(f"{URL}/pending", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def write_all(c):
    r = c.post(f"{URL}/write", json={"all": pending(c)["mark"]})
    assert r.status_code == 202, r.text
    return wait(c)


def undo(c, *ids):
    r = c.post(f"{URL}/history/undo", json={"ids": list(ids)})
    assert r.status_code == 202, r.text
    return wait(c)


def history(c):
    return c.get(f"{URL}/history").json()


def leftovers(c):
    return [p for p in c.app_settings.default_music_dir.rglob(f"{scanner.TEMP}*")]


def kept(c):
    return list((c.app_settings.data_dir / "cofanie").glob("*")) if (c.app_settings.data_dir / "cofanie").is_dir() else []


def words(c, tid, text=TEXT, lines=LINES, source="manual"):
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        assert lyrics.save(conn, tid, text, source=source, lines=lines, language="pl")


@pytest.fixture()
def shop(admin):  # noqa: F811
    """Po jednym pliku w każdym formacie, a zapisywanie włączone."""
    music = admin.app_settings.default_music_dir / "formaty"
    music.mkdir()
    admin.files = {ext: make_file(music, ext, name=f"nagranie-{ext}") for ext in CODECS}
    scan(admin)
    admin.ids = {ext: query(admin, "SELECT id FROM tracks WHERE path = ?", str(p))[0]["id"] for ext, p in admin.files.items()}
    assert admin.put(URL, json={"on": True, "asr": False}).status_code == 200
    return admin


def correct(c, tid, cover=True, text=True):
    patch(c, tid, **NEW)
    if cover:
        assert put_cover(c, tid, image()).status_code == 200
    if text:
        words(c, tid)


# --- przepis na powrót ------------------------------------------------------------------------

@pytest.mark.parametrize("timed", [True, False])
@pytest.mark.parametrize("ext", CODECS)
def test_recipe_gives_back_every_byte(tmp_path, ext, timed):
    path, jpg = make_file(tmp_path, ext, image()), tmp_path / "okladka.jpg"
    jpg.write_bytes(edits.make_cover(image(color=(200, 0, 0), size=(1200, 1200))))
    src = tagcopy.FileSource(path)
    copy = tagcopy.build(src, tagcopy.Changes(NEW, cover=jpg, words=tagcopy.Words(TEXT, LINES if timed else None, "pl")))
    data = tagcopy.recipe(src, copy)
    new = tmp_path / f"nowy.{ext}"
    new.write_bytes(b"".join(copy.stream()))
    assert b"".join(tagcopy.restored(tagcopy.FileSource(new), data).stream()) == path.read_bytes()
    assert audio(new.read_bytes()) == audio(path.read_bytes())
    meta = metadata.read(new)
    assert (meta.title, meta.artist, meta.has_cover) == (NEW["title"], NEW["artist"], True)
    text, lines = meta.lyrics
    assert text == TEXT
    if timed:
        assert [(x["text"], x["start"]) for x in lines] == [(x["text"], x["start"]) for x in LINES]
        assert [x["end"] for x in lines] == pytest.approx([1.2, 1.9, 6.0])
    else:
        assert lines is None


def test_recipe_of_odd_files(tmp_path):
    """ID3v1 i APE na końcu, dwa tagi pod rząd, M4A z opisem na początku, tekst w kilku miejscach."""
    mp3 = make_file(tmp_path, "mp3", None, "-write_id3v1", "1")
    from mutagen.apev2 import APEv2
    tag = APEv2()
    tag["Title"], tag["Lyrics"] = "stary", "stary tekst w innym tagu"
    tag.save(mp3)
    t = id3.ID3(mp3)
    t.add(id3.USLT(encoding=3, lang="eng", desc="x", text="old words of the song"))
    t.add(id3.TXXX(encoding=3, desc="UNSYNCEDLYRICS", text=["old words of the song"]))
    t.add(id3.SYLT(encoding=3, lang="eng", format=2, type=5, desc="akordy", text=[("Am", 0)]))
    t.save(mp3)
    for path in (mp3, make_file(tmp_path, "m4a", image(), "-movflags", "+faststart", name="szybki")):
        src = tagcopy.FileSource(path)
        copy = tagcopy.build(src, tagcopy.Changes(NEW, words=tagcopy.Words(TEXT, LINES, "pl")))
        new = tmp_path / f"nowy{path.suffix}"
        new.write_bytes(b"".join(copy.stream()))
        assert b"".join(tagcopy.restored(tagcopy.FileSource(new), tagcopy.recipe(src, copy)).stream()) == path.read_bytes()
        assert b"old words" not in new.read_bytes() and "old words".encode("utf-16-le") not in new.read_bytes()
        assert metadata.read(new).lyrics[0] == TEXT
    assert [f.type for f in id3.ID3(tmp_path / "nowy.mp3").getall("SYLT")].count(5) == 1


# --- włącznik i uprawnienia ---------------------------------------------------------------------

def test_off_by_default_and_nothing_works(admin):  # noqa: F811
    body = admin.get(URL).json()
    assert (body["on"], body["asr"], body["pending"], body["folders"]) == (False, False, None, None)
    assert admin.get(f"{URL}/pending").status_code == 409
    for path, json in (("write", {"all": "x"}), ("history/undo", {"ids": [1]}), ("trash", {"ids": [1]}), ("trash/restore", {"ids": [1]}),
                       ("trash/delete", {"ids": [1], "confirm": "na zawsze"}), ("check", None)):
        r = admin.post(f"{URL}/{path}", json=json)
        assert r.status_code == 409 and "wyłączone" in r.json()["detail"], path


def test_bad_bodies(shop):
    for body in ({}, {"on": True}, {"on": 1, "asr": False}, {"on": True, "asr": False, "x": 1}):
        assert shop.put(URL, json=body).status_code == 422
    for body in ({"items": []}, {"items": [{"id": 1}]}, {"items": [{"id": "1", "mark": "x"}]}):
        assert shop.post(f"{URL}/write", json=body).status_code == 422
    assert shop.post(f"{URL}/write", json={}).status_code == 409
    assert shop.post(f"{URL}/trash/delete", json={"ids": [1]}).status_code == 422
    assert shop.post(f"{URL}/trash/delete", json={"ids": [1], "confirm": "tak"}).status_code == 422


# --- zapis i cofnięcie --------------------------------------------------------------------------

@pytest.mark.parametrize("ext", CODECS)
def test_write_and_undo(shop, ext):
    tid, path = shop.ids[ext], shop.files[ext]
    before, original, sound = row(shop, tid), path.read_bytes(), audio(path.read_bytes())
    mode = path.stat().st_mode
    correct(shop, tid)
    listed = pending(shop)
    assert listed["total"] == 1 and listed["items"][0]["track"]["id"] == tid
    fields = {f["field"]: f for f in listed["items"][0]["fields"]}
    assert set(fields) == {*NEW, "cover", "lyrics"} and fields["title"]["new"] == NEW["title"]
    assert fields["lyrics"]["timed"] is True and fields["lyrics"]["old"] is None and "Pierwszy wers" in fields["lyrics"]["new"]

    job = write_all(shop)
    assert (job["done"], job["failed"], job["errors"]) == (1, 0, [])
    data = path.read_bytes()
    assert data != original and audio(data) == sound and path.stat().st_mode == mode and not leftovers(shop)
    meta = metadata.read(path)
    assert (meta.title, meta.artist, meta.album, meta.year, meta.genre, meta.track_no, meta.has_cover) == (*NEW.values(), True) and meta.lyrics[0] == TEXT
    after = row(shop, tid)
    for k in ("id", "path", "mtime", "size", "fingerprint", "added_at", "plays", "downloads", "title", "artist", "main_artist", "cover_edit", "has_lyrics"):
        assert after[k] == (before[k] if k not in NEW and k not in ("main_artist", "cover_edit", "has_lyrics") else after[k]), k
    assert (after["title"], after["has_lyrics"]) == (NEW["title"], 1)
    assert pending(shop)["total"] == 0
    assert shop.get("/api/settings/edits").json()["total"] == 0        # plik mówi już to samo, więc to nie są poprawki
    assert scan(shop) == (0, 0, 0) and row(shop, tid) == after
    assert query(shop, "SELECT source, lines FROM lyrics WHERE track_id = ?", tid)[0]["source"] == "manual"
    # Pobrany plik to dokładnie ten z biblioteki.
    assert shop.get(f"/api/tracks/{tid}/download").content == data

    entry = history(shop)["items"][0]
    assert entry["can_undo"] and entry["track_id"] == tid and history(shop)["bytes"] > 0
    assert undo(shop, entry["id"])["errors"] == []
    assert path.read_bytes() == original and not leftovers(shop) and not kept(shop)
    assert history(shop)["total"] == 0 and pending(shop)["total"] == 1 and row(shop, tid)["title"] == NEW["title"]
    assert row(shop, tid)["mtime"] == before["mtime"] and scan(shop) == (0, 0, 0) and pending(shop)["total"] == 1
    assert write_all(shop)["done"] == 1 and path.read_bytes() == data


def test_reparse_keeps_identity_and_lyrics(shop):
    for tid in shop.ids.values():
        correct(shop, tid)
    assert write_all(shop)["done"] == len(CODECS)
    before = {tid: row(shop, tid) for tid in shop.ids.values()}
    query(shop, "SELECT 1")
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        db.set_setting(conn, "parser_version", -1)
    scan(shop)
    assert {tid: row(shop, tid) for tid in shop.ids.values()} == before
    assert {r["source"] for r in query(shop, "SELECT source FROM lyrics WHERE text = ?", TEXT)} == {"manual"} and pending(shop)["total"] == 0


def test_moved_file_keeps_identity(shop):
    tid, path = shop.ids["flac"], shop.files["flac"]
    correct(shop, tid)
    write_all(shop)
    before = row(shop, tid)
    path.rename(path.with_name("inna nazwa.flac"))
    scan(shop)
    after = row(shop, tid)
    assert after["path"].endswith("inna nazwa.flac") and all(after[k] == before[k] for k in ("mtime", "size", "fingerprint", "disk_mark", "title"))
    assert undo(shop, history(shop)["items"][0]["id"])["errors"] == []        # cofa w nowym miejscu


def test_foreign_change_wins_over_written_edit(shop):
    tid, path = shop.ids["mp3"], shop.files["mp3"]
    correct(shop, tid)
    write_all(shop)
    entry = history(shop)["items"][0]["id"]
    f = mutagen.File(path, easy=True)
    f["title"] = ["Tytuł z innego programu"]
    f.save()
    t = id3.ID3(path)
    t.delall("SYLT"), t.delall("USLT")
    t.add(id3.USLT(encoding=3, lang="pol", desc="", text="Zupełnie inny tekst\nwpisany gdzie indziej"))
    t.save(path)
    os.utime(path, (time.time() + 10,) * 2)
    scan(shop)
    after = row(shop, tid)
    assert after["title"] == "Tytuł z innego programu" and after["artist"] == NEW["artist"] and after["disk_mtime"] is None and after["mtime"] == path.stat().st_mtime
    assert query(shop, "SELECT text FROM lyrics WHERE track_id = ?", tid)[0]["text"].startswith("Zupełnie inny")
    now = path.read_bytes()
    job = undo(shop, entry)
    assert job["failed"] == 1 and "zmienił się już po tym zapisie" in job["errors"][0]["message"] and path.read_bytes() == now


def test_stripped_lyrics_wait_again(shop):
    """Inny program wyrzucił tekst z pliku: praca administratora zostaje i znowu czeka na zapis."""
    tid, path = shop.ids["flac"], shop.files["flac"]
    words(shop, tid)
    write_all(shop)
    f = mutagen.File(path)
    del f["lyrics"]
    f.save()
    os.utime(path, (time.time() + 10,) * 2)
    scan(shop)
    assert query(shop, "SELECT text FROM lyrics WHERE track_id = ?", tid)[0]["text"] == TEXT and pending(shop)["total"] == 1


def test_second_edit_and_undo_order(shop):
    tid, path = shop.ids["ogg"], shop.files["ogg"]
    files = [path.read_bytes()]
    for title in ("Raz", "Dwa"):
        patch(shop, tid, title=title)
        write_all(shop)
        files.append(path.read_bytes())
    newest, oldest = [i["id"] for i in history(shop)["items"]]
    assert [i["can_undo"] for i in history(shop)["items"]] == [True, False]
    assert undo(shop, oldest)["failed"] == 1 and path.read_bytes() == files[2]
    assert undo(shop, newest)["done"] == 1 and path.read_bytes() == files[1] and row(shop, tid)["title"] == "Dwa"
    assert undo(shop, oldest)["done"] == 1 and path.read_bytes() == files[0]
    write_all(shop)
    assert metadata.read(path).title == "Dwa"


def test_several_undone_at_once(shop):
    path, tid = shop.files["opus"], shop.ids["opus"]
    original = path.read_bytes()
    for title in ("Raz", "Dwa", "Trzy"):
        patch(shop, tid, title=title)
        write_all(shop)
    assert undo(shop, *[i["id"] for i in history(shop)["items"]][::-1])["done"] == 3 and path.read_bytes() == original


def test_reverted_after_write_is_a_new_correction(shop):
    tid, path = shop.ids["m4a"], shop.files["m4a"]
    old = row(shop, tid)["title"]
    patch(shop, tid, title="Pomyłka")
    write_all(shop)
    patch(shop, tid, title=old)
    assert pending(shop)["items"][0]["fields"] == [{"field": "title", "old": "Pomyłka", "new": old}]
    write_all(shop)
    assert metadata.read(path).title == old


def test_merged_artist_is_written(shop):
    tid = shop.ids["mp3"]
    patch(shop, shop.ids["flac"], artist="Wspólna Nazwa")
    patch(shop, tid, artist="Stara Nazwa")
    write_all(shop)
    assert shop.post("/api/settings/artist-merges", json={"name": "Stara Nazwa", "into": "Wspólna Nazwa"}).status_code == 200
    found = pending(shop)
    assert [(i["track"]["id"], i["fields"]) for i in found["items"]] == [(tid, [{"field": "artist", "old": "Stara Nazwa", "new": "Wspólna Nazwa"}])]
    assert write_all(shop)["done"] == 1
    assert metadata.read(shop.files["mp3"]).artist == "Wspólna Nazwa" and row(shop, tid)["artist"] == "Wspólna Nazwa" and pending(shop)["total"] == 0


def test_recognised_lyrics_only_on_request(shop):
    words(shop, shop.ids["mp3"], source="asr")
    words(shop, shop.ids["flac"])
    assert [i["track"]["id"] for i in pending(shop)["items"]] == [shop.ids["flac"]]
    shop.put(URL, json={"on": True, "asr": True})
    assert pending(shop)["total"] == 2 and write_all(shop)["done"] == 2
    scan(shop)
    assert [r["source"] for r in query(shop, "SELECT source FROM lyrics WHERE track_id IN (?, ?) ORDER BY source", shop.ids["mp3"], shop.ids["flac"])] == ["asr", "manual"]


def test_empty_lyrics_are_not_written(shop):
    words(shop, shop.ids["mp3"], text="", lines=None)
    assert pending(shop)["total"] == 0


def test_short_lyrics_do_not_come_back(shop):
    words(shop, shop.ids["mp3"], text="la la", lines=None)
    assert write_all(shop)["done"] == 1 and pending(shop)["total"] == 0
    scan(shop)
    assert pending(shop)["total"] == 0


def test_approval_is_for_what_was_shown(shop):
    tid = shop.ids["mp3"]
    patch(shop, tid, title="Pierwsza wersja")
    mark, item = pending(shop)["mark"], pending(shop)["items"][0]
    patch(shop, tid, title="Druga wersja")
    assert shop.post(f"{URL}/write", json={"all": mark}).status_code == 409
    assert shop.post(f"{URL}/write", json={"items": [{"id": tid, "mark": item["mark"]}]}).status_code == 409
    patch(shop, shop.ids["wav"], title="Inny")
    fresh = {i["track"]["id"]: i["mark"] for i in pending(shop)["items"]}
    assert shop.post(f"{URL}/write", json={"items": [{"id": tid, "mark": fresh[tid]}]}).status_code == 202
    assert wait(shop)["done"] == 1 and pending(shop)["total"] == 1


def test_cached_results_stay(shop):
    """Wyniki liczone z dźwięku zostają; nowe są tylko te, które zależą od opisu w pliku."""
    tid = shop.ids["mp3"]
    wave = shop.get(f"/api/tracks/{tid}/waveform").json()
    key = shop.app.state.pitch.path_for(row(shop, tid), 2)
    assert put_cover(shop, tid, image()).status_code == 200
    write_all(shop)
    assert shop.app.state.pitch.path_for(row(shop, tid), 2) == key and shop.get(f"/api/tracks/{tid}/waveform").json() == wave
    assert shop.get(f"/api/tracks/{tid}/cover").status_code == 200
    assert shop.delete(f"/api/tracks/{tid}/edits/cover").status_code in (200, 204, 405)
    assert shop.get(f"/api/tracks/{tid}/cover").status_code == 200


def test_changed_pitch_gets_new_tags(shop):
    """Tonacja policzona przed zapisem ma w środku stary opis, a pobiera się z nowym."""
    tid = shop.ids["mp3"]
    patch(shop, tid, title="Nowy tytuł")
    write_all(shop)
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        r = conn.execute("SELECT * FROM tracks WHERE id = ?", (tid,)).fetchone()
        assert edits.for_download(conn, r, shop.app_settings.cover_edits) is None
        assert edits.for_download(conn, r, shop.app_settings.cover_edits, "+2 półtony").values["title"] == "Nowy tytuł (+2 półtony)"


def test_backup_from_before_the_write(shop):
    """Po przywróceniu starej bazy plik wygląda na zmieniony z zewnątrz, ale poprawki już w nim są."""
    tid = shop.ids["flac"]
    patch(shop, tid, **NEW)
    old = shop.app_settings.db_path.with_name("stara.db")
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        conn.execute("VACUUM INTO ?", (str(old),))
    write_all(shop)
    with db.closing(db.connect(shop.app_settings.db_path)) as conn, db.closing(db.connect(old)) as src:
        src.backup(conn)
    scan(shop)
    assert row(shop, tid)["title"] == NEW["title"] and pending(shop)["total"] == 0


# --- odmowy ---------------------------------------------------------------------------------------

def refused(c, text):
    job = write_all(c)
    assert job["done"] == 0 and job["failed"] == 1 and text in job["errors"][0]["message"], job
    assert not leftovers(c) and not query(c, "SELECT 1 FROM file_writes") and not kept(c)
    return job


def test_changed_linked_and_missing_files_are_left_alone(shop, tmp_path):
    tid, path = shop.ids["mp3"], shop.files["mp3"]
    patch(shop, tid, title="Nowy")
    os.link(path, path.with_name("drugi.bin"))
    before = sha(path)
    refused(shop, "pod kilkoma nazwami")
    path.with_name("drugi.bin").unlink()
    st = path.stat()
    os.utime(path, (st.st_atime, st.st_mtime + 60))
    refused(shop, "zmienił się od ostatniego skanu")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert sha(path) == before
    real = tmp_path / "prawdziwy.mp3"
    path.rename(real)
    path.symlink_to(real)
    refused(shop, "skrót")
    path.unlink()
    refused(shop, "nie ma już na swoim miejscu")


def test_unsupported_file(shop, monkeypatch):
    patch(shop, shop.ids["mp3"], title="Nowy")
    monkeypatch.setattr(tagcopy, "_parts", lambda *a: (_ for _ in ()).throw(ValueError("dziwny")))
    refused(shop, "nietypową budowę")


def test_unmounted_share_stops_the_job(shop):
    patch(shop, shop.ids["mp3"], title="Nowy"), patch(shop, shop.ids["flac"], title="Nowy")
    music = shop.app_settings.default_music_dir
    hidden = music.with_name("odlaczony")
    music.rename(hidden)
    music.mkdir()
    job = write_all(shop)
    assert job["failed"] == 1 and job["halted"] and "niedostępny" in job["halted"] and not list(music.iterdir())
    music.rmdir()
    hidden.rename(music)
    assert write_all(shop)["done"] == 2


def test_full_disk(shop, monkeypatch):
    patch(shop, shop.ids["mp3"], title="Nowy")
    monkeypatch.setattr(filewrites, "SPARE", 10**18)
    assert "brakuje miejsca" in refused(shop, "brakuje miejsca")["halted"]
    monkeypatch.setattr(filewrites, "SPARE", 0)
    monkeypatch.setattr(filewrites, "DATA_SPARE", 10**18)
    refused(shop, "W kontenerze Melodexa")


# --- błędy i nagłe wyłączenie na każdym etapie -------------------------------------------------------

class Dead(BaseException):
    """Koniec procesu: żaden kod po tym miejscu już się nie wykonuje."""


def _nth(real, n, exc):
    calls = {"n": 0}

    def fake(*a, **k):
        calls["n"] += 1
        if calls["n"] == n:
            raise exc
        return real(*a, **k)
    return fake


STEPS = {"zapis": (filewrites.os, "fsync"), "właściciel i czas": (filewrites.os, "utime"), "sprawdzenie": (tagcopy, "restored"), "odczyt": (filewrites.metadata, "read"),
         "dane do cofania": (filewrites, "_atomic_write"), "zamiana": (filewrites.os, "replace")}


@pytest.mark.parametrize("code", [errno.EIO, errno.ENOSPC, errno.EACCES, errno.ESTALE, errno.EROFS])
@pytest.mark.parametrize("step", STEPS)
def test_error_at_every_step_of_writing(shop, monkeypatch, step, code):
    tid, path = shop.ids["ogg"], shop.files["ogg"]
    correct(shop, tid)
    original, (where, name) = path.read_bytes(), STEPS[step]
    monkeypatch.setattr(filewrites, "PAUSE", 0)
    real = getattr(where, name)

    def broken(*a, **k):
        # os.replace służy też do zapisu danych w katalogu Melodexa; psujemy tylko zamianę utworu
        if name == "replace" and Path(a[1]) != path:
            return real(*a, **k)
        raise OSError(code, os.strerror(code))
    with monkeypatch.context() as m:
        m.setattr(where, name, broken)
        job = write_all(shop)
    assert job["failed"] == 1 and job["errors"][0]["message"], job
    assert path.read_bytes() == original and not leftovers(shop) and not kept(shop)
    assert not query(shop, "SELECT 1 FROM file_writes") and pending(shop)["total"] == 1
    assert write_all(shop)["done"] == 1 and history(shop)["total"] == 1


@pytest.mark.parametrize("when", ["przed", "po"])
@pytest.mark.parametrize("step", [*STEPS, "katalog"])
@pytest.mark.parametrize("action", ["write", "undo"])
def test_power_loss_at_every_step(shop, monkeypatch, action, step, when):
    """Proces ginie tuż przed albo tuż po kroku. Plik jest zawsze cały, a następny start doprowadza sprawę do końca."""
    tid, path = shop.ids["m4a"], shop.files["m4a"]
    correct(shop, tid)
    service = shop.app.state.files
    first = path.read_bytes()
    if action == "undo":
        write_all(shop)
    now = path.read_bytes()
    where, name = {**STEPS, "katalog": (service.scanner, "refresh")}[step]
    real = getattr(where, name)

    def dying(*a, **k):
        if name == "replace" and Path(a[1]) != path:
            return real(*a, **k)
        if when == "po":
            real(*a, **k)
        raise Dead
    with monkeypatch.context() as m, service.connect() as conn:
        m.setattr(where, name, dying)
        m.setattr(service, "_after_error", lambda conn, entry, exc: (_ for _ in ()).throw(exc))
        real_settle = service._settle
        m.setattr(service, "_settle", lambda c, e: (_ for _ in ()).throw(Dead()) if step == "zamiana" else real_settle(c, e))
        try:
            if action == "write":
                service.write(conn, tid, filewrites.pending(conn, shop.app_settings.cover_edits, False, tid)[0].mark)
            else:
                service.undo(conn, query(shop, "SELECT id FROM file_writes")[0]["id"])
        except Dead:
            pass
    middle = path.read_bytes()
    assert audio(middle) == audio(first)
    scan(shop)                      # skan może trafić na sam środek
    service.recover()
    assert path.read_bytes() == middle and not leftovers(shop)
    assert not query(shop, "SELECT 1 FROM file_writes WHERE state != 'done'")
    changed = middle != now
    written = changed if action == "write" else not changed
    for p in kept(shop):            # dane, których wpis już albo jeszcze nie istnieje, znikają po dobie
        os.utime(p, (1, 1))
    service.recover()
    assert pending(shop)["total"] == (0 if written else 1) and history(shop)["total"] == int(written) and len(kept(shop)) == int(written)
    assert row(shop, tid)["title"] == NEW["title"] and scan(shop) == (0, 0, 0)
    if written:
        assert undo(shop, history(shop)["items"][0]["id"])["errors"] == []
        assert path.read_bytes() == first


def test_server_lost_the_target_during_rename(shop, monkeypatch):
    """Niektóre serwery plików kasują stary plik, zanim nazwą nowy. Gotowy nowy plik wtedy zajmuje jego miejsce."""
    tid, path = shop.ids["mp3"], shop.files["mp3"]
    patch(shop, tid, title="Nowy")
    real, calls = os.replace, []

    def half(a, b):
        if Path(b) == path and not calls:
            calls.append(1)
            os.unlink(b)
            raise OSError(errno.EIO, "zerwane połączenie")
        return real(a, b)
    monkeypatch.setattr(filewrites.os, "replace", half)
    assert write_all(shop)["done"] == 1 and metadata.read(path).title == "Nowy" and not leftovers(shop)


def test_share_lost_during_write_waits(shop, monkeypatch):
    """Udział zniknął w połowie i nie da się nawet sprawdzić, co jest na dysku: niczego nie zgadujemy, rozstrzygnie następna próba."""
    tid, path = shop.ids["mp3"], shop.files["mp3"]
    patch(shop, tid, title="Nowy")
    original = path.read_bytes()
    with monkeypatch.context() as m:
        m.setattr(filewrites, "_mark", lambda p: (_ for _ in ()).throw(OSError(errno.ENOTCONN, "x")))
        m.setattr(filewrites.os, "replace", lambda a, b, real=os.replace: real(a, b) if Path(b) != path else (_ for _ in ()).throw(OSError(errno.ENOTCONN, "x")))
        job = write_all(shop)
        assert job["halted"] and len(query(shop, "SELECT 1 FROM file_writes WHERE state = 'writing'")) == 1
        shop.app.state.files.recover()
        assert len(leftovers(shop)) == 1
    assert path.read_bytes() == original
    shop.app.state.files.recover()
    assert not leftovers(shop) and not query(shop, "SELECT 1 FROM file_writes") and pending(shop)["total"] == 1


def test_locked_file_is_tried_again(shop, monkeypatch):
    path = shop.files["mp3"]
    patch(shop, shop.ids["mp3"], title="Nowy")
    monkeypatch.setattr(filewrites, "PAUSE", 0)
    real, left = os.replace, [3]

    def busy(a, b):
        if Path(b) == path and left[0]:
            left[0] -= 1
            raise OSError(errno.EBUSY, "zajęty")
        return real(a, b)
    monkeypatch.setattr(filewrites.os, "replace", busy)
    assert write_all(shop)["done"] == 1


def test_file_replaced_while_writing(shop, monkeypatch):
    path = shop.files["mp3"]
    patch(shop, shop.ids["mp3"], title="Nowy")
    real = filewrites._atomic_write

    def meanwhile(target, data):
        path.write_bytes(path.read_bytes() + b"\0")
        return real(target, data)
    monkeypatch.setattr(filewrites, "_atomic_write", meanwhile)
    refused(shop, "w trakcie zapisu")


def test_damaged_copy_never_gets_in(shop, monkeypatch):
    path = shop.files["flac"]
    patch(shop, shop.ids["flac"], title="Nowy")
    before, real = sha(path), filewrites.FileService._stage

    def flipped(p, st, temp, copy):
        real(p, st, temp, copy)
        with open(temp, "r+b") as f:
            f.seek(-100, 2)
            byte = f.read(1)
            f.seek(-100, 2)
            f.write(bytes([byte[0] ^ 1]))
    monkeypatch.setattr(filewrites.FileService, "_stage", staticmethod(flipped))
    refused(shop, "nie zgadza się z oryginałem")
    assert sha(path) == before


def test_scan_during_the_write(shop, monkeypatch):
    """Skan czytający plik w chwili zamiany nie może uznać zapisu za obcą zmianę."""
    tid = shop.ids["mp3"]
    correct(shop, tid)
    before = row(shop, tid)
    real = shop.app.state.scanner.refresh

    def late(*a):
        scan(shop)
        return real(*a)
    monkeypatch.setattr(shop.app.state.scanner, "refresh", late)
    # skan w innym wątku czeka na swoją transakcję, więc wołamy go przed transakcją odświeżenia
    assert write_all(shop)["done"] == 1
    after = row(shop, tid)
    assert (after["mtime"], after["fingerprint"]) == (before["mtime"], before["fingerprint"]) and after["disk_mark"] and pending(shop)["total"] == 0


def test_orphans_are_swept(shop):
    music = shop.app_settings.default_music_dir
    old, young = music / f"{scanner.TEMP}stary.mp3", music / f"{scanner.TEMP}nowy.mp3"
    for p in (old, young):
        p.write_bytes(b"x")
    os.utime(old, (1, 1))
    shop.app.state.scanner.scan_blocking()
    shop.app.state.files.recover()
    assert not old.exists() and young.exists()


def test_stop_and_one_job_at_a_time(shop, monkeypatch):
    for tid in shop.ids.values():
        patch(shop, tid, title="Nowy")
    service = shop.app.state.files
    real = service.write

    def slow(*a):
        service.cancel()
        assert shop.post(f"{URL}/write", json={"all": pending(shop)["mark"]}).status_code == 409
        assert shop.put(URL, json={"on": False, "asr": False}).status_code == 409
        assert shop.get(URL).json()["job"]["current"]
        return real(*a)
    monkeypatch.setattr(service, "write", slow)
    job = write_all(shop)
    assert job["done"] == 1 and job["stopping"] and pending(shop)["total"] == len(CODECS) - 1
    assert shop.delete(f"{URL}/job").json()["job"] is None


def test_forget_history_frees_space(shop):
    patch(shop, shop.ids["mp3"], title="Nowy")
    write_all(shop)
    assert kept(shop)
    assert shop.delete(f"{URL}/history").json()["history"] == {"total": 0, "bytes": 0} and not kept(shop)
    assert row(shop, shop.ids["mp3"])["title"] == "Nowy" and pending(shop)["total"] == 0


# --- sprawdzanie folderów ------------------------------------------------------------------------------

def test_probe(shop, monkeypatch):
    body = shop.post(f"{URL}/check").json()["folders"]
    assert [f["state"] for f in body] == ["ok"] and not leftovers(shop)
    music = str(shop.app_settings.default_music_dir)

    def state(**k):
        return folderprobe.check([(music, None)], write=True, **k)[0]
    for code, wanted in ((errno.EROFS, "readonly"), (errno.EACCES, "denied"), (errno.ENOSPC, "full"), (errno.EHOSTDOWN, "stuck"), (errno.EINVAL, "error")):
        with monkeypatch.context() as m:
            m.setattr(folderprobe, "_try", lambda d, code=code: (_ for _ in ()).throw(OSError(code, os.strerror(code))))
            found = state()
            assert found["state"] == wanted and found["message"] and (found["help"] or wanted == "error"), found
    assert folderprobe.check([(music + "/nie-ma", None)], write=False)[0]["state"] == "missing"
    with monkeypatch.context() as m:
        m.setattr(folderprobe, "WAIT", 0.05)
        m.setattr(folderprobe, "_check", lambda *a: time.sleep(0.5))
        assert state()["state"] == "stuck"
    assert "ro=1" in folderprobe._readonly("/mnt/muzyka")["help"] and "/mnt" in folderprobe._readonly("/srv/muzyka")["help"]
