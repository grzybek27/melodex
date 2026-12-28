"""Rozpoznawanie tekstu: lista zadań w bazie i odbiór wyników. Kontener separacji zastępuje atrapa klienta."""
from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import pytest

from melodex import asr, db, lyrics, stems
from melodex.processing import Scope

RESULT = {"text": "ona tańczy dla mnie", "lines": [{"start": 1.0, "end": 2.0, "text": "ona tańczy dla mnie"}],
          "language": None, "model": "atrapa 1"}


class FakeWorker:
    key = staticmethod(stems.StemsClient.key)
    installed = True

    def __init__(self):
        self.models = []
        self.jobs, self.posts, self.result, self.refuse, self.offline, self.can = {}, [], RESULT, None, False, True

    def status(self):
        if self.offline:
            raise stems.Offline()
        return {"lyrics_model": {"ready": True}} if self.can else {}

    def call(self, method, url, body=None, headers=None, timeout=10):
        if self.offline:
            raise stems.Offline()
        u = urlsplit(url)
        if method == "GET":
            if u.path not in self.jobs:
                raise stems.WorkerError(404, "Brak zadania")
            st = self.jobs[u.path]
            return {"status": st, "progress": 0.5, "queue_position": 0, "error": None, "result": self.result if st == "ready" else None}
        if method == "DELETE":
            if self.jobs.pop(u.path, None) is None:
                raise stems.WorkerError(404, "Brak zadania")
            return None
        if self.refuse:
            raise stems.WorkerError(self.refuse, "odmowa")
        self.posts.append((u.path, parse_qs(u.query)["background"][0]))
        self.models.append(parse_qs(u.query)["model"][0])
        self.jobs[u.path] = "queued"

    def finish(self, status="ready"):
        self.jobs = {k: status for k in self.jobs}


@pytest.fixture()
def env(tmp_path):
    path = tmp_path / "m.db"
    db.init(path)
    conn = db.connect(path)
    for i in range(1, 5):
        f = tmp_path / f"{i}.mp3"
        f.write_bytes(b"x" * i)
        conn.execute("INSERT INTO tracks(id, path, mtime, size, title, artist, duration, format, sort_title, sort_artist, added_at, plays) "
                     "VALUES(?,?,1,?,?,'a',?,'mp3','t','a','2026',?)", (i, str(f), i, f"t{i}", 3600 if i == 4 else 100, i))
    w = FakeWorker()
    s = asr.AsrService(path, w)
    s.init()
    yield conn, w, s
    conn.close()


def track(conn, i):
    return conn.execute("SELECT * FROM tracks WHERE id=?", (i,)).fetchone()


def library(s, on=True):
    s.run = lambda conn: Scope("1") if on else None


def test_library_is_off_by_default(env):
    conn, w, s = env
    assert s.step(conn) is False and w.posts == []


def test_manual_order_saves_and_cleans_worker(env):
    conn, w, s = env
    s.order(conn, 1)
    assert s.step(conn) and w.posts[0][1] == "false"
    assert s.state(conn, track(conn, 1))["status"] == "queued"
    w.finish()
    s.step(conn)
    row = conn.execute("SELECT * FROM lyrics WHERE track_id=1").fetchone()
    assert (row["text"], row["source"], row["model"]) == (RESULT["text"], "asr", "atrapa 1")
    assert w.jobs == {} and s.state(conn, track(conn, 1))["status"] == "none" and s.step(conn) is False


def test_library_goes_one_by_one_by_popularity_and_skips_long(env):
    conn, w, s = env
    library(s)
    order = []
    for _ in range(12):
        s.step(conn)
        assert len(w.jobs) <= 1
        order += [p[0].split("/")[2].split("_")[0] for p in w.posts[len(order):]]
        w.finish()
    assert order == ["3", "2", "1"]                       # utwór 4 trwa godzinę
    assert s.summary(conn)["left"] == 0 and s.summary(conn)["recognized"] == 3
    assert {p[1] for p in w.posts} == {"true"}


def test_restart_resumes_without_duplicates(env):
    conn, w, s = env
    library(s)
    s.order(conn, 1)
    s.step(conn)
    again = asr.AsrService(s.db_path, w)
    again.run = s.run
    again.init()
    again.step(conn)
    assert len(w.posts) == 2                              # te same dwa zadania, nic drugi raz
    w.jobs.clear()                                        # restart kontenera separacji gubi kolejkę
    again.step(conn)
    assert len(w.posts) == 4


def test_turning_library_off_drops_background_only(env):
    conn, w, s = env
    library(s)
    s.order(conn, 1)
    s.step(conn)
    library(s, False)
    s.step(conn)
    assert [k.split("/")[2].split("_")[0] for k in w.jobs] == ["1"]
    assert conn.execute("SELECT COUNT(*) FROM asr_jobs").fetchone()[0] == 1


def test_file_text_wins_and_is_not_queued(env):
    conn, w, s = env
    lyrics.save(conn, 3, "tekst z pliku lrc", source="file")
    library(s)
    s.step(conn)
    assert w.posts[0][0].startswith("/lyrics/2_")
    s.order(conn, 3)
    s.step(conn)
    w.finish()
    s.step(conn)
    assert conn.execute("SELECT source FROM lyrics WHERE track_id=3").fetchone()[0] == "file"


def test_instrumental_is_not_repeated_but_new_recording_is(env):
    conn, w, s = env
    conn.execute("DELETE FROM tracks WHERE id != 1")
    library(s)
    w.result = {**RESULT, "text": "", "lines": []}
    s.step(conn); w.finish(); s.step(conn); s.step(conn)
    assert len(w.posts) == 1
    conn.execute("UPDATE tracks SET fingerprint='f1' WHERE id=1")   # skaner dopisał odcisk, nagranie to samo
    s.step(conn)
    assert len(w.posts) == 1
    conn.execute("UPDATE tracks SET fingerprint='f2', size=99 WHERE id=1")
    s.step(conn)
    assert len(w.posts) == 2


def test_busy_waits_error_stops_offline_keeps(env):
    conn, w, s = env
    s.order(conn, 1)
    w.refuse = 429
    assert s.step(conn) and s.state(conn, track(conn, 1))["status"] == "queued"
    w.refuse = None
    s.step(conn); w.finish("error"); s.step(conn)
    assert s.state(conn, track(conn, 1))["status"] == "error"
    s.order(conn, 2)
    w.offline = True
    assert s.step(conn) is False
    w.offline, w.can = False, False                       # stara wersja kontenera
    assert s.step(conn) is False and len(w.posts) == 1
    w.can = True
    s.step(conn)
    assert len(w.posts) == 2


def test_full_worker_is_not_asked_about_every_track_and_reasons_are_kept(env):
    conn, w, s = env
    asked, real = [], w.call
    w.call = lambda method, url, *a, **kw: (asked.append(method), real(method, url, *a, **kw))[1]
    for i in (1, 2, 3):
        s.order(conn, i)
    s.prioritize(conn, [3, 2])
    w.refuse = 429
    s.step(conn)
    assert asked == ["GET", "POST"]
    w.refuse = None
    s.step(conn)
    assert [p[0].split("/")[2].split("_")[0] for p in w.posts] == ["3", "2", "1"]     # przesunięte na początek, w podanej kolejności
    w.jobs.clear()
    w.refuse = 422
    s.step(conn)
    assert db.get_setting(conn, "asr_errors")["3"] == {"reason": None, "text": "odmowa"} and s.state(conn, track(conn, 3))["status"] == "error"


def test_library_skips_removed_track(env):
    conn, w, s = env
    library(s)
    assert [r["id"] for r in s.candidates(conn, "")] == [3, 2, 1] and s.is_candidate(conn, 3, "")
    s.skip(conn, 3)
    assert [r["id"] for r in s.candidates(conn, "")] == [2, 1] and not s.is_candidate(conn, 3, "")
    s.step(conn)
    assert w.posts[0][0].startswith("/lyrics/2_")


def test_cancel_removes_text_and_library_does_not_bring_it_back(env):
    conn, w, s = env
    conn.execute("DELETE FROM tracks WHERE id != 1")
    s.order(conn, 1); s.step(conn); w.finish(); s.step(conn)
    assert s.cancel(conn, track(conn, 1))
    assert conn.execute("SELECT COUNT(*) FROM lyrics").fetchone()[0] == 0
    library(s)
    s.step(conn)
    assert len(w.posts) == 1
    s.order(conn, 1); s.step(conn)
    assert s.cancel(conn, track(conn, 1)) and w.jobs == {}


@pytest.mark.skipif("manual" not in lyrics.SOURCES, reason="lyrics.py bez źródła manual")
def test_manual_edit_wins_and_removing_it_restores_recognized_text(env):
    conn, w, s = env
    s.order(conn, 1); s.step(conn); w.finish(); s.step(conn)
    assert s.edit(conn, 1, [{"start": 1.0, "end": 2.0, "text": "ona tańczy dla nas"}])
    s.order(conn, 1); s.step(conn); w.finish(); s.step(conn)       # rozpoznanie nie nadpisuje poprawki
    assert lyrics.save(conn, 1, "tekst z pliku lrc", source="file") is False
    row = conn.execute("SELECT text, source FROM lyrics WHERE track_id=1").fetchone()
    assert tuple(row) == ("ona tańczy dla nas", "manual")
    library(s)
    s.step(conn)
    assert all(not k.startswith("/lyrics/1_") for k in w.jobs)
    assert s.cancel(conn, track(conn, 1))
    row = conn.execute("SELECT text, source FROM lyrics WHERE track_id=1").fetchone()
    assert tuple(row) == (RESULT["text"], "asr")
    assert s.cancel(conn, track(conn, 1))
    assert conn.execute("SELECT COUNT(*) FROM lyrics").fetchone()[0] == 0


def test_cancelling_a_repeat_keeps_the_old_text(env):
    conn, w, s = env
    s.order(conn, 1); s.step(conn); w.finish(); s.step(conn)
    s.order(conn, 1); s.step(conn)
    assert s.cancel(conn, track(conn, 1)) and w.jobs == {}
    assert conn.execute("SELECT text FROM lyrics WHERE track_id=1").fetchone()[0] == RESULT["text"]
    assert s.cancel(conn, track(conn, 1), only_job=True) is False   # spóźnione „Anuluj” nie rusza tekstu
    assert conn.execute("SELECT COUNT(*) FROM lyrics").fetchone()[0] == 1
    assert s.cancel(conn, track(conn, 1))                 # drugi raz: usuwa tekst
    assert conn.execute("SELECT COUNT(*) FROM lyrics").fetchone()[0] == 0


def test_model_is_chosen_per_song_and_library_uses_the_default(env):
    conn, w, s = env
    s.order(conn, 1, "whisper"); s.step(conn)
    assert w.models == ["whisper"]
    s.order(conn, 1); s.step(conn)                        # zmiana zdania w trakcie: stare zadanie znika, rusza nowe
    assert w.models == ["whisper", "cohere"] and len(w.jobs) == 1
    s.order(conn, 1); s.step(conn)                        # ten sam model drugi raz nie przerywa pracy
    assert len(w.posts) == 2
    w.finish(); s.step(conn)
    library(s)
    s.step(conn)
    assert w.models[2:] == ["cohere"]


def refuses(w, part, error):
    """Kontener odrzuca zlecenia z `part` w adresie; zwraca poprzednie zachowanie."""
    real = w.call

    def call(method, url, *a, **kw):
        if method == "POST" and part in url:
            raise error
        return real(method, url, *a, **kw)
    w.call = call
    return real


def test_one_bad_order_does_not_stop_the_list(env):
    conn, w, s = env
    real = refuses(w, "model=whisper", stems.WorkerError(503, "Model nie jest jeszcze pobrany"))
    s.order(conn, 1, "whisper"); s.order(conn, 2); s.step(conn)                     # usunięty model dodatkowy
    assert s.state(conn, track(conn, 1))["status"] == "error" and [p[0][:10] for p in w.posts] == ["/lyrics/2_"]
    w.call = real
    refuses(w, "/lyrics/1_", stems.Unreadable(5, "Input/output error"))
    s.order(conn, 1); s.order(conn, 3); s.step(conn)
    assert s.state(conn, track(conn, 1))["status"] == "error" and w.posts[-1][0].startswith("/lyrics/3_")


def test_reason_of_waiting(env):
    conn, w, s = env
    s.order(conn, 1); s.step(conn)
    w.refuse = 507
    s.order(conn, 2); s.step(conn)
    assert s.refusal(1) is None and (s.refusal(2).status, s.refusal(2).detail) == (507, "odmowa")      # pierwszy kontener ma już u siebie
    w.refuse = 429
    s.step(conn)
    assert s.refusal(2) is None                          # pełna kolejka to zwykłe czekanie
    w.refuse, w.can = None, False
    s.step(conn)
    assert s.refusal(2).status == 503
    w.can = True
    s.step(conn)
    assert s.refusal(2) is None and s.refusal(3) is None


def test_missing_music_folder_is_not_a_failure(env, tmp_path):
    """Odłączony udział z muzyką: przebieg biblioteki czeka, aż wróci, zamiast oznaczyć wszystko jako nieudane. Brak samego pliku to dalej błąd."""
    conn, w, s = env
    folder = tmp_path / "muzyka"
    db.set_setting(conn, "library_dirs", [str(folder)])
    conn.execute("UPDATE tracks SET path = replace(path, ?, ?)", (str(tmp_path), str(folder)))
    library(s)
    s.order(conn, 1)
    for made in (False, True):                           # folderu nie ma, a potem jest pusty, jak punkt montowania bez dysku
        if made:
            folder.mkdir()
        for _ in range(3):
            assert s.step(conn)
        assert w.posts == [] and {r[0] for r in conn.execute("SELECT state FROM asr_jobs")} == {"waiting"}
        assert (s.refusal(1).status, s.refusal(1).detail) == (503, "Folder z muzyką jest niedostępny")
    (folder / "3.mp3").write_bytes(b"xxx")
    s.step(conn)
    assert s.state(conn, track(conn, 1))["status"] == "error" and [p[0][:10] for p in w.posts] == ["/lyrics/3_"]


def test_order_moves_a_library_track_forward(env):
    """Utwór wysłany na zapas, o który ktoś teraz prosi, trafia do kontenera drugi raz, już nie w tle. Kontener tylko zmienia mu miejsce."""
    conn, w, s = env
    library(s)
    s.step(conn)
    s.order(conn, 3)
    for _ in range(3):
        s.step(conn)
    assert [background for path, background in w.posts if path.startswith("/lyrics/3_")] == ["true", "false"]


def test_words_use_the_model_of_the_saved_text(env):
    """Nieudana próba innym modelem nie zmienia modelu, z którego jest zapisany tekst."""
    conn, w, s = env
    s.ready = lambda model="cohere": True
    for saved, tried in (("cohere", "whisper"), ("whisper", "cohere")):
        w.result = {**RESULT, "model_id": saved}
        s.order(conn, 1, saved); s.step(conn); w.finish(); s.step(conn)
        s.order(conn, 1, tried); s.step(conn)
        assert s.cancel(conn, track(conn, 1), only_job=True)
        s.order_words(conn, track(conn, 1)); s.step(conn)
        assert w.models[-1] == saved
        w.finish(); s.step(conn)


def test_old_database_and_old_worker(env):
    conn, w, s = env
    conn.executescript("DROP TABLE asr_jobs; CREATE TABLE asr_jobs(track_id INTEGER PRIMARY KEY, mark TEXT NOT NULL, "
                       "manual INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL, result TEXT); INSERT INTO asr_jobs VALUES(1, 'size:1', 1, 'waiting', NULL)")
    s.init(); s.init()
    s.step(conn)
    assert w.models == ["cohere"]
    assert [m["id"] for m in s.models()] == ["cohere"] and s.ready() and not s.ready("whisper")
    w.can = False
    assert s.models() == [] and not s.ready()
