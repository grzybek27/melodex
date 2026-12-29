"""Najlepsza kolejność listy i plik w innym tempie na atrapie."""
from playwright.sync_api import expect

from qa_limits import OLA, _as, _look

MODULE = "const { player } = await import(new URL('player.js', document.querySelector('script[type=module]').src).href);"
MAKE = """async (ids) => { const { accounts } = await import(new URL('accounts-api.js', document.querySelector('script[type=module]').src).href);
  const l = await accounts.createList({ name: 'Na parkiet' }); await accounts.addToList(l.id, ids); location.hash = `#/list/${l.id}`; }"""


def order(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name, tid = "telefon" if mobile else "komputer", lambda t: q.tid(page, t)
    q.go(page, "/?mock=1#/", 300)
    _as(page, q, OLA, "#/me/listy")
    page.evaluate(MAKE, [4, 9, 2, 11, 6, 13, 8])
    expect(tid("track-row")).to_have_count(7)
    titles = lambda: tid("track-row").locator(".t-title").all_inner_texts()  # noqa: E731
    before = titles()
    tid("list-smart-order").click()
    expect(tid("order-row")).to_have_count(7)
    q.check("zostało" in tid("order-waiting").inner_text(), f"{name}: {tid('order-waiting').inner_text()}")
    expect(tid("order-waiting")).to_be_hidden(timeout=9000)
    q.check("z 6" in tid("order-summary").inner_text(), f"{name}: {tid('order-summary').inner_text()}")
    q.check("BPM" in tid("order-facts").first.inner_text() and "·" in tid("order-facts").first.inner_text(), f"{name}: przy utworach widać tonację i tempo")
    _look(page, q, name, "najlepsza kolejność", "kolejnosc", "[data-testid=order-dialog]")
    tid("order-pace").select_option("falling")
    page.wait_for_function("() => !document.querySelector('[data-testid=order-rows]').hasAttribute('aria-busy')")
    tid("order-first").check()
    page.wait_for_function("() => !document.querySelector('[data-testid=order-rows]').hasAttribute('aria-busy')")
    planned = tid("order-row").locator(".t-title").all_inner_texts()
    q.check(planned[0] == before[0] and sorted(planned) == sorted(before), f"{name}: pierwszy utwór zostaje pierwszy")
    q.check(titles() == before, f"{name}: przed zapisem lista się nie zmienia")
    tid("order-save").click()
    expect(tid("order-dialog")).to_have_count(0)
    q.check(titles() == planned, f"{name}: lista ma nową kolejność")
    page.locator(".toast button", has_text="Cofnij").click()
    page.wait_for_timeout(400)
    q.check(titles() == before, f"{name}: cofnięcie przywraca dawną kolejność")
    _tempo(page, q, name)
    ctx.close()


def _tempo(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/t/5", 700)
    q.check(tid("retempo").count() == 0, f"{name}: konto z samym demem nie widzi pliku w innym tempie")
    q.mock_as(page, "full"); q.go(page, "/?mock=1#/t/5", 700)
    page.locator("#toasts").evaluate("e => e.replaceChildren()")
    q.check(tid("retempo-make").is_disabled(), f"{name}: zwykłe tempo nie wymaga pliku")
    tid("retempo-percent").fill("90"); tid("retempo-percent").press("Tab")
    q.check(tid("tempo").input_value() == "90" and tid("tempo-value").inner_text().startswith("90%"), f"{name}: suwak idzie za wpisanym tempem")
    if tid("retempo-bpm").is_visible():
        at90 = float(tid("retempo-bpm").input_value())
        want = round(at90 / 0.9 * 1.05)
        tid("retempo-bpm").fill(str(want)); tid("retempo-bpm").press("Tab")
        got = float(tid("retempo-percent").input_value())
        q.check(abs(got - 105) < 1 and abs(float(tid("retempo-bpm").input_value()) - want) <= 0.1, f"{name}: tempo z BPM ({want} BPM to {got}%)")
        rate = page.evaluate(f"async () => {{ {MODULE} return player.rateOf(5); }}")
        q.check(abs(rate * 100 - got) < 0.06, f"{name}: odtwarzacz gra w tym samym tempie ({rate})")
    else:
        q.check(False, f"{name}: brak pola BPM")
    tid("retempo-percent").fill("400"); tid("retempo-percent").press("Tab")
    q.check(tid("retempo-percent").input_value() == "150", f"{name}: najwyżej 150%")
    tid("retempo-percent").fill("108.3"); tid("retempo-percent").press("Tab")
    tid("retempo-make").click()
    expect(tid("retempo-ready")).to_be_visible(timeout=15000)
    q.check("108,3%" in tid("retempo-ready").inner_text() and tid("retempo-make").is_disabled(), f"{name}: {tid('retempo-ready').inner_text()!r}")
    _look(page, q, name, "plik w innym tempie", "tempo-plik", "[data-testid=practice]")
    tid("retempo-play").click()
    page.wait_for_function(f"async () => {{ {MODULE} return player.playing && /#arr-t/.test(player.current._key); }}", timeout=15000)
    q.check(page.evaluate(f"async () => {{ {MODULE} return player.audio.playbackRate; }}") == 1, f"{name}: gotowy plik gra bez dodatkowego przyspieszania")
    page.evaluate(f"async () => {{ {MODULE} player.pause(); }}")
    q.check(tid("retempo-ready").is_visible() and tid("retempo-percent").input_value() == "108.3", f"{name}: w czasie grania plik i jego tempo zostają")
    tid("product-play").click()
    page.wait_for_function(f"async () => {{ {MODULE} return player.playing && !/#arr/.test(player.current._key || ''); }}", timeout=15000)
    q.check(tid("retempo-ready").is_visible(), f"{name}: po powrocie do oryginału plik zostaje do pobrania")
    page.evaluate(f"async () => {{ {MODULE} player.pause(); }}")
    tid("retempo-percent").fill("95"); tid("retempo-percent").press("Tab")
    q.check(tid("retempo-ready").count() == 0, f"{name}: po zmianie tempa stary plik znika")
