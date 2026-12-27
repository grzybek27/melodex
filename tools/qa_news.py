"""Nowości, ostatnio szukane, podpowiedź przy literówce i instalacja jako aplikacja (atrapa)."""
import json

from playwright.sync_api import expect

from qa_requests import CALL


def news(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    for step in (_app, _typo, _recent, _news):
        step(page, q, name)
    ctx.close()


def _app(page, q, name):
    q.go(page, "/?mock=1#/", 500)
    got = page.evaluate("""async () => { const url = document.querySelector('link[rel=manifest]').href, m = await (await fetch(url)).json();
        const size = async (src) => { const i = new Image(); i.src = new URL(src, url); await i.decode(); return `${i.naturalWidth}x${i.naturalHeight}`; };
        return { sizes: await Promise.all(m.icons.map(async (i) => i.sizes === await size(i.src))), apple: await size(document.querySelector('link[rel=apple-touch-icon]').href), start: new URL(m.start_url, url).pathname, display: m.display }; }""")
    q.check(all(got["sizes"]) and got["apple"] == "180x180" and got["display"] == "standalone" and got["start"] == "/", f"{name}: opis aplikacji i ikony w podanych rozmiarach {json.dumps(got)}")
    errors = page.context.new_cdp_session(page).send("Page.getAppManifest")["errors"]
    q.check(not errors, f"{name}: przeglądarka przyjmuje opis aplikacji {errors}")


def _typo(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/?q=coldpaly", 700)
    expect(tid("suggest")).to_contain_text("Czy chodziło Ci o: coldplay (3 utwory)?")
    page.screenshot(path=q.OUT / f"news-{name}-1-literowka.png")
    tid("suggest-link").click(); expect(tid("product-card")).to_have_count(3)
    q.check(tid("search-input").input_value() == "coldplay", f"{name}: poprawiona fraza trafia do pola")
    q.go(page, "/?mock=1#/?q=zzzzqqq", 700)
    q.check(tid("empty-state").count() == 1 and not tid("suggest").is_visible(), f"{name}: bez podobnych słów nie zgadujemy")


def _recent(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    box, items = tid("search-input"), tid("searches-item")
    q.go(page, "/?mock=1#/", 500)
    box.click(); q.check(not tid("searches").is_visible(), f"{name}: bez wcześniejszych wyszukiwań nic się nie otwiera")
    box.fill("coldplay"); expect(tid("product-card")).to_have_count(3)
    tid("product-card").first.locator("a").first.click(); expect(tid("product-page")).to_be_visible()
    box.click(); box.fill("abba"); page.wait_for_timeout(500); box.press("Enter")
    q.go(page, "/?mock=1#/artists", 500); box.click()
    q.check(items.all_inner_texts() == ["abba", "coldplay"], f"{name}: ostatnio szukane od najnowszego {items.all_inner_texts()}")
    q.check(q.overflow(page) <= 1, f"{name}: lista mieści się na ekranie")
    page.screenshot(path=q.OUT / f"news-{name}-2-szukane.png")
    box.press("Escape"); q.check(not tid("searches").is_visible(), f"{name}: Esc zamyka listę")
    box.click(); box.press("ArrowDown"); page.keyboard.press("ArrowDown"); page.keyboard.press("Enter")
    expect(tid("product-card")).to_have_count(3)
    q.check(box.input_value() == "coldplay" and not tid("searches").is_visible(), f"{name}: wybór strzałkami i Enterem")
    q.go(page, "/?mock=1#/artists", 400); box.click(); box.type("x"); q.check(not tid("searches").is_visible(), f"{name}: pisanie chowa listę")
    q.go(page, "/?mock=1#/genres", 400); box.click(); expect(tid("searches")).to_be_visible()
    page.mouse.click(page.viewport_size["width"] - 4, 620); q.check(not tid("searches").is_visible(), f"{name}: kliknięcie obok zamyka listę")
    box.click(); tid("searches-clear").click(); q.check(not tid("searches").is_visible(), f"{name}: „Wyczyść” usuwa listę")


def _news(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.check(not tid("nav-news").is_visible(), f"{name}: gość nie ma licznika nowości")
    # Bez dzwonka licznik jest przy „Moja muzyka”; z dzwonkiem sprawdza to qa_inbox.py.
    q.mock_as(page, "admin"); page.evaluate(CALL, ["PUT", "/api/settings/inbox", {"on": False}])
    q.mock_as(page, "full")
    q.go(page, "/?mock=1#/artists", 400)
    before = int(tid("nav-news").locator("span").first.inner_text())
    q.go(page, "/?mock=1#/me/ulubione", 500)
    followed = int(tid("news-dla-ciebie").inner_text()) if tid("news-dla-ciebie").count() else 0
    q.check(before == followed + 1 and tid("news-zgloszenia").inner_text() == "1", f"{name}: licznik w menu to suma zakładek ({before})")
    for w in ((390, 360, 320) if name == "telefon" else (1440,)):
        page.set_viewport_size({"width": w, "height": 844}); page.wait_for_timeout(150)
        q.check(q.overflow(page) <= 1, f"{name}: {w}px: liczniki mieszczą się")
        page.screenshot(path=q.OUT / f"news-{name}-3-{w}.png")
    q.go(page, "/?mock=1#/me/zgloszenia", 600)
    q.check(tid("request-news").count() == 1 and tid("news-zgloszenia").count() == 0, f"{name}: nowa odpowiedź oznaczona na liście")
    page.screenshot(path=q.OUT / f"news-{name}-4-zgloszenia.png")
    q.go(page, "/?mock=1#/me/dla-ciebie", 700)
    q.go(page, "/?mock=1#/artists", 400)
    q.check(not tid("nav-news").is_visible(), f"{name}: po obejrzeniu licznik znika")
    # Odpowiedź przychodzi przy otwartej stronie.
    for call in (["POST", "/api/auth/login", {"email": "admin@example.com", "password": "admin"}], ["PATCH", "/api/requests/801", {"reply": "Pytamy zespół."}],
                 ["POST", "/api/auth/login", {"email": "ola@example.com", "password": "haslo-ola"}]):
        page.evaluate(CALL, call)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(page.locator("#toasts")).to_contain_text("Jest odpowiedź na Twoje zgłoszenie"); expect(tid("nav-news")).to_be_visible()
    page.locator("#toasts").get_by_text("Zobacz").click()
    expect(tid("my-request").filter(has=tid("request-news"))).to_contain_text("Pytamy zespół.")
