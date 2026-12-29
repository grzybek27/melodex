"""Lista z wklejonego spisu i granie listy bez przerw na atrapie."""
from playwright.sync_api import expect

from qa_limits import OLA, _as, _look

DECKS = """() => window.__decks.map((a) => ({ playing: !a.paused, at: a.currentTime, long: a.duration, src: a.src.slice(-30) }))"""
# Okno trzyma swoje elementy audio dla siebie, więc zbieramy je przy tworzeniu.
SPY = """(() => { const A = window.Audio; window.__decks = []; window.Audio = function (...x) { const a = new A(...x); window.__decks.push(a); return a; }; window.Audio.prototype = A.prototype; })()"""


def paste(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    page.add_init_script(SPY)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    _as(page, q, OLA, "#/me/listy")
    _paste(page, q, name)
    _gapless(page, q, name)
    ctx.close()


def _titles(page, n):
    return page.evaluate("""async (n) => { const { api } = await import(new URL('api.js', document.querySelector('script[type=module]').src).href); const r = await api.tracks({ limit: n }); return r.items.map((t) => [t.artist, t.title]); }""", n)


def _paste(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    songs = _titles(page, 3)
    tid("paste-list").click()
    q.check(page.evaluate("document.activeElement.id") == "paste-text", f"{name}: można od razu wkleić")
    tid("paste-search").click()
    expect(tid("paste-text-error")).to_have_text("Wklej przynajmniej jeden tytuł.")
    _look(page, q, name, "wklejanie spisu", "spis-wklejanie", "[data-testid=paste-dialog]")
    tid("paste-text").fill("Do tańca:\n" + "\n".join(f"{i}. {a} – {t}" for i, (a, t) in enumerate(songs, 1)) + "\n4. Zupełnie Nieznani – Piosenka, której nie ma\n5. Chłopcy z Sąsiedztwa – Też nie")
    tid("paste-search").click()
    expect(tid("paste-row")).to_have_count(5)
    q.check("Nie ma w katalogu: 2" in tid("paste-count").inner_text(), f"{name}: {tid('paste-count').inner_text()}")
    picks = tid("paste-pick")
    for i in range(picks.count()):
        picks.nth(i).select_option(index=1)
    states = [x.get_attribute("data-state") for x in tid("paste-row").all()]
    q.check(states == ["found"] * 3 + ["missing"] * 2, f"{name}: stany wierszy {states}")
    _look(page, q, name, "wynik spisu", "spis-wynik", "[data-testid=paste-dialog]")
    tid("paste-save").click()
    expect(tid("paste-name-error")).to_have_text("Wpisz nazwę listy.")
    tid("paste-back").click()
    q.check(tid("paste-form").is_visible() and "Zupełnie Nieznani" in tid("paste-text").input_value(), f"{name}: poprawianie spisu zachowuje tekst")
    tid("paste-search").click()
    for i in range(picks.count()):
        picks.nth(i).select_option(index=1)
    tid("paste-name").fill("Wesele Ani"); tid("paste-ask").check(); tid("paste-save").click()
    expect(page.locator(".toast").last).to_contain_text("Zgłoszono brakujące utwory: 2")
    expect(page.locator("h1")).to_have_text("Wesele Ani")
    expect(tid("track-row")).to_have_count(3)


def _gapless(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.locator("#toasts").evaluate("e => e.replaceChildren()")
    rows = page.locator("[data-testid=track-row] .t-title").all_inner_texts()
    tid("list-gapless").click()
    playing = lambda: [d for d in page.evaluate(DECKS)[-2:] if d["playing"]]  # noqa: E731
    expect(tid("gapless-title")).to_have_text(rows[0], timeout=15000)
    page.wait_for_function("() => window.__decks.slice(-2).some((a) => !a.paused && a.currentTime > 0.3)", timeout=15000)
    q.check(len(playing()) == 1 and rows[1] in tid("gapless-next").inner_text(), f"{name}: gra pierwszy, zapowiada drugi")
    q.check("dema" in tid("gapless-dialog").inner_text(), f"{name}: konto z samym demem wie, że słyszy dema")
    page.wait_for_timeout(300)
    _look(page, q, name, "granie bez przerw", "bez-przerw", "[data-testid=gapless-dialog]")
    # pod koniec drugi zaczyna, zanim pierwszy skończy
    tid("gapless-fade").select_option("3")
    tid("gapless-seek").evaluate("(e) => { e.value = 800; e.dispatchEvent(new Event('change')); }")
    page.wait_for_function("() => window.__decks.slice(-2).every((a) => !a.paused)", timeout=20000)
    expect(tid("gapless-title")).to_have_text(rows[1])
    q.check(True, f"{name}: w czasie przejścia grają oba utwory")
    page.wait_for_timeout(3600)
    q.check(len(playing()) == 1, f"{name}: po przejściu gra już tylko następny")
    tid("gapless-play").click()
    q.check(not playing() and tid("gapless-play").get_attribute("aria-label") == "Odtwórz", f"{name}: pauza zatrzymuje wszystko")
    tid("gapless-play").click()
    page.wait_for_function("() => window.__decks.slice(-2).some((a) => !a.paused)")
    tid("gapless-item").nth(2).click()
    expect(tid("gapless-title")).to_have_text(rows[2], timeout=15000)
    q.check(tid("gapless-skip").is_disabled() and "ostatni" in tid("gapless-next").inner_text(), f"{name}: ostatni utwór nie ma następnego")
    tid("gapless-repeat").check()
    q.check(tid("gapless-skip").is_enabled() and rows[0] in tid("gapless-next").inner_text(), f"{name}: powtarzanie wraca na początek")
    tid("gapless-repeat").uncheck()
    tid("gapless-shuffle").check()
    q.check(tid("gapless-item").first.locator(".t-title").inner_text() == rows[2] and tid("gapless-item").count() == 3, f"{name}: losowa kolejność nie przerywa grającego")
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    q.check(not playing() and tid("gapless-dialog").count() == 0, f"{name}: zamknięcie okna kończy granie")
    page.locator("[data-testid=row-play]").first.click()
    page.wait_for_function("() => !window.__decks[0].paused || window.__decks.some((a) => !a.paused)", timeout=15000)
    tid("list-gapless").click()
    expect(tid("gapless-title")).to_have_text(rows[0], timeout=15000)
    page.wait_for_timeout(800)
    q.check(len([d for d in page.evaluate(DECKS) if d["playing"]]) == 1, f"{name}: zwykły odsłuch i granie bez przerw nie nakładają się")
    q.check(tid("gapless-fade").input_value() == "3", f"{name}: długość przejścia jest zapamiętana")
