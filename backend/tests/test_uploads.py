"""Wgrywanie utworów przez stronę: folder, części i wznawianie, złe pliki, nazwy, wyścig ze skanem, usuwanie."""
from __future__ import annotations

import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from mutagen.id3 import ID3, USLT
from PIL import Image

from melodex import cli, db, main, metadata, pitch, scanner, uploads
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import by_title, client, ffmpeg, library, sine, tracks  # noqa: F401 — fixtures
from test_backup import make, reboot, restore

URL, SETTINGS = "/api/uploads", "/api/settings/uploads"


@pytest.fixture(scope="session")
def songs(tmp_path_factory):
    """Pliki, które ktoś ma na swoim komputerze: nazwa -> treść."""
    root, cover = tmp_path_factory.mktemp("songs"), None
    cover = root / "cover.png"
    Image.new("RGB", (300, 300), (10, 90, 200)).save(cover)
    raw = root / "raw.mp3"
    sine(raw, 4, 520, ("-b:a", "192k"))
    ffmpeg("-i", str(raw), "-i", str(cover), "-map", "0", "-map", "1", "-c", "copy", "-id3v2_version", "3", "-metadata", "title=Nowa Piosenka",
           "-metadata", "artist=Zespół Żółty", "-metadata", "genre=Rock", str(root / "tagi.mp3"))
    tags = ID3(root / "tagi.mp3")
    tags.add(USLT(encoding=3, lang="pol", desc="", text="pierwszy wers\ndrugi wers\ntrzeci"))
    tags.save()
    sine(root / "bez tagow.mp3", 2, 300)
    sine(root / "inna.mp3", 3, 700)
    sine(root / "cisza.flac", 2, 200)
    return SimpleNamespace(**{p.stem.replace(" ", "_"): p.read_bytes() for p in root.iterdir() if p.suffix in (".mp3", ".flac")})


@pytest.fixture()
def shop(admin, monkeypatch):  # noqa: F811
    """Administrator z włączonym wgrywaniem do folderu w kontenerze. Dysk testowy bywa mały, więc bez zapasu miejsca."""
    monkeypatch.setattr(uploads, "RESERVE", 0)
    admin.uploads, admin.own = admin.app.state.uploads, admin.app_settings.uploads_dir
    r = switch(admin, admin.own)
    assert r.status_code == 200, r.text
    return admin


def switch(c, folder=None, on=True):
    return c.put(SETTINGS, json={"on": on, **({"folder": str(folder)} if folder else {})})


def begin(c, name, size):
    r = c.post(URL, json={"name": name, "size": size})
    assert r.status_code == 201, r.text
    return f"{URL}/{r.json()['id']}"


def put(c, url, data, offset=0):
    return c.put(url, params={"offset": offset}, content=data)


def send(c, name, data, part=30_000):
    """Cały plik w częściach; odpowiedź na zakończenie."""
    url, at = begin(c, name, len(data)), 0
    while at < len(data):
        r = put(c, url, data[at:at + part], at)
        assert r.status_code == 200, r.text
        at = r.json()["received"]
    return c.post(f"{url}/finish")


def files(folder):
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())


def scan(c):
    c.app.state.scanner.scan_blocking()
    st = c.app.state.scanner.state.snapshot()
    return st["added"], st["updated"], st["removed"]


def setting(c, key):
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        return db.get_setting(conn, key)


# --- włącznik i folder --------------------------------------------------------------------

def test_off_until_folder_is_chosen(admin):
    s = admin.get(SETTINGS).json()
    assert (s["on"], s["folder"], s["problem"], s["room_bytes"]) == (False, None, None, None)
    assert s["own_folder"] == str(admin.app_settings.uploads_dir) and not admin.app_settings.uploads_dir.exists()
    assert ".mp3" in s["formats"] and s["part_bytes"] <= 8 * 1024 ** 2
    assert switch(admin).status_code == 422 and "wybierz folder" in switch(admin).json()["detail"]
    for r in (admin.post(URL, json={"name": "a.mp3", "size": 10}), admin.get(f"{URL}/{'0' * 32}"), put(admin, f"{URL}/{'0' * 32}", b"x"),
              admin.post(f"{URL}/{'0' * 32}/finish"), admin.delete(f"{URL}/tracks/1")):
        assert r.status_code == 409 and "wyłączone" in r.json()["detail"]
    assert admin.get(URL).json() == {"total": 0, "items": []}
    assert "uploads" not in me(admin)["features"] and admin.get("/api/settings").json()["uploads_folder"] is None


def test_only_for_admin(shop, songs):
    """Reguły dostępu wszystkich tras pilnuje test_access.py; tu zwykłe konto z pełnym dostępem i gość na włączonej funkcji."""
    user, guest = make_user(shop, can_download=True), other(shop)
    url = begin(shop, "a.mp3", 10)
    for c, status in ((user, 403), (guest, 401)):
        assert [r.status_code for r in (c.get(SETTINGS), c.post(URL, json={"name": "a.mp3", "size": 10}), put(c, url, b"x"), c.get(URL), c.delete(url))] == [status] * 5
        assert "uploads" not in me(c)["features"]
    assert shop.get(url).json()["received"] == 0 and "uploads" in me(shop)["features"]


def test_folder_in_container_is_an_ordinary_library_folder(shop):
    own, s = str(shop.own), shop.get("/api/settings").json()
    assert shop.own.is_dir() and s["library_dirs"][-1] == own == s["uploads_folder"] and len(s["library_dirs"]) == 2
    # Zapis listy folderów przepuszcza dokładnie tę jedną ścieżkę spoza dozwolonych lokalizacji.
    save = lambda dirs: shop.put("/api/settings", json={"library_dirs": dirs, "scan_interval": 0})  # noqa: E731
    assert save(s["library_dirs"]).status_code == 200
    (shop.own / "w srodku").mkdir()
    for bad in (shop.app_settings.data_dir, shop.app_settings.data_dir / "cache", shop.own / "w srodku", shop.own / ".." / "cache"):
        r = save([own, str(bad)])
        assert r.status_code == 422 and "poza dozwolonymi" in r.json()["detail"], bad
    assert switch(shop, on=False).json()["on"] is False
    assert shop.get("/api/settings").json()["library_dirs"] == s["library_dirs"]   # wyłączenie niczego nie usuwa
    assert switch(shop).json()["folder"] == own and len(setting(shop, "library_dirs")) == 2


def test_folders_that_are_refused(admin, monkeypatch):
    s, music, free = admin.app_settings, admin.app_settings.default_music_dir, admin.app_settings.allowed_roots[1]
    (free / "lib" / "deep").mkdir(parents=True)
    assert admin.put("/api/settings", json={"library_dirs": [str(music), str(free / "lib")], "scan_interval": 0}).status_code == 200
    os.symlink(music, free / "skrot")
    os.symlink(music / "Album FLAC", free / "skrot2")
    (free / pitch.CACHE_DIRNAME / "x").mkdir(parents=True)
    monkeypatch.setattr(admin.app.state.pitch, "cache_dir", free / "tony")
    (free / "tony").mkdir()
    for folder, why in ((music, "Twoja muzyka"), (free / "lib", "Twoja muzyka"), (music / "Album FLAC", "wewnątrz"), (free / "lib" / "deep", "wewnątrz"), (free, "leży folder z muzyką"),
                        (free / "skrot", "Twoja muzyka"), (free / "skrot2", "wewnątrz"), (free / pitch.CACHE_DIRNAME, "tonacji"), (free / "tony", "tonacji"),
                        (free / "nie-ma", "nie istnieje"), ("/etc", "poza dozwolonymi"), ("wzgledny", "poza dozwolonymi"), (s.data_dir / "cache", "poza dozwolonymi"),
                        (s.data_dir / "wgrane" / "..", "poza dozwolonymi")):
        for r in (admin.post(f"{SETTINGS}/check", json={"folder": str(folder)}), switch(admin, folder)):
            assert r.status_code == 422 and why in r.json()["detail"], (folder, r.text)
    good = free / "dobry"
    good.mkdir()

    def fail(folder):
        raise OSError(30, "Read-only file system")
    with monkeypatch.context() as m:
        m.setattr(pitch, "check_writable", fail)
        assert "tylko do odczytu" in switch(admin, good).json()["detail"]
    assert setting(admin, "uploads") is None and len(setting(admin, "library_dirs")) == 2
    r = admin.post(f"{SETTINGS}/check", json={"folder": str(good)}).json()
    assert r["folder"] == str(good) and r["has_audio"] is False and list(good.iterdir()) == []
    shutil.copy(music / "peja.mp3", good)
    assert admin.post(f"{SETTINGS}/check", json={"folder": str(good)}).json()["has_audio"] is True


def test_data_folder_inside_allowed_root_is_refused(admin):
    s = admin.app_settings
    object.__setattr__(s, "allowed_roots", (s.data_dir.parent,))
    for folder in (s.data_dir, s.data_dir / "cache", s.data_dir.parent):
        r = switch(admin, folder)
        assert r.status_code == 422, folder


def test_existing_music_in_chosen_folder_shows_up(admin, monkeypatch):
    folder, scans = admin.app_settings.allowed_roots[1] / "moje", []
    folder.mkdir()
    monkeypatch.setattr(admin.app.state.scanner, "start_async", lambda: scans.append(1))
    assert switch(admin, folder).status_code == 200 and not scans   # pusty: nie ma czego skanować
    switch(admin, on=False)
    admin.put("/api/settings", json={"library_dirs": [str(admin.app_settings.default_music_dir)], "scan_interval": 0})
    shutil.copy(admin.app_settings.default_music_dir / "peja.mp3", folder / "x.mp3")
    scans.clear()
    assert switch(admin, folder).status_code == 200 and scans == [1]


def test_removing_folder_from_library_turns_uploads_off(shop, songs):
    t = send(shop, "Ktoś - Coś.mp3", songs.bez_tagow).json()["track"]
    url = begin(shop, "b.mp3", 100)
    put(shop, url, b"x" * 50)
    r = shop.put("/api/settings", json={"library_dirs": [str(shop.app_settings.default_music_dir)], "scan_interval": 0})
    assert r.status_code == 200 and r.json()["uploads_folder"] is None and "uploads" not in me(shop)["features"]
    assert put(shop, url, b"x" * 50, 50).status_code == 409
    assert files(shop.own) == ["Ktoś - Coś.mp3"]   # sam plik zostaje, znika tylko niedokończony
    scan(shop)
    assert shop.get(f"/api/tracks/{t['id']}").status_code == 404
    # Dodany z powrotem jako zwykły folder nie przyjmuje plików, dopóki ktoś tego nie włączy.
    dirs = [str(shop.app_settings.default_music_dir), str(shop.own)]
    assert shop.put("/api/settings", json={"library_dirs": dirs, "scan_interval": 0}).json()["uploads_folder"] is None
    scan(shop)
    assert shop.get(f"/api/tracks/{t['id']}").status_code == 200 and switch(shop).json()["on"] is True


def test_changing_folder_keeps_old_tracks(shop, songs):
    first = send(shop, "Pierwszy.mp3", songs.bez_tagow).json()["track"]
    begin(shop, "porzucony.mp3", 100)
    new = shop.app_settings.allowed_roots[1] / "nowy"
    new.mkdir()
    s = switch(shop, new).json()
    assert s["folder"] == str(new) and setting(shop, "library_dirs")[1:] == [str(shop.own), str(new)] and files(shop.own) == ["Pierwszy.mp3"]
    second = send(shop, "Drugi.mp3", songs.inna).json()["track"]
    assert files(new) == ["Drugi.mp3"] and [x["track"]["id"] for x in shop.get(URL).json()["items"]] == [second["id"]]
    assert shop.delete(f"{URL}/tracks/{first['id']}").status_code == 409 and (shop.own / "Pierwszy.mp3").exists()
    scan(shop)
    assert {t["id"] for t in tracks(shop, limit=100)["items"]} >= {first["id"], second["id"]}
    assert switch(shop, shop.own).status_code == 200   # powrót do folderu, który był już do tego używany
    assert shop.delete(f"{URL}/tracks/{first['id']}").status_code == 204


def test_music_folder_cannot_wrap_uploads(shop):
    outer = shop.app_settings.allowed_roots[1]
    (outer / "wgrane").mkdir()
    switch(shop, outer / "wgrane")
    dirs = setting(shop, "library_dirs")
    r = shop.put("/api/settings", json={"library_dirs": [*dirs, str(outer)], "scan_interval": 0})
    assert r.status_code == 422 and "osobne" in r.json()["detail"] and setting(shop, "library_dirs") == dirs
    # Innymi drogami (konsola, kopia zapasowa) się da, więc folder jest sprawdzany także przed każdym zapisem.
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        db.set_setting(conn, "library_dirs", [*dirs, str(outer)])
    assert "wewnątrz folderu z muzyką" in shop.get(SETTINGS).json()["problem"]
    assert shop.post(URL, json={"name": "a.mp3", "size": 10}).status_code == 409


def test_folder_that_disappeared_or_became_a_link(shop, songs):
    shutil.rmtree(shop.own)
    assert "nie istnieje" in shop.get(SETTINGS).json()["problem"]
    os.symlink(shop.app_settings.default_music_dir, shop.own)
    before = files(shop.app_settings.default_music_dir)
    for r in (shop.post(URL, json={"name": "a.mp3", "size": 10}), switch(shop), shop.delete(f"{URL}/tracks/1")):
        assert r.status_code in (409, 422), r.text
    assert files(shop.app_settings.default_music_dir) == before


def test_console_and_backup_accept_the_folder(shop, monkeypatch, capsys):
    shop.app.state.backup.restart_soon = lambda: None
    assert restore(shop, make(shop)).status_code == 202
    again = reboot(shop)
    assert db_dirs(again) == [str(shop.app_settings.default_music_dir), str(shop.own)]
    monkeypatch.setattr(cli, "load_settings", lambda: shop.app_settings)
    assert cli.main(["set-library", str(shop.own)]) == 0 and cli.main(["set-library", str(shop.app_settings.data_dir)]) == 2


def db_dirs(c):
    return setting(c, "library_dirs")


# --- przesyłanie --------------------------------------------------------------------------

def test_track_appears_without_scanning(shop, songs):
    last = shop.app.state.scanner.state.last_scan
    before = tracks(shop)["total"]
    r = send(shop, "Zespół Żółty - Nowa Piosenka.mp3", songs.tagi)
    assert r.status_code == 200, r.text
    t = r.json()["track"]
    assert r.json()["status"] == "added" and r.json()["versions"] == []
    assert (t["title"], t["artist"], t["genre"], t["has_cover"], t["has_lyrics"], t["bitrate"] // 10) == ("Nowa Piosenka", "Zespół Żółty", "Rock", True, True, 19)
    assert tracks(shop)["total"] == before + 1 and [x["id"] for x in tracks(shop, q="zespol zolty")["items"]] == [t["id"]]
    assert shop.get(t["cover_url"]).status_code == 200 and shop.get(t["download_url"]).content == songs.tagi
    assert [x["id"] for x in tracks(shop, category="genre:Rock")["items"]] == [t["id"]] and [x["id"] for x in tracks(shop, q="trzeci")["items"]] == [t["id"]]
    assert shop.app.state.scanner.state.last_scan == last and files(shop.own) == ["Zespół Żółty - Nowa Piosenka.mp3"]
    items = shop.get(URL).json()
    assert items["total"] == 1 and items["items"][0]["track"]["id"] == t["id"] and items["items"][0]["file"] == "Zespół Żółty - Nowa Piosenka.mp3"
    assert scan(shop) == (0, 0, 0) and shop.get(f"/api/tracks/{t['id']}").json()["added_at"] == t["added_at"]


def test_uploaded_files_do_not_make_a_collection(shop, songs):
    ids = [send(shop, f"Ktoś - Utwór {i}.mp3", data).json()["track"]["id"] for i, data in enumerate((songs.bez_tagow, songs.inna, songs.tagi))]
    assert not [c for c in shop.get("/api/categories").json()["items"] if c["kind"] == "collection"]
    assert shop.get(f"/api/tracks/{ids[0]}").json()["collection"] is None


def test_resume_from_confirmed_place(shop, songs):
    data = songs.tagi
    url = begin(shop, "Wznowiony.mp3", len(data))
    assert put(shop, url, data[:40_000]).json() == {"received": 40_000}
    # Złe miejsce, w obie strony: odpowiedź mówi, od którego bajtu kontynuować, a plik się nie zmienia.
    for offset in (0, 39_999, 40_001, len(data)):
        r = put(shop, url, b"inne dane", offset)
        assert r.status_code == 409 and r.json()["received"] == 40_000, offset
    # Odrzuconą część serwer czyta do końca: odpowiedzi wysłanej wcześniej przeglądarka mogłaby nie zobaczyć.
    left = [b"x" * 1000] * 20
    r = shop.put(url, params={"offset": 0}, content=(left.pop() for _ in range(20)), headers={"Content-Length": "20000"})
    assert r.status_code == 409 and not left
    r = shop.post(f"{url}/finish")
    assert r.status_code == 409 and r.json()["received"] == 40_000
    again = TestClient(main.create_app(shop.app_settings, background=False), cookies=shop.cookies)   # usługa wystartowała od nowa
    s = again.get(url).json()
    assert (s["received"], s["size"], s["name"]) == (40_000, len(data), "Wznowiony.mp3")
    assert put(again, url, data[40_000:], 40_000).json()["received"] == len(data)
    assert again.post(f"{url}/finish").json()["status"] == "added" and (shop.own / "Wznowiony.mp3").read_bytes() == data


def test_broken_request_gives_way_to_the_next_one(shop):
    url = begin(shop, "a.mp3", 100)
    upload_id = url.rsplit("/", 1)[1]
    hanging = shop.uploads.part(upload_id, 0)   # przeglądarka już się rozłączyła, a serwer jeszcze o tym nie wie
    hanging.write(b"a" * 30)
    fresh = shop.uploads.part(upload_id, 30)
    with pytest.raises(uploads.Refused):
        hanging.write(b"b" * 10)
    fresh.write(b"c" * 70)
    hanging.close(), fresh.close()
    assert next((shop.own / uploads.TEMP).glob("*.mp3")).read_bytes() == b"a" * 30 + b"c" * 70


def test_finish_twice_gives_the_same_answer(shop, songs):
    data = songs.bez_tagow
    url = begin(shop, "Raz.mp3", len(data))
    put(shop, url, data)
    with ThreadPoolExecutor(3) as pool:
        answers = [r.json() for r in pool.map(lambda _: shop.post(f"{url}/finish"), range(3))]
    assert [a["status"] for a in answers] == ["added"] * 3 and len({a["track"]["id"] for a in answers}) == 1
    assert files(shop.own) == ["Raz.mp3"]
    bad = begin(shop, "Zły.mp3", 5)
    put(shop, bad, b"zle\n\n")
    assert [shop.post(f"{bad}/finish").status_code for _ in range(2)] == [422, 422]


def test_size_limits(shop, monkeypatch):
    for size in (0, -1):
        assert shop.post(URL, json={"name": "a.mp3", "size": size}).status_code == 422
    r = shop.post(URL, json={"name": "a.mp3", "size": uploads.MAX_FILE + 1})
    assert r.status_code == 422 and "najwyżej 2,0 GB" in r.json()["detail"]
    url = begin(shop, "a.mp3", 100)
    assert put(shop, url, b"x" * 101).status_code == 422 and shop.get(url).json()["received"] == 0   # więcej, niż zapowiedziano
    monkeypatch.setattr(uploads, "PART_MAX", 50)
    assert put(shop, url, b"x" * 51).status_code == 413
    assert shop.put(url, params={"offset": 0}, content=iter([b"x" * 40, b"x" * 40])).status_code == 413   # bez Content-Length
    assert shop.get(url).json()["received"] <= 50
    assert shop.delete(url).status_code == 204 and shop.get(url).status_code == 404


@pytest.mark.parametrize("name, content", [
    ("Tekst.mp3", b"To nie jest nagranie, tylko zwykly tekst.\n" * 500),
    ("Obrazek.mp3", None),
    ("Losowe.mp3", bytes((i * i * 7 + i // 3) % 256 for i in range(400_000))),
    ("Losowe.flac", bytes((i * 31 + i // 7) % 256 for i in range(100_000))),
    ("Naglowek.m4a", b"\x00\x00\x00\x20ftypM4A " + b"\0" * 5000),
    ("Naglowek.wav", b"RIFF\xff\xff\x00\x00WAVEfmt " + b"\0" * 3000),
])
def test_file_that_is_not_music(shop, tmp_path, name, content):
    if content is None:
        Image.effect_noise((900, 900), 90).convert("RGB").save(tmp_path / "x.jpg", quality=95)
        content = (tmp_path / "x.jpg").read_bytes()
    before = tracks(shop)["total"]
    r = send(shop, name, content, 200_000)
    assert r.status_code == 422 and r.json()["detail"] == uploads.UNREADABLE, r.text
    assert files(shop.own) == [] and tracks(shop)["total"] == before


@pytest.mark.parametrize("name", ["film.mp4", "tekst.txt", "bez rozszerzenia", ".mp3", "a.mp3/", "utwor.mp3.exe", ""])
def test_only_audio_extensions(shop, name):
    r = shop.post(URL, json={"name": name, "size": 10})
    assert r.status_code == 422 and "FLAC" in r.json()["detail"]


def test_same_file_is_not_added_twice(shop):
    music = shop.app_settings.default_music_dir
    data = (music / "peja.mp3").read_bytes()
    known = by_title(shop, "Życie Nie Rozpieszcza")
    r = send(shop, "zupełnie inna nazwa.mp3", data).json()
    assert r["status"] == "duplicate" and r["track"]["id"] == known["id"] and files(shop.own) == [] and shop.get(URL).json()["total"] == 0
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:   # utwór sprzed wersji, która zapisuje skróty plików
        conn.execute("UPDATE tracks SET fingerprint = NULL WHERE id = ?", (known["id"],))
    assert send(shop, "x.mp3", data).json()["track"]["id"] == known["id"]
    (music / "peja.mp3").unlink()   # pliku już nie ma, a skan jeszcze tego nie wie: wgrany zajmuje miejsce tamtego utworu
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        conn.execute("UPDATE tracks SET fingerprint = ? WHERE id = ?", (scanner.fingerprint(_write(shop, data), len(data)), known["id"]))
    r = send(shop, "peja.mp3", data).json()
    assert r["status"] == "added" and r["track"]["id"] == known["id"] and scan(shop) == (0, 0, 0)


def _write(c, data):
    path = c.app_settings.data_dir / "probka"
    path.write_bytes(data)
    return path


def test_other_version_is_added_and_mentioned(shop, songs):
    r = send(shop, "Basshunter - Boten Anna (Remix).mp3", songs.inna).json()
    assert r["status"] == "added" and [v["title"] for v in r["versions"]] == ["Boten Anna"]
    assert send(shop, "Kto Inny - Boten Anna.mp3", songs.bez_tagow).json()["versions"] == []
    sine(shop.app_settings.data_dir / "x.mp3", 1, 900)
    assert send(shop, "01.mp3", (shop.app_settings.data_dir / "x.mp3").read_bytes()).json()["versions"] == []


@pytest.mark.parametrize("name, saved", [
    ("Zespół - Utwór.MP3", "Zespół - Utwór.mp3"),
    ("../../../etc/passwd.mp3", "passwd.mp3"),
    (r"C:\Users\ktos\Muzyka\Utwór.flac", "Utwór.flac"),
    ("/etc/cron.d/x.mp3", "x.mp3"),
    ("...ukryty.mp3", "ukryty.mp3"),
    (".. .mp3", "utwor.mp3"),
    ("a\x00b\nc\x1b[31m.mp3", "a b c [31m.mp3"),
    ("gpj.\u202exe.mp3", "gpj. xe.mp3"),
    ('co? "tak" <nie>|*:.mp3', "co tak nie.mp3"),
    ("CON.mp3", "_CON.mp3"), ("lpt1.live.ogg", "_lpt1.live.ogg"), ("Con Te Partirò.mp3", "Con Te Partirò.mp3"),
    ("Z\u0307ycie.mp3", "Życie.mp3"),
    ("  odstępy  .mp3 ", "odstępy.mp3"),
    ("ż" * 300 + ".mp3", "ż" * 90 + ".mp3"),
    ("🎵" * 100 + ".opus", "🎵" * 45 + ".opus"),
])
def test_file_names(name, saved):
    assert uploads.safe_name(name) == saved and len(saved.encode()) < 200


def test_names_never_leave_the_folder_nor_overwrite(shop, songs):
    root = shop.app_settings.data_dir.parent
    outside = set(files(root))
    assert send(shop, "../../../ucieczka.mp3", songs.bez_tagow).json()["status"] == "added"
    (shop.own / "Zajęta.mp3").write_bytes(b"cudzy plik")
    os.symlink("/nie/ma", shop.own / "Zajęta (2).mp3")
    r = send(shop, "Zajęta.mp3", songs.inna).json()
    assert r["track"]["title"].startswith("Zajęta") and r["file"] == "Zajęta (3).mp3" and (shop.own / r["file"]).read_bytes() == songs.inna
    assert (shop.own / "Zajęta.mp3").read_bytes() == b"cudzy plik"
    assert {f for f in set(files(root)) - outside if not f.startswith(("data/wgrane/", "data/melodex.db"))} == set()
    assert (shop.own / "ucieczka.mp3").is_file()


def test_same_name_at_the_same_time(shop, songs, tmp_path):
    made = []
    for i in range(4):
        sine(tmp_path / f"{i}.mp3", 1, 400 + 50 * i)
        made.append((tmp_path / f"{i}.mp3").read_bytes())
    with ThreadPoolExecutor(4) as pool:
        out = [r.json() for r in pool.map(lambda data: send(shop, "Ta sama.mp3", data), made)]
    assert [r["status"] for r in out] == ["added"] * 4 and len({r["track"]["id"] for r in out}) == 4
    assert files(shop.own) == ["Ta sama (2).mp3", "Ta sama (3).mp3", "Ta sama (4).mp3", "Ta sama.mp3"]


def test_disk_without_hard_links(shop, songs, monkeypatch):
    def refuse(*_a, **_k):
        raise OSError(95, "Operation not supported")
    monkeypatch.setattr(os, "link", refuse)
    (shop.own / "Utwór.mp3").write_bytes(b"cudzy")
    assert send(shop, "Utwór.mp3", songs.bez_tagow).json()["status"] == "added"
    assert files(shop.own) == ["Utwór (2).mp3", "Utwór.mp3"] and (shop.own / "Utwór.mp3").read_bytes() == b"cudzy"


@pytest.mark.parametrize("links", [True, False])
def test_failed_registration_can_be_repeated(shop, songs, monkeypatch, links):
    if not links:
        monkeypatch.setattr(os, "link", lambda *a, **k: (_ for _ in ()).throw(OSError(1, "nie wolno")))
    data = songs.bez_tagow
    url = begin(shop, "Utwór.mp3", len(data))
    put(shop, url, data)
    with monkeypatch.context() as m:
        m.setattr(shop.app.state.scanner, "add", lambda path: (_ for _ in ()).throw(OSError(5, "dysk")))
        assert shop.post(f"{url}/finish").status_code == 503
    assert files(shop.own) == sorted(f for f in files(shop.own) if f.startswith(uploads.TEMP)) and shop.get(url).json()["received"] == len(data)
    assert shop.post(f"{url}/finish").json()["status"] == "added" and files(shop.own) == ["Utwór.mp3"]


def test_no_space_is_said_before_sending(shop, songs, monkeypatch):
    real, free = shutil.disk_usage, 60 * uploads.MB
    monkeypatch.setattr(shutil, "disk_usage", lambda path: real(path)._replace(free=free))
    monkeypatch.setattr(uploads, "RESERVE", 10 * uploads.MB)
    assert shop.get(SETTINGS).json()["room_bytes"] == 50 * uploads.MB
    begin(shop, "pierwszy.mp3", 30 * uploads.MB)
    r = shop.post(URL, json={"name": "drugi.mp3", "size": 30 * uploads.MB})   # liczy się też to, co jest już w drodze
    assert r.status_code == 409 and r.json()["space"] is True and "30 MB" in r.json()["detail"] and "20 MB" in r.json()["detail"]
    url = begin(shop, "trzeci.mp3", 10 * uploads.MB)
    free = 15 * uploads.MB   # dysk zapełniło coś innego
    r = put(shop, url, b"x" * 100)
    assert r.status_code == 409 and r.json()["space"] is True and shop.get(url).json()["received"] == 0
    free = 60 * uploads.MB
    assert put(shop, url, b"x" * 100).status_code == 200


def test_full_disk_in_the_middle_of_a_part(shop, monkeypatch):
    url = begin(shop, "a.mp3", 1000)
    part = shop.uploads.part(url.rsplit("/", 1)[1], 0)

    class Full:
        def write(self, view):
            raise OSError(28, "No space left on device")
    part.file = Full()
    with pytest.raises(uploads.Refused, match="jest pełny"):
        part.write(b"x")


def test_abandoned_uploads_are_removed_after_a_day(shop):
    old, fresh = begin(shop, "stary.mp3", 100), begin(shop, "świeży.mp3", 100)
    put(shop, old, b"x" * 10), put(shop, fresh, b"x" * 10)
    temp = shop.own / uploads.TEMP
    (temp / "notatka.txt").write_text("nie nasz plik")
    for p in temp.iterdir():
        os.utime(p, (time.time() - 90_000,) * 2)
    os.utime(next(p for p in temp.glob("*.mp3") if fresh.rsplit("/", 1)[1] in p.name))   # wolne łącze: zaczęte dawno, ale wciąż idzie
    shop.app.state.scanner.scan_blocking()
    assert shop.get(old).status_code == 404 and shop.get(fresh).json()["received"] == 10
    assert (temp / "notatka.txt").exists() and len(list(temp.iterdir())) == 3
    assert shop.delete(fresh).status_code == 204 and shop.delete(fresh).status_code == 404


def test_hidden_folder_replaced_with_a_link(shop):
    music = shop.app_settings.default_music_dir
    os.symlink(music, shop.own / uploads.TEMP)
    before = files(music)
    r = shop.post(URL, json={"name": "a.mp3", "size": 10})
    assert r.status_code == 409 and "dowiązaniem" in r.json()["detail"] and files(music) == before
    shop.uploads.sweep(shop.own, 0)
    assert files(music) == before


def test_work_that_follows_a_scan_runs_once_after_the_last_file(shop, songs, monkeypatch):
    calls = []
    monkeypatch.setattr(shop.app.state.scanner, "after_scan", lambda: calls.append(1))
    send(shop, "a.mp3", songs.bez_tagow)
    first = shop.uploads._timer
    monkeypatch.setattr(uploads, "SETTLE", 0.1)
    send(shop, "b.mp3", songs.inna)
    shop.uploads._timer.join(10)
    assert first.finished.is_set() and calls == [1]


# --- wyścig ze skanem ---------------------------------------------------------------------

def scan_with(monkeypatch, c, *, before=None, after=None):
    """Skan, w którym `before` dzieje się tuż przed przejrzeniem folderów, a `after` tuż po nim."""
    real = scanner.iter_audio_files

    def files_and_more(*args):
        (before or (lambda: None))()
        found = list(real(*args))
        (after or (lambda: None))()
        return iter(found)
    with monkeypatch.context() as m:
        m.setattr(scanner, "iter_audio_files", files_and_more)
        return scan(c)


@pytest.mark.parametrize("when", ["before", "after"])
def test_upload_during_a_scan(shop, songs, monkeypatch, when):
    out = []
    counts = scan_with(monkeypatch, shop, **{when: lambda: out.append(send(shop, "W trakcie.mp3", songs.bez_tagow).json())})
    tid = out[0]["track"]["id"]
    assert shop.app.state.scanner.state.last_error is None and counts[0] == 0 and counts[2] == 0
    assert shop.get(f"/api/tracks/{tid}").status_code == 200 and tracks(shop, q="trakcie")["total"] == 1
    assert scan(shop) == (0, 0, 0)


def test_upload_replaces_a_vanished_file_during_a_scan(shop, monkeypatch):
    """Skan widzi, że pliku nie ma, a tymczasem ten sam plik wraca przez stronę: utwór zachowuje id i liczniki."""
    anna = shop.app_settings.default_music_dir / "Basshunter - Boten Anna (Official Video).mp3"
    data, t = anna.read_bytes(), by_title(shop, "Boten Anna")
    anna.unlink()
    out = []
    counts = scan_with(monkeypatch, shop, after=lambda: out.append(send(shop, "Boten.mp3", data).json()))
    assert out[0]["track"]["id"] == t["id"] and counts == (0, 0, 0)
    assert query(shop, "SELECT path FROM tracks WHERE id = ?", t["id"])[0]["path"] == str(shop.own / "Boten.mp3")


def test_delete_during_a_scan_leaves_no_ghost(shop, songs, monkeypatch):
    t = send(shop, "Znikający.mp3", songs.bez_tagow).json()["track"]
    os.utime(shop.own / "Znikający.mp3", (1, 1))   # zmieniony plik skan czyta od nowa
    real = metadata.read

    def read(path):
        meta = real(path)
        if path.name == "Znikający.mp3":
            assert shop.delete(f"{URL}/tracks/{t['id']}").status_code == 204
        return meta
    monkeypatch.setattr(metadata, "read", read)
    scan(shop)
    assert shop.get(f"/api/tracks/{t['id']}").status_code == 404 and tracks(shop, q="znikajacy")["total"] == 0


def test_uploads_while_scans_run(shop, tmp_path):
    names = [f"Seria {i}.mp3" for i in range(6)]
    for i, name in enumerate(names):
        sine(tmp_path / name, 1, 300 + 40 * i)
    with ThreadPoolExecutor(2) as pool:
        scans = pool.submit(lambda: [scan(shop) for _ in range(12)])
        added = [send(shop, n, (tmp_path / n).read_bytes()).json()["track"]["id"] for n in names]
        scans.result()
    assert len(set(added)) == 6 and shop.app.state.scanner.state.last_error is None
    assert {t["id"] for t in tracks(shop, q="seria", limit=50)["items"]} == set(added) and scan(shop) == (0, 0, 0)


# --- usuwanie -----------------------------------------------------------------------------

def test_delete_and_upload_again(shop, songs):
    t = send(shop, "Do usunięcia.mp3", songs.tagi).json()["track"]
    assert shop.put(f"/api/me/favorites/{t['id']}").status_code == 204
    assert shop.delete(f"{URL}/tracks/{t['id']}").status_code == 204
    assert files(shop.own) == [] and shop.get(f"/api/tracks/{t['id']}").status_code == 404 and tracks(shop, q="zolty")["total"] == 0
    assert shop.get(URL).json()["total"] == 0 and shop.delete(f"{URL}/tracks/{t['id']}").status_code == 404
    again = send(shop, "Pod inną nazwą.mp3", songs.tagi).json()   # to samo nagranie wraca pod swoim id, także do ulubionych
    assert again["status"] == "added" and again["track"]["id"] == t["id"] and shop.get(URL).json()["total"] == 1


def test_delete_touches_only_uploaded_files_in_the_folder(shop, songs, tmp_path):
    music = shop.app_settings.default_music_dir
    before = files(music)
    for t in tracks(shop, limit=50)["items"]:   # utwory użytkownika
        assert shop.delete(f"{URL}/tracks/{t['id']}").status_code == 404
    shutil.copy(music / "peja.mp3", shop.own / "podrzucony recznie.mp3")
    (shop.own / "podrzucony recznie.mp3").write_bytes(songs.inna)
    scan(shop)
    assert shop.delete(f"{URL}/tracks/{tracks(shop, q='podrzucony')['items'][0]['id']}").status_code == 404

    t = send(shop, "Wędrowny.mp3", songs.bez_tagow).json()["track"]
    (shop.own / "Wędrowny.mp3").rename(music / "Wędrowny.mp3")   # ktoś przeniósł plik do swojej muzyki: id zostaje, ale to już jego plik
    scan(shop)
    r = shop.delete(f"{URL}/tracks/{t['id']}")
    assert r.status_code == 409 and "poza folderem" in r.json()["detail"] and shop.get(URL).json()["total"] == 0
    assert files(music) == sorted([*before, "Wędrowny.mp3"])

    t = send(shop, "Link.mp3", songs.tagi).json()["track"]   # plik podmieniony na dowiązanie do cudzego
    (shop.own / "Link.mp3").unlink()
    os.symlink(music / "peja.mp3", shop.own / "Link.mp3")
    assert shop.delete(f"{URL}/tracks/{t['id']}").status_code == 409 and files(music) == sorted([*before, "Wędrowny.mp3"])


def test_delete_failure_keeps_the_track(shop, songs, monkeypatch):
    t = send(shop, "Zostaje.mp3", songs.bez_tagow).json()["track"]
    monkeypatch.setattr(uploads.Path, "unlink", lambda *a, **k: (_ for _ in ()).throw(OSError(30, "Read-only file system")))
    r = shop.delete(f"{URL}/tracks/{t['id']}")
    assert r.status_code == 409 and "tylko do odczytu" in r.json()["detail"] and shop.get(f"/api/tracks/{t['id']}").status_code == 200


def test_recent_pages(shop, tmp_path):
    for i in range(3):
        sine(tmp_path / f"{i}.mp3", 1, 500 + 60 * i)
        send(shop, f"Numer {i}.mp3", (tmp_path / f"{i}.mp3").read_bytes())
    page = shop.get(URL, params={"limit": 2}).json()
    assert page["total"] == 3 and [x["file"] for x in page["items"]] == ["Numer 2.mp3", "Numer 1.mp3"]
    assert [x["file"] for x in shop.get(URL, params={"limit": 2, "offset": 2}).json()["items"]] == ["Numer 0.mp3"]
