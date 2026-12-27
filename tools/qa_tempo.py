"""Tempo utworów (BPM) na atrapie: strona utworu, poprawka administratora, zmiana szybkości, wyszukiwarka, lista na występ i włącznik."""
from urllib.parse import unquote

from playwright.sync_api import expect

from qa_edits import CALL


def tempo(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    tid = lambda t: q.tid(page, t)  # noqa: E731
    call = lambda method, url, body=None: page.evaluate(CALL, [method, url, body])  # noqa: E731
    go = lambda url: q.go(page, f"/?mock=1#{url}", 700)  # noqa: E731

    def look(what, shot):
        page.wait_for_function("() => document.getAnimations().every((a) => a.playState !== 'running' || a.effect.getComputedTiming().iterations === Infinity)")
        q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {what}: bez poziomego przewijania, kontrolki mają nazwy {q.unnamed(page)[:3]}")
        for theme in ("dark", "light"):
            page.evaluate("(t) => { document.documentElement.dataset.theme = t; }", theme)
            page.wait_for_timeout(250)
            page.screenshot(path=q.OUT / f"tempo-{name}-{shot}-{theme}.png")
        page.evaluate("() => { document.documentElement.dataset.theme = 'dark'; }")

    # słuchacz
    go("/")
    items = call("GET", "/api/tracks?limit=200")["items"]
    sure = next(t for t in items if t["bpm"] and t["bpm"]["sure"])
    unsure = next(t for t in items if t["bpm"] and not t["bpm"]["sure"])
    none, waiting = next(t for t in items if t["id"] % 10 == 7), next(t for t in items if t["id"] % 10 == 9)
    go(f"/t/{sure['id']}")
    q.check(tid("bpm-value").inner_text() == f"{round(sure['bpm']['value'])} BPM" and tid("bpm-note").inner_text() == "" and not tid("bpm-edit").is_visible(), f"{name}: tempo na stronie utworu, bez poprawiania")
    look("strona utworu", "1-utwor")
    go(f"/t/{unsure['id']}")
    q.check(tid("bpm-value").inner_text().startswith("ok. ") and "niepewne" in tid("bpm-note").inner_text(), f"{name}: niepewne tempo jest oznaczone: {tid('bpm-box').inner_text()!r}")
    go(f"/t/{none['id']}")
    q.check(not tid("bpm-box").is_visible(), f"{name}: bez rytmu słuchacz nie widzi pustego wiersza")
    go(f"/t/{waiting['id']}")
    expect(tid("bpm-value")).to_contain_text("BPM", timeout=15000)
    q.check(True, f"{name}: wynik pojawia się sam, gdy serwer go policzy")

    # wyszukiwarka
    want = [t for t in call("GET", "/api/tracks?limit=200")["items"] if t["bpm"] and 100 <= round(t["bpm"]["value"]) <= 130]
    go("/?q=bpm:100-130")
    q.check(call("GET", "/api/tracks?limit=1&q=bpm:100-130")["total"] == len(want) and "Tempo: 100–130 BPM" in page.locator("body").inner_text(), f"{name}: bpm:100-130 i opis filtra")
    tid("search-filters").click()
    q.check(tid("filter-bpm-from").input_value() == "100" and tid("filter-bpm-to").input_value() == "130", f"{name}: panel filtrów zna zakres")
    tid("filter-bpm-to").fill("140"); page.wait_for_timeout(700)
    q.check("bpm:100-140" in unquote(page.url), f"{name}: panel zmienia zapytanie")
    tid("filter-bpm-from").scroll_into_view_if_needed()
    look("panel filtrów", "2-filtry")

    # administrator
    q.mock_as(page, "admin")
    go(f"/t/{sure['id']}")
    value = sure["bpm"]["value"]
    tid("tempo").fill("80")
    q.check(tid("tempo-value").inner_text() == f"80% · {round(value * 0.8)} BPM", f"{name}: BPM po zmianie szybkości: {tid('tempo-value').inner_text()!r}")
    tid("bpm-edit").click()
    q.check(tid("bpm-form").is_visible() and tid("bpm-input").input_value() == f"{value:g}" and not tid("bpm-reset").is_visible(), f"{name}: formularz z obecnym tempem")
    small = page.evaluate("[...document.querySelectorAll('.bpm-box :is(button, input)')].filter(e => e.getClientRects().length && e.getBoundingClientRect().height < 44).map(e => e.textContent)")
    q.check(not mobile or not small, f"{name}: cele dotyku ≥ 44 px {small}")
    look("poprawka", "3-poprawka")
    tid("bpm-double").click()
    expect(tid("bpm-value")).to_have_text(f"{round(value * 2)} BPM")
    q.check(tid("tempo-value").inner_text() == f"80% · {round(value * 1.6)} BPM" and not tid("bpm-form").is_visible(), f"{name}: „×2” zapisuje od razu, także przy suwaku")
    tid("bpm-edit").click(); tid("bpm-half").click()
    expect(tid("bpm-value")).to_have_text(f"{round(value)} BPM")
    tid("bpm-edit").click(); tid("bpm-input").fill("500"); tid("bpm-save").click()
    q.check(tid("bpm-form").is_visible() and tid("bpm-value").inner_text() == f"{round(value)} BPM", f"{name}: wartość spoza zakresu nie przechodzi")
    tid("bpm-input").fill("99.5"); tid("bpm-save").click()
    expect(tid("bpm-value")).to_have_text("100 BPM")
    tid("bpm-edit").click(); tid("bpm-reset").click()
    expect(tid("bpm-value")).to_have_text(f"{round(value)} BPM")
    q.check(page.evaluate("document.activeElement.dataset.testid") == "bpm-edit", f"{name}: po zapisie fokus wraca na przycisk")
    go(f"/t/{none['id']}")
    q.check("brak wyraźnego rytmu" in tid("bpm-value").inner_text() and tid("bpm-edit").is_visible(), f"{name}: administrator może wpisać tempo ręcznie")

    # lista na występ
    lst = call("GET", "/api/lists")["items"][0]
    call("POST", f"/api/lists/{lst['id']}/items", {"track_ids": [sure["id"]]})
    names = [i["bpm"] for i in call("GET", f"/api/lists/{lst['id']}/stage")["items"]]
    q.check(any(names), f"{name}: lista na występ zna tempo")
    go(f"/list/{lst['id']}/stage")
    expect(tid("stage-about")).to_be_visible()
    at = next(i for i, b in enumerate(names) if b)
    tid("stage-pick").select_option(str(at))
    q.check("BPM" in tid("stage-about").inner_text(), f"{name}: tempo w widoku na scenę: {tid('stage-about').inner_text()!r}")
    look("widok na scenę", "4-wystep")

    # ustawienia
    go("/settings/dzwiek")
    expect(tid("bpm-summary")).to_be_visible()
    tid("settings-bpm").scroll_into_view_if_needed(); look("karta w Ustawieniach", "5-ustawienia")
    q.check("bpm" in unquote(tid("bpm-summary").locator("a").nth(1).get_attribute("href")), f"{name}: niepewne utwory otwiera jedno kliknięcie")
    tid("bpm-enabled").scroll_into_view_if_needed(); tid("bpm-enabled").click(); page.wait_for_timeout(500)
    go(f"/t/{sure['id']}")
    q.check(tid("bpm-box").count() == 0 and "BPM" not in tid("tempo-value").inner_text(), f"{name}: po wyłączeniu tempo znika ze strony")
    tid("search-filters").click()
    q.check(tid("filter-bpm-from").count() == 0, f"{name}: i z filtrów")
    ctx.close()
