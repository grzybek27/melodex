"""Utwór z wyciszonymi słowami: szukanie miejsc, prawdziwy ffmpeg na sztucznych tonach, trasy i kroki zlecenia z atrapą kontenera separacji."""
from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import subprocess
import threading
import time
from array import array
from dataclasses import replace

import pytest

import test_stems
from melodex import clean, content_rules, db, demo, demo_variants, home, mixes, pitch, stems
from test_accounts import make_admin, make_user, me
from test_api import library  # noqa: F401 — fixture library
from test_mixes import LEN, SR, onset, pcm, quad  # noqa: F401 — fixture quad
from test_stems import Handler, Server, env, first  # noqa: F401 — fixture env

V, S, A = (content_rules.BITS[k] for k in ("vulgar", "sex", "alcohol"))


def line(start, *words, step=0.5):
    """Rozpoznana linijka: każde słowo trwa 0,4 s, następne zaczyna się po `step`."""
    return [[round(start + i * step, 2), round(start + i * step + 0.4, 2), w] for i, w in enumerate(words)]


def look(text="", words=None, lines=None, manual=None, own=None, language=None):
    return clean.analyse(text, language, json.dumps(lines) if lines else None, json.dumps(words) if words is not None else None, manual, json.dumps(own) if own else None)


def marks(a):
    return [(p.start, p.end, p.kind, p.source) for p in a.places]


# --- szukanie miejsc ---------------------------------------------------------------------------

def test_word_from_recognition():
    a = look("jedzie kurwa pociąg nocny", [line(1, "jedzie", "kurwa", "pociąg", "nocny")])
    assert marks(a) == [(1.5, 1.9, "vulgar", "word")] and a.checked and a.timed and a.lost == ()
    assert a.spans(V) == ((1.25, 1.95),) and a.spans(S) == () and a.found(V | S) == ["vulgar"]
    assert replace(a, length=1.6).spans(V) == ((1.25, 1.95),) and replace(a, length=1.4).spans(V) == ()     # po końcu nagrania nie ma czego wyciszać


def test_word_without_a_length():
    """Rozpoznanie bywa, że podaje ten sam początek i koniec. Takie słowo też ma zniknąć i dać się pominąć."""
    words = [[[1, 1, "kurwa"]]]
    a = look("", words)
    assert marks(a) == [(1, 1.3, "vulgar", "word")] and a.spans(V) == ((0.75, 1.35),)
    assert look("", words, own={"skip": [[1, 1.3, "vulgar"]]}).places == ()


def test_last_word_of_a_line_without_a_length():
    """Źle zmierzony koniec ma najczęściej ostatnie słowo wersu, a to właśnie ono bywa powodem wyciszenia."""
    words = [[[5, 5.4, "chcę"], [5.5, 5.9, "twojego"], [6, 6, "seksu"]]]
    for text in ("", "chcę twojego seksu"):
        a = look(text, words)
        assert marks(a) == [(6, 6.3, "sex", "word")] and a.spans(S) == ((5.75, 6.35),) and a.length == 6.3
    assert look("", [[[12.3, 12.34, "kurwa"]]], own={"skip": [[12.3, 12.34, "vulgar"]]}).places == ()      # pominięte, zanim poprawialiśmy końce słów


def test_every_kind_mutes_only_the_word():
    a = look("", [line(1, "nowy", "dzień"), line(5, "seks", "w", "wielkim", "mieście"), line(9, "koniec")])
    assert marks(a) == [(5, 5.4, "sex", "word")]
    words = [line(1, "potem", "wyciągam", "gnata", "nocą")]                             # wyrażenie milknie w całości, bez sąsiadów
    for a in (look("", words), look("potem wyciągam gnata nocą", words)):
        assert marks(a) == [(1.5, 2.4, "violence", "word")]


def test_phrase_found_in_part_mutes_the_line():
    """Gdy rozpoznanie zna czas tylko części wyrażenia, reszta zostałaby słyszalna, więc milknie wers."""
    a = look("nocą na ulicy zostawiam ślady i wyciągam gnata", [line(1, "nocą", "na", "ulicy", "zostawiam", "ślady", "i", "wyciągam")])
    assert marks(a) == [(1, 4.4, "violence", "line")] and a.lost == ()


def test_line_skipped_before_words_were_muted():
    """Dawniej milkł cały wers. Kto go wtedy pominął, nie ma teraz wyciszonego słowa z tego wersu."""
    words = [line(5, "seks", "w", "wielkim", "mieście"), line(9, "kurwa", "mać")]
    a = look("", words, own={"skip": [[5, 6.9, "sex"], [8, 12, "vulgar"]]})
    assert [p.kind for p in a.places] == ["vulgar"] and [p.kind for p in a.skipped] == ["sex"]      # szerokie zgadywanie nie odsłania wulgaryzmu


def test_text_from_file_finds_misheard_and_missing_words():
    heard = [line(1, "jedzie", "kurka", "pociąg", "nocny"), line(4, "stoi", "peron")]
    a = look("jedzie kurwa pociąg nocny\nstoi zjebany peron", heard)
    assert marks(a) == [(1.5, 1.9, "vulgar", "word"), (4, 4.9, "vulgar", "word")]       # przesłyszane słowo; brakujące sklejone z sąsiadami


def test_line_time_when_the_word_is_unknown():
    text, lines = "jedzie pociąg\nzostaw to kurwa", [{"start": 1, "end": 3, "text": ""}, {"start": 4, "end": 7, "text": ""}]
    a = look(text, None, lines)
    assert marks(a) == [(4, 7, "vulgar", "line")] and not a.timed and a.lost == ()
    a = look(text, [line(20, "zupełnie", "inny", "tekst")])
    assert a.places == () and a.lost == (("vulgar", "zostaw to kurwa"),) and a.unplaced(V) == 1 and a.unplaced(S) == 0


def test_weak_hits_count_only_for_a_marked_kind():
    words = [line(1, "polej", "zimna"), line(5, "ciepły", "wiatr")]
    text = "polej zimna\nciepły wiatr"
    weak = [h for h in content_rules.find(text) if not h.strong]
    assert weak and look(text, words).places == ()
    assert [p.kind for p in look(text, words, manual=A).places] == ["alcohol"]


def test_admin_decision_and_silence_without_text():
    assert look("jedzie kurwa pociąg", [line(1, "jedzie", "kurwa", "pociąg")], manual=0).found(V) == []
    a = look("zwykły tekst o niczym", [line(1, "zwykły", "tekst")], manual=S)
    assert a.lost == (("sex", ""),) and a.unplaced(S) == 1
    assert look().reason == "no_text" and look("", []).reason == "no_text"        # pusty wynik rozpoznania to nie dowód
    assert not look("ich weiß nicht was soll es bedeuten dass ich so traurig bin ein märchen aus alten zeiten das kommt mir nicht aus dem sinn").checked
    ok = look("jedzie pociąg z daleka i nikogo nie czeka", None)
    assert ok.checked and ok.found(content_rules.ALL) == []


def test_manual_places():
    words = [line(1, "jedzie", "kurwa", "pociąg"), line(5, "kurwa", "mać")]
    a = look("", words, own={"skip": [[1.45, 1.92, "vulgar"]], "add": [[8, 9, "vulgar"]]})
    assert [p.start for p in a.places] == [5, 8] and [p.start for p in a.skipped] == [1.5]
    lost = look("jedzie\nkurwa", [line(1, "nic", "podobnego")], own={"done": [["vulgar", "kurwa"]]})
    assert lost.lost == () and lost.places == ()


def test_neighbours_join_and_repeated_word_is_not_lost():
    a = look("kurwa kurwa ja kurwa", [line(1, "kurwa", "ja", "kurwa")])
    assert a.spans(V)[-1][1] == pytest.approx(2.45)
    assert look("", [line(1, "kurwa", "kurwa", "kurwa")]).spans(V) == ((0.75, 2.45),)


def test_long_text_is_quick():
    began = time.monotonic()
    look("\n".join(["la la la kurwa la la"] * 400), [line(i * 4, *["la"] * 6) for i in range(380)])
    assert time.monotonic() - began < 20


# --- dźwięk ----------------------------------------------------------------------------------------

def render(quad, tmp_path, spec, track=None):  # noqa: F811
    src = tmp_path / "src.wav"
    if not src.exists():
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(quad), "-af", "pan=stereo|c0=c0|c1=c1", str(src)], check=True)
    track = {"id": 1, "path": str(src), "format": "flac", "title": "t", "artist": "a", "duration": LEN, "sample_rate": SR, "bitrate": 900, **(track or {})}
    out = tmp_path / f"{spec.name}.out"
    rubber = "rubberband" in subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    job = mixes.pitch.Job("k", 1, spec.semitones, out)
    mixes.pitch.PitchService.run_ffmpeg(job, track, mixes.command(spec, track, quad, out, rubber), mixes.gain(spec.spans, spec.fade) if spec.spans else None)
    return pcm(out.read_bytes(), tmp_path)


def peak(ch, a, b):
    return max(abs(v) for v in ch[round(a * SR):round(b * SR)]) / 32768


EVERY = list(content_rules.KINDS)
SPANS = ((1.5, 2.0), (2.6, 3.1))


def test_only_the_vocal_goes_silent(quad, tmp_path):  # noqa: F811
    plain, muted = (render(quad, tmp_path, mixes.Spec(0, None, V, s)) for s in (((100.0, 101.0),), SPANS))
    assert len(muted) == 4 and len(muted[0]) == len(plain[0]) == LEN * SR
    assert muted[2] == plain[2] and muted[3] == plain[3]                     # podkład co do próbki
    for ch in (0, 1):
        for a, b in SPANS:
            assert peak(muted[ch], a, b) == 0
        assert muted[ch][:round(1.46 * SR)] == plain[ch][:round(1.46 * SR)]     # poza oknami i brzegami bez zmian
        assert muted[ch][round(2.04 * SR):round(2.56 * SR)] == plain[ch][round(2.04 * SR):round(2.56 * SR)]
        assert muted[ch][round(3.14 * SR):] == plain[ch][round(3.14 * SR):]
    # Bez trzasku: kolejne próbki nigdy nie skaczą bardziej niż w samym nagraniu.
    jump = lambda x: max(abs(a - b) for a, b in zip(x[round(1.2 * SR):], x[round(1.2 * SR) + 1:]))  # noqa: E731
    assert jump(muted[0]) <= jump(plain[0]) + 40


def test_stereo_with_other_volume_and_key(quad, tmp_path):  # noqa: F811
    loud = render(quad, tmp_path, mixes.Spec(0, (100, 0), V, SPANS))
    assert len(loud) == 2 and len(loud[0]) == LEN * SR and peak(loud[0], 1.52, 1.98) < 0.001 < 0.1 < peak(loud[0], 2.1, 2.5)
    moved = render(quad, tmp_path, mixes.Spec(3, (100, 0), V, SPANS))
    assert abs(len(moved[0]) / SR - LEN) < 0.1 and abs(onset(moved[0]) - 1) < 0.06
    assert peak(moved[0], 1.6, 1.9) < 0.02 and peak(moved[0], 2.2, 2.45) > 0.1 and peak(moved[0], 2.7, 3.0) < 0.02   # tonacja nie przesuwa czasu


def test_three_hundred_places(quad, tmp_path):  # noqa: F811
    """Dwie minuty nagrania i 300 wyciszeń; po nich jeszcze takie, których nagranie nie obejmuje."""
    seconds, out = 125, tmp_path / "out.flac"
    long = tmp_path / "long.flac"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=440:r={SR}:d={seconds}", "-filter_complex", "[0]volume=4,asplit=4[a][b][c][d];[a][b][c][d]amerge=4,channelmap=map=0|1|2|3:channel_layout=quad", "-sample_fmt", "s16", str(long)], check=True)
    spans = tuple((round(1 + i * 0.4, 3), round(1.1 + i * 0.4, 3)) for i in range(300))
    spec = mixes.Spec(0, None, V, spans + tuple((200.0 + i, 200.4 + i) for i in range(50)))
    cmd = mixes.command(spec, {"path": "x", "format": "flac"}, long, out, False)
    assert sum(map(len, cmd)) < 2000
    mixes.pitch.PitchService.run_ffmpeg(mixes.pitch.Job("k", 1, 0, out), {"duration": seconds}, cmd, mixes.gain(spec.spans))
    vocal, backing, before = (array("h", subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-af", f"pan=mono|c0=c{c}", "-f", "s16le", "-"], capture_output=True, check=True).stdout)
                              for f, c in ((out, 0), (out, 2), (long, 2)))
    assert len(vocal) == seconds * SR and backing == before
    for a, b in spans:
        assert not any(vocal[round(a * SR):round(b * SR)]), a
        assert max(vocal[round((b + 0.05) * SR):round((b + 0.2) * SR)]) > 8000, b


def test_gain_is_smooth():
    def take(spans, seconds, fade=mixes.FADE):
        data, stream = b"", mixes.gain(spans, fade)
        while len(data) < seconds * SR * 4:
            data += next(stream)
        return memoryview(data[:int(seconds * SR) * 4]).cast("f")
    for spans in (((0.0, 0.5),), SPANS):
        x = take(spans, 4)
        for a, b in spans:
            assert not any(x[round(a * SR):round(b * SR)])
        assert x[-1] == 1 and max(abs(p - q) for p, q in zip(x, x[1:])) < 0.002
    close = ((0.1, 0.5), (0.8, 1.0), (1.301, 1.6), (3.0, 3.2))        # przerwy krótsze niż dwa brzegi
    x = take(close, 5, mixes.SMOOTH)
    assert all(not any(x[round(a * SR):round(b * SR)]) for a, b in close)
    assert max(abs(p - q) for p, q in zip(x, x[1:])) < 0.0002 and 0.5 < max(x[round(0.5 * SR):round(0.8 * SR)]) < 0.9
    assert x[round(2.2 * SR)] == x[-1] == 1 and 0.4 < x[round(2.875 * SR)] < 0.6 and 0.4 < x[round(3.325 * SR)] < 0.6


def test_smoothing_only_softens_the_edges(quad, tmp_path):  # noqa: F811
    plain, sharp, soft = (render(quad, tmp_path, mixes.Spec(0, None, V, s, fade=f)) for s, f in ((((100.0, 101.0),), mixes.FADE), (SPANS, mixes.FADE), (SPANS, mixes.SMOOTH)))
    assert soft[2] == plain[2] and soft[3] == plain[3]
    for a, b in SPANS:
        assert peak(soft[0], a, b) == 0
    assert peak(soft[0], 1.4, 1.46) < 0.35 * peak(sharp[0], 1.4, 1.46) and soft[0][:round(1.24 * SR)] == plain[0][:round(1.24 * SR)] and soft[0][round(3.36 * SR):] == plain[0][round(3.36 * SR):]


def test_names():
    for name in ("0v100i100c1", "-3c1", "2v0i100c127", "0c5", "0wc1", "-12v100i100wc127"):
        assert mixes.parse(name).name == name and mixes.parse(name).problem is None
    assert mixes.parse("0v100i100c0") is None and mixes.parse("0c999").problem and mixes.parse("0v100i100").problem
    assert mixes.Spec(2, (100, 100), V | S).label == "+2 półtony, wyciszone: wulgaryzmy, seks"
    a, b = (mixes.suffix(mixes.Spec(0, (100, 100), V, s), None) for s in (SPANS, SPANS[:1]))
    levelled = mixes.suffix(mixes.Spec(0, (100, 100), V, SPANS, levelled=True), None)
    assert len({a, b, levelled}) == 3 and mixes.pitch.FILE_RE.fullmatch(f"5_-7_+0{a}.mp3")


# --- trasy i kroki --------------------------------------------------------------------------------

TEXT = "jedzie kurwa pociąg nocny przez las"
HEARD = [line(1.0, "jedzie", "kurwa", "pociąg", "nocny")]


class Worker(Handler):
    """Atrapa separacji z rozpoznawaniem tekstu. Odmowy jak w prawdziwym kontenerze: `mix_refused`, `stems_refused` i `lyrics_refused` = (kod, powód), a `job` i `lyrics_job` zmieniają stan zadania.
    `gate`: plik miksera czeka, aż test na to pozwoli."""

    def do_GET(self):
        st, m = self.state, re.fullmatch(r"/lyrics/([^/?]+)", self.path)
        if re.fullmatch(r"/jobs/[^/]+/mix\w*", self.path):
            st["mixes"] = st.get("mixes", 0) + 1
            if gate := st.get("gate"):
                gate.wait(30)
            if refused := st.get("mix_refused"):
                return self.reply(refused[0], {"detail": refused[1]})
        if self.path == "/status":
            return self.reply(200, {"version": "t", "config": st["config"], "mix": st.get("mix", True), "mix_level": bool(st.get("mix_level")), "lyrics_model": {"ready": True}, **({"lyrics_words": True} if st["words"] else {})})
        if not m:
            return super().do_GET()
        if m[1] not in st["lyrics"]:
            return self.reply(404, {"detail": "Brak zadania"})
        if st.get("lyrics_job"):
            return self.reply(200, {"status": "queued", "progress": 0, "queue_position": 1, "error": None, "result": None, **st["lyrics_job"]})
        lines = [{"start": x[0][0], "end": x[-1][1], "text": " ".join(w[2] for w in x), **({"words": x} if st["words"] else {})} for x in st["heard"]]
        done = {"text": "\n".join(x["text"] for x in lines), "lines": lines, "language": None, "model": "atrapa"}
        self.reply(200, {"status": "ready", "progress": 1, "queue_position": 0, "error": None, "result": done})

    do_HEAD = Handler.do_HEAD

    def do_POST(self):
        if not self.path.startswith("/lyrics/"):
            self.state["sent"] = self.state.get("sent", 0) + 1
            if refused := self.state.get("stems_refused"):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                return self.reply(refused[0], {"detail": refused[1]})
            return super().do_POST()
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if refused := self.state.get("lyrics_refused"):
            return self.reply(refused[0], {"detail": refused[1]})
        self.state["lyrics"].add(self.path.split("?")[0].split("/")[2])
        self.state["asked"] = self.state.get("asked", 0) + 1
        self.reply(202, {})

    def do_DELETE(self):
        if self.path.startswith("/lyrics/"):
            self.state["lyrics"].discard(self.path.split("/")[2])
            return self.reply(204)
        super().do_DELETE()


@pytest.fixture()
def shop(env, quad, monkeypatch):  # noqa: F811
    c, sock = env
    sock.parent.mkdir()
    monkeypatch.setattr(test_stems, "AUDIO", quad.read_bytes())
    Handler.state = {"jobs": {}, "ready": False, "config": {}, "lyrics": set(), "heard": HEARD, "words": True}
    srv = Server(str(sock), Worker)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    c.app_settings = c.app.state.settings
    c.user = make_admin(c)
    sql(c, "UPDATE tracks SET duration = ?", LEN)      # tyle trwa nagranie z atrapy
    c.track = first(c)
    c.base = f"/api/tracks/{c.track['id']}"
    yield c
    srv.shutdown()
    srv.server_close()


def sql(c, query, *args):
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        return conn.execute(query, args).fetchall()


def orders(c):
    """Zlecenia, które ktoś złożył. Bez wersji robionej przy okazji."""
    return sql(c, "SELECT * FROM clean_jobs WHERE asked_stems != ?", clean.SPARE)


def write(c, text, source="file"):
    sql(c, "INSERT OR REPLACE INTO lyrics(track_id, text, source, updated_at) VALUES(?, ?, ?, '2026')", c.track["id"], text, source)


def turn(c, times=1):
    """Tyle obiegów pętli rozpoznawania i wyciszeń; w testach nie działają w tle."""
    for _ in range(times):
        with db.closing(db.connect(c.app_settings.db_path)) as conn:
            c.app.state.asr.step(conn)
            c.app.state.clean.step(conn)


def finish(c, url, **params):
    for _ in range(150):
        turn(c)
        j = c.get(url, params=params).json()
        if j["status"] in ("ready", "error", "clean"):
            turn(c)                                                               # plik bywa gotowy tuż przed końcem zlecenia
            return j
        time.sleep(0.1)
    raise AssertionError(j)


def test_one_order_does_every_step(shop, tmp_path):
    write(shop, TEXT)
    url = f"{shop.base}/clean"
    j = shop.get(url).json()
    assert (j["status"], j["missing"], j["can_order"], j["found"], j["muted"], j["unplaced"]) == ("none", ["words", "stems"], True, ["vulgar"], 0, 1)
    assert shop.post(url, json={}).status_code == 202
    turn(shop)
    assert shop.get(url).json()["step"] == "words"
    turn(shop, 3)
    j = shop.get(url).json()
    assert j["step"] == "stems" and j["status"] == "queued" and len(Handler.state["jobs"]) == 1
    Handler.state["ready"] = True
    j = finish(shop, url)
    assert j["status"] == "ready" and (j["muted"], j["unplaced"], j["name"]) == (1, 0, "0v100i100c1") and Handler.state["asked"] == 1
    assert sql(shop, "SELECT text, source FROM lyrics")[0][:] == (TEXT, "file") and sql(shop, "SELECT * FROM clean_jobs") == []    # tekst z pliku nietknięty
    r = shop.get(j["url"], headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and "content-disposition" not in r.headers
    r = shop.get(j["download_url"])
    assert "attachment" in r.headers["content-disposition"] and "(wyciszone wulgaryzmy)" in r.headers["content-disposition"]
    assert len(pcm(r.content, tmp_path)) == 2
    assert shop.post(url, json={}).status_code == 200                       # gotowe drugi raz się nie robi
    Handler.state["jobs"].clear()                                              # kontener usunął ścieżki: plik dalej działa
    assert shop.get(url).json()["status"] == "ready" and shop.get(j["url"]).status_code == 200


def test_other_kinds_see_the_same_progress(shop):
    """Rozpoznanie i rozdzielenie są wspólne: inny wybór rodzajów w trakcie nie pokazuje „Przygotuj”, tylko trwającą pracę."""
    Handler.state["heard"] = [*HEARD, line(3.2, "seks", step=0.2)]
    write(shop, "")
    url, both = f"{shop.base}/clean", ["vulgar", "sex"]
    full = make_user(shop, can_download=True)
    shop.post(url, json={})
    assert shop.get(url, params={"kinds": both}).json()["status"] == "queued"
    turn(shop)
    j = full.get(url, params={"kinds": both}).json()
    assert (j["status"], j["step"]) == ("queued", "words") and "shared" not in j
    assert full.post(url, json={"kinds": both}).status_code == 202 and len(sql(shop, "SELECT * FROM clean_jobs")) == 1    # bez prawa do separacji tylko patrzy
    assert shop.post(url, json={"kinds": both}).status_code == 202 and len(sql(shop, "SELECT * FROM clean_jobs")) == 2
    r = shop.post(f"{shop.base}/mixes", json={"vocals": 50, "instrumental": 100, "remove": ["vulgar"]})
    assert r.status_code == 409 and "jeszcze przygotowywana" in r.json()["detail"]       # cudzy postęp to nie zlecenie tego miksu
    assert shop.get(f"{shop.base}/mixes/0v50i100c1").json()["status"] == "unchecked"
    turn(shop, 3)
    assert shop.get(url, params={"kinds": ["sex"]}).json()["step"] == "stems" and len(Handler.state["jobs"]) == 1 and Handler.state["asked"] == 1
    j = shop.get(url, params={"kinds": ["drugs"]}).json()                                   # tego tu nie ma, więc nie ma na co czekać
    assert (j["status"], j["found"], j["present"]) == ("clean", [], both)
    Handler.state["ready"] = True
    assert finish(shop, url)["muted"] == 1 and finish(shop, url, kinds=both)["muted"] == 2
    j = full.get(url, params={"kinds": ["sex"]}).json()
    assert (j["status"], j["missing"], j["can_order"]) == ("none", [], True)              # sam plik zrobi się przy odsłuchu


def test_failed_step_is_shared_too(shop):
    """Nieudane rozdzielenie widzi przy każdym wyborze ten, kto może je ponowić. Gdy się potem uda, stary błąd nikogo już nie zatrzymuje."""
    Handler.state["heard"] = [*HEARD, line(3.2, "seks", step=0.2)]
    write(shop, "")
    url, both = f"{shop.base}/clean", {"kinds": ["vulgar", "sex"]}
    full = make_user(shop, can_download=True)
    shop.post(url, json={})
    shop.post(url, json=both)
    turn(shop, 4)
    Handler.state["job"] = {"status": "error", "error": "Zabrakło pamięci"}
    turn(shop, 2)
    assert Handler.state["sent"] == 1                                               # drugie zlecenie czekało na tę samą pracę, więc nie zaczyna jej od nowa
    for params in ({}, both):
        j = shop.get(url, params=params).json()
        assert j["status"] == "error" and j["message"] == "Zabrakło pamięci" and j["can_order"]
    for params in ({}, {"kinds": ["sex"]}):                                             # kto nie może ponowić, ten nie czyta o kolejce i pamięci serwera
        j = full.get(url, params=params).json()
        assert j["status"] == "none" and "administrator" in j["message"] and not j["can_order"]
    del Handler.state["job"]
    Handler.state["jobs"].clear()
    Handler.state["ready"] = True
    assert shop.post(url, json=both).status_code == 202 and finish(shop, url, **both)["status"] == "ready"
    j = full.get(url, params={"kinds": ["sex"]}).json()
    assert (j["status"], j["missing"], j["can_order"]) == ("none", [], True) and orders(shop) == []


def test_kind_without_a_place(shop):
    """Seks jest w tekście, ale nie wiadomo gdzie: powód widać od razu, a wybór z nim nie robi drugiego pliku ani nie udaje, że coś wyciszył."""
    write(shop, f"{TEXT}\nseks w wielkim mieście")
    url, both = f"{shop.base}/clean", ["vulgar", "sex"]
    shop.post(url, json={})
    turn(shop, 4)
    assert shop.get(url).json()["step"] == "stems"
    j = shop.get(url, params={"kinds": ["sex"]}).json()
    assert j["status"] == "none" and clean.NO_PLACE in j["message"] and not j["can_order"]
    Handler.state["ready"] = True
    one, two = finish(shop, url), finish(shop, url, kinds=both)
    assert one["url"] == two["url"] and two["label"] == "wyciszone: wulgaryzmy" and (one["unplaced"], two["unplaced"]) == (0, 1)
    r = shop.post(f"{shop.base}/mixes", json={"vocals": 50, "instrumental": 100, "remove": both}).json()
    assert r["name"] == "0v50i100c1" and r["unplaced"] == 1


def test_unknown_place_is_not_a_failure(shop):
    """Rozpoznanie się udało, tylko nie wiadomo, gdzie jest seks: powód dotyczy tego wyboru i znika, gdy administrator poda czas."""
    write(shop, f"{TEXT}\nseks w wielkim mieście")
    url, sex = f"{shop.base}/clean", {"kinds": ["sex"]}
    places = lambda *add: shop.put(f"{url}/places", json={"add": list(add), "skip": [], "done": []})  # noqa: E731
    look = lambda **params: shop.get(url, params=params).json()  # noqa: E731
    assert shop.post(url, json=sex).status_code == 202
    turn(shop, 4)
    j = look(**sex)
    assert j["status"] == "none" and clean.NO_PLACE in j["message"] and not j["can_order"] and sql(shop, "SELECT * FROM clean_jobs") == []
    assert places({"start": 3, "end": 3.4, "kind": "sex"}).status_code == 200
    for j in (look(), look(**sex)):
        assert (j["status"], j["missing"], j["can_order"]) == ("none", ["stems"], True) and clean.NO_PLACE not in j["message"]
    places()
    shop.post(url, json={})
    turn(shop, 2)
    Handler.state["job"] = {"status": "error", "error": "Zabrakło pamięci"}
    turn(shop)
    assert look()["message"] == "Zabrakło pamięci" and look(**sex)["status"] == "none" and clean.NO_PLACE in look(**sex)["message"]


def test_container_gone_while_recognising(shop, monkeypatch):
    write(shop, TEXT)
    shop.post(f"{shop.base}/clean", json={})

    def step():
        with db.closing(db.connect(shop.app_settings.db_path)) as conn:
            shop.app.state.clean.step(conn)

    def gone():
        raise stems.Offline()

    step()
    assert shop.get(f"{shop.base}/clean").json()["step"] == "words"
    monkeypatch.setattr(shop.app.state.stems, "status", gone)
    step()
    assert sql(shop, "SELECT error FROM clean_jobs")[0][0] is None                # krótka przerwa: czeka
    monkeypatch.setattr(clean, "OFFLINE_LIMIT", -1)
    step()
    assert sql(shop, "SELECT error FROM clean_jobs")[0][0] == clean.GONE


def test_nothing_found_ends_without_separation(shop):
    Handler.state["heard"] = [line(1, *"jedzie pociąg z daleka i na nikogo nie czeka konduktorze łaskawy byle nie do Warszawy tak to jest że nie ma mnie tu".split(), step=0.1)]
    url = f"{shop.base}/clean"
    assert shop.get(url).json()["status"] == "unchecked"
    assert shop.post(url, json={}).status_code == 202
    assert finish(shop, url)["status"] == "clean" and Handler.state["jobs"] == {}
    r = shop.post(f"{shop.base}/mixes", json={"vocals": 100, "instrumental": 100, "remove": ["vulgar"]})
    assert r.status_code == 422                                                 # nie ma czego usuwać: to byłby oryginał


def test_mix_says_what_to_do_first(shop):
    write(shop, TEXT)

    def refused(shown):
        page = {"sections": [{"id": key, "on": shown or key != "clean"} for key in home.TRACK_SECTIONS]}
        assert shop.put("/api/settings/track-page", json=page).status_code == 200
        r = shop.post(f"{shop.base}/mixes", json={"vocals": 50, "instrumental": 100, "remove": ["vulgar"]})
        assert r.status_code == 409, r.text
        return r.json()["detail"]
    assert refused(True) == "Najpierw przygotuj wersję z wyciszeniami w części „Bez niepożądanych treści”"
    assert "w części" not in refused(False) and "w ustawieniach konta" in refused(False)     # nie odsyła do ukrytej sekcji
    assert shop.post(f"{shop.base}/clean", json={"kinds": ["vulgar"]}).status_code == 202
    assert "jeszcze przygotowywana" in refused(True) and "w części „Bez niepożądanych treści”" in refused(True)
    assert "jeszcze przygotowywana" in refused(False) and "w części" not in refused(False)


def test_old_container(shop):
    Handler.state["words"] = False
    write(shop, TEXT)
    j = shop.get(f"{shop.base}/clean").json()
    assert j["status"] == "none" and not j["can_order"] and "Zaktualizuj" in j["message"]
    assert shop.post(f"{shop.base}/clean", json={}).status_code == 409 and sql(shop, "SELECT * FROM clean_jobs") == []
    sql(shop, "UPDATE lyrics SET lines = ?", json.dumps([{"start": 1, "end": 3, "text": TEXT}]))
    Handler.state["ready"] = True
    assert shop.post(f"{shop.base}/clean", json={}).status_code == 202         # czas wersu wystarczy: cichnie cały wers
    j = finish(shop, f"{shop.base}/clean")
    assert j["status"] == "ready" and j["muted"] == 1
    assert shop.get(f"{shop.base}/clean/places").json()["places"][0]["source"] == "line"


def test_levelled_backing(shop):
    write(shop, TEXT)
    url, want = f"{shop.base}/clean", {"mixer": True, "levelled": True}
    Handler.state["ready"] = True
    assert shop.post(url, json={}).status_code == 202 and finish(shop, url)["status"] == "ready"
    j = shop.get(url, params=want).json()
    assert j["name"] == "0wc1" and j["status"] == "none" and not j["can_order"] and "wyrównanego" in j["message"]
    assert shop.post(url, json=want).status_code == 409
    assert shop.post(f"{shop.base}/mixes", json={"levelled": True, "remove": ["vulgar"]}).status_code == 409
    Handler.state["mix_level"] = True
    assert shop.post(url, json=want).status_code in (200, 202)
    j = finish(shop, url, **want)
    assert j["url"].split("?")[0].endswith("/0wc1/stream") and shop.get(j["url"]).status_code == 200 and Handler.state["served"] == "mix_level"
    assert finish(shop, url, mixer=True)["name"] == "0c1" if shop.post(url, json={"mixer": True}).status_code < 300 else False


def test_no_text_and_failed_recognition(shop):
    Handler.state["heard"] = []
    url = f"{shop.base}/clean"
    assert shop.post(url, json={}).status_code == 202
    turn(shop, 4)
    j = shop.get(url).json()
    assert j["status"] == "unchecked" and "nie mamy tekstu" in j["message"] and not j["can_order"] and j["url"] is None and sql(shop, "SELECT * FROM clean_jobs") == []


def test_kinds_volume_and_places(shop):
    Handler.state["ready"] = True
    Handler.state["heard"] = [*HEARD, line(3.2, "seks", step=0.2)]
    write(shop, "")
    url = f"{shop.base}/clean"
    shop.post(url, json={"kinds": ["vulgar", "sex"]})
    both = finish(shop, url, kinds=["vulgar", "sex"])
    assert both["muted"] == 2 and both["name"].endswith("c3") and both["label"] == "wyciszone: wulgaryzmy, seks"
    shop.post(url, json={})                                                    # przy okazji serwer robi tylko wersję bez wszystkich rodzajów, a tą była już poprzednia
    one = finish(shop, url)
    assert one["status"] == "ready" and one["name"].endswith("c1") and one["muted"] == 1
    r = shop.post(f"{shop.base}/mixes", json={"semitones": 2, "vocals": 50, "instrumental": 100, "remove": ["vulgar"]})
    assert r.status_code in (200, 202) and r.json()["name"] == "2v50i100c1", r.text
    assert finish(shop, f"{shop.base}/mixes/2v50i100c1")["url"].endswith("/2v50i100c1/file")
    assert shop.get(f"{shop.base}/mixes/2v50i100c1/stream").status_code == 404    # własna głośność tylko jako pobranie

    p = shop.get(f"{url}/places").json()
    assert [(x["kind"], x["text"]) for x in p["places"]] == [("vulgar", "kurwa"), ("sex", "seks")]
    vulgar = {k: p["places"][0][k] for k in ("start", "end", "kind")}
    p = shop.put(f"{url}/places", json={"skip": [vulgar], "add": [{"start": 2.5, "end": 2.9, "kind": "vulgar"}]}).json()
    assert [x["source"] for x in p["places"]] == ["manual", "word"] and len(p["skipped"]) == 1
    assert shop.get(url, params={"kinds": ["vulgar", "sex"]}).json()["status"] == "none"       # inna lista, inny plik
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:                         # ponowne rozpoznanie nie rusza poprawek
        shop.app.state.asr.order_words(conn, conn.execute("SELECT * FROM tracks WHERE id = ?", (shop.track["id"],)).fetchone())
    turn(shop, 3)
    assert shop.get(f"{url}/places").json()["edits"] == p["edits"] and Handler.state["asked"] == 2
    for bad in ({"add": [{"start": 3, "end": 2, "kind": "vulgar"}]}, {"add": [{"start": 9999, "end": 10000, "kind": "vulgar"}]}, {"add": [{"start": 1, "end": 2, "kind": "x"}]}):
        assert shop.put(f"{url}/places", json=bad).status_code == 422
    sql(shop, "UPDATE tracks SET fingerprint = 'inne nagranie', size = size + 1")               # podmiana pliku unieważnia czasy i poprawki
    p = shop.get(f"{url}/places").json()
    assert not p["timed"] and p["edits"] == {"add": [], "skip": [], "done": []}


def test_rights_and_switches(shop):
    write(shop, TEXT)
    put = lambda **f: shop.put("/api/settings/processing", json={"features": f})  # noqa: E731
    full = make_user(shop, can_download=True)
    poor = make_user(shop, {"email": "druga@example.com", "name": "Druga", "password": "haslo-haslo-1"})
    url = f"{shop.base}/clean"
    for c in (full, poor):
        j = c.get(url).json()
        assert not j["can_order"] and "administrator" in j["message"].lower() and "kurwa" not in json.dumps(j) and c.get(f"{url}/places").status_code == 403
        assert c.post(url, json={}).status_code == 403
    shop.put("/api/settings/stems", json={"access": "everyone"})
    assert full.get(url).json()["can_order"] and not poor.get(url).json()["can_order"]
    shop.put("/api/settings/stems", json={"access": "admin"})
    Handler.state["ready"] = True
    shop.post(url, json={})
    ready = finish(shop, url)
    assert full.get(url).json()["url"] == ready["url"] and full.get(ready["url"]).status_code == 200
    assert poor.get(url).json()["url"] is None and poor.get(ready["url"]).status_code == 403
    r = full.post(url, json={"semitones": 2})                                    # sam miks jest tani, więc słuchacz może go zlecić
    assert r.status_code == 202, r.text
    assert finish(shop, url, semitones=2)["status"] == "ready"

    put(cleanmix=False)
    assert {"clean"} == {"clean", "cleanmix"} & set(me(full)["features"]) == {"clean", "cleanmix"} & set(me(poor)["features"])
    assert full.get(ready["url"]).status_code == 200 and full.get(ready["download_url"]).status_code == 403 and full.get(url).json()["download_url"] is None
    more = full.get(url, params={"kinds": ["vulgar", "sex"]}).json()            # odsłuch bez dowolnych rodzajów nie wymaga zgody na pobieranie
    assert more["url"] == ready["url"] and more["download_url"] is None and more["label"] == "wyciszone: wulgaryzmy"    # seksu tu nie ma: ten sam plik
    assert full.get(f"{shop.base}/mixes/0v100i100c3/stream").status_code == 200 and full.get(f"{shop.base}/mixes/0v100i100c3/file").status_code == 403
    put(clean=False)
    assert full.get(url).status_code == 403 and full.get(ready["url"]).status_code == 403 and shop.get(url).status_code == 200
    put(clean=True, cleanmix=True)

    assert me(full)["user"]["clean"] is False and full.patch("/api/me", json={"clean": True}).json()["clean"] is True
    assert me(full)["user"]["clean"] and full.patch("/api/me", json={"name": "Nowa"}).json()["name"] == "Nowa" and me(full)["user"]["clean"]
    assert me(full)["user"]["clean_kinds"] == EVERY      # sam włącznik usuwa wszystkie rodzaje
    u = full.patch("/api/me", json={"clean": True, "clean_kinds": ["violence", "vulgar"]}).json()
    assert u["clean"] is True and u["clean_kinds"] == ["vulgar", "violence"] and full.patch("/api/me", json={"clean": True}).json()["clean_kinds"] == u["clean_kinds"]
    assert full.patch("/api/me", json={"clean": False, "clean_kinds": ["sex"]}).json()["clean"] is False and me(full)["user"]["clean_kinds"] == EVERY
    assert full.patch("/api/me", json={"clean_kinds": ["inne"]}).status_code == 422 and full.patch("/api/me", json={"clean_kinds": []}).status_code == 422
    assert full.patch("/api/me", json={"clean_kinds": ["sex"]}).status_code == 422 and me(full)["user"]["clean"] is False      # same rodzaje nie włączają ustawienia
    assert full.patch("/api/me", json={"clean": 1}).status_code == 422 and full.patch("/api/me", json={}).status_code == 422


def test_download_counts_once(shop):
    write(shop, TEXT)
    Handler.state["ready"] = True
    shop.post(f"{shop.base}/clean", json={})
    ready = finish(shop, f"{shop.base}/clean")
    c = make_user(shop, can_download=True)
    shop.patch(f"/api/users/{c.user['id']}", json={"download_limit": {"count": 1, "period": "day"}})
    for _ in range(3):
        assert c.get(ready["url"]).status_code == 200                        # odtwarzanie nie zużywa limitu
    assert me(c)["quota"]["left"] == 1
    assert c.get(ready["download_url"]).status_code == 200 and c.get(ready["download_url"]).status_code == 200 and me(c)["quota"]["left"] == 0
    assert c.get(f"{shop.base}/download").status_code == 429


def test_demo(shop, tmp_path):
    url, info = f"{shop.base}/demo", f"{shop.base}/demo/info"
    assert shop.put(url, json={"start": 0, "duration": LEN}).status_code == 200
    assert shop.get(url, params={"clean": True}).status_code == 409 and shop.get(info, params={"clean": True}).json()["status"] == "refused"
    write(shop, TEXT)
    j = shop.get(info, params={"clean": True}).json()
    assert j["status"] == "refused" and "kurwa" not in json.dumps(j)
    assert shop.get(info, params={"clean": True, "variant": "instrumental"}).json()["status"] != "refused"
    Handler.state["ready"] = True
    shop.post(f"{shop.base}/clean", json={})
    finish(shop, f"{shop.base}/clean")
    r = ask(shop, url, clean=True)
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg", r.text
    j = shop.get(info, params={"clean": True}).json()
    assert j["status"] == "ready" and j["muted"] == 1 and j["unplaced"] == 0
    assert any("_clean-" in p.name for p in shop.app.state.demo.cache_dir.iterdir())
    guest = type(shop)(shop.app)
    assert guest.get(url, params={"clean": True}).content == r.content
    write(shop, "jedzie pociąg z daleka i na nikogo nie czeka", "manual")
    sql(shop, "UPDATE track_words SET lines = '[]'")
    assert shop.get(info, params={"clean": True}).json()["muted"] == 0 and shop.get(url, params={"clean": True}).content != r.content


def ask(c, url, **params):
    """Pyta, aż serwer przestanie przygotowywać demo."""
    for _ in range(150):
        r = c.get(url, params=params)
        if r.status_code != 202:
            return r
        time.sleep(0.1)
    raise AssertionError(r.text)


def tone(ch, at, freq):
    """Siła tonu w 50 ms od chwili `at`."""
    part = ch[round(at * SR):round((at + 0.05) * SR)]
    return 2 * abs(sum(v * complex(math.cos(2 * math.pi * freq * i / SR), math.sin(2 * math.pi * freq * i / SR)) for i, v in enumerate(part))) / len(part) / 32768


def test_demo_is_cut_without_the_whole_song(shop, tmp_path, monkeypatch):
    """Gość może zaznaczyć dowolny zestaw rodzajów, więc powstaje sam fragment: nie zajmuje kolejki ani miejsca pełnych plików."""
    monkeypatch.setattr(shop.app.state.clean, "_default", lambda *_: None)
    Handler.state["ready"] = True
    Handler.state["heard"] = [*HEARD, line(3.2, "seks", step=0.2)]                 # wulgaryzm 1,5–1,9 s, seks 3,2–3,6 s
    write(shop, "")
    shop.post(f"{shop.base}/clean", json={"kinds": ["drugs", "sex"]})
    finish(shop, f"{shop.base}/clean", kinds=["drugs", "sex"])
    url, info, songs = f"{shop.base}/demo", f"{shop.base}/demo/info", shop.app.state.pitch.cache_dir
    assert shop.put(url, json={"start": 0.5}).json()["duration"] == 2              # fragment 0,5–2,5 s
    before, guest = sorted(songs.iterdir()), type(shop)(shop.app)
    r = ask(guest, url, clean=True)
    assert r.status_code == 200 and sorted(songs.iterdir()) == before, r.text
    a, b = 1.5 - clean.BEFORE - 0.5, 1.9 + clean.AFTER - 0.5                        # wyciszenie liczone od początku fragmentu
    ch = pcm(r.content, tmp_path)[0]
    assert abs(len(ch) / SR - 2) < 0.1
    for at, voice in ((a - 0.12, True), (a + 0.07, False), ((a + b) / 2, False), (b - 0.12, False), (b + 0.09, True)):
        assert (tone(ch, at, 440) > 0.05) is voice and tone(ch, at, 1000) > 0.1, (at, tone(ch, at, 440), tone(ch, at, 1000))    # podkład gra cały czas
    assert ask(guest, url, clean=True, kinds=["vulgar", "sex"]).content == r.content        # różnica dopiero poza fragmentem: ten sam plik
    assert len(list(shop.app.state.demo.cache_dir.glob("*_clean-*"))) == 1 and not list(shop.app.state.demo.cache_dir.glob("*.part"))

    old = guest.get(info, params={"clean": True}).json()["version"]                   # idzie do adresu, więc po poprawce przeglądarka nie weźmie starego dema
    assert guest.get(info, params={"clean": True, "kinds": ["vulgar", "sex"]}).json()["version"] == old
    shop.put(f"{shop.base}/clean/places", json={"add": [{"start": 2, "end": 2.2, "kind": "vulgar"}]})
    assert guest.get(info, params={"clean": True}).json()["version"] != old and ask(guest, url, clean=True).content != r.content

    seen = lambda c: c.get(info, params={"clean": True}).json().get("present")  # noqa: E731
    assert seen(guest) == ["vulgar", "sex"] and shop.get(f"{shop.base}/clean").json()["present"] == ["vulgar", "sex"]
    shop.put("/api/settings/processing", json={"features": {"content": False}})     # oznaczenia treści wyłączone: słuchacz ich nie widzi także tutaj
    assert seen(guest) is None and "present" not in guest.get(f"{shop.base}/clean").json() and seen(shop) == ["vulgar", "sex"]


def test_demo_when_the_server_is_busy(shop, monkeypatch):
    url = f"{shop.base}/demo"
    monkeypatch.setattr(demo, "MAX_PENDING", 0)
    assert shop.get(url, params={"clean": True}).status_code == 429                  # utwór przed analizą, pełna kolejka
    Handler.state["ready"] = True
    Handler.state["heard"] = [*HEARD, line(3.2, "seks", step=0.2)]
    write(shop, "")
    shop.post(f"{shop.base}/clean", json={"kinds": ["sex"]})
    finish(shop, f"{shop.base}/clean", kinds=["sex"])
    shop.put(url, json={"start": 0.5})
    shop.put("/api/settings/demo/variants", json={"daily_keys": 1})
    poor = make_user(shop)
    assert poor.get(url, params={"clean": True, "semitones": 2}).status_code == 429
    monkeypatch.setattr(demo, "MAX_PENDING", 8)
    assert poor.get(url, params={"clean": True, "semitones": 3}).status_code in (200, 202)    # nieprzyjęte zlecenie nie zużyło limitu
    r = poor.get(url, params={"clean": True, "semitones": 4})
    assert r.status_code == 429 and "Dzienny limit" in r.json()["detail"]


def test_listening_without_other_kinds(shop):
    """Odsłuch bez wulgaryzmów i seksu: cały utwór i demo, bez pobierania. Zbędny rodzaj w wyborze nie robi drugiego pliku."""
    Handler.state["ready"] = True
    Handler.state["heard"] = [*HEARD, line(3.2, "seks", step=0.2)]
    write(shop, "")
    shop.put("/api/settings/processing", json={"features": {"cleanmix": False}})
    url, both = f"{shop.base}/clean", ["vulgar", "sex"]
    full = make_user(shop, can_download=True)
    shop.post(url, json={"kinds": [*both, "drugs"]})                              # zlecone, zanim wiadomo, co jest w nagraniu
    j = finish(shop, url, kinds=[*both, "drugs"])
    assert j["name"] == "0v100i100c3" and j["muted"] == 2 and orders(shop) == []
    assert full.get(url, params={"kinds": both}).json()["url"] == j["url"] and full.get(j["url"]).status_code == 200

    demo_url, info = f"{shop.base}/demo", f"{shop.base}/demo/info"
    shop.put(demo_url, json={"start": 0, "duration": LEN})
    guest = type(shop)(shop.app)
    heard = {}
    for name, kinds in (("vulgar", []), ("both", both)):
        r = ask(guest, demo_url, clean=True, kinds=kinds)
        assert r.status_code == 200, r.text
        heard[name] = guest.get(info, params={"clean": True, "kinds": kinds}).json()["muted"], r.content
    assert heard["vulgar"][0] == 1 and heard["both"][0] == 2 and heard["vulgar"][1] != heard["both"][1]
    assert guest.get(info, params={"clean": True, "kinds": ["drugs"]}).json()["muted"] == 0 and guest.get(info, params={"clean": True, "kinds": ["inne"]}).status_code == 422


def test_queue_is_full_and_survives_restart(shop, monkeypatch):
    write(shop, TEXT)
    url = f"{shop.base}/clean"
    shop.post(url, json={})
    turn(shop, 3)
    Handler.state["jobs"].clear()
    Handler.state["full"] = True
    sql(shop, "UPDATE clean_jobs SET asked_stems = 0")
    with monkeypatch.context() as m:
        m.setattr(clean, "OFFLINE_LIMIT", -1)
        turn(shop, 2)
    assert shop.get(url).json()["status"] == "queued"                             # pełna kolejka: czeka choćby godzinę, a nie zgłasza błąd
    Handler.state.update(full=False, ready=True)
    shop.app.state.clean = clean.CleanService(shop.app_settings.db_path, shop.app.state.stems, shop.app.state.asr, shop.app.state.pitch)
    assert finish(shop, url)["status"] == "ready"


# --- kontener odmawia, gubi pracę albo zaczyna ją od nowa -------------------------------------------

LOW = 507, "Za mało miejsca na dysku kontenera separacji"
OFFLINE_NOW = -1        # w miejsce OFFLINE_LIMIT: pół godziny właśnie minęło
FILES = {s: {"name": f"{s}.mp3", "ext": "mp3", "size": 5} for s in stems.STEMS}     # dotychczasowe ścieżki, które kontener oddaje w trakcie rozdzielania od nowa


def until(c, url, ok, **params):
    for _ in range(150):
        turn(c)
        if ok(j := c.get(url, params=params).json()):
            return j
        time.sleep(0.05)
    raise AssertionError(j)


def redone(c) -> dict:
    """Utwory, których pliki z wyciszeniami trzeba będzie zrobić od nowa."""
    return json.loads((sql(c, "SELECT value FROM settings WHERE key = ?", clean.REDO) or [["{}"]])[0][0])


def test_full_queue_gets_one_file_at_a_time(shop):
    """Każda próba to przesłanie całego utworu, więc po odmowie czekają wszystkie zlecenia, a nie każde wysyła swój plik co 3 sekundy."""
    write(shop, TEXT)
    url, wanted = f"{shop.base}/clean", ({}, {"mixer": True}, {"semitones": 2})
    Handler.state["full"] = True
    for body in wanted:
        assert shop.post(url, json=body).status_code == 202
    turn(shop, 8)
    look = lambda: {(j["status"], j["step"], j["message"]) for j in (shop.get(url, params=body).json() for body in wanted)}  # noqa: E731
    assert Handler.state["sent"] == 1 and look() == {("queued", "stems", None)}
    Handler.state.update(full=False, stems_refused=LOW)
    shop.app.state.clean._refused = 0.0, None                                              # minęło 20 sekund
    turn(shop, 4)
    assert Handler.state["sent"] == 2 and look() == {("queued", "stems", f"{LOW[1]}. Próbuję dalej.")}      # powód widać przy każdym
    del Handler.state["stems_refused"]
    Handler.state["ready"] = True
    shop.app.state.clean._refused = 0.0, None
    assert [finish(shop, url, **body)["status"] for body in wanted] == ["ready"] * 3 and Handler.state["sent"] == 3


def test_refused_file_says_why_and_waits(shop):
    """Ścieżki są, ale kontener nie może oddać pliku. Powód widać od razu, a następna próba jest dopiero po minucie."""
    write(shop, TEXT)
    url = f"{shop.base}/clean"
    Handler.state.update(ready=True, mix_refused=LOW)
    shop.post(url, json={})
    j = until(shop, url, lambda j: j["message"])
    assert (j["status"], j["step"], j["message"]) == ("queued", "mix", f"{LOW[1]}. Próbuję dalej.")
    turn(shop, 5)
    assert Handler.state["mixes"] == 1


def test_refused_file_ends_after_three_tries(shop, monkeypatch):
    monkeypatch.setattr(clean, "MIX_PAUSE", 0)
    write(shop, TEXT)
    url = f"{shop.base}/clean"
    Handler.state.update(ready=True, mix_refused=LOW)
    shop.post(url, json={})
    j = until(shop, url, lambda j: j["status"] == "error")
    turn(shop, 3)
    assert j["message"] == LOW[1] and j["can_order"] and Handler.state["mixes"] == clean.MIX_TRIES
    full = make_user(shop, can_download=True)                                      # ścieżki są, więc ponowić może też słuchacz
    assert full.get(url).json()["can_order"]
    del Handler.state["mix_refused"]
    assert full.post(url, json={}).status_code == 202 and finish(shop, url)["status"] == "ready"


def test_refused_recognition(shop, monkeypatch):
    """Pełna kolejka to zwykłe czekanie. Brak miejsca widać od razu, a po pół godzinie zlecenie się kończy, zamiast stać bez końca."""
    write(shop, TEXT)
    url = f"{shop.base}/clean"
    Handler.state["lyrics_refused"] = 429, "Kolejka jest pełna"
    shop.post(url, json={})
    look = lambda: [shop.get(url).json()[k] for k in ("status", "step", "message")]  # noqa: E731
    with monkeypatch.context() as m:
        m.setattr(clean, "OFFLINE_LIMIT", OFFLINE_NOW)
        turn(shop, 3)
    assert look() == ["queued", "words", None]
    Handler.state["lyrics_refused"] = LOW
    turn(shop, 2)
    assert look() == ["queued", "words", f"{LOW[1]}. Próbuję dalej."]
    with monkeypatch.context() as m:
        m.setattr(clean, "OFFLINE_LIMIT", OFFLINE_NOW)
        turn(shop)
    assert look() == ["error", None, LOW[1]]
    del Handler.state["lyrics_refused"]
    Handler.state["ready"] = True
    assert shop.post(url, json={}).status_code == 202 and finish(shop, url)["status"] == "ready"


def test_removed_stems_are_not_made_again(shop):
    """Administrator usunął ścieżki, gdy zlecenie czekało już tylko na plik. Rozdzielanie nie wraca do kolejki, a plik gotowy przed chwilą zostaje."""
    write(shop, TEXT)
    url, mixer = f"{shop.base}/clean", {"mixer": True}
    Handler.state.update(ready=True, mix_refused=LOW)
    shop.post(url, json={})
    until(shop, url, lambda j: j["message"])
    assert shop.delete(f"{shop.base}/stems").status_code == 204 and Handler.state["jobs"] == {}
    turn(shop, 2)
    j = shop.get(url).json()
    assert j["status"] == "error" and "usunięto" in j["message"] and j["can_order"] and Handler.state["sent"] == 1
    del Handler.state["mix_refused"]
    assert shop.post(url, json=mixer).status_code == 202
    look = lambda: shop.get(url, params=mixer).json()  # noqa: E731
    until(shop, url, lambda j: j["step"] == "mix", **mixer)
    while look()["status"] != "ready":                                               # bez obiegu pętli
        time.sleep(0.05)
    Handler.state["jobs"].clear()
    turn(shop)
    assert look()["status"] == "ready" and Handler.state["sent"] == 2 and orders(shop) == []


@pytest.mark.parametrize("gone", (False, True))
def test_version_for_listeners_comes_by_itself(shop, monkeypatch, gone):
    """Po każdym zleceniu powstaje też wersja bez wszystkich rodzajów, domyślna dla słuchaczy. Przy pełnej kolejce plików czeka na miejsce, a gdy ścieżki zdążą zniknąć, po prostu jej nie ma."""
    Handler.state["heard"] = [*HEARD, line(3.2, "seks", step=0.2)]
    write(shop, "")
    Handler.state["ready"] = True
    url, every = f"{shop.base}/clean", {"kinds": EVERY}
    look = lambda **params: [shop.get(url, params=params).json()[k] for k in ("status", "step", "message")]  # noqa: E731
    shop.post(url, json={})
    with monkeypatch.context() as m:
        m.setattr(pitch, "MAX_PENDING", 0)
        turn(shop, 6)
        assert look() == ["queued", "mix", None]                                       # rozdzielanie skończone, brakuje tylko pliku
    turn(shop)
    while look()[0] != "ready":                                                        # bez obiegu pętli, więc wersja dla słuchaczy jeszcze nie ruszyła
        time.sleep(0.05)
    with monkeypatch.context() as m:
        m.setattr(pitch, "MAX_PENDING", 0)
        turn(shop, 2)
        assert look(**every) == ["queued", "mix", None]
    if gone:
        Handler.state["jobs"].clear()
        turn(shop)
        j = shop.get(url, params=every).json()
        assert (j["status"], j["missing"]) == ("none", ["stems"])
    else:
        assert finish(shop, url, **every)["status"] == "ready"
    assert sql(shop, "SELECT * FROM clean_jobs") == [] and Handler.state["sent"] == 1


def test_smoothing_switch(shop):
    """Nowe brzegi to nowy plik, ale gdy ścieżek już nie ma, dalej gra poprzedni; noc nie robi gotowych od nowa."""
    Handler.state["ready"] = True
    url, switch = f"{shop.base}/clean", "/api/settings/processing"
    put = lambda on: shop.put(switch, json={"features": {"clean_smooth": on}}).json()["features"]["clean_smooth"]  # noqa: E731
    assert shop.get(switch).json()["features"]["clean_smooth"] is False
    shop.post(url, json={"kinds": EVERY})
    sharp = finish(shop, url, kinds=EVERY)
    turn(shop, 2)
    jobs = dict(Handler.state["jobs"])
    assert sharp["status"] == "ready" and put(True) is True
    assert shop.get(switch).json()["library"]["left"]["clean"] == 0
    fresh = shop.get(url, params={"kinds": EVERY}).json()
    assert (fresh["status"], fresh["missing"], fresh["can_order"]) == ("none", [], True)        # zostaje sam miks
    Handler.state["jobs"].clear()
    old = shop.get(url, params={"kinds": EVERY}).json()
    assert old["status"] == "ready" and old["url"] == sharp["url"] and shop.get(f"{shop.base}/demo", params={"clean": True}).status_code in (200, 202)
    Handler.state["jobs"].update(jobs)
    shop.post(url, json={"kinds": EVERY})
    soft = finish(shop, url, kinds=EVERY)
    assert soft["status"] == "ready" and soft["url"] != sharp["url"] and soft["muted"] == sharp["muted"] and Handler.state["sent"] == 1
    assert put(False) is False and shop.get(url, params={"kinds": EVERY}).json()["url"] == sharp["url"]


def test_order_goes_on_after_a_retry_elsewhere(shop):
    """Rozdzielanie zlecone w panelu ścieżek rusza też nieudane zlecenie, a nowe rozpoznanie tekstu tylko zdejmuje stary błąd. Usunięte z kolejki nie wraca."""
    url, panel = f"{shop.base}/clean", f"{shop.base}/stems"
    look = lambda: [shop.get(url).json()[k] for k in ("status", "step", "message")]  # noqa: E731
    assert shop.post(url, json={}).status_code == 202
    Handler.state["lyrics_job"] = {"status": "error", "error": "Zabrakło pamięci"}
    turn(shop, 4)
    assert look() == ["error", None, "Nie udało się rozpoznać czasów słów."]
    del Handler.state["lyrics_job"]
    assert shop.post(f"{shop.base}/lyrics").status_code == 202 and look()[0] == "unchecked" and sql(shop, "SELECT * FROM clean_jobs") == []
    turn(shop, 4)
    assert look()[0] == "none" and "sent" not in Handler.state                         # czasy słów już są, ale o rozdzielanie nikt teraz nie prosił
    assert shop.post(url, json={}).status_code == 202
    turn(shop)
    assert look() == ["queued", "stems", None]
    Handler.state["job"] = {"status": "error", "error": "Zabrakło pamięci"}
    turn(shop)
    assert look() == ["error", None, "Zabrakło pamięci"]
    Handler.state["job"] = {"status": "processing", "progress": 0.4}
    assert shop.post(panel).status_code == 202 and look()[0] == "queued"
    turn(shop)
    assert look() == ["processing", "stems", None] and Handler.state["sent"] == 2      # raz zlecenie, raz panel
    assert shop.delete(panel).status_code == 204 and look() == ["error", None, clean.REMOVED]
    assert shop.post(panel).status_code == 202
    turn(shop, 2)
    assert look() == ["error", None, clean.REMOVED]
    del Handler.state["job"]
    Handler.state["ready"] = True
    turn(shop)
    j = shop.get(url).json()
    assert (j["status"], j["missing"], j["can_order"]) == ("none", [], True)          # ścieżki są, więc plik zrobi się przy odsłuchu


def test_order_removed_during_the_round(shop, monkeypatch):
    """Obieg bywa długi, bo wysyła całe pliki. Zlecenie usunięte, zanim przyszła na nie kolej, nie może już niczego zacząć."""
    write(shop, TEXT)
    C, seen = shop.app.state.clean, []
    for body in ({}, {"mixer": True}):
        shop.post(f"{shop.base}/clean", json=body)

    def advance(conn, row):
        seen.append(row["name"])
        C.drop(conn, lambda track_id: True, "words", "stems")
        return False

    monkeypatch.setattr(C, "_advance", advance)
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        C.step(conn)
    assert len(seen) == 1 and {r[0] for r in sql(shop, "SELECT error FROM clean_jobs")} == {clean.REMOVED}


def test_paused_queue(shop):
    write(shop, TEXT)
    url = f"{shop.base}/clean"
    Handler.state["config"]["paused"] = True
    Handler.state["lyrics_job"] = {"status": "queued"}
    shop.post(url, json={})
    look = lambda: [shop.get(url).json()[k] for k in ("status", "step", "message")]  # noqa: E731
    turn(shop, 2)
    assert look() == ["queued", "words", clean.PAUSED]
    del Handler.state["lyrics_job"]
    turn(shop, 3)
    assert look() == ["queued", "stems", clean.PAUSED]
    Handler.state["config"]["paused"] = False
    turn(shop)
    assert look() == ["queued", "stems", None]


def test_lost_separation_is_sent_again(shop):
    """Po restarcie kontener nie pamięta kolejki. Utwór idzie do niej jeszcze raz, ale nie bez końca."""
    write(shop, TEXT)
    url = f"{shop.base}/clean"
    shop.post(url, json={})
    turn(shop, 4)
    for sent in range(2, clean.STEM_TRIES + 1):
        Handler.state["jobs"].clear()
        turn(shop, 2)
        assert shop.get(url).json()["status"] == "queued" and Handler.state["sent"] == sent
    Handler.state["jobs"].clear()
    turn(shop)
    j = shop.get(url).json()
    assert j["status"] == "error" and "przerwane" in j["message"] and j["can_order"] and Handler.state["sent"] == clean.STEM_TRIES


def test_container_without_mix(shop):
    """Wydanie 1.2.2 kontenera nie umie zrobić tego pliku. Mówimy o tym przed kilkunastoma minutami rozdzielania, a nie po nich."""
    Handler.state["mix"] = False
    write(shop, TEXT)
    sql(shop, "UPDATE lyrics SET lines = ?", json.dumps([{"start": 1, "end": 3, "text": TEXT}]))
    j = shop.get(f"{shop.base}/clean").json()
    assert j["status"] == "none" and not j["can_order"] and "wymaga aktualizacji" in j["message"]
    assert shop.post(f"{shop.base}/clean", json={}).status_code == 409 and Handler.state["jobs"] == {}


def test_unreadable_track(shop, monkeypatch):
    """Zniknął folder z muzyką: to nie jest awaria kontenera, więc nie czekamy na niego pół godziny."""
    def broken(self, size=-1):
        raise stems.Unreadable(5, "Input/output error")

    write(shop, TEXT)
    url = f"{shop.base}/clean"
    shop.post(url, json={})
    turn(shop, 2)
    monkeypatch.setattr(stems._Upload, "read", broken)
    turn(shop)
    j = shop.get(url).json()
    assert j["status"] == "error" and j["message"] == "Nie udało się odczytać pliku utworu."


def test_stems_stay_usable_while_separated_again(shop):
    """Podczas ponownego rozdzielania kontener dalej oddaje poprzednie ścieżki."""
    assert shop.post(f"{shop.base}/stems").status_code == 202
    Handler.state["job"] = {"status": "processing", "progress": 0.4, "files": FILES}
    write(shop, TEXT)
    url = f"{shop.base}/clean"
    assert shop.post(url, json={}).status_code == 202 and finish(shop, url)["status"] == "ready" and Handler.state["sent"] == 1
    assert shop.post(f"{shop.base}/mixes", json={"vocals": 50, "instrumental": 100}).status_code in (200, 202)


def test_new_separation_refreshes_the_file(shop, monkeypatch):
    """Po „Rozdziel od nowa” gotowa wersja gra do końca pracy, a potem powstaje z nowych ścieżek, razem z demem."""
    write(shop, TEXT)
    Handler.state.update(ready=True, job={"created": 100.5, "files": FILES})
    url, demos, waiting = f"{shop.base}/clean", shop.app.state.demo.cache_dir, lambda: redone(shop)
    shop.post(url, json={})
    old = finish(shop, url)
    shop.put(f"{shop.base}/demo", json={"start": 0, "duration": LEN})
    assert ask(shop, f"{shop.base}/demo", clean=True).status_code == 200 and list(demos.glob("*_clean-*"))
    Handler.state.update(ready=False, mixes=0)
    assert shop.post(f"{shop.base}/stems", json={"again": True}).status_code == 202
    turn(shop, 2)
    assert waiting() == {str(shop.track["id"]): [True, 100.5]} and shop.get(old["url"]).status_code == 200 and Handler.state["mixes"] == 0
    Handler.state["ready"] = True                                                    # nie udało się: kontener oddaje poprzednie ścieżki
    turn(shop, 2)
    assert waiting() == {} and Handler.state["mixes"] == 0 and list(demos.glob("*_clean-*"))
    shop.post(f"{shop.base}/stems", json={"again": True})
    Handler.state["job"]["created"] = 200.5
    with monkeypatch.context() as m:
        m.setattr(pitch, "MAX_PENDING", 0)                                           # słuchacze zajęli całą kolejkę plików: nowa wersja czeka na miejsce, zamiast przepaść
        turn(shop, 3)
        j = shop.get(url).json()
        assert waiting() == {} and not list(demos.glob("*_clean-*")) and shop.get(old["url"]).status_code == 409 and (j["status"], j["step"]) == ("queued", "mix")
    assert finish(shop, url)["status"] == "ready" and Handler.state["mixes"] == 1 and sql(shop, "SELECT * FROM clean_jobs") == []


def test_redo_from_the_previous_version(shop):
    """Aktualizacja w trakcie rozdzielania: wpis zapisany przez poprzednią wersję to sama data dawnych ścieżek, bez nich nic."""
    write(shop, TEXT)
    Handler.state.update(ready=True, job={"created": 200.5, "files": FILES})
    url, me = f"{shop.base}/clean", str(shop.track["id"])
    shop.post(url, json={})
    finish(shop, url)
    for before in (100.5, None):
        sql(shop, "INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)", clean.REDO, json.dumps({me: before}))
        made = Handler.state["mixes"]
        turn(shop)
        assert redone(shop) == {} and finish(shop, url)["status"] == "ready" and Handler.state["mixes"] == made + 1


def test_file_made_during_the_swap_is_made_again(shop):
    """Plik i demo zaczęte tuż przed końcem ponownego rozdzielania mają w sobie poprzednie ścieżki, więc nie mogą zostać."""
    write(shop, TEXT)
    Handler.state.update(ready=True, job={"created": 100.5, "files": FILES})
    url, C, V, me = f"{shop.base}/clean", shop.app.state.clean, shop.app.state.demo_variants, shop.track["id"]
    shop.post(url, json={})
    finish(shop, url)
    Handler.state["ready"] = False
    assert shop.post(f"{shop.base}/stems", json={"again": True}).status_code == 202
    gate = Handler.state["gate"] = threading.Event()
    assert shop.post(url, json={"mixer": True}).status_code == 202
    until(shop, url, lambda j: j["status"] == "processing", mixer=True)
    Handler.state["ready"], Handler.state["job"]["created"] = True, 200.5
    turn(shop, 2)
    assert redone(shop)                                                              # nowe ścieżki już są, ale plik z poprzednich dopiero powstaje
    gate.set()
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        track = conn.execute("SELECT * FROM tracks WHERE id = ?", (me,)).fetchone()
    while shop.app.state.pitch.making(track, mixes.MUTED):                           # pętla stoi, więc plik z poprzednich ścieżek jest gotowy i nikt go jeszcze nie usunął
        time.sleep(0.05)
    assert shop.get(url, params={"mixer": True}).json()["status"] == "ready"
    for busy in (C._cuts, {f"{me}_1_2_3_+0_clean-0a1b2c3d.mp3": "processing"}), (V._jobs, {(me, 0, "vocals"): demo_variants.Job(me, 0, "vocals", status="processing")}):
        kept = dict(busy[0])
        busy[0].update(busy[1])
        turn(shop, 2)
        assert redone(shop)
        busy[0].clear()
        busy[0].update(kept)
    turn(shop)
    assert redone(shop) == {} and shop.get(url, params={"mixer": True}).json()["status"] == "none"
    assert finish(shop, url)["status"] == "ready"


def test_ordered_demos_survive_the_separation(shop):
    """Słuchacz zamówił podkład dema, a on powstał z samego fragmentu. Pierwsze rozdzielenie całego utworu go nie rusza, a następne robi go od nowa."""
    shop.put(f"{shop.base}/demo", json={"start": 0, "duration": LEN})
    D = shop.app.state.demo
    file = D.path_for(*D.current(shop.track["id"]), 0, "instrumental")
    file.write_bytes(b"z fragmentu")
    assert shop.post(f"{shop.base}/stems").status_code == 202 and redone(shop) == {str(shop.track["id"]): [False, None]}
    Handler.state.update(ready=True, job={"created": 100.5, "files": FILES})
    turn(shop)
    assert redone(shop) == {} and file.read_bytes() == b"z fragmentu"
    shop.post(f"{shop.base}/stems", json={"again": True})
    Handler.state["job"]["created"] = 200.5
    turn(shop)
    for _ in range(100):
        if file.exists():
            break
        time.sleep(0.1)
    assert redone(shop) == {} and file.stat().st_size > 1000


def test_other_key_does_not_wait_for_other_work(shop):
    """Inna tonacja powstaje z gotowego pliku, więc nie czeka na cudze rozdzielanie ani nie ukrywa, że się nie udało."""
    write(shop, TEXT)
    Handler.state["ready"] = True
    url, mixer, higher = f"{shop.base}/clean", {"mixer": True}, {"semitones": 2}
    shop.post(url, json={})
    finish(shop, url)
    Handler.state["jobs"].clear()
    Handler.state["ready"] = False
    full = make_user(shop, can_download=True)
    assert shop.post(url, json=mixer).status_code == 202
    turn(shop)
    assert full.get(url, params=mixer).json()["step"] == "stems"
    j = full.get(url, params=higher).json()
    assert (j["status"], j["missing"], j["can_order"]) == ("none", [], True)
    Handler.state["job"] = {"status": "error", "error": "Zabrakło pamięci"}
    turn(shop, 2)
    assert full.post(url, json=higher).status_code == 202
    j = shop.get(url, params=mixer).json()
    assert (j["status"], j["message"]) == ("error", "Zabrakło pamięci")


def test_other_key_without_stems(shop, tmp_path, monkeypatch):
    """Kontener usunął ścieżki albo jest wyłączony: inna tonacja powstaje z gotowego pliku i dalej ma wyciszenia."""
    def gone(*_, **__):
        raise stems.Offline()

    write(shop, TEXT)
    Handler.state["ready"] = True
    url = f"{shop.base}/clean"
    shop.post(url, json={})
    finish(shop, url)
    Handler.state["jobs"].clear()
    full = make_user(shop, can_download=True)
    assert full.post(url, json={"semitones": 12}).status_code == 202
    j = finish(shop, url, semitones=12)
    assert (j["status"], j["muted"], j["label"]) == ("ready", 1, "+12 półtonów, wyciszone: wulgaryzmy")
    r = full.get(j["url"])
    ch = pcm(r.content, tmp_path)
    assert len(ch) == 2 and abs(len(ch[0]) / SR - LEN) < 0.1
    assert tone(ch[0], 1.6, 880) < 0.02 < 0.04 < tone(ch[0], 2.6, 880) and tone(ch[0], 1.6, 2000) > 0.04
    monkeypatch.setattr(shop.app.state.stems, "_open", gone)
    assert full.post(url, json={"semitones": -3}).status_code == 202
    for _ in range(100):
        if (j := full.get(url, params={"semitones": -3}).json())["status"] == "ready":
            break
        time.sleep(0.1)
    assert j["status"] == "ready", j


def test_words_after_the_tagged_end(shop):
    """Tagi MP3 o zmiennym bitrate potrafią zaniżyć długość. Słowo z końca utworu i tak ma zniknąć, a miejsce da się dodać ręcznie."""
    sql(shop, "UPDATE tracks SET duration = 1.2")
    Handler.state["ready"] = True
    write(shop, TEXT)
    url = f"{shop.base}/clean"
    shop.post(url, json={})
    assert finish(shop, url)["muted"] == 1
    put = lambda start: shop.put(f"{url}/places", json={"add": [{"start": start, "end": start + 0.2, "kind": "vulgar"}]}).status_code  # noqa: E731
    assert shop.get(f"{url}/places").json()["length"] == 2.9 and (put(2.5), put(3)) == (200, 422)
    sql(shop, "INSERT INTO track_demos(track_id, mtime, seconds) SELECT id, mtime, 4 FROM tracks WHERE id = ? ON CONFLICT(track_id) DO UPDATE SET mtime = excluded.mtime, seconds = 4", shop.track["id"])
    assert shop.get(f"{url}/places").json()["length"] == 4 and put(3) == 200                  # długość zmierzona przy analizie dema


def test_place_without_a_length_can_be_changed(shop):
    Handler.state["heard"] = [[[1, 1.2, "jedzie"], [1.5, 1.5, "kurwa"], [1.9, 2.2, "pociąg"]]]
    write(shop, TEXT)
    url = f"{shop.base}/clean"
    shop.post(url, json={})
    turn(shop, 4)
    place = shop.get(f"{url}/places").json()["places"][0]
    assert (place["start"], place["end"]) == (1.5, 1.8)
    r = shop.put(f"{url}/places", json={"skip": [{k: place[k] for k in ("start", "end", "kind")}]})
    assert r.status_code == 200 and r.json()["places"] == [] and len(r.json()["skipped"]) == 1


def test_muted_files_leave_the_cache_last(shop):
    """Zwykłą tonację serwer zrobi od nowa w chwilę, a wersja z wyciszeniami może wymagać rozdzielania. Zajmują jednak najwyżej połowę miejsca."""
    P = shop.app.state.pitch

    def put(name, age):
        f = P.cache_dir / name
        f.write_bytes(b"x" * 300 * 1024)
        os.utime(f, (time.time() - age,) * 2)

    left = lambda: {f.name.split("_")[0] for f in P.cache_dir.iterdir()}  # noqa: E731
    for name, age in (("1_7_+1_v100i100c3-0a1b2c3d.mp3", 500), ("2_7_+0_mixc1-0a1b2c3d.flac", 400), ("3_7_+2.mp3", 300), ("4_7_+2_v50i100-0a1b2c3d.mp3", 200)):
        put(name, age)
    P.set_limit(1)
    assert left() == {"2", "3", "4"}                                               # drugi plik z wyciszeniami nie mieści się już w połowie, więc liczy się tylko jego wiek
    put("5_7_+1.mp3", 100)
    P.set_limit(1)
    assert left() == {"2", "4", "5"}


def test_prepared_files_have_their_own_room(shop):
    """Wersje bez niepożądanych treści i zwykłe tonacje nie wypychają się nawzajem, także zaraz po starcie usługi."""
    P = shop.app.state.pitch
    for n in range(4):
        for name in (f"{n}_7_+0_v100i100c{2 * n + 1}-0a1b2c3d.mp3", f"{n}_7_+2.mp3"):
            (P.cache_dir / name).write_bytes(b"x" * 300 * 1024)
            os.utime(P.cache_dir / name, (time.time() - 100 + n,) * 2)
    P.set_limit(1, 10)
    assert P.usage()["files"] == 3 and P.kept_usage()["kept_files"] == 4
    P.set_limit(1, 1)
    assert P.usage()["files"] == 3 and {f.name[0] for f in P.cache_dir.glob("*_v100i100c*")} == {"1", "2", "3"}
    r = shop.put("/api/settings/pitch", json={"kept_limit_mb": 500}).json()
    assert (r["kept_limit_mb"], r["limit_mb"], r["kept_files"]) == (500, 2048, 3)
    again = shop.app.state.pitch.__class__
    from melodex.main import create_app
    fresh = create_app(shop.app_settings, background=False).state.pitch
    assert isinstance(fresh, again) and fresh.kept_limit == 500 * 1024 * 1024 and fresh.kept_usage()["kept_files"] == 3


# --- na zapas -------------------------------------------------------------------------------------

RUN = "/api/settings/processing"


def swears(c, *ids):
    """Teksty z wulgaryzmami w tych utworach; oznaczenia liczą się w tle, więc wpisujemy je od razu."""
    for i in ids:
        sql(c, "INSERT OR REPLACE INTO lyrics(track_id, text, source, updated_at) VALUES(?, ?, 'file', '2026')", i, TEXT)
        sql(c, "UPDATE tracks SET content = ? WHERE id = ?", V, i)


def real(c, n):
    """Utwory, których pliki naprawdę da się otworzyć."""
    return [r["id"] for r in sql(c, "SELECT id FROM tracks ORDER BY id") if c.get(f"/api/tracks/{r['id']}/clean").status_code == 200][:n]


def rounds(c, until, times=300):
    for _ in range(times):
        turn(c)
        with db.closing(db.connect(c.app_settings.db_path)) as conn:
            c.app.state.processing.tick(conn)
        if until():
            return
        time.sleep(0.05)
    raise AssertionError(c.get(RUN).json()["run"])


def test_prepared_for_the_whole_library(shop, monkeypatch):
    monkeypatch.setattr(clean, "SURVEY", 60)                                               # na obciążonym komputerze licznik bywa chwilowo niepełny
    ids = real(shop, 3)
    swears(shop, *ids)
    sql(shop, "UPDATE tracks SET plays = 9 WHERE id = ?", ids[2])
    Handler.state["ready"] = True
    s = shop.get(RUN).json()
    assert s["library"]["left"]["clean"] == 3 and s["library"]["clean_ready"] and s["schedule"]["tasks"] == ["lyrics", "key", "demo"]     # droga praca tylko na życzenie
    space = s["library"]["clean_space"]
    assert space["files"] == 0 and space["needs_bytes"] > 0
    turn(shop, 3)
    assert orders(shop) == []                                                                 # bez przebiegu nic nie rusza
    assert shop.post(f"{RUN}/run", json={"tasks": ["clean"]}).json()["run"]["left"] == {"clean": 3}
    turn(shop)
    assert [r["track_id"] for r in orders(shop)] == [ids[2]]                                  # po jednym, najpierw najczęściej słuchany
    rounds(shop, lambda: shop.get(RUN).json()["run"] is None)
    s = shop.get(RUN).json()
    assert s["last"]["reason"] == "done" and s["last"]["done"] == {"clean": 3} and s["library"]["left"]["clean"] == 0 and s["library"]["clean_space"]["files"] == 3
    assert s["library"]["estimate"]["clean"]["average"] is not None
    for i in ids:
        assert shop.get(f"/api/tracks/{i}/clean").json()["status"] == "ready"
    place = shop.get(f"/api/tracks/{ids[0]}/clean/places").json()["places"][0]                 # poprawka administratora: potrzebny jest inny plik
    shop.put(f"/api/tracks/{ids[0]}/clean/places", json={"add": [{"start": place["end"] + 1, "end": place["end"] + 1.5, "kind": "vulgar"}]})
    assert shop.get(RUN).json()["library"]["left"]["clean"] == 1


def test_prepared_version_has_no_kind_at_all(shop):
    """Na zapas powstaje plik bez wszystkich rodzajów, o który prosi konto bez własnego wyboru. Gotowy plik bez samych wulgaryzmów wystarcza tylko tam, gdzie nic więcej nie ma."""
    both, rude, fight = real(shop, 3)
    swears(shop, both, rude)
    Handler.state["ready"] = True
    every = {"kinds": EVERY}
    for i in (both, rude):
        shop.post(f"/api/tracks/{i}/clean", json={"kinds": ["vulgar"]})
        finish(shop, f"/api/tracks/{i}/clean")
    turn(shop, 3)
    assert shop.get(RUN).json()["library"]["left"]["clean"] == 0
    second = {"add": [{"start": 0.3, "end": 0.5, "kind": "violence"}]}
    for i in (both, fight):
        shop.put(f"/api/tracks/{i}/clean/places", json=second)
        sql(shop, "UPDATE tracks SET content = ? WHERE id = ?", clean.rules.BITS["violence"] | (V if i == both else 0), i)
    assert shop.get(f"/api/tracks/{both}/clean", params=every).json()["status"] == "none" and shop.get(f"/api/tracks/{rude}/clean", params=every).json()["status"] == "ready"
    assert shop.get(RUN).json()["library"]["left"]["clean"] == 2                               # rude ma już swój plik
    shop.post(f"{RUN}/run", json={"tasks": ["clean"]})
    rounds(shop, lambda: shop.get(RUN).json()["run"] is None)
    last = shop.get(RUN).json()["last"]
    assert last["done"] == {"clean": 2} and not last["failed"].get("clean")
    done = {i: shop.get(f"/api/tracks/{i}/clean", params=every).json() for i in (both, rude, fight)}
    assert {i: (j["status"], j["name"], j["muted"]) for i, j in done.items()} == {both: ("ready", "0v100i100c5", 2), rude: ("ready", "0v100i100c1", 1), fight: ("ready", "0v100i100c5", 2)}      # w fight wulgaryzm słychać dopiero w nagraniu


def test_listener_goes_first_and_restart_keeps_the_run(shop):
    ids = real(shop, 3)
    swears(shop, *ids[:2])
    shop.post(f"{RUN}/run", json={"tasks": ["clean"]})
    swears(shop, ids[2])
    assert shop.post(f"/api/tracks/{ids[2]}/clean", json={}).status_code == 202
    turn(shop, 4)
    assert [r["track_id"] for r in orders(shop)] == [ids[2]]
    old = shop.app.state.clean
    shop.app.state.clean = new = clean.CleanService(shop.app_settings.db_path, shop.app.state.stems, shop.app.state.asr, shop.app.state.pitch)
    new.run, new.on_done = old.run, old.on_done
    shop.app.state.processing.clean = new
    Handler.state["ready"] = True
    rounds(shop, lambda: shop.get(RUN).json()["run"] is None)
    assert shop.get(RUN).json()["library"]["left"]["clean"] == 0


def test_run_does_not_repeat_failures(shop, monkeypatch):
    ids = real(shop, 2)
    swears(shop, *ids)
    sql(shop, "UPDATE tracks SET duration = 90000, plays = 5 WHERE id = ?", ids[0])            # za długi dla kontenera
    Handler.state["ready"] = True
    shop.post(f"{RUN}/run", json={"tasks": ["clean"]})
    rounds(shop, lambda: shop.get(RUN).json()["run"] is None)
    s = shop.get(RUN).json()
    assert s["last"]["done"] == {"clean": 1} and s["last"]["failed"] == {"clean": 1} and s["library"]["left"]["clean"] == 0
    C = shop.app.state.clean
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        C.again(conn, every=False)
        assert C.left(conn) == 0
        C.again(conn, every=True)
        assert C.left(conn) == 1
        for why, back in ((clean.GONE, 1), (clean.UNREADABLE, 1), (clean.REMOVED, 0)):          # wyłączony kontener albo dysk to nie wina utworu
            conn.execute("INSERT INTO clean_jobs(track_id, name, error) VALUES(?, ?, ?)", (ids[0], clean.PREPARED.name, why))
            C.again(conn, every=False)
            assert C.left(conn) == back


def test_run_ends_when_there_is_no_room(shop, monkeypatch):
    swears(shop, shop.track["id"])
    monkeypatch.setattr(clean, "MIN_FREE", 1 << 60)
    shop.post(f"{RUN}/run", json={"tasks": ["clean"]})
    rounds(shop, lambda: shop.get(RUN).json()["run"] is None, 5)
    assert shop.get(RUN).json()["last"]["reason"] == "space" and orders(shop) == []


def test_run_needs_a_container_that_knows_words(shop):
    swears(shop, shop.track["id"])
    Handler.state["words"] = False
    s = shop.get(RUN).json()["library"]
    assert s["lyrics_ready"] and not s["clean_ready"]
    assert shop.post(f"{RUN}/run", json={"tasks": ["clean"]}).status_code == 503
    assert shop.post(f"{RUN}/run", json={"tasks": ["key", "clean"]}).status_code == 202
    turn(shop, 3)
    assert orders(shop) == [] and sql(shop, "SELECT * FROM clean_jobs") == []                  # utwory czekają, a nie psują się po kolei
    assert shop.delete(f"{RUN}/run").status_code == 204
    shop.put(RUN, json={"features": {"clean": False, "cleanmix": False}})
    assert shop.post(f"{RUN}/run", json={"tasks": ["clean"]}).status_code in (409, 503)


def test_migration(shop):
    write(shop, TEXT)
    path = shop.app_settings.db_path
    with db.closing(sqlite3.connect(path)) as conn:
        conn.executescript("DROP TABLE track_words; DROP TABLE clean_edits; DROP TABLE clean_jobs; ALTER TABLE users DROP COLUMN clean; PRAGMA user_version = 28;")
    db.init(path)
    db.init(path)
    assert sql(shop, "PRAGMA user_version")[0][0] == db.SCHEMA_VERSION >= 29 and sql(shop, "SELECT text FROM lyrics")[0][0] == TEXT
    assert shop.get(f"{shop.base}/clean").json()["status"] == "none"


# --- przegląd wyciszeń ----------------------------------------------------------------------------

REVIEW = "/api/settings/clean/review"


def timed(c, *ids):
    """Czasy słów bez rozpoznawania: „kurwa” pada w 1,5 s."""
    for i in ids:
        sql(c, f"INSERT OR REPLACE INTO track_words(track_id, mark, lines, at) SELECT t.id, {clean.asr._MARK}, ?, '2026' FROM tracks t WHERE t.id = ?", json.dumps(HEARD), i)


def test_review_of_the_whole_library(shop):
    ids = real(shop, 3)
    swears(shop, *ids)
    timed(shop, *ids[:2])
    sql(shop, "UPDATE tracks SET plays = 9 WHERE id = ?", ids[1])
    look = lambda **p: shop.get(REVIEW, params=p).json()  # noqa: E731
    r = look()
    assert [x["track"]["id"] for x in r["items"]] == [ids[1], ids[0]] and r["next"] is None and r["untimed"] == 1
    place = r["items"][0]["places"][0]
    assert (place["text"], place["kind"], place["source"]) == ("kurwa", "vulgar", "word")
    one = look(limit=1)
    assert len(one["items"]) == 1 and [x["track"]["id"] for x in look(limit=1, after=one["next"])["items"]] == [ids[0]]
    assert look(kind="sex") == {"items": [], "next": None, "untimed": 0} and look(kind="vulgar")["items"] == r["items"]

    say = lambda i, verdict: shop.post(REVIEW, json={"track_id": i, "place": {k: place[k] for k in ("start", "end", "kind")}, "verdict": verdict}).status_code  # noqa: E731
    url = f"/api/tracks/{ids[1]}/clean"
    assert say(ids[1], "keep") == 204 == say(ids[1], "keep")
    assert [x["track"]["id"] for x in look()["items"]] == [ids[0]] and shop.get(url).json()["muted"] == 1                     # sprawdzone, dalej wyciszane
    assert shop.put(f"{url}/places", json={"add": [{"start": 2.5, "end": 2.7, "kind": "vulgar"}]}).json()["edits"].keys() == {"add", "skip", "done"}
    assert len(look()["items"]) == 1                                                           # poprawki na stronie utworu nie kasują oceny, a miejsce ręczne nie wymaga sprawdzania
    assert say(ids[1], "remove") == 204 and len(look()["items"]) == 1 and shop.get(url).json()["muted"] == 1                  # zostaje samo ręczne
    assert say(ids[1], "undo") == 204 and len(look()["items"]) == 2 and shop.get(url).json()["muted"] == 2
    assert say(9999, "keep") == 404 and shop.get(REVIEW, params={"after": "x"}).status_code == 422
    assert make_user(shop).get(REVIEW).status_code in (401, 403)


def test_review_stops_in_time_and_goes_on(shop, monkeypatch):
    ids = real(shop, 3)
    swears(shop, *ids)
    timed(shop, *ids)
    monkeypatch.setattr(clean, "REVIEW", -1)
    first = shop.get(REVIEW).json()
    assert len(first["items"]) == 1 and first["next"]                                          # skończył się czas, ale to nie koniec listy
    monkeypatch.setattr(clean, "REVIEW", 60)
    assert len(shop.get(REVIEW, params={"after": first["next"]}).json()["items"]) == 2


def test_own_words_change_the_places(shop):
    ids = real(shop, 1)
    swears(shop, *ids)
    timed(shop, *ids)
    muted = lambda kinds=("vulgar", "alcohol"): shop.get(f"/api/tracks/{ids[0]}/clean", params={"kinds": list(kinds)}).json()["muted"]  # noqa: E731
    try:
        assert muted() == 1
        shop.put("/api/settings/content/words", json={"mute": [{"text": "nocny", "kind": "alcohol"}], "skip": []})
        assert muted() == 2
        shop.put("/api/settings/content/words", json={"mute": [], "skip": ["kurwa"]})
        assert muted() == 0 and shop.get(REVIEW).json()["items"] == []
    finally:
        clean.rules.use([], [])
