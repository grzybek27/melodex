"""Duplikaty i jakość: grupowanie nagrań, wybór najlepszego pliku, sprawdzanie uszkodzeń, CSV i API."""
from __future__ import annotations

import csv
import io
import shutil
import sys
import time

import pytest

from melodex import db, quality, text
from test_api import client, library, login, sine  # noqa: F401 — fixtures

URL = "/api/settings/quality"


# --- to samo nagranie czy inna wersja ---------------------------------------------------

@pytest.mark.parametrize("a, b, same", [
    (("Słoń", "Życie"), ("SLON", "zycie!"), True),
    (("Darude", "Sandstorm (Original Mix)"), ("Darude", "Sandstorm"), True),
    (("Nena", "Go"), ("Nena", "Go!"), True),
    (("Darude", "Sandstorm"), ("Darude", "Sandstorm (Remix)"), False),
    (("Darude", "Sandstorm"), ("Darude", "Sandstorm - Live"), False),
    (("Darude", "Sandstorm (Radio Edit)"), ("Darude", "Sandstorm (Extended Mix)"), False),
    (("Darude", "Sandstorm (2011 Remaster)"), ("Darude", "Sandstorm"), False),
    (("Darude", "Part 1"), ("Darude", "Part 2"), False),
    (("Darude", "Sandstorm"), ("Inny", "Sandstorm"), False),
    (("A ft. B", "Song"), ("A", "Song (feat. B)"), True),
    (("A", "Song ft. B (Club Remix)"), ("A", "Song ft. B"), False),
    (("A", "Song ft. B (Club Remix)"), ("A feat. B", "Song (Club Remix)"), True),
])
def test_recording_key(a, b, same):
    assert (text.recording_key(*a) == text.recording_key(*b)) is same


def test_recording_key_uses_version_from_file_name():
    assert text.recording_key("A", "Song", "A - Song (Live Video)") != text.recording_key("A", "Song", "A - Song (Official Video)")
    assert text.recording_key("A", "Song (Live)", "03") == text.recording_key("A", "Song (Live)", "A - Song (Live Video)")
    assert text.recording_key("A", "???") is None


@pytest.fixture()
def conn(tmp_path):
    db.init(tmp_path / "x.db")
    with db.closing(db.connect(tmp_path / "x.db")) as c:
        yield c


def add(conn, title="Song", artist="A", duration=200.0, fmt="mp3", bitrate=320, size=1000, mark=None, rate=44100, path=None):
    n = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM tracks").fetchone()[0]
    conn.execute("INSERT INTO tracks(id, path, mtime, size, title, artist, main_artist, duration, bitrate, sample_rate, format, sort_title, sort_artist, added_at, fingerprint) "
                 "VALUES(?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?)",
                 (n, path or f"/music/{n}.{fmt}", size, title, artist, text.main_artist(artist), duration, bitrate, rate, fmt, text.fold(title), text.fold(artist), mark or f"{size}-{n}"))
    return n


def ids(groups):
    return [[r["id"] for r in g["files"]] for g in groups]


def test_length_limit_does_not_drift(conn):
    a, b, c, d = (add(conn, duration=x) for x in (200.0, 201.9, 203.0, 240.0))
    assert [sorted(g) for g in ids(quality.duplicates(conn, set()))] == [[a, b]]
    e = add(conn, duration=204.0)
    assert sorted(sorted(g) for g in ids(quality.duplicates(conn, set()))) == [[a, b], [c, e]] and d


def test_guests(conn):
    a, b = add(conn, "Song (feat. X)"), add(conn, "Song")
    assert sorted(ids(quality.duplicates(conn, set()))[0]) == [a, b]
    c = add(conn, "Song (feat. Y)")  # dwie wersje z różnymi gośćmi: plik bez gościa nie pasuje już do żadnej
    assert quality.duplicates(conn, set()) == []
    d = add(conn, artist="A ft. Y")
    assert sorted(ids(quality.duplicates(conn, set()))[0]) == [c, d]


def test_identical_content_and_unknown_files(conn):
    a, b = add(conn, "Tytuł", mark="9-abc"), add(conn, "Zupełnie inny", "B", mark="9-abc")
    for _ in range(2):
        add(conn, "Track 01", quality.UNKNOWN_ARTIST)       # nieznany wykonawca niczego nie dowodzi
        add(conn, "Pusty", "C", None, size=0, mark="0-ten sam")
    groups = quality.duplicates(conn, set())
    assert [sorted(g) for g in ids(groups)] == [[a, b]] and groups[0]["match"] == "content" and groups[0]["best"] == set()


def test_best_quality(conn):
    mp3, flac, low, wav, m4a = (add(conn, fmt=f, bitrate=b, size=s) for f, b, s in
                                (("mp3", 320, 80), ("flac", 900, 250), ("mp3", 128, 30), ("wav", 1411, 400), ("m4a", 256, 60)))
    g = quality.duplicates(conn, set())[0]
    assert g["best"] == {flac, wav} and ids([g]) == [[flac, wav, mp3, m4a, low]]
    assert g["bytes"] == 400 + 80 + 30 + 60 and g["match"] == "tags"
    assert quality.duplicates(conn, {flac, wav})[0]["best"] == {mp3}  # uszkodzony plik nie jest najlepszy
    hires = add(conn, fmt="flac", bitrate=2900, rate=96000, size=900)
    assert quality.duplicates(conn, set())[0]["best"] == {hires}


def test_equal_quality_marks_nothing(conn):
    add(conn, bitrate=320), add(conn, bitrate=319)
    assert quality.duplicates(conn, set())[0]["best"] == set()


def test_low_bitrate(conn):
    a, b = add(conn, bitrate=128), add(conn, bitrate=160)
    add(conn, bitrate=191), add(conn, bitrate=192), add(conn, bitrate=None), add(conn, fmt="flac", bitrate=100), add(conn, fmt="wav", bitrate=64)
    assert [r["id"] for r in quality.low(conn, 192, 10, 0)] == [a, b] and quality.low_count(conn, 192) == 2
    assert [r["id"] for r in quality.low(conn, 192, 1, 1)] == [b] and quality.low_count(conn, 256) == 4


def test_fast_with_large_library(conn):
    rows = [(i, f"/music/Wykonawca {i % 700}/{i}.mp3", f"Życie {i % 2400} (Radio Edit)", f"Wykonawca {i % 800} ft. Gość", 200 + i % 3, f"5-{i}") for i in range(1, 5001)]
    with db.transaction(conn):
        conn.executemany("INSERT INTO tracks(id, path, mtime, size, title, artist, duration, bitrate, format, sort_title, sort_artist, added_at, fingerprint) "
                         "VALUES(?, ?, 1, 5, ?, ?, ?, 320, 'mp3', '', '', '', ?)", rows)
    started = time.perf_counter()
    groups = quality.duplicates(conn, set())
    took = time.perf_counter() - started
    print(f"5000 utworów: {took:.2f} s, {len(groups)} grup")
    assert groups and took < 3


# --- uszkodzenia ---------------------------------------------------------------------------

def noise(path, at, size=3000):
    data = bytearray(path.read_bytes())
    start = int(len(data) * at)
    data[start:start + size] = bytes((i * 7919 + i // 256 * 31) % 256 for i in range(size))
    path.write_bytes(data)


def cut(path):
    path.write_bytes(path.read_bytes()[: path.stat().st_size * 6 // 10])


@pytest.fixture(scope="module")
def sounds(tmp_path_factory):
    d = tmp_path_factory.mktemp("sounds")
    for name, extra in (("a.mp3", ("-b:a", "192k")), ("vbr.mp3", ("-q:a", "2", "-write_xing", "0")), ("a.flac", ()), ("a.wav", ()), ("a.m4a", ()),
                        ("a.ogg", ("-c:a", "libvorbis")), ("a.opus", ("-c:a", "libopus")), ("a.aac", ())):
        sine(d / name, 12, extra=extra)
    return d


def verdict(tmp_path, path):
    from melodex import metadata
    st = path.stat()
    service = quality.QualityService(tmp_path / "x.db", tmp_path / "x.json")
    return service.check({"id": 1, "path": str(path), "mtime": st.st_mtime, "size": st.st_size, "disk_mtime": None, "disk_size": None, "duration": metadata.read(path).duration}, [tmp_path])


NAMES = ["a.mp3", "vbr.mp3", "a.flac", "a.wav", "a.m4a", "a.ogg", "a.opus", "a.aac"]


@pytest.mark.parametrize("name", NAMES)
def test_healthy_files(sounds, tmp_path, name):
    path = tmp_path / name
    shutil.copy(sounds / name, path)
    assert verdict(tmp_path, path) == ("", "")
    if name != "a.wav":
        path.write_bytes(path.read_bytes() + b"TAG" + b"x" * 125)  # stary tag na końcu nie jest uszkodzeniem
        assert verdict(tmp_path, path) == ("", "")


@pytest.mark.parametrize("name, how, expected", [
    ("a.mp3", cut, "truncated"), ("a.flac", cut, "truncated"), ("a.wav", cut, "truncated"), ("a.m4a", cut, "unreadable"),
    ("a.mp3", lambda p: noise(p, .5), "errors"), ("a.flac", lambda p: noise(p, .5), "errors"), ("a.ogg", lambda p: noise(p, .5), "errors"),
    ("a.mp3", lambda p: p.write_bytes(b"to nie jest dzwiek" * 500), "unreadable"), ("a.mp3", lambda p: p.write_bytes(b""), "unreadable"),
])
def test_damaged_files(sounds, tmp_path, name, how, expected):
    path = tmp_path / name
    shutil.copy(sounds / name, path)
    how(path)
    code, detail = verdict(tmp_path, path)
    assert code == expected and detail


def test_events_not_lines():
    assert quality.count_errors("") == 0 and quality.count_errors("[mjpeg @ 0x1] overread 8\n") == 0
    assert quality.count_errors("[mp3float @ 1] Header missing\n[dec] Error submitting packet to decoder: x\n") == 1
    assert quality.count_errors("[mp3float @ 1] Header missing\nError while decoding stream #0:0: x\n    Last message repeated 4 times\n") == 5


def test_file_outside_library_or_changed_is_not_judged(sounds, tmp_path):
    service = quality.QualityService(tmp_path / "x.db", tmp_path / "x.json")
    st = (sounds / "a.mp3").stat()
    r = {"id": 1, "path": str(sounds / "a.mp3"), "mtime": st.st_mtime, "size": st.st_size, "disk_mtime": None, "disk_size": None, "duration": 12.0}
    assert service.check(r, [tmp_path]) is None and service.check({**r, "size": 1}, [sounds]) is None
    assert service.check({**r, "path": str(sounds / "brak.mp3")}, [sounds]) is None and service.check(r, [sounds]) == ("", "")


# --- API -------------------------------------------------------------------------------------

def wait(c):
    for _ in range(300):
        s = c.get(f"{URL}/check").json()
        if not s["running"]:
            return s
        time.sleep(0.1)
    raise AssertionError("sprawdzanie nie skończyło się")


@pytest.fixture()
def shop(client):
    music = client.app_settings.default_music_dir
    sine(music / "Basshunter - Boten Anna.flac", 3)
    sine(music / "Basshunter - Boten Anna (Remix).mp3", 3, extra=("-b:a", "96k"))
    shutil.copy(music / "peja.mp3", music / "Album FLAC" / "kopia.mp3")
    sine(music / "Zespół - Ucięty.mp3", 12, extra=("-b:a", "192k"))
    cut(music / "Zespół - Ucięty.mp3")
    (music / "=cmd - Zły.mp3").write_bytes(b"to nie jest dzwiek" * 100)
    client.app.state.scanner.scan_blocking()
    assert login(client).status_code == 204
    client.music = music
    return client


def test_lists(shop):
    before = {p: p.read_bytes() for p in shop.music.rglob("*") if p.is_file()}
    s = shop.get(URL).json()
    assert s["duplicates"]["groups"] == 2 and s["duplicates"]["files"] == 4 and s["low"] == 2
    assert {k: s["check"][k] for k in ("running", "checked", "tracks", "damaged", "last")} == {"running": False, "checked": 0, "tracks": 9, "damaged": 1, "last": None}

    dup = shop.get(f"{URL}/duplicates").json()
    by = {g["match"]: g for g in dup["items"]}
    assert dup["total"] == 2 and set(by) == {"content", "tags"}
    assert [(f["track"]["format"], f["best"]) for f in by["tags"]["files"]] == [("flac", True), ("mp3", False)]
    assert not any(f["best"] for f in by["content"]["files"]) and by["content"]["files"][0]["path"].startswith(str(shop.music))
    pages = [shop.get(f"{URL}/duplicates", params={"limit": 1, "offset": i}).json() for i in range(3)]
    assert [len(p["items"]) for p in pages] == [1, 1, 0] and [p["items"][0] for p in pages[:2]] == dup["items"]

    low = shop.get(f"{URL}/low").json()
    assert low["total"] == 2 and [i["track"]["title"] for i in low["items"]] == ["zly-link", "Boten Anna (Remix)"]
    assert shop.get(f"{URL}/low", params={"below": 320}).json()["total"] > 1 and shop.get(f"{URL}/low", params={"below": 5}).status_code == 422
    assert [i["problem"] for i in shop.get(f"{URL}/damaged").json()["items"]] == ["header"]
    assert {p: p.read_bytes() for p in shop.music.rglob("*") if p.is_file()} == before


def test_check_run(shop):
    assert shop.post(f"{URL}/check", json={}).status_code == 202
    s = wait(shop)
    assert s["last"]["reason"] == "done" and s["last"]["done"] == s["tracks"] == 9
    assert s["last"]["skipped"] == 1 and s["checked"] == 8  # dowiązanie poza bibliotekę
    items = shop.get(f"{URL}/damaged").json()["items"]
    assert [i["problem"] for i in items] == ["unreadable", "truncated"] and "ucięte" in items[1]["detail"]

    # Wyniki przeżywają restart, a następny przebieg bierze tylko to, czego jeszcze nie sprawdzono.
    again = quality.QualityService(shop.app_settings.db_path, shop.app.state.quality.store)
    assert again._results == shop.app.state.quality._results and again._last["reason"] == "done"
    shop.post(f"{URL}/check", json={})
    assert wait(shop)["last"]["done"] == 1
    shop.post(f"{URL}/check", json={"full": True})
    assert wait(shop)["last"]["done"] == 9

    # Naprawiony plik znika z listy zaraz po skanowaniu.
    sine(shop.music / "Zespół - Ucięty.mp3", 5)
    shop.app.state.scanner.scan_blocking()
    assert [i["problem"] for i in shop.get(f"{URL}/damaged").json()["items"]] == ["unreadable"]
    assert shop.get(f"{URL}/check").json()["checked"] == 7


def test_stop_and_only_one_run(shop, monkeypatch):
    service = shop.app.state.quality
    monkeypatch.setattr(service, "check", lambda r, roots: service._stop.wait(20) and None)
    assert shop.post(f"{URL}/check", json={}).status_code == 202
    assert shop.post(f"{URL}/check", json={}).status_code == 409
    state = shop.get(f"{URL}/check").json()
    assert state["running"] and state["done"] == 0 and state["total"] == 9
    assert shop.delete(f"{URL}/check").status_code == 204
    state = shop.get(f"{URL}/check").json()
    assert not state["running"] and state["last"]["reason"] == "stopped" and state["checked"] == 0
    assert shop.delete(f"{URL}/check").status_code == 204  # nic nie trwa: bez błędu


def test_stop_kills_decoder(sounds, tmp_path, monkeypatch):
    service = quality.QualityService(tmp_path / "x.db", tmp_path / "x.json")
    service._stop.set()
    real, made = quality.subprocess.Popen, []
    monkeypatch.setattr(quality.subprocess, "Popen", lambda cmd, **kw: made.append(real([sys.executable, "-c", "import time; time.sleep(60)"], **kw)) or made[-1])
    started = time.monotonic()
    assert service._decode(sounds / "a.mp3") is None and time.monotonic() - started < 10 and made[0].poll() is not None


def test_missing_ffmpeg_and_broken_store(shop, monkeypatch):
    def nothing(*a, **k):
        raise FileNotFoundError("ffmpeg")
    monkeypatch.setattr(quality.subprocess, "Popen", nothing)
    shop.post(f"{URL}/check", json={})
    s = wait(shop)
    assert s["last"]["reason"] == "error" and s["checked"] == 0
    store = shop.app.state.quality.store
    for junk in ("{", "[]", '{"files": {"x": 1}}', "null"):
        store.write_text(junk)
        assert quality.QualityService(shop.app_settings.db_path, store)._results == {}


def test_csv(shop):
    def table(kind, **p):
        r = shop.get(f"{URL}/csv", params={"kind": kind, **p})
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv") and "attachment" in r.headers["content-disposition"]
        assert r.content.startswith(b"\xef\xbb\xbf")
        return list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig")), delimiter=";"))
    dup = table("duplicates")
    assert len(dup) == 4 and [r["Najlepsza jakość"] for r in dup if r["Format"] == "flac"] == ["tak"]
    bad = table("damaged")
    assert len(bad) == 1 and bad[0]["Wykonawca"] == "'=cmd" and bad[0]["Ścieżka"].endswith("Zły.mp3") and bad[0]["Długość (s)"] == ""
    assert len(table("low")) == 2 and len(table("low", below=320)) > 1
    assert shop.get(f"{URL}/csv", params={"kind": "inne"}).status_code == 422


@pytest.mark.parametrize("value, expected", [
    ("=1+1", "'=1+1"), ("+48", "'+48"), ("-5", "'-5"), ("@SUM(A1)", "'@SUM(A1)"), ("  =1", "'  =1"), ("\t=1", "'\t=1"), ("＝1", "'＝1"),
    ("Zwykły – tytuł", "Zwykły – tytuł"), (192, "192"), (None, ""),
])
def test_csv_cells_are_not_formulas(value, expected):
    from melodex.quality_api import cell
    assert cell(value) == expected
