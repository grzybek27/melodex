"""Metronom i odliczanie na atrapie: przyciski, równość stuknięć z utworem, takt przed startem na początku i w środku, wstrzymanie w trakcie, przesunięcie taktu."""
from playwright.sync_api import expect

from qa_ending import looks
from qa_limits import OLA, _as, _look

PANEL = "[data-testid=metronome]"
MODULE = "const { player } = await import(new URL('player.js', document.querySelector('script[type=module]').src).href);"
# Każde stuknięcie zapisuje chwilę na zegarze dźwięku; para zegarów (dźwięk, utwór) pozwala potem policzyć, w której sekundzie utworu wypadło.
SPY = f"""async () => {{ {MODULE}
    window.__clicks = []; window.__clock = [];
    const start = OscillatorNode.prototype.start; OscillatorNode.prototype.start = function (at) {{ window.__clicks.push({{ at, high: this.frequency.value > 1500 }}); return start.call(this, at); }};
    setInterval(() => {{ if (player.ctx) window.__clock.push([player.ctx.currentTime, player.audio.currentTime, player.playing, player._gate?.gain.value, player.audio.playbackRate]); }}, 10); }}"""
CLEAR = "() => { window.__clicks.length = window.__clock.length = 0; }"
READ = "() => ({ clicks: window.__clicks, clock: window.__clock })"
STATE = f"async () => {{ {MODULE} return {{ t: player.audio.currentTime, playing: player.playing, counting: !!player.counting, active: player.active, gate: player._gate?.gain.value }}; }}"
DO = f"async ([what, x]) => {{ {MODULE} await player[what](x); }}"


def metronome(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    _as(page, q, OLA, "#/t/5")
    q.check(q.tid(page, "metronome").count() == 0, f"{name}: konto z samym demem nie ma metronomu")
    q.mock_as(page, "full"); q.go(page, "/?mock=1#/t/5", 700)
    page.evaluate(SPY)
    for step in (_panel, _steady, _start, _middle, _no_rhythm):
        step(page, q, name)
    ctx.close()


def _panel(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.check(tid("metronome-shift").is_hidden() and tid("metronome-text").inner_text() == "", f"{name}: przed włączeniem nic nie jest liczone")
    tid("metronome-on").click()
    expect(tid("metronome-text")).to_contain_text("Szukam rytmu")
    expect(tid("metronome-text")).to_contain_text("Przesuń takt", timeout=9000)
    q.check(tid("metronome-on").get_attribute("aria-pressed") == "true" and tid("metronome-dots").locator("i").count() == 4, f"{name}: włączony, cztery kropki taktu")
    _look(page, q, name, "metronom", "metronom-1", PANEL)
    looks(page, q, name, "metronom", PANEL)


def _beats(page):
    return page.evaluate("async () => { const { api } = await import(new URL('api.js', document.querySelector('script[type=module]').src).href); return (await api.trackBeats(5)).beats; }")


def _placed(page):
    """[(sekunda utworu, czy mocne)] każdego stuknięcia; mediana różnicy zegarów pomija drżenie pojedynczych odczytów."""
    d = page.evaluate(READ)
    play = [(c, t, r) for c, t, on, _, r in d["clock"] if on and t > 0]
    out = []
    for k in d["clicks"]:
        near = sorted((t - c * r, r) for c, t, r in play if abs(c - k["at"]) < 0.4)
        if near:
            off, rate = near[len(near) // 2]
            out.append((k["at"] * rate + off, k["high"]))
    return out, d


def _steady(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    beats = _beats(page)
    tid("product-play").click(); page.wait_for_timeout(4200)
    placed, _ = _placed(page)
    late = [min(abs(t - b) for b, _ in beats) for t, _ in placed[1:]]
    q.check(len(late) > 4 and max(late) < 0.03, f"{name}: stuknięcia równo z uderzeniami, najdalej o {max(late or [9]) * 1000:.0f} ms")
    gaps = [round(b[0] - a[0], 2) for a, b in zip(placed[1:], placed[2:])]
    q.check(max(gaps) - min(gaps) < 0.06, f"{name}: żadne nie wypadło i nie powtórzyło się {gaps}")
    strong = {p for t, high in placed[1:] if high for b, p in beats if abs(b - t) < 0.03}
    q.check(strong == {1}, f"{name}: mocne stuknięcie na początku taktu {strong}")
    tid("metronome-shift").click(); page.evaluate(CLEAR); page.wait_for_timeout(3000)
    strong = {p for t, high in _placed(page)[0][1:] if high for b, p in beats if abs(b - t) < 0.03}
    q.check(strong == {2}, f"{name}: „Przesuń takt” przenosi mocne o jedno uderzenie {strong}")
    for _ in range(3):
        tid("metronome-shift").click()
    page.evaluate(DO, ["seek", 12]); page.wait_for_timeout(300); page.evaluate(CLEAR); page.wait_for_timeout(2200)
    late = [min(abs(t - b) for b, _ in beats) for t, _ in _placed(page)[0][1:]]
    q.check(len(late) > 1 and max(late) < 0.03, f"{name}: po przewinięciu dalej równo ({max(late or [9]) * 1000:.0f} ms)")
    tid("metronome-on").click(); page.evaluate(CLEAR); page.wait_for_timeout(1200)
    q.check(not page.evaluate(READ)["clicks"], f"{name}: wyłączony milczy")
    page.evaluate(DO, ["pause", None])


def _start(page, q, name):
    """Od zera: utwór czeka w ciszy, aż wybrzmi cały takt."""
    beats = _beats(page); gap = beats[1][0] - beats[0][0]
    q.tid(page, "metronome-count").click()
    page.evaluate(DO, ["seek", 0]); page.wait_for_timeout(200); page.evaluate(CLEAR)
    page.evaluate("async () => { const { player } = await import(new URL('player.js', document.querySelector('script[type=module]').src).href); player.toggle(); }")
    page.wait_for_timeout(600)
    s = page.evaluate(STATE)
    q.check(s["counting"] and s["active"] and not s["playing"] and s["t"] == 0, f"{name}: na początku utworu najpierw samo odliczanie {s}")
    page.wait_for_timeout(int(gap * 4000) + 900)
    d = page.evaluate(READ); clicks = [k["at"] for k in d["clicks"]]
    q.check(len(clicks) == 4 and [k["high"] for k in d["clicks"]] == [True, False, False, False], f"{name}: jeden takt, cztery stuknięcia {len(clicks)}")
    play = sorted(t - c for c, t, on, *_ in d["clock"] if on and t > 0.3)
    first = beats[0][0] - play[len(play) // 2]      # chwila, w której naprawdę zabrzmiało pierwsze uderzenie utworu
    q.check(abs(first - clicks[-1] - gap) < 0.06, f"{name}: „raz” utworu wypada równo po odliczaniu ({(first - clicks[-1] - gap) * 1000:+.0f} ms)")
    page.evaluate(DO, ["pause", None]); page.evaluate(DO, ["seek", 0])
    page.evaluate("async () => { const { player } = await import(new URL('player.js', document.querySelector('script[type=module]').src).href); player.toggle(); }")
    page.wait_for_timeout(500); page.evaluate(DO, ["pause", None]); page.wait_for_timeout(int(gap * 4000))
    s = page.evaluate(STATE)
    q.check(not s["playing"] and not s["active"] and s["t"] == 0, f"{name}: wstrzymane odliczanie nie rusza utworu {s}")


def _middle(page, q, name):
    """Ze środka: takt przed miejscem startu gra bezgłośnie, więc stuknięcia są równo z utworem."""
    beats = _beats(page); gap = beats[1][0] - beats[0][0]
    page.evaluate(DO, ["seek", 12]); page.wait_for_timeout(200); page.evaluate(CLEAR)
    q.tid(page, "product-play").click(); page.wait_for_timeout(int(gap * 4000) + 1500)
    placed, d = _placed(page)
    late = [min(abs(t - b) for b, _ in beats) for t, _ in placed]
    q.check(len(placed) == 4 and max(late) < 0.03, f"{name}: takt przed środkiem utworu, najdalej o {max(late or [9]) * 1000:.0f} ms")
    quiet = [t for _, t, on, gate, _ in d["clock"] if on and gate < 0.01]; heard = [t for _, t, on, gate, _ in d["clock"] if on and gate > 0.9]
    q.check(quiet and heard and max(quiet) < 12.05 and 11.93 < min(heard) < 12.1, f"{name}: utwór słychać dopiero od wybranego miejsca ({min(quiet or [0]):.2f}–{max(quiet or [0]):.2f} cicho, dalej od {min(heard or [0]):.2f})")
    page.evaluate(DO, ["pause", None]); page.evaluate(DO, ["seek", 12]); q.tid(page, "product-play").click(); page.wait_for_timeout(400); q.tid(page, "product-play").click(); page.wait_for_timeout(200)
    s = page.evaluate(STATE); q.check(abs(s["t"] - 12) < 0.05 and s["gate"] > 0.9 and not s["playing"], f"{name}: pauza w odliczaniu wraca do miejsca startu, a dźwięk nie zostaje wyciszony {s}")


def _no_rhythm(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/t/7", 700)
    tid("metronome-on").click(); expect(tid("metronome-text")).to_contain_text("nie słychać równego rytmu", timeout=9000)
    q.check(tid("metronome-on").is_disabled() and tid("metronome-dots").is_hidden(), f"{name}: bez równego rytmu przyciski są wyłączone, a powód napisany")
