"""Pobierany plik z poprawionym opisem: ten sam dźwięk, nowe tagi, oryginał nietknięty. Wszystkie formaty i wszystkie drogi pobierania."""
from __future__ import annotations

import base64
import hashlib
import io
import subprocess
import tempfile
import time
import tracemalloc
import zipfile

import mutagen
import pytest
from mutagen import id3
from mutagen.apev2 import APEv2
from mutagen.flac import FLAC, Picture
from mutagen.mp4 import MP4
from PIL import Image

from melodex import metadata, pitch, stems, tagcopy
from test_accounts import admin, query  # noqa: F401 — fixtures
from test_api import by_title, client, ffmpeg, library  # noqa: F401 — fixtures
from test_edits import image, patch, put_cover, scan

CODECS = {"mp3": ["-c:a", "libmp3lame", "-b:a", "128k"], "flac": ["-c:a", "flac"], "m4a": ["-c:a", "aac"], "ogg": ["-c:a", "libvorbis"],
          "opus": ["-c:a", "libopus", "-b:a", "48k"], "wav": ["-c:a", "pcm_s16le"], "aac": ["-c:a", "aac", "-f", "adts"]}
TAGS = {"title": "Stary tytuł", "artist": "Stary Wykonawca", "album": "Stara płyta", "date": "2001", "genre": "Rock", "composer": "Kompozytor", "track": "7"}
NEW = {"title": "Zażółć gęślą", "artist": "Nowy Wykonawca", "album": "Nowa płyta", "year": 1994, "genre": "Pop", "track_no": 12}


def audio(data: bytes) -> str:
    """Skrót zdekodowanego dźwięku; błąd dekodowania zatrzymuje test."""
    with tempfile.NamedTemporaryFile() as f:
        f.write(data)
        f.flush()
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", f.name, "-map", "0:a:0", "-f", "s16le", "-"], capture_output=True)
    assert r.returncode == 0 and r.stdout and not r.stderr, r.stderr.decode()[-500:]
    return hashlib.sha256(r.stdout).hexdigest()


def probe(tmp_path, data: bytes, ext: str) -> dict:
    """Tagi widziane przez ffprobe, czyli nie przez bibliotekę, która je zapisała."""
    path = tmp_path / f"sprawdz.{ext}"
    path.write_bytes(data)
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "format_tags:stream_tags", "-of", "flat=s=_", str(path)], capture_output=True, text=True).stdout
    found = {}
    for line in out.splitlines():
        key, value = line.split("=", 1)
        found.setdefault(key.rsplit("_tags_", 1)[-1].lower(), value.strip('"'))
    return found


def make_file(tmp_path, ext: str, cover: bytes | None = None, *extra, seconds=3, name="plik"):
    path = tmp_path / f"{name}.{ext}"
    ffmpeg("-f", "lavfi", "-i", f"sine=440:duration={seconds}", "-ac", "2", *(x for k, v in TAGS.items() for x in ("-metadata", f"{k}={v}")), *CODECS[ext], *extra, str(path))
    if ext == "aac":  # ffmpeg nie wpisuje tagów do ADTS
        tags = id3.ID3()
        tags.add(id3.TIT2(encoding=3, text=TAGS["title"])); tags.add(id3.TPE1(encoding=3, text=TAGS["artist"])); tags.add(id3.TCOM(encoding=3, text="Kompozytor"))
        tags.save(path)
    if ext == "wav":
        f = mutagen.File(path)
        if f.tags is None:
            f.add_tags()
        f.tags.add(id3.TCOM(encoding=3, text="Kompozytor"))
        f.save()
    if cover:
        add_cover(path, ext, cover)
    return path


def add_cover(path, ext, cover):
    if ext in ("mp3", "aac", "wav"):
        f = mutagen.File(path) if ext == "wav" else id3.ID3(path)
        if ext == "wav":
            f.tags.add(id3.APIC(encoding=0, mime="image/png", type=3, desc="", data=cover)); f.save()
        else:
            f.add(id3.APIC(encoding=0, mime="image/png", type=3, desc="", data=cover)); f.add(id3.APIC(encoding=3, mime="image/png", type=4, desc="tył", data=image())); f.save()
    elif ext == "flac":
        f = FLAC(path)
        for kind, data in ((3, cover), (4, image())):
            p = Picture(); p.type, p.mime, p.data = kind, "image/png", data; f.add_picture(p)
        f.save()
    elif ext == "m4a":
        f = MP4(path); f["covr"] = [cover]; f.save()
    else:
        f = mutagen.File(path); p = Picture(); p.type, p.mime, p.data = 3, "image/png", cover
        f["metadata_block_picture"] = [base64.b64encode(p.write()).decode()]; f.save()


def embedded(path) -> bytes | None:
    """Okładka z pliku; w WAV Melodex jej nie czyta, więc sprawdzamy ją mutagenem."""
    if path.suffix == ".wav":
        pics = mutagen.File(path).tags.getall("APIC")
        return pics[0].data if pics else None
    return metadata._embedded_cover(path, metadata.raw_tags(path))


def joined(copy) -> bytes:
    data = b"".join(copy.stream())
    assert len(data) == copy.size
    return data


def check_ranges(copy, data):
    n = copy.size
    for start, end in ((0, 0), (0, n - 1), (1, 70_000), (n // 2, n // 2 + 5000), (n - 1, n - 1), (n - 300, n - 1), (n // 3, n - 1)):
        end = min(end, n - 1)
        assert b"".join(copy.stream(start, end)) == data[start:end + 1], (start, end)


@pytest.mark.parametrize("with_cover", [False, True])
@pytest.mark.parametrize("ext", CODECS)
def test_every_format_keeps_sound_and_other_tags(tmp_path, ext, with_cover):
    big = image("JPEG", (1400, 1400), quality=100)   # nagłówek Ogg na wielu stronach
    path = make_file(tmp_path, ext, image() if with_cover else None)
    before = path.read_bytes()
    cover = tmp_path / "okladka.jpg"
    cover.write_bytes(big)
    copy = tagcopy.make(tagcopy.FileSource(path), tagcopy.Changes(NEW, cover=cover))
    assert copy is not None
    data = joined(copy)
    assert path.read_bytes() == before and data != before
    assert audio(data) == audio(before)
    check_ranges(copy, data)
    found = probe(tmp_path, data, ext)
    assert (found["title"], found["artist"], found["album"], found["genre"]) == (NEW["title"], NEW["artist"], NEW["album"], NEW["genre"])
    assert (found.get("date") or found.get("tyer")) == "1994" and found["composer"] == "Kompozytor"
    out = tmp_path / f"sprawdz.{ext}"
    assert embedded(out) == big
    if ext not in ("wav", "aac"):
        meta = metadata.read(out)
        assert (meta.title, meta.artist, meta.album, meta.year, meta.genre, meta.track_no) == tuple(NEW.values())
    if with_cover and ext in ("mp3", "flac"):  # drugi obraz (tył okładki) zostaje
        kinds = [p.type for p in (FLAC(out).pictures if ext == "flac" else id3.ID3(out).getall("APIC"))]
        assert sorted(kinds) == [3, 4]
    assert "Stary" not in str(found) and "Stara" not in str(found)

    # Usunięte pola znikają, reszta zostaje; druga taka sama kopia ma ten sam ETag, inna inny.
    less = tagcopy.make(tagcopy.FileSource(path), tagcopy.Changes({"album": None, "year": None, "genre": None}))
    data = joined(less)
    found = probe(tmp_path, data, ext)
    assert not {"album", "date", "genre", "tyer"} & set(found) and found["title"] == TAGS["title"] and audio(data) == audio(before)
    assert embedded(out) == (image() if with_cover else None)
    again = tagcopy.make(tagcopy.FileSource(path), tagcopy.Changes({"album": None, "year": None, "genre": None}))
    assert (again.etag, again.size) == (less.etag, less.size) and copy.etag != less.etag


def test_two_pictures_without_description(tmp_path):
    path = make_file(tmp_path, "mp3")
    tags = id3.ID3(path); tags.add(id3.APIC(encoding=0, mime="image/png", type=4, desc="", data=image())); tags.save()
    cover = tmp_path / "o.jpg"; cover.write_bytes(image("JPEG"))
    out = tmp_path / "nowy.mp3"
    out.write_bytes(joined(tagcopy.make(tagcopy.FileSource(path), tagcopy.Changes({}, cover=cover))))
    assert {p.type: p.data for p in id3.ID3(out).getall("APIC")} == {3: cover.read_bytes(), 4: image()}


def test_m4a_with_index_at_the_front(tmp_path):
    path = make_file(tmp_path, "m4a", None, "-movflags", "+faststart")
    raw = path.read_bytes()
    assert raw.index(b"moov") < raw.index(b"mdat")
    cover = tmp_path / "o.jpg"; cover.write_bytes(image("JPEG"))
    data = joined(tagcopy.make(tagcopy.FileSource(path), tagcopy.Changes(NEW, cover=cover)))
    assert audio(data) == audio(raw) and probe(tmp_path, data, "m4a")["title"] == NEW["title"]


def test_old_tags_do_not_survive_at_the_end(tmp_path):
    path = make_file(tmp_path, "mp3", None, "-write_id3v1", "1")
    clean = path.read_bytes()
    assert clean[-128:-125] == b"TAG"
    ape = APEv2(); ape["Title"] = "Stary tytuł"; ape["ALBUM"] = "Stara płyta"; ape["REPLAYGAIN_TRACK_GAIN"] = "-3 dB"
    body = tmp_path / "ape"; body.write_bytes(b""); ape.save(body)
    path.write_bytes(clean[:-128] + body.read_bytes() + clean[-128:])
    data = joined(tagcopy.make(tagcopy.FileSource(path), tagcopy.Changes({**NEW, "album": None})))
    out = tmp_path / "nowy.mp3"; out.write_bytes(data)
    found = APEv2(out)
    assert str(found["Title"]) == NEW["title"] and "Album" not in found and str(found["REPLAYGAIN_TRACK_GAIN"]) == "-3 dB"
    assert data[-128:-125] == b"TAG" and b"Nowy Wykonawca" in data[-128:] and b"1994" in data[-128:]
    assert "Star".encode() not in data and "Star".encode("utf-16-le") not in data and audio(data) == audio(clean)


def test_file_without_any_tags(tmp_path):
    for ext in CODECS:
        path = tmp_path / f"goly.{ext}"
        ffmpeg("-f", "lavfi", "-i", "sine=440:duration=2", "-map_metadata", "-1", *CODECS[ext], str(path))
        data = joined(tagcopy.make(tagcopy.FileSource(path), tagcopy.Changes({"title": "Tytuł"})))
        assert probe(tmp_path, data, ext)["title"] == "Tytuł" and audio(data) == audio(path.read_bytes()), ext


def test_wrong_extension_and_broken_files(tmp_path):
    m4a = make_file(tmp_path, "m4a")
    wrong = tmp_path / "udaje.mp3"; wrong.write_bytes(m4a.read_bytes())
    data = joined(tagcopy.make(tagcopy.FileSource(wrong), tagcopy.Changes(NEW)))
    assert data[4:8] == b"ftyp" and audio(data) == audio(m4a.read_bytes())
    ogg = make_file(tmp_path, "ogg").read_bytes()
    cases = {"a.mp3": b"to nie jest muzyka" * 5000, "b.flac": b"fLaC\x00\x00\x00\x22", "c.ogg": ogg[:-100], "d.m4a": m4a.read_bytes()[:-100],
             "e.wav": b"RF64\xff\xff\xff\xffWAVE" + bytes(range(256)) * 500, "f.mp3": b"", "g.ogg": ogg + ogg}
    cover = tmp_path / "o.jpg"; cover.write_bytes(image("JPEG", (1400, 1400), quality=100))
    for name, data in cases.items():
        path = tmp_path / name; path.write_bytes(data)
        assert tagcopy.make(tagcopy.FileSource(path), tagcopy.Changes(NEW, cover=cover)) is None, name


def test_big_file_stays_out_of_memory(tmp_path):
    path = make_file(tmp_path, "wav", seconds=400)
    assert path.stat().st_size > 60_000_000
    tracemalloc.start()
    size = sum(len(c) for c in tagcopy.make(tagcopy.FileSource(path), tagcopy.Changes(NEW)).stream())
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert size > 60_000_000 and peak < 8_000_000, peak


# --- drogi pobierania ------------------------------------------------------------------

@pytest.fixture()
def shop(admin, tmp_path):
    folder = admin.app_settings.default_music_dir
    for ext in CODECS:
        make_file(folder, ext, name=f"Zespół - Piosenka {ext}")
    scan(admin)
    admin.tracks = {r["format"]: {"id": r["id"], "path": r["path"]} for r in query(admin, "SELECT id, format, path FROM tracks WHERE path LIKE '%Piosenka%'")}
    return admin


def test_download_range_and_etag(shop, tmp_path):
    for ext, t in shop.tracks.items():
        url, disk = f"/api/tracks/{t['id']}/download", open(t["path"], "rb").read()
        plain = shop.get(url)
        assert plain.content == disk and "etag" not in plain.headers
        patch(shop, t["id"], **NEW)
        assert put_cover(shop, t["id"], image()).status_code == 200
        full = shop.get(url)
        etag, size = full.headers["etag"], len(full.content)
        assert full.status_code == 200 and int(full.headers["content-length"]) == size and full.headers["content-disposition"].endswith(f".{ext}")
        assert probe(tmp_path, full.content, ext)["title"] == NEW["title"] and audio(full.content) == audio(disk)
        assert shop.head(url).headers["etag"] == etag and int(shop.head(url).headers["content-length"]) == size
        before = query(shop, "SELECT downloads FROM tracks WHERE id = ?", t["id"])[0][0]
        part = shop.get(url, headers={"Range": f"bytes={size // 2}-", "If-Range": etag})
        assert part.status_code == 206 and part.content == full.content[size // 2:] and part.headers["etag"] == etag
        assert part.headers["content-range"] == f"bytes {size // 2}-{size - 1}/{size}"
        assert query(shop, "SELECT downloads FROM tracks WHERE id = ?", t["id"])[0][0] == before  # wznowienie się nie liczy
        assert shop.get(url, headers={"Range": f"bytes={size}-"}).status_code == 416
        patch(shop, t["id"], title="Jeszcze inny")
        new = shop.get(url, headers={"Range": f"bytes={size // 2}-", "If-Range": etag})
        assert new.status_code == 200 and new.headers["etag"] != etag   # inny plik: od początku, bez sklejania
        assert shop.get(f"/api/tracks/{t['id']}/stream").content == disk
        assert shop.delete(f"/api/tracks/{t['id']}/edits").status_code == 200
        back = shop.get(url, headers={"Range": "bytes=10-", "If-Range": etag})
        assert back.status_code == 200 and back.content == disk and open(t["path"], "rb").read() == disk


def test_missing_cover_or_odd_file_still_downloads(shop, monkeypatch, tmp_path):
    t = shop.tracks["mp3"]
    put_cover(shop, t["id"], image())
    for p in shop.app_settings.cover_edits.iterdir():
        p.unlink()
    assert audio(shop.get(f"/api/tracks/{t['id']}/download").content) == audio(open(t["path"], "rb").read())
    patch(shop, t["id"], title="Nowy")
    monkeypatch.setattr(tagcopy, "_parts", lambda *a: 1 / 0)
    assert shop.get(f"/api/tracks/{t['id']}/download").content == open(t["path"], "rb").read()


def test_title_and_artist_go_together(shop, tmp_path):
    """W pliku tytuł „Wykonawca - Tytuł” bez wykonawcy: sama poprawka tytułu nie może zgubić wykonawcy."""
    path = shop.app_settings.default_music_dir / "cokolwiek.mp3"
    ffmpeg("-f", "lavfi", "-i", "sine=440:duration=2", "-metadata", "title=Kapela - Dawny", *CODECS["mp3"], str(path))
    scan(shop)
    t = by_title(shop, "Dawny")
    patch(shop, t["id"], title="Świeży")
    found = probe(tmp_path, shop.get(f"/api/tracks/{t['id']}/download").content, "mp3")
    assert (found["title"], found["artist"]) == ("Świeży", "Kapela")


def test_zip(shop, tmp_path):
    ids = [t["id"] for t in shop.tracks.values()]
    for i in ids[:4]:
        patch(shop, i, **NEW)
    r = shop.post("/api/download/zip", json={"ids": ids})
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert z.testzip() is None and len(z.namelist()) == len(ids)
        for (ext, t), name in zip(shop.tracks.items(), z.namelist()):
            data, disk = z.read(name), open(t["path"], "rb").read()
            if t["id"] in ids[:4]:
                assert probe(tmp_path, data, ext)["title"] == NEW["title"] and audio(data) == audio(disk)
            else:
                assert data == disk


def test_pitch(shop, tmp_path):
    P, n = shop.app.state.pitch, 2
    for ext, out in (("mp3", "mp3"), ("flac", "flac")):
        t = shop.tracks[ext]
        patch(shop, t["id"], title="Nowy", album="Płyta")
        row = query(shop, "SELECT * FROM tracks WHERE id = ?", t["id"])[0]
        shop.post(f"/api/tracks/{t['id']}/pitch", json={"semitones": n})
        for _ in range(200):
            if P.path_for(dict(row), n).is_file() and P.status(dict(row), n).status == "ready":
                break
            time.sleep(0.1)
        url, file = f"/api/tracks/{t['id']}/pitch/{n}/download", P.path_for(dict(row), n)
        disk = file.read_bytes()
        first, second = shop.get(url), shop.get(url)
        found = probe(tmp_path, first.content, out)
        assert found["title"] == f"Nowy ({pitch.label(n)})" and found["album"] == "Płyta" and audio(first.content) == audio(disk)
        assert first.headers["etag"] == second.headers["etag"] and file.read_bytes() == disk
        # Po cofnięciu poprawek gotowy plik ma opis z oryginału, bo tak został zapisany.
        shop.delete(f"/api/tracks/{t['id']}/edits")
        after = shop.get(url)
        assert after.content == disk and "etag" not in after.headers
        assert pitch.label(n) in probe(tmp_path, disk, out)["title"] and "Nowy" not in probe(tmp_path, disk, out)["title"]


def test_stems(shop, tmp_path, monkeypatch):
    t, files = shop.tracks["mp3"], {"vocals": make_file(tmp_path, "mp3", name="wokal"), "instrumental": make_file(tmp_path, "flac", name="podklad")}

    def open_file(track, stem, method, headers, kind="jobs"):
        data, kind = files[stem].read_bytes(), "audio/flac" if files[stem].suffix == ".flac" else "audio/mpeg"
        out = {"content-type": kind, "content-length": str(len(data)), "etag": '"e1"'}
        if method == "HEAD":
            return 200, out, iter([b""])
        if rng := headers.get("range"):
            a, b = rng.removeprefix("bytes=").split("-")
            return 206, out, iter([data[int(a):int(b) + 1]])
        return 200, out, iter([data])

    monkeypatch.setattr(shop.app.state.stems, "open_file", open_file)
    for stem, path in files.items():
        url, ext = f"/api/tracks/{t['id']}/stems/{stem}/download", path.suffix[1:]
        assert shop.get(url).content == path.read_bytes()
        patch(shop, t["id"], title="Nowy", year=1994)
        put_cover(shop, t["id"], image())
        r = shop.get(url)
        found = probe(tmp_path, r.content, ext)
        assert found["title"] == f"Nowy ({stems.STEMS[stem]})" and r.headers["content-type"] == {"mp3": "audio/mpeg", "flac": "audio/flac"}[ext]
        assert audio(r.content) == audio(path.read_bytes()) and f".{ext}" in r.headers["content-disposition"]
        part = shop.get(url, headers={"Range": "bytes=100-", "If-Range": r.headers["etag"]})
        assert part.status_code == 206 and part.content == r.content[100:]
        assert shop.get(f"/api/tracks/{t['id']}/stems/{stem}/stream").content == path.read_bytes()
        shop.delete(f"/api/tracks/{t['id']}/edits")
