"""Metronom: siatka uderzeń i taktów, sieć na dźwięku, kolejka, dostęp, włącznik i poprawka tempa."""
from __future__ import annotations

import numpy as np
import pytest

from melodex import beatgrid, metronome, temponet
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_bpm import drums, finish, shop, step  # noqa: F401 — fixtures
from test_merges import run as execute


def heard(gap=0.5, meter=4, seconds=60, first=0.3, phase=0, lost=(), strong=8.0):
    """Oceny sieci dla równego utworu: uderzenie co `gap` s, takt co `meter`; `lost` to numery uderzeń, których nie słychać."""
    s = np.full((int(seconds * temponet.FPS), 2), -8.0, np.float32)
    for i in range(int((seconds - first) / gap)):
        if i not in lost:
            at = round((first + i * gap) * temponet.FPS)
            s[at] = (6.0, strong if (i - phase) % meter == 0 else -8.0)
    return s


@pytest.mark.parametrize("meter,phase", [(4, 0), (4, 3), (3, 1)])
def test_bars_of_a_steady_song(meter, phase):
    beats, even, sure = beatgrid.grid(heard(meter=meter, phase=phase))
    assert even == 1.0 and sure >= beatgrid.SURE and {p for _, p in beats} == set(range(1, meter + 1))
    assert all(p == (i - phase) % meter + 1 for i, (_, p) in enumerate(beats))
    assert np.allclose(np.diff([t for t, _ in beats]), 0.5, atol=0.021)


def test_missing_beats_are_filled_but_long_silence_stays_silent():
    beats, even, _ = beatgrid.grid(heard(lost={20, 21, 22, 50}))
    assert len(beats) == len(beatgrid.grid(heard())[0]) and even == 1.0
    quiet = beatgrid.grid(heard(seconds=90, lost=set(range(60, 90))))[0]
    assert max(b[0] - a[0] for a, b in zip(quiet, quiet[1:])) > 15


def test_one_wrong_bar_does_not_move_the_rest():
    s = heard()
    s[round((0.3 + 41 * 0.5) * temponet.FPS), 1] = 9            # jedno fałszywe „raz”
    assert [p for _, p in beatgrid.grid(s)[0]] == [i % 4 + 1 for i in range(119)]
    extra = np.concatenate([heard(seconds=30.3)[:1515], heard(seconds=30, first=0.0 + 0.2, phase=2)])      # w połowie takt naprawdę zaczyna się gdzie indziej
    places = [p for _, p in beatgrid.grid(extra)[0]]
    assert places[:8] == [1, 2, 3, 4, 1, 2, 3, 4] and places[-8:] in ([i % 4 + 1 for i in range(k, k + 8)] for k in range(4))


def test_no_rhythm():
    assert beatgrid.grid(np.full((1500, 2), -5.0, np.float32)) == ([], 0.0, 0.0)
    rng = np.random.default_rng(3)
    s = np.full((3000, 2), -8.0, np.float32)
    s[np.sort(rng.choice(3000, 90, replace=False))] = (5, -2)
    _, even, sure = beatgrid.grid(s)
    assert even < beatgrid.EVEN or sure < beatgrid.SURE


def test_long_song_is_joined_from_windows():
    class Net:
        asked = []

        def scores(self, spec):
            self.asked.append(len(spec))
            return np.repeat(spec[:, :1], 2, axis=1)
    whole = np.arange(5000, dtype=np.float32)[:, None]
    assert np.array_equal(beatgrid.scores(Net(), whole)[:, 0], whole[:, 0]) and set(Net.asked) == {temponet.FRAMES}
    assert np.array_equal(beatgrid.scores(Net(), whole[:700])[:, 0], whole[:700, 0])


def test_corrected_tempo_changes_the_clicks():
    beats = [[i * 0.5, i % 4 + 1] for i in range(16)]
    assert metronome.fit(beats, None) == beats == metronome.fit(beats, 121)
    twice = metronome.fit(beats, 240)
    assert twice[:5] == [[0.0, 1], [0.25, 2], [0.5, 3], [0.75, 4], [1.0, 1]] and len(twice) == 31
    assert metronome.fit(beats, 60) == [[i * 1.0, i % 4 + 1] for i in range(8)]
    later = [[t, (p + 1) % 4 + 1] for t, p in beats]                 # takt zaczyna się od trzeciego uderzenia
    assert next(p for t, p in metronome.fit(later, 60) if t == 1.0) == 1
    assert metronome.fit([[i * 0.5, i % 3 + 1] for i in range(9)], 60)[1] == [0.5, 2]          # na trzy nie da się co drugie


def test_network_finds_beats_of_the_whole_song(client, tmp_path):  # noqa: F811
    drums(tmp_path / "x.flac", 120, seconds=45)
    beats, even, _ = client.app.state.bpm.analyse("beatgrid", str(tmp_path / "x.flac"), 45)
    late = [abs((t - 0.3) / 0.5 - round((t - 0.3) / 0.5)) * 500 for t, _ in beats]
    assert even >= beatgrid.EVEN and len(beats) >= 85 and np.median(late) < 35      # sztuczna stopa narasta wolno; na nagraniach z GTZAN mediana to 5 ms


# --- sklep ----------------------------------------------------------------------------

def url(track_id):
    return f"/api/tracks/{track_id}/beats"


@pytest.fixture()
def rhythm(shop, monkeypatch):  # noqa: F811
    """`shop.found[id]`: co znajdzie sieć; `shop.counted`: dla których utworów pracowała."""
    shop.found, shop.counted, shop.first = {}, [], sorted(shop.paths.values())[0]
    steady = [[[round(i * 0.5, 3), i % 4 + 1] for i in range(20)], 1.0, 9.0]

    def fake(module, path, duration):
        assert module == "beatgrid"
        shop.counted.append(shop.paths[path])
        out = shop.found.get(shop.paths[path], steady)
        if isinstance(out, Exception):
            raise out
        return out
    monkeypatch.setattr(shop.svc, "analyse", fake)
    return shop


def test_counted_once_on_request(rhythm):
    t = rhythm.first
    finish(rhythm)
    assert rhythm.counted == []                                        # samo z siebie nic się nie liczy
    assert rhythm.get(url(t)).json() == rhythm.get(url(t)).json() == {"status": "processing", "beats": None}
    finish(rhythm)
    d = rhythm.get(url(t)).json()
    assert rhythm.counted == [t] and d["status"] == "ready" and d["beats"][:2] == [[0.0, 1], [0.5, 2]] and len(d["beats"]) == 20
    assert rhythm.put(f"/api/tracks/{t}/bpm", json={"value": 60}).status_code == 200
    assert rhythm.get(url(t)).json()["beats"][1] == [1.0, 2]           # poprawka tempa działa od razu, bez liczenia
    assert rhythm.get(url(10**9)).status_code == 404


@pytest.mark.parametrize("even,sure", [(0.5, 9.0), (1.0, 1.0), (0.0, 0.0)])
def test_uneven_song_has_no_clicks(rhythm, even, sure):
    rhythm.found[rhythm.first] = [[[1.0, 1], [2.0, 2], [2.5, 3]], even, sure]
    rhythm.get(url(rhythm.first)); finish(rhythm)
    assert rhythm.get(url(rhythm.first)).json() == {"status": "ready", "beats": None} and rhythm.counted == [rhythm.first]


def test_changed_file_long_track_and_failure(rhythm):
    a, b, c = [i for i in sorted(rhythm.paths.values()) if rhythm.get(f"/api/tracks/{i}/bpm").status_code == 200][:3]
    rhythm.get(url(a)); finish(rhythm)
    execute(rhythm, "UPDATE tracks SET mtime = mtime + 5 WHERE id = ?", a)
    assert rhythm.get(url(a)).json()["status"] == "processing"
    execute(rhythm, "UPDATE tracks SET duration = 5000 WHERE id = ?", b)
    assert rhythm.get(url(b)).json() == {"status": "ready", "beats": None}
    rhythm.found[c] = RuntimeError("zepsuty plik")
    rhythm.get(url(c)); finish(rhythm)
    assert rhythm.get(url(c)).json() == {"status": "error", "beats": None} and rhythm.counted == [a, a, c]


def test_who_can_use_it(rhythm):
    t = rhythm.first
    full, demo, guest = make_user(rhythm, can_download=True), make_user(rhythm, {"email": "d@example.com", "name": "D", "password": "haslo-dd-1"}), other(rhythm)
    has = lambda c: "metronome" in me(c)["features"]  # noqa: E731
    assert [(has(c), c.get(url(t)).status_code) for c in (rhythm, full, demo, guest)] == [(True, 200), (True, 200), (False, 403), (False, 403)]
    assert rhythm.put("/api/settings/processing", json={"features": {"metronome": False, "arrange": False, "bpm": False}}).status_code == 200
    assert [(has(c), c.get(url(t)).status_code) for c in (rhythm, full)] == [(True, 200), (False, 403)]
    assert step(rhythm) == 0.0 and rhythm.counted == [t]               # działa także przy wyłączonym rozpoznawaniu tempa
    assert len(query(rhythm, "SELECT 1 FROM track_beats")) == 1
