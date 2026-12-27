"""Oznaczanie treści na atrapie: opis na kaflach, „E” na listach, opis na stronie utworu, filtry, panel administratora i karta w Ustawieniach."""
from urllib.parse import unquote

from playwright.sync_api import expect

from qa_edits import CALL


def content(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    tid = lambda t: q.tid(page, t)  # noqa: E731
    call = lambda method, url, body=None: page.evaluate(CALL, [method, url, body])  # noqa: E731
    go = lambda url: q.go(page, f"/?mock=1#{url}", 700)  # noqa: E731

    def look(what, shot, full=False):
        page.wait_for_function("() => document.getAnimations().every((a) => a.playState !== 'running' || a.effect.getComputedTiming().iterations === Infinity)")
        q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {what}: bez poziomego przewijania, kontrolki mają nazwy {q.unnamed(page)[:3]}")
        page.screenshot(path=q.OUT / f"content-{name}-{shot}.png", full_page=full)

    def one(query):
        return call("GET", f"/api/tracks?limit=1&q=tre%C5%9B%C4%87:{query}")["items"][0]

    # słuchacz
    go("/")
    items = call("GET", "/api/tracks?limit=200")["items"]
    NAMES = {"vulgar": "Wulgaryzmy", "sex": "Seks", "violence": "Przemoc", "drugs": "Narkotyki", "alcohol": "Alkohol", "hate": "Nienawiść", "selfharm": "Samobójstwo"}

    def expected(c):
        if not c["checked"]:
            return "Treść: Treść niesprawdzona"
        text = "Treść: " + (", ".join(NAMES[k] for k in c["kinds"]) or "Bez uwag do treści")
        return ("E" if set(c["kinds"]) - {"alcohol"} else "") + text
    tiles = page.evaluate("[...document.querySelectorAll('[data-testid=product-card]')].map(e => [+e.dataset.trackId, e.querySelector('[data-testid=content-tile]')?.textContent])")
    by_id = {t["id"]: t["content"] for t in items}
    wrong = [x for x in tiles if x[0] in by_id and x[1] != expected(by_id[x[0]])]
    q.check(tiles and not wrong and len({x[1] for x in tiles}) >= 4, f"{name}: każdy kafel mówi, co jest w tekście ({len(tiles)}) {wrong[:3]}")
    cut = page.evaluate("[...document.querySelectorAll('[data-testid=content-tile]')].filter(e => e.scrollHeight > e.clientHeight + 1).map(e => e.textContent)")
    q.check(not cut, f"{name}: opis treści mieści się na kaflu {cut[:2]}")
    look("strona główna", "1-glowna")
    rude, quiet, drunk, unchecked = one("przemoc"), one("czysta"), one("alkohol"), one("niesprawdzona")
    for t, text, mark in ((rude, "automatycznie", 1), (quiet, "Nie znaleziono kontrowersyjnych treści", 0), (drunk, "Alkohol", 0), (unchecked, "Treść niesprawdzona", 0)):
        go(f"/t/{t['id']}")
        line = tid("content-line")
        q.check(text in line.inner_text() and line.locator("[data-testid=content-badge]").count() == mark, f"{name}: strona utworu: {line.inner_text()!r}")
        q.check(tid("content-panel").count() == 0, f"{name}: słuchacz nie widzi panelu z cytatami")
        look("strona utworu", f"2-utwor-{t['id']}")
    go("/?q=tre%C5%9B%C4%87:bez-wulgaryzm%C3%B3w")
    want = [t for t in items if t["content"]["checked"] and "vulgar" not in t["content"]["kinds"]]
    q.check(call("GET", "/api/tracks?limit=1&q=tre%C5%9B%C4%87:bez-wulgaryzm%C3%B3w")["total"] == len(want) and "Bez wulgaryzmów" in page.locator("#view, main").first.inner_text(), f"{name}: wyszukiwanie „bez wulgaryzmów”, opis filtra")
    look("wyniki", "3-wyniki")
    tid("search-filters").click()
    q.check(tid("filter-content").input_value() == "bez-wulgaryzmów" and tid("filter-content-note").is_visible(), f"{name}: panel filtrów zna wartość i mówi, że sprawdza automat")
    tid("filter-content").select_option("sprawdzona"); page.wait_for_timeout(500)
    q.check("sprawdzona" in unquote(page.url), f"{name}: wybór w panelu zmienia zapytanie")
    look("panel filtrów", "4-filtry")
    go("/c/popular")
    chip = tid("filter-polite")
    q.check(chip.is_visible() and tid("filter-checked").is_visible(), f"{name}: szybkie filtry w kategorii")
    chip.click(); page.wait_for_timeout(600)
    q.check(chip.get_attribute("aria-pressed") == "true" and "content=polite" in page.url and tid("content-tile").count() and all("Wulgaryzmy" not in b.inner_text() for b in tid("content-tile").all()), f"{name}: „Bez wulgaryzmów” w adresie i w wynikach")
    tid("filter-checked").click(); page.wait_for_timeout(600)
    q.check("content=checked" in page.url and chip.get_attribute("aria-pressed") == "false", f"{name}: „Tylko sprawdzone” zastępuje poprzedni wybór")
    look("kategoria", "5-kategoria")

    # administrator
    q.mock_as(page, "admin")
    go(f"/t/{rude['id']}")
    panel = tid("content-panel")
    expect(panel).to_be_visible()
    q.check(panel.locator("mark").count() >= 2 and "Automat znalazł" in tid("content-status").inner_text(), f"{name}: panel pokazuje linijki i zaznaczone słowa")
    panel.scroll_into_view_if_needed(); look("panel utworu", "6-panel", full=True)
    tid("content-violence").uncheck(); tid("content-save").click()
    expect(tid("content-auto")).to_be_visible()
    q.check("Przemoc" not in tid("content-line").inner_text() and "administrator" in tid("content-line").inner_text() and tid("content-status").inner_text().endswith("Wulgaryzmy."), f"{name}: poprawka od razu na stronie")
    q.check(page.evaluate("document.activeElement.textContent") == "Oznaczenie treści", f"{name}: fokus zostaje w panelu")
    small = page.evaluate("[...document.querySelectorAll('[data-testid=content-panel] :is(button, summary, label.check-line)')].filter(e => e.getClientRects().length && e.getBoundingClientRect().height < 44).map(e => e.textContent)")
    q.check(not mobile or not small, f"{name}: cele dotyku ≥ 44 px {small[:4]}")
    panel.scroll_into_view_if_needed(); look("po poprawce", "7-poprawka")
    tid("content-auto").click(); expect(tid("content-auto")).to_have_count(0)
    q.check("Przemoc" in tid("content-line").inner_text(), f"{name}: powrót do automatu")

    go("/settings/dzwiek")
    card = tid("settings-content")
    expect(tid("content-summary")).to_be_visible()
    card.scroll_into_view_if_needed(); look("karta w Ustawieniach", "8-ustawienia")
    card.screenshot(path=q.OUT / f"content-{name}-8-karta.png")
    tid("content-check").click()
    expect(card.locator("[role=progressbar]")).to_be_visible(); q.check(tid("content-check").is_disabled(), f"{name}: postęp po „Sprawdź teraz”")
    expect(card.locator("[role=progressbar]")).to_have_count(0, timeout=15000)
    q.check(tid("content-check").is_enabled() and "sprawdzone" in tid("content-progress").inner_text(), f"{name}: koniec sprawdzania")
    tid("content-enabled").click(); page.wait_for_timeout(500)
    go("/")
    q.check(tid("content-tile").count() + tid("content-badge").count() == 0 and tid("product-card").count(), f"{name}: po wyłączeniu opis treści znika z kafli")
    go(f"/t/{rude['id']}")
    expect(tid("content-panel")).to_be_visible()  # panel wczytuje się po stronie
    q.check(tid("content-line").count() == 0 and tid("content-panel").is_visible(), f"{name}: administrator dalej ma panel")
    go("/c/popular")
    q.check(tid("quick-filters").is_visible() and not tid("filter-polite").is_visible(), f"{name}: bez szybkich filtrów")
    ctx.close()
