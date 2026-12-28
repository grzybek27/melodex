"""Tonacja do mojego głosu: skala melodii z wokalu, liczenie w tle, głos na koncie, włączniki i migracja."""
from __future__ import annotations

import shutil
import sqlite3
import subprocess

import numpy as np
import pytest

from melodex import db, melody, stems, voice
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_share import EWA
from test_stage import switch

RATE = 22050


def sing(notes, seconds=0.7):
    """Głos: składowe harmoniczne, wibrato i przerwa na oddech po każdym dźwięku."""
    t = np.arange(int(RATE * seconds)) / RATE
    bend = 2 ** (0.2 * np.sin(2 * np.pi * 5.5 * t) / 12)
    parts = []
    for note in notes:
        phase = 2 * np.pi * np.cumsum(440 * 2 ** ((note - 69) / 12) * bend) / RATE
        parts += [0.2 * np.minimum(1, np.minimum(t, t[::-1]) / 0.03) * sum(np.sin(k * phase) / k for k in range(1, 9)), np.zeros(RATE // 5)]
    return np.concatenate(parts)


def save(path, x):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "f32le", "-ar", str(RATE), "-ac", "1", "-i", "pipe:0", str(path)],
                   input=x.astype("<f4").tobytes(), check=True)
    return path


def measure(monkeypatch, client, file):
    """Prawdziwy proces analizy, a wokal zamiast z kontenera z pliku."""
    monkeypatch.setattr(client.app.state.stems, "save", lambda key, stem, out: shutil.copy(file, out))
    return client.app.state.voice.measure("1_1")


# --- skala z dźwięku -------------------------------------------------------------------------------

@pytest.mark.parametrize("notes", [[45, 47, 48, 50, 52, 53, 55, 57, 59, 60], [57, 60, 62, 64, 65, 67, 69, 72, 74, 76]])     # niski męski i wysoki kobiecy
def test_scale_of_a_voice(client, tmp_path, monkeypatch, notes):
    assert measure(monkeypatch, client, save(tmp_path / "w.flac", sing(notes * 2))) == (pytest.approx(notes[0], abs=0.3), pytest.approx(notes[-1], abs=0.3))


def test_leftovers_of_other_instruments_do_not_count(client, tmp_path, monkeypatch):
    x = sing([57, 59, 60, 62, 64, 65, 67, 69] * 3)
    t = np.arange(len(x)) / RATE
    found = measure(monkeypatch, client, save(tmp_path / "w.flac", x + 0.05 * np.sin(2 * np.pi * 55 * t)))                 # bas w całym utworze
    assert found == (pytest.approx(57, abs=0.3), pytest.approx(69, abs=0.3))


def test_no_melody(client, tmp_path, monkeypatch):
    rng, t = np.random.default_rng(1), np.arange(RATE * 30) / RATE
    glide = 0.3 * np.sin(2 * np.pi * np.cumsum(180 * 2 ** (np.sin(2 * np.pi * 1.7 * t))) / RATE)                            # jak mowa: dźwięk cały czas się ślizga
    leftovers = 0.01 * sing([57, 60, 64, 67] * 10)                                                                          # utwór bez śpiewu: ciche resztki instrumentów
    for x in (glide, 0.1 * rng.normal(size=len(t)), np.zeros(len(t)), sing([60, 62, 64]), leftovers):
        assert measure(monkeypatch, client, save(tmp_path / "x.flac", x)) == (None, None)
    (tmp_path / "zly.flac").write_bytes(b"to nie jest dzwiek")
    with pytest.raises(RuntimeError):
        measure(monkeypatch, client, tmp_path / "zly.flac")
    assert not list(client.app.state.voice.folder.iterdir())        # po wokalu nic nie zostaje


def test_edges_of_the_scale():
    def held(*parts):
        return np.concatenate([np.full(int(seconds * 100), float(note)) for note, seconds in parts])
    song = [(60, 10), (62, 10), (64, 10), (67, 10)]
    assert melody.scale(held(*song)) == (60, 67)
    assert melody.scale(held(*song, (72, 0.3), (57, 0.3))) == (60, 67)          # pojedynczy okrzyk albo pomyłka
    assert melody.scale(held(*song, (72, 1), (57, 1))) == (57, 72)              # krótko, ale naprawdę
    assert melody.scale(held(*song, (45, 1.5), (81, 1.5))) == (60, 67)          # daleko od reszty i mało: inny instrument
    assert melody.scale(held(*song, (45, 5), (81, 5))) == (45, 81)              # daleko, ale dużo: np. drugi głos
    assert melody.scale(held((60, 4))) is None and melody.scale(np.empty(0)) is None
    assert melody.scale(np.linspace(40, 90, 1000)) is None                      # nigdzie nie zatrzymuje się na dłużej
    wobble = np.linspace(-0.4, 0.4, 200)                                        # wibrato na skrajnych dźwiękach: liczy się ich środek
    assert melody.scale(np.concatenate([held(*song), 57 + wobble, 72 + wobble])) == (57, 72)


def test_short_leaps_are_mistakes():
    def heard(*parts):                                                                      # (wysokość, sekundy, wibrato w półtonach), po każdym dźwięku krótka przerwa
        sound = lambda note, seconds, sway=0: note + sway * np.sin(2 * np.pi * 5.5 * np.arange(round(seconds * 100)) / 100)  # noqa: E731
        midi = np.concatenate([np.r_[sound(*part), np.full(10, np.nan)] for part in parts])
        return melody.scale(melody.held(midi, np.zeros(len(midi))))
    song = [(57, 0.5), (60, 0.5), (62, 0.5), (64, 0.5)] * 5
    assert heard(*song * 3) == (57, 64)
    assert heard(*[(45, 0.6), *song[:4], (76, 0.6)] * 15) == (57, 64)                       # chórek i pomyłki o oktawę niżej i wyżej
    assert heard(*[*song, (72, 2, 0.7)] * 3) == (57, pytest.approx(72, abs=0.6))            # skok do długiego dźwięku z wibrato jest prawdziwy
    phrase = [(note, 0.5) for note in (57, 60, 62, 64, 62, 60, 57, 60, 62, 64, 69, 74)] * 12
    assert heard(*phrase) == heard(*phrase[::-1]) == (57, 74)                               # krótki szczyt każdej frazy: melodia dochodzi do niego albo z niego schodzi krokami
    assert heard(*[(45, 0.3), (47, 0.3), (50, 0.3)] * 20, *[(65, 0.3), (69, 0.3), (72, 0.3)] * 60) == (45, 72)     # niska zwrotka i dużo dłuższy wysoki refren


# --- liczenie w tle -----------------------------------------------------------------------------------

@pytest.fixture()
def shop(admin, monkeypatch):
    """Kontener separacji zastąpiony atrapą. `shop.made[id]`: kiedy powstał wokal utworu, `shop.used[id]`: kiedy ktoś go ostatnio używał,
    `shop.scales[id]`: wynik analizy, `shop.done`: kolejność liczenia, `shop.job`: zadanie utworu bez gotowych ścieżek, `shop.online`."""
    s, W = admin, admin.app.state.stems
    s.svc = s.app.state.voice
    s.made, s.used, s.scales, s.done, s.job, s.online = {}, {}, {}, [], None, True
    row = lambda i: query(s, "SELECT * FROM tracks WHERE id = ?", i)[0]  # noqa: E731
    s.row = row

    def job(track):
        if not s.online:
            raise stems.Offline()
        if track["id"] in s.made:
            return {"status": "ready", "files": {"vocals": {"size": 1, "ext": "flac"}}, "created": s.made[track["id"]]}
        return s.job

    def call(method, url, timeout=10):
        if not s.online or (method, url) != ("GET", "/results"):
            raise stems.Offline()
        return {"items": [{"key": W.key(row(i)), "created": at, "used": s.used.get(i, 0)} for i, at in s.made.items()]
                + [{"key": f"{next(iter(s.made), 1)}_{10 ** 12 + 5}", "created": 1, "used": 0}, {"key": "999999_7", "created": 1, "used": 0}]}

    def fake(key):
        if not s.online:
            raise stems.Offline()
        i = int(key.split("_")[0])
        s.done.append(i)
        found = s.scales.get(i, (57.2, 71.8))
        if isinstance(found, Exception):
            raise found
        return found
    monkeypatch.setattr(W, "job", job)
    monkeypatch.setattr(W, "call", call)
    monkeypatch.setattr(s.svc, "measure", fake)
    s.ids = [t["id"] for t in tracks(s, limit=50)["items"] if "zly" not in t["title"].lower()]
    return s


def step(s):
    with db.closing(db.connect(s.app_settings.db_path)) as conn:
        return s.svc.step(conn)


def finish(s):
    while step(s) is not None:
        pass


def later(s):
    """Minął czas do następnego pytania o gotowe ścieżki."""
    s.svc._listed = None
    finish(s)


def of(c, i):
    r = c.get(f"/api/tracks/{i}/voice")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
    return r.json()


def known(s):
    return s.get("/api/settings/processing").json()["library"]["voiced"]


READY = {"status": "ready", "scale": {"low": 57, "high": 72}}


def test_scale_from_the_moment_someone_looks(shop):
    i, guest = shop.ids[0], other(shop)
    assert of(guest, i) == {"status": "no_stems", "scale": None} and step(shop) is None
    shop.job = {"status": "processing", "files": None}
    assert of(guest, i) == {"status": "splitting", "scale": None}
    shop.job = {"status": "error", "files": None}
    assert of(guest, i)["status"] == "no_stems"
    shop.made[i] = 100.0
    assert of(guest, i) == of(guest, i) == {"status": "processing", "scale": None}
    assert step(shop) == 0.0 and shop.done == [i]
    assert of(guest, i) == READY
    finish(shop)
    assert shop.done == [i] and guest.get(f"/api/tracks/{10 ** 9}/voice").status_code == 404
    shop.made.clear(); shop.online = False
    assert of(guest, i) == READY                                    # ścieżki zniknęły, skala zostaje
    assert known(shop) == 1


def test_whole_library_from_the_oldest_results(shop):
    a, b, c = shop.ids
    shop.made, shop.used, shop.scales[c] = {a: 1.0, b: 2.0}, {a: 30, b: 10}, (None, None)
    assert step(shop) > 0                                               # przerwa, bo nikt na to nie czeka
    shop.made[c] = 3.0
    assert of(shop, c)["status"] == "processing"
    finish(shop)
    assert shop.done == [b, c, a]                                       # najpierw te, które kontener usunie pierwsze, a oglądany przed resztą
    assert of(shop, c) == {"status": "ready", "scale": None}
    assert known(shop) == 2                                             # bez tego, w którym nikt nie śpiewa
    later(shop)
    assert len(shop.done) == 3
    shop.made[a] = 50.0                                                 # rozdzielony od nowa, np. lepszym modelem
    shop.scales[a] = (50.0, 60.0)
    assert of(shop, a) == READY                                         # do końca liczenia obowiązuje poprzednia
    later(shop)
    assert shop.done[3:] == [a] and of(shop, a)["scale"] == {"low": 50, "high": 60}


def test_newer_analysis_and_replaced_file(shop, monkeypatch):
    i = shop.ids[0]
    shop.made[i] = 1.0
    finish(shop)
    monkeypatch.setattr(voice, "VERSION", voice.VERSION + 1)
    assert of(shop, i) == READY
    later(shop)
    assert shop.done == [i, i]
    query(shop, "UPDATE tracks SET mtime = mtime + 1 WHERE id = ?", i)       # biblioteka skopiowana na inny dysk: to samo nagranie
    assert of(shop, i) == READY and known(shop) == 1
    query(shop, "UPDATE tracks SET fingerprint = 'inne' WHERE id = ?", i)    # inny plik pod tą samą ścieżką
    assert of(shop, i)["status"] == "processing" and known(shop) == 0
    finish(shop)
    query(shop, "UPDATE tracks SET fingerprint = NULL WHERE id = ?", i)      # skrótu jeszcze nie policzono
    assert of(shop, i)["status"] == "processing"
    finish(shop)
    assert of(shop, i) == READY and known(shop) == 1
    query(shop, "UPDATE tracks SET fingerprint = 'nowy' WHERE id = ?", i)
    assert of(shop, i) == READY and known(shop) == 1


def test_file_replaced_while_we_measure(shop, monkeypatch):
    i, real = shop.ids[0], shop.svc.measure
    shop.made[i] = 1.0

    def replaced(key):
        query(shop, "UPDATE tracks SET fingerprint = 'inne' WHERE id = ?", i)
        return real(key)
    monkeypatch.setattr(shop.svc, "measure", replaced)
    assert of(shop, i)["status"] == "processing" and step(shop) == 0.0
    assert of(shop, i)["status"] == "processing" and known(shop) == 0       # skala poprzedniego nagrania nie przechodzi na nowe


def test_more_important_work_goes_first(shop, monkeypatch):
    i = shop.ids[0]
    shop.made[i] = 1.0
    monkeypatch.setattr(shop.svc, "_busy", lambda: True)
    assert of(shop, i)["status"] == "processing" and step(shop) == voice.WAIT and shop.done == []
    monkeypatch.setattr(shop.svc, "_busy", lambda: False)
    query(shop, "INSERT INTO settings(key, value) VALUES('processing_run', '{\"tasks\": [\"key\"]}')")
    shop.made[shop.ids[1]] = 2.0
    finish(shop)
    assert shop.done == [i]                                             # tylko to, na co ktoś patrzy
    query(shop, "DELETE FROM settings WHERE key = 'processing_run'")
    finish(shop)
    assert shop.done == [i, shop.ids[1]]


def test_busy_watches_other_services(shop, monkeypatch):
    svc, state = shop.svc, shop.app.state
    assert not svc._busy()
    with monkeypatch.context() as m:
        m.setattr(state.bpm, "_proc", object())               # liczy się tempo
        assert svc._busy()
    monkeypatch.setattr(state.scanner.state, "running", True)
    assert svc._busy()


def test_failure_is_not_repeated_all_the_time(shop, caplog):
    i = shop.ids[0]
    shop.made[i], shop.scales[i] = 1.0, RuntimeError("uszkodzony plik")
    assert of(shop, i)["status"] == "processing"
    finish(shop)
    assert of(shop, i) == {"status": "error", "scale": None}
    later(shop)
    assert shop.done == [i] and "uszkodzony plik" in caplog.text
    del shop.scales[i]
    shop.made[i] = 2.0                                                  # nowy wokal: próbujemy od razu
    assert of(shop, i)["status"] == "processing"
    finish(shop)
    assert of(shop, i) == READY


def test_vocals_removed_in_the_meantime(shop, caplog):
    """Kontener zwalnia miejsce, a lista gotowych ścieżek jest sprzed chwili. To nie awaria, więc bez wpisu w dzienniku dla każdego utworu."""
    i = shop.ids[0]
    shop.made[i], shop.scales[i] = 1.0, stems.WorkerError(404, "Ta ścieżka nie jest jeszcze gotowa")
    finish(shop)
    assert shop.done == [i] and "nieznana" not in caplog.text and known(shop) == 0
    shop.made.clear()
    assert of(shop, i)["status"] == "no_stems"


def test_container_goes_offline(shop):
    i = shop.ids[0]
    shop.made[i] = 1.0
    assert of(shop, i)["status"] == "processing"
    shop.online = False
    finish(shop)
    assert of(shop, i)["status"] == "no_stems" and shop.done == []
    shop.online = True
    later(shop)
    assert of(shop, i) == READY


def test_older_container(shop, monkeypatch):
    """Bez listy wyników i bez chwili powstania ścieżek: skala liczy się dopiero, gdy ktoś wejdzie na stronę utworu."""
    i, W = shop.ids[0], shop.app.state.stems

    def call(*_a, **_k):
        raise stems.WorkerError(404, "Not Found")
    monkeypatch.setattr(W, "call", call)
    monkeypatch.setattr(W, "job", lambda track: {"status": "ready", "files": {"vocals": {}}})
    assert step(shop) is None
    assert of(shop, i)["status"] == "processing" and step(shop) == 0.0 and of(shop, i) == READY
    later(shop)
    assert shop.done == [i]


# --- włączniki ------------------------------------------------------------------------------------------

def test_switches(shop):
    i, guest, ola = shop.ids[0], other(shop), make_user(shop)
    shop.made[i] = 1.0
    finish(shop)
    mine = {"low": 45, "high": 64}
    assert all("voice" in me(c)["features"] and of(c, i) == READY for c in (guest, ola, shop))
    assert ola.put("/api/me/voice", json=mine).status_code == 200
    switch(shop, voice=False)
    for c in (guest, ola):
        assert "voice" not in me(c)["features"]
        r = c.get(f"/api/tracks/{i}/voice")
        assert r.status_code == 404 and "wyłączone" in r.json()["detail"]
    assert ola.put("/api/me/voice", json=mine).status_code == 404 and ola.get("/api/me/voice").json() == {"voice": mine}
    assert ola.delete("/api/me/voice").status_code == 204                   # swoje dane można usunąć zawsze
    assert "voice" in me(shop)["features"] and of(shop, i) == READY         # administrator sprawdza przed włączeniem
    b, c = shop.ids[1:]
    shop.made[b] = shop.made[c] = 1.0
    later(shop)
    assert shop.done == [i] and of(shop, b)["status"] == "processing"       # na zapas nic się nie liczy, tylko to, co otworzy
    finish(shop)
    assert shop.done == [i, b] and of(shop, b) == READY
    switch(shop, voice=True, pitch=False)
    assert "voice" not in me(shop)["features"] and shop.get(f"/api/tracks/{i}/voice").status_code == 404
    switch(shop, pitch=True, stems=False)
    later(shop)
    assert shop.done == [i, b] and of(guest, i) == READY and of(guest, c)["status"] == "no_stems"
    switch(shop, stems=True)
    later(shop)
    assert shop.done == shop.ids


# --- głos na koncie ---------------------------------------------------------------------------------------

def test_my_voice(shop):
    guest, ola, ewa = other(shop), make_user(shop), make_user(shop, EWA)
    for method in ("get", "put", "delete"):
        assert getattr(guest, method)("/api/me/voice").status_code == 401
    assert ola.get("/api/me/voice").json() == {"voice": None} and ola.get("/api/me/library").json()["voice"] is None
    for bad in ({}, {"low": 45}, {"low": 45, "high": 49}, {"low": 64, "high": 45}, {"low": 32, "high": 60}, {"low": 60, "high": 97}, {"low": 45.5, "high": 64}, {"low": None, "high": 64}):
        r = ola.put("/api/me/voice", json=bad)
        assert r.status_code == 422, bad
    assert "co najmniej o 5 półtonów" in ola.put("/api/me/voice", json={"low": 45, "high": 49}).json()["detail"]
    assert ola.put("/api/me/voice", json={"low": 45, "high": 64}).json() == {"voice": {"low": 45, "high": 64}}
    assert ola.put("/api/me/voice", json={"low": 47, "high": 62}).json() == {"voice": {"low": 47, "high": 62}}
    assert ola.get("/api/me/library").json()["voice"] == {"low": 47, "high": 62} and ewa.get("/api/me/voice").json() == {"voice": None}
    assert ola.delete("/api/me/voice").status_code == ola.delete("/api/me/voice").status_code == 204
    assert ola.get("/api/me/voice").json() == {"voice": None}


def test_voice_goes_away_with_the_account(shop):
    ola = make_user(shop)
    ola.put("/api/me/voice", json={"low": 45, "high": 64})
    assert len(query(shop, "SELECT * FROM user_voice")) == 1
    assert shop.delete(f"/api/users/{ola.user['id']}").status_code == 204
    assert query(shop, "SELECT * FROM user_voice") == []


def test_scale_returns_with_the_track(shop):
    """Pusty folder sieciowy usuwa utwory z katalogu. Gdy wrócą z tym samym id, wokalu może już nie być w kontenerze."""
    i = shop.ids[0]
    shop.made[i] = 1.0
    finish(shop)
    shop.made.clear()
    row = dict(shop.row(i))
    query(shop, "DELETE FROM tracks WHERE id = ?", i)
    assert known(shop) == 0 and shop.get(f"/api/tracks/{i}/voice").status_code == 404
    query(shop, f"INSERT INTO tracks({', '.join(row)}) VALUES({', '.join('?' * len(row))})", *row.values())
    assert of(shop, i) == READY and known(shop) == 1


def test_migration(tmp_path):
    """Baza sprzed tej funkcji dostaje nowe tabele, a reszta zostaje."""
    path = tmp_path / "m.db"
    db.init(path)
    with db.closing(sqlite3.connect(path)) as conn:
        conn.executescript("DROP TABLE track_voice; DROP TABLE user_voice; PRAGMA user_version = 34;")
    db.init(path)
    with db.closing(db.connect(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION >= 35
        assert conn.execute("SELECT COUNT(*) FROM track_voice").fetchone()[0] == conn.execute("SELECT COUNT(*) FROM user_voice").fetchone()[0] == 0
