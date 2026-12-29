"""Etykiety na atrapie: karta w Ustawieniach, nadawanie jednemu i wielu naraz z cofaniem, kafelek, filtr, lista i włącznik."""
from playwright.sync_api import expect

from qa_ending import looks
from qa_limits import ADMIN, OLA, _as, _look

CARD, DIALOG, HERO = "[data-testid=settings-labels]", "[data-testid=labels-dialog]", ".product-hero"
EVIL = "<img src=x onerror=alert(1)>"


def labels(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    page.on("dialog", lambda d: (q.check(False, "HTML z nazwy wykonał skrypt"), d.dismiss()))
    q.go(page, "/?mock=1#/", 300)
    _as(page, q, ADMIN, "#/settings/biblioteka")
    for step in (_card, _one, _many, _client, _off):
        step(page, q, name)
    ctx.close()


def _toast(page, text):
    expect(page.locator(".toast").last).to_contain_text(text)


def _clear(page):
    page.locator("#toasts").evaluate("e => e.replaceChildren()")


def _hash(page, q, to, wait):
    """Bez przeładowania: atrapa trzyma etykiety w pamięci strony."""
    page.evaluate("(h) => { location.hash = h; }", to); expect(q.tid(page, wait).first).to_be_visible(); page.wait_for_timeout(300)


def _card(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    expect(tid("label-count")).to_contain_text("Nie ma jeszcze"); tid("label-add").click(); expect(tid("label-error")).to_contain_text("Wpisz nazwę")
    for label in ("Wesele", "Kolęda", EVIL):
        tid("label-name").fill(label); page.keyboard.press("Enter"); expect(tid("label-row").filter(has_text=label)).to_have_count(1)
    q.check(page.locator(f"{CARD} img").count() == 0, f"{name}: znaczniki w nazwie to zwykły tekst")
    tid("label-name").fill("koleda"); tid("label-add").click(); expect(tid("label-error")).to_contain_text("„Kolęda” już istnieje")
    tid("label-name").fill("")
    tid("label-rename").nth(2).click(); tid("label-new-name").fill("wesele"); tid("confirm-yes").click(); expect(tid("confirm-error")).to_contain_text("już istnieje")
    tid("label-new-name").fill("Pierwszy taniec dla państwa młodych i gości"[:40]); tid("confirm-yes").click(); expect(tid("confirm-dialog")).to_have_count(0)
    expect(tid("label-rename").nth(2)).to_be_focused()
    tid("row-handle").nth(1).focus(); page.keyboard.press("ArrowUp"); page.wait_for_timeout(200)
    page.locator(CARD).scroll_into_view_if_needed(); _clear(page)
    _look(page, q, name, "karta etykiet", "labels-1-karta", CARD)
    looks(page, q, name, "labels-karta", CARD)
    tid("label-remove").nth(2).click(); q.check("żadnemu utworowi" in tid("confirm-dialog").inner_text(), f"{name}: usuwanie mówi, ilu utworów dotyczy"); tid("confirm-yes").click()
    expect(tid("label-row")).to_have_count(2); expect(tid("label-count")).to_be_focused()
    q.check([x.split("\n")[0] for x in tid("label-row").all_inner_texts()] == ["Kolęda", "Wesele"], f"{name}: nowa kolejność")


def _one(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _hash(page, q, "#/t/5", "labels-open")
    q.check(tid("track-labels").count() == 0, f"{name}: bez etykiet nie ma pustego miejsca")
    tid("labels-open").click(); expect(tid("labels-pick").first).to_be_focused()
    tid("labels-pick").nth(1).check(); tid("labels-new").fill("Do auta")
    _look(page, q, name, "okno etykiet", "labels-2-okno", DIALOG)
    tid("labels-save").click(); expect(tid("labels-dialog")).to_have_count(0); expect(tid("track-label")).to_have_text(["Wesele", "Do auta"]); expect(tid("labels-open")).to_be_focused()
    _look(page, q, name, "znaczki", "labels-3-znaczki", "[data-testid=track-labels]"); page.locator(HERO).screenshot(path=q.OUT / f"labels-utwor-{name}.png")
    q.check(name != "telefon" or tid("labels-open").bounding_box()["height"] >= 43.5, f"{name}: przycisk „Etykiety” jest dość duży")
    page.locator(".toast button").last.click(); _toast(page, "Przywrócono"); expect(tid("track-label")).to_have_count(0)
    tid("labels-open").click(); tid("labels-pick").nth(1).check(); tid("labels-save").click(); expect(tid("track-label")).to_have_text(["Wesele"])
    tid("labels-open").click(); tid("labels-save").click(); _toast(page, "Nic się nie zmieniło")
    tid("track-label").click(); expect(tid("category-hero")).to_contain_text("Etykieta"); expect(tid("category-count")).to_contain_text("1 utwór")
    q.check(tid("category-hero").locator("h1").inner_text() == "Wesele", f"{name}: znaczek prowadzi do wszystkich utworów z etykietą")


def _many(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _hash(page, q, "#/c/new", "select-start"); _clear(page)
    expect(page.locator('[data-testid="product-card"][data-track-id="5"]')).to_have_count(1)
    tid("select-start").click(); page.locator('[data-track-id="5"] [data-testid="select-box"]').click()
    others = page.locator('[data-testid="product-card"]:not([data-track-id="5"]) [data-testid="select-box"]')
    others.nth(0).click(); others.nth(1).click()
    for w in ((390, 320) if name == "telefon" else (1440, 1100, 800)):
        page.set_viewport_size({"width": w, "height": 844}); page.wait_for_timeout(200)
        cut = page.evaluate("[...document.querySelectorAll('.select-bar button')].filter(b => b.getClientRects().length && (b.scrollWidth > b.clientWidth + 1 || b.getBoundingClientRect().right > innerWidth)).map(b => b.dataset.testid)")
        q.check(not cut and q.overflow(page) <= 1, f"{name}, {w}px: pasek zaznaczania mieści przyciski {cut}")
        page.screenshot(path=q.OUT / f"labels-pasek-{name}-{w}.png")
    page.set_viewport_size({"width": 390, "height": 844} if name == "telefon" else {"width": 1440, "height": 900})
    tid("select-labels").click()
    box = tid("labels-pick").nth(1)
    q.check(box.evaluate("e => e.indeterminate") and "ma 1 z 3" in tid("labels-picks").inner_text(), f"{name}: widać, że etykietę ma część zaznaczonych")
    tid("labels-pick").nth(0).check(); tid("labels-save").click(); _toast(page, "Zapisano etykiety: 3 utwory")
    _hash(page, q, "#/", "browse-label")
    tiles = page.locator("[data-testid=browse-label] [data-testid=category-tile]")
    q.check([t.replace("\n", " ") for t in tiles.all_inner_texts()] == ["Kolęda 3 utwory", "Wesele 1 utwór"], f"{name}: kafelki; nietknięta etykieta bez zmian {tiles.all_inner_texts()}")
    _look(page, q, name, "kafelki", "labels-4-kafelki", "[data-testid=browse-label]")


def _client(page, q, name):
    """Klient w tej samej karcie: bez przeładowania atrapa pamięta etykiety."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _login(page, OLA); _hash(page, q, "#/t/5", "track-label")
    q.check(tid("labels-open").count() == 0, f"{name}: klient widzi znaczek, ale nie zmienia etykiet")
    _hash(page, q, "#/", "browse-label")
    page.locator("#filter-btn, [data-testid=filter-open], .filter-btn").first.click(); expect(tid("filter-label")).to_be_visible()
    tid("filter-label").select_option(label="Kolęda (3)")
    expect(tid("product-card")).to_have_count(3); q.check("Etykieta: Kolęda" in page.locator("#search-chips").inner_text(), f"{name}: filtr po etykiecie")
    page.screenshot(path=q.OUT / f"labels-filtr-{name}.png")
    tid("filter-clear").click(); tid("filter-done").click()


def _off(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _login(page, ADMIN); _hash(page, q, "#/settings/dzwiek", "labels-enabled"); tid("labels-enabled").click(); _toast(page, "Etykiety: wyłączone")
    _hash(page, q, "#/t/5", "track-label")
    _login(page, OLA); _hash(page, q, "#/t/6", "product-title"); _hash(page, q, "#/t/5", "product-title")
    q.check(tid("track-label").count() == 0, f"{name}: po wyłączeniu klient nie widzi znaczków")
    page.evaluate("location.hash = '#/'"); expect(tid("category-tile").first).to_be_visible(); page.wait_for_timeout(400)
    q.check(tid("browse-label").count() == 0, f"{name}: ani kafelków")


def _login(page, who):
    page.evaluate("""async (call) => { const at = (f) => import(new URL(f, document.querySelector('script[type=module]').src).href);
        const { api, req } = await at('api.js'), { session } = await at('session.js'); await req(call[1], { method: call[0], headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(call[2]) }); api.invalidate(); await session.refresh(); }""", who)
