"""Teksty piosenek: źródła w plikach, zapis, skaner i styk z rozpoznawaniem głosu."""
from __future__ import annotations

import json
import os
import sqlite3
import unicodedata

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3, SYLT, USLT
from mutagen.mp4 import MP4

from melodex import db, lyrics, search
from test_api import by_title, client, library, login, sine, tracks  # noqa: F401 — fixture'y

VERSE = "Zażółć gęślą jaźń o poranku\nniech żyje próba mikrofonu"
LRC = "[ar:Ktoś]\n[by:Edytor]\n[00:01.50]Pierwszy wers próbny\n[00:03.00]\n[00:05.00][00:09.00]<00:05.10>Refren <00:05.60>testowy leci\n"


def rows(c, sql="SELECT * FROM lyrics", *p):
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        return [dict(r) for r in conn.execute(sql, p)]


def scan(c):
    c.app.state.scanner.scan_blocking()
    return c.get("/api/scan").json()


def beside(c, title, ext):
    path = rows(c, "SELECT path FROM tracks WHERE title = ?", title)[0]["path"]
    return type(c.app_settings.data_dir)(path).with_suffix(ext)


def total(c, q):
    return tracks(c, q=q)["total"]


# --- odczyt ------------------------------------------------------------------------

@pytest.mark.parametrize("junk", ["", "\r\n", "»» DJ Barney® ««", "www.FreeNutka.pl", "vk.com/speeeedy", "Instrumental",
                                  "Pobrano z www.muzyka.pl za darmo i legalnie", "Lyrics not available for this one"])
def test_junk_is_not_lyrics(junk):
    assert lyrics.plain(junk) is None and lyrics.parse_lrc(junk) is None


def test_ads_are_cut_out():
    text, lines = lyrics.plain(f"Więcej na www.teksty.pl\r\n{VERSE}\r\nhttp://reklama.com/x")
    assert text == VERSE and lines is None


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "cp1250"])
def test_encodings(encoding):
    assert lyrics.decode(VERSE.encode(encoding)) == VERSE


def test_lrc():
    text, lines = lyrics.parse_lrc(LRC)
    assert text == "Pierwszy wers próbny\nRefren testowy leci\nRefren testowy leci"
    assert lines == [{"start": 1.5, "end": 3.0, "text": "Pierwszy wers próbny"}, {"start": 5.0, "end": 9.0, "text": "Refren testowy leci"},
                     {"start": 9.0, "end": 14.0, "text": "Refren testowy leci"}]
    assert lyrics.parse_lrc("[offset:+500]\n" + LRC)[1][0]["start"] == 1.0
    assert lyrics.parse_lrc("Bez czasów, ale to nadal zwykły tekst")[1] is None


def test_tags(client):
    d = client.app_settings.default_music_dir
    for name in ("Uslt.mp3", "Sylt.mp3", "Vorbis.flac", "Ogg.ogg", "Mp4.m4a", "Smiec.mp3"):
        sine(d / f"Tag - {name}", 1)
    t = ID3(); t.add(USLT(encoding=1, lang="pol", desc="", text=VERSE)); t.save(d / "Tag - Uslt.mp3")
    t = ID3(); t.add(SYLT(encoding=3, lang="pol", format=2, type=1, desc="", text=[("Za", 1000), ("żółć jaźń", 1200), ("\nniech gra dalej", 4000)]))
    t.save(d / "Tag - Sylt.mp3")
    t = ID3(); t.add(USLT(encoding=0, lang="eng", desc="", text="»» DJ Barney® ««")); t.save(d / "Tag - Smiec.mp3")
    f = FLAC(d / "Tag - Vorbis.flac"); f["LYRICS"] = VERSE; f.save()
    from mutagen.oggvorbis import OggVorbis
    f = OggVorbis(d / "Tag - Ogg.ogg"); f["UNSYNCEDLYRICS"] = VERSE; f.save()
    f = MP4(d / "Tag - Mp4.m4a"); f["\xa9lyr"] = VERSE; f.save()
    assert scan(client)["with_lyrics"] == 5
    for title in ("Uslt", "Sylt", "Vorbis", "Ogg", "Mp4"):
        assert by_title(client, title)["has_lyrics"], title
    assert not by_title(client, "Smiec")["has_lyrics"] and total(client, "barney") == 0
    assert total(client, "tekst:zazolc") == 5
    synced = json.loads(rows(client, "SELECT l.lines FROM lyrics l JOIN tracks t ON t.id=l.track_id WHERE t.title='Sylt'")[0]["lines"])
    assert [(x["start"], x["text"]) for x in synced] == [(1.0, "Zażółć jaźń"), (4.0, "niech gra dalej")]


def test_sidecars_order_and_changes(client):
    """Sam .lrc/.txt, bez zmiany pliku audio, jest wykrywany przy zwykłym skanie."""
    txt, lrc = beside(client, "Boten Anna", ".txt"), beside(client, "Boten Anna", ".LRC")
    txt.write_text("zwykły tekst z pliku obok", encoding="utf-8")
    st = scan(client)
    assert (st["updated"], st["with_lyrics"]) == (0, 1) and total(client, "tekst:obok") == 1
    lrc.write_text(LRC, encoding="utf-8")
    scan(client)
    assert total(client, "tekst:refren") == 1 and total(client, "tekst:obok") == 0  # .lrc przed .txt
    lrc.write_text(LRC.replace("Refren", "Zwrotka"), encoding="utf-8")
    scan(client)
    assert total(client, "tekst:zwrotka") == 1 and total(client, "tekst:refren") == 0
    lrc.write_text("www.reklama.pl")  # śmieci w .lrc nie zasłaniają .txt
    scan(client)
    assert total(client, "tekst:obok") == 1
    lrc.unlink(); txt.unlink()
    assert scan(client)["with_lyrics"] == 0
    assert rows(client) == [] and total(client, "tekst:obok") == 0 and total(client, "boten") == 1


def test_unchanged_files_are_not_read_again(client, monkeypatch):
    beside(client, "Boten Anna", ".txt").write_text(VERSE, encoding="utf-8")
    scan(client)
    monkeypatch.setattr(lyrics, "from_files", lambda *a: pytest.fail("ponowny odczyt"))
    scan(client)


def test_sidecar_limits(client, tmp_path):
    secret = tmp_path / "sekret.txt"
    secret.write_text(VERSE, encoding="utf-8")
    link = beside(client, "Boten Anna", ".txt")
    link.symlink_to(secret)
    assert scan(client)["with_lyrics"] == 0  # dowiązanie na zewnątrz biblioteki
    link.unlink()
    link.write_text("słowo inne trzecie " * 20000, encoding="utf-8")
    assert scan(client)["with_lyrics"] == 0  # za duży
    link.unlink(); link.mkdir()
    assert scan(client)["errors"] == 0


def test_audio_change_drops_file_text_and_keeps_asr(client):
    a, b = by_title(client, "Boten Anna"), by_title(client, "Życie Nie Rozpieszcza")
    d = client.app_settings.default_music_dir
    ID3(d / "peja.mp3").save()
    t = ID3(d / "peja.mp3"); t.add(USLT(encoding=3, lang="pol", desc="", text=VERSE)); t.save()
    scan(client)
    with db.closing(db.connect(client.app_settings.db_path)) as conn:
        assert lyrics.save(conn, a["id"], "wynik rozpoznawania głosu", source="asr", model="m1")
    t.delall("USLT"); t.save(d / "peja.mp3")
    os.utime(beside(client, "Boten Anna", ".mp3"), (1_700_000_000, 1_700_000_000))
    assert scan(client)["updated"] == 2
    assert not client.get(f"/api/tracks/{b['id']}").json()["has_lyrics"]
    assert client.get(f"/api/tracks/{a['id']}").json()["has_lyrics"] and total(client, "tekst:rozpoznawania") == 1


# --- styk z rozpoznawaniem głosu ------------------------------------------------------

def test_save_and_delete(client):
    tid = by_title(client, "Boten Anna")["id"]
    lines = [{"start": 0.5, "end": 2.0, "text": "śpiewamy próbnie"}]
    with db.closing(db.connect(client.app_settings.db_path)) as conn:
        assert lyrics.save(conn, tid, "śpiewamy próbnie", source="asr", lines=lines, model="m1", language="pl") is True
        r = conn.execute("SELECT * FROM lyrics").fetchone()
        assert (r["source"], r["model"], r["language"], json.loads(r["lines"])) == ("asr", "m1", "pl", lines)
        assert total(client, "spiewamy") == 1
        assert lyrics.save(conn, tid, "drugi przebieg modelu", source="asr", model="m2") is True  # asr zastępuje asr
        assert total(client, "spiewamy") == 0 and total(client, "przebieg") == 1
        assert conn.execute("SELECT lines, language, model FROM lyrics").fetchone()[:] == (None, None, "m2")
        assert lyrics.delete(conn, tid, source="file") is False
        assert lyrics.save(conn, tid, "tekst prosto z pliku", source="file") is True  # plik zastępuje asr
        assert lyrics.save(conn, tid, "asr nie nadpisze", source="asr") is False
        assert lyrics.save(conn, tid, "", source="asr") is False
        assert lyrics.delete(conn, tid, source="asr") is False
        assert total(client, "prosto") == 1 and total(client, "nadpisze") == 0
        assert lyrics.delete(conn, tid, source="file") is True
        assert total(client, "prosto") == 0 and conn.execute("SELECT COUNT(*) FROM lyrics").fetchone()[0] == 0
        assert lyrics.save(conn, 9999, "nie ma takiego utworu", source="asr") is False
        for bad in (lambda: lyrics.save(conn, tid, "x", source="inne"), lambda: lyrics.delete(conn, tid, source="inne")):
            with pytest.raises(ValueError):
                bad()
        with db.transaction(conn):  # działa też wewnątrz cudzej transakcji
            assert lyrics.save(conn, tid, "wewnątrz transakcji zapis", source="asr")
        assert total(client, "wewnatrz") == 1


def test_manual_wins_until_deleted(client):
    """Poprawki administratora nie rusza rozpoznawanie, zmiana .lrc ani nagrania; po usunięciu wraca tekst z pliku."""
    tid = by_title(client, "Boten Anna")["id"]
    lrc, audio = beside(client, "Boten Anna", ".lrc"), beside(client, "Boten Anna", ".mp3")
    lrc.write_text(LRC, encoding="utf-8")
    scan(client)
    lines = [{"start": 0.5, "end": 2.0, "text": "poprawka administratora próbna", "unsure": [0, 2]}]

    def current():
        (r,) = rows(client)
        return r["source"], r["text"], json.loads(r["lines"] or "null")

    with db.closing(db.connect(client.app_settings.db_path)) as conn:
        assert lyrics.save(conn, tid, lines[0]["text"], source="manual", lines=lines) is True  # zastępuje plik
        for source in ("asr", "file"):
            assert lyrics.save(conn, tid, "nie może nadpisać", source=source) is False
            assert lyrics.delete(conn, tid, source=source) is False
        assert lyrics.save(conn, tid, "", source="file") is False
    manual = ("manual", lines[0]["text"], lines)
    assert current() == manual and total(client, "administratora") == 1

    lrc.write_text(LRC.replace("Pierwszy", "Zmieniony"), encoding="utf-8")
    scan(client)
    assert current() == manual
    os.utime(audio, (1_700_000_000, 1_700_000_000))
    assert scan(client)["updated"] == 1 and current() == manual

    with db.closing(db.connect(client.app_settings.db_path)) as conn:
        assert lyrics.delete(conn, tid, source="manual") is True
    assert total(client, "administratora") == 0
    scan(client)
    assert current()[0] == "file" and total(client, "zmieniony") == 1

    with db.closing(db.connect(client.app_settings.db_path)) as conn:  # „tu nikt nie śpiewa” też jest poprawką
        assert lyrics.save(conn, tid, "", source="manual") is True
        assert lyrics.save(conn, tid, "nie może nadpisać", source="asr") is False
    lrc.unlink()
    scan(client)
    assert current() == ("manual", "", None) and client.get("/api/health").json()["with_lyrics"] == 0


def test_asr_without_singing(client):
    """Pusty „asr” = rozpoznano, brak śpiewu: ślad zostaje, ale utwór nie ma tekstu."""
    tid = by_title(client, "Boten Anna")["id"]
    with db.closing(db.connect(client.app_settings.db_path)) as conn:
        assert lyrics.save(conn, tid, "coś jednak usłyszano", source="asr", model="m1")
        assert lyrics.save(conn, tid, "  ", source="asr", model="m2", lines=[]) is True
        assert conn.execute("SELECT text, lines, model FROM lyrics").fetchone()[:] == ("", None, "m2")
    assert total(client, "uslyszano") == 0 and total(client, "ma:tekst") == 0 and total(client, "boten") == 1
    assert client.get("/api/health").json()["with_lyrics"] == 0 and not by_title(client, "Boten Anna")["has_lyrics"]
    scan(client)
    assert len(rows(client)) == 1  # zwykły skan nie kasuje śladu
    beside(client, "Boten Anna", ".txt").write_text(VERSE, encoding="utf-8")
    assert scan(client)["with_lyrics"] == 1 and rows(client)[0]["source"] == "file"
    with db.closing(db.connect(client.app_settings.db_path)) as conn:
        assert lyrics.save(conn, tid, "", source="file") is False  # pusty tekst z pliku = brak tekstu
        assert conn.execute("SELECT COUNT(*) FROM lyrics").fetchone()[0] == 0


def test_text_is_stored_composed(client):
    with db.closing(db.connect(client.app_settings.db_path)) as conn:
        lyrics.save(conn, by_title(client, "Boten Anna")["id"], unicodedata.normalize("NFD", "żółta łódź płynie\x00"), source="asr")
        assert conn.execute("SELECT text FROM lyrics").fetchone()[0] == "żółta łódź płynie"


def test_removed_track_takes_lyrics_and_index(client):
    beside(client, "Boten Anna", ".txt").write_text(VERSE, encoding="utf-8")
    scan(client)
    beside(client, "Boten Anna", ".mp3").unlink()
    assert scan(client)["removed"] == 1
    assert rows(client) == [] and total(client, "tekst:poranku") == 0 and total(client, "boten") == 0


# --- migracja -------------------------------------------------------------------------

def test_old_library_is_filled_once(client):
    """Baza v5: liczniki zostają, indeks powstaje od nowa, teksty dochodzą przy pierwszym skanie bez zmiany plików."""
    beside(client, "Boten Anna", ".txt").write_text(VERSE, encoding="utf-8")
    t = by_title(client, "Boten Anna")
    client.post(f"/api/tracks/{t['id']}/play")
    path = client.app_settings.db_path
    old = sqlite3.connect(path)
    old.executescript("DROP TABLE search_fts; DROP TABLE tracks_fts; DROP TABLE lyrics; DROP INDEX ix_tracks_has_lyrics;"
                      "ALTER TABLE tracks DROP COLUMN has_lyrics; ALTER TABLE tracks DROP COLUMN lyrics_sig;"
                      "CREATE VIRTUAL TABLE tracks_fts USING fts5(title, artist, album, filename, tokenize='unicode61 remove_diacritics 2');"
                      "PRAGMA user_version=5;")
    old.close()
    db.init(path)
    db.init(path)
    assert total(client, "boten") == 1 and total(client, "gatunek:hip-hop") == 1  # działa jeszcze przed skanem
    st = scan(client)
    assert (st["updated"], st["added"], st["with_lyrics"]) == (0, 0, 1)
    again = client.get(f"/api/tracks/{t['id']}").json()
    assert again["plays"] == 1 and again["has_lyrics"] and total(client, "tekst:poranku") == 1
    with db.closing(db.connect(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        for table in ("tracks_fts", "search_fts"):
            conn.execute(f"INSERT INTO {table}({table}) VALUES('integrity-check')")
        search.rebuild(conn)
    assert total(client, "tekst:poranku") == 1


def test_admin_adds_text_from_scratch(client):
    """Wklejony tekst: zwykły bez czasów, LRC z czasami; po usunięciu od razu wraca tekst z pliku."""
    tid = by_title(client, "Boten Anna")["id"]
    login(client)
    url = f"/api/tracks/{tid}/lyrics"
    got = client.put(url, json={"text": "\ufeff" + VERSE + "\n\n\n\nostatni wers"}).json()["lyrics"]
    assert (got["source"], got["lines"], got["text"]) == ("manual", [], VERSE + "\n\nostatni wers") and total(client, "tekst:poranku") == 1
    got = client.put(url, json={"text": LRC}).json()["lyrics"]
    assert [x["start"] for x in got["lines"]] == [1.5, 5.0, 9.0] and got["text"].startswith("Pierwszy wers próbny\nRefren")
    lines = [{"start": 3.0, "end": 4.0, "text": "jeden dwa trzy"}]
    assert client.put(url, json={"lines": lines}).json()["lyrics"]["lines"] == lines
    for bad in ({}, {"text": VERSE, "lines": lines}, {"text": ""}, {"text": "la la la"}, {"text": "raz dwa trzy " * 50}, {"text": "raz dwa trzy\n" * 2001}):
        assert client.put(url, json=bad).status_code == 422, bad
    assert rows(client)[0]["text"] == "jeden dwa trzy"
    beside(client, "Boten Anna", ".txt").write_text(VERSE, encoding="utf-8")
    assert client.delete(url).status_code == 204
    assert client.get(url).json()["lyrics"]["source"] == "file" and total(client, "tekst:poranku") == 1
    assert client.delete(url).status_code == 404      # tekstu z pliku strona nie usuwa
