"""Układ strony głównej i ogłoszenie na atrapie: kolejność, ukrywanie, półka z listy, odbiorcy, zamykanie, błędy. Komputer i telefon."""
from datetime import date, timedelta

from playwright.sync_api import expect

from qa_requests import CALL
from qa_theme import CONTRAST

ORDER = "() => [...document.querySelectorAll('#view [data-testid^=browse-]')].map(e => e.dataset.testid.slice(7))"
EVIL = "<img src=x onerror=alert(1)> Promocja\ndo niedzieli"


def home(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.mock_as(page, "admin")
    for step in (_default, _layout, _picked, _notice, _audience, _errors):
        step(page, q, name)
    ctx.close()


def _open(page, q):
    q.go(page, "/?mock=1#/settings/sklep", 700)
    expect(q.tid(page, "home-form")).to_be_visible(); expect(q.tid(page, "notice-form")).to_be_visible()


def _look(page, q, name, shot, full=True):
    page.mouse.move(1, 1); page.wait_for_timeout(400)
    page.screenshot(path=q.OUT / f"home-{name}-{shot}.png", full_page=full)
    got = page.evaluate(CONTRAST, False)
    q.check(got["n"] > 3 and not got["bad"] and q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {shot}: kontrast {got['n']} tekstów, bez przewijania w bok, kontrolki mają nazwy {got['bad'][:4]} {q.unnamed(page)[:3]}")


def _default(page, q, name):
    q.go(page, "/?mock=1#/", 900)
    got = page.evaluate(ORDER)
    q.check(got[:2] == ["featured", "new"] and [x for x in got if x in ("collection", "genre", "decade")] == ["collection", "genre", "decade"] and "popular" not in got and q.tid(page, "notice").count() == 0,
            f"{name}: domyślnie strona wygląda jak dotąd {got}")
    if name == "telefon":
        gap = page.evaluate("""() => [...document.querySelectorAll('.cat-grid')].filter(g => { const a = g.lastElementChild.getBoundingClientRect(), b = g.getBoundingClientRect(); return b.right - a.right > 4; }).length""")
        q.check(gap == 0, "telefon: obok ostatniego kafla nie ma pustego miejsca")


def _layout(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _open(page, q)
    q.check(not tid("home-picked-box").is_visible() and tid("home-unsaved").inner_text() == "", f"{name}: bez włączonej półki nie ma jej ustawień")
    row = tid("home-row-genre")
    handle = q.tid(row, "row-handle"); handle.focus()
    for _ in range(tid("home-order").locator("li").count()):  # z zapasem, na samej górze strzałka nic nie robi
        handle.press("ArrowUp")
    q.check(page.evaluate("document.querySelector('[data-testid=home-order]').firstElementChild.dataset.id") == "genre" and handle.evaluate("e => e === document.activeElement"), f"{name}: strzałki przenoszą sekcję na górę, fokus zostaje")
    tid("home-popular").check(); tid("home-decade").uncheck()
    q.check("niezapisane" in tid("home-unsaved").inner_text(), f"{name}: widać, że zmiany nie są zapisane")
    a, b = q.tid(tid("home-row-collection"), "row-handle"), tid("home-row-new")
    tid("home-row-foryou").evaluate("e => e.scrollIntoView({block: 'center'})"); page.wait_for_timeout(200)  # oba wiersze na ekranie, z dala od krawędzi, przy których strona sama się przewija
    s, t = a.bounding_box(), b.bounding_box()
    page.mouse.move(s["x"] + s["width"] / 2, s["y"] + s["height"] / 2); page.mouse.down()
    page.mouse.move(s["x"] + s["width"] / 2, t["y"] + 5, steps=8); page.mouse.up()
    ids = page.evaluate("[...document.querySelectorAll('[data-testid=home-order] li')].map(e => e.dataset.id)")
    q.check(ids.index("collection") < ids.index("new"), f"{name}: przeciąganie myszą zmienia kolejność {ids}")
    tid("home-save").click(); expect(tid("toast").last).to_contain_text("Zapisano układ")
    q.check(tid("home-unsaved").inner_text() == "" and tid("home-save").evaluate("e => e === document.activeElement"), f"{name}: po zapisie nic nie czeka, fokus na przycisku")
    _look(page, q, name, "ustawienia")
    q.go(page, "/?mock=1#/", 900)
    got = page.evaluate(ORDER)
    q.check(got[0] == "genre" and "decade" not in got and "popular" in got and got.index("collection") < got.index("new"), f"{name}: strona główna ma nowy układ {got}")


def _picked(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _open(page, q)
    tid("home-picked").check(); expect(tid("home-picked-box")).to_be_visible()
    tid("home-save").click(); expect(tid("home-list-error")).to_have_text("Wybierz listę.")
    q.check(tid("home-list").evaluate("e => e === document.activeElement"), f"{name}: bez listy zapis wskazuje brakujące pole")
    options = tid("home-list").locator("option").all_inner_texts()
    q.check(any("Klasyka parkietu" in x for x in options) and not any("Na imprezę" in x for x in options), f"{name}: do wyboru tylko własne listy {options}")
    tid("home-list").select_option("12"); tid("home-title").fill("Hity tygodnia")
    tid("home-save").click(); expect(tid("home-unsaved")).to_have_text("")
    q.go(page, "/?mock=1#/", 900)
    shelf = tid("browse-picked")
    q.check(shelf.locator("h2").inner_text() == "Hity tygodnia" and q.tid(shelf, "product-card").count() == 4 and shelf.locator(".section-head a").get_attribute("href") == "#/shared/mock-public",
            f"{name}: półka ma utwory z listy i odnośnik do niej")
    _look(page, q, name, "glowna", False)


def _notice(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _open(page, q)
    q.check("nie ma żadnego" in tid("notice-state").inner_text() and not tid("notice-delete").is_visible() and not tid("notice-label").is_visible(), f"{name}: pusty formularz ogłoszenia")
    tid("notice-save").click(); expect(tid("notice-text-error")).to_contain_text("Wpisz treść")
    tid("notice-text").fill(EVIL); tid("notice-url").fill("javascript:alert(1)"); tid("notice-save").click()
    expect(tid("notice-url-error")).to_contain_text("https://")
    tid("notice-url").fill("#/lists"); tid("notice-label").fill("Zobacz listy"); tid("notice-until").fill("2020-01-01"); tid("notice-save").click()
    expect(tid("notice-until-error")).to_contain_text("minęła")
    tid("notice-until").fill((date.today() + timedelta(days=3)).isoformat()); tid("notice-important").check()
    q.check("<img" in tid("notice-preview").inner_text() and tid("notice-preview").locator("img").count() == 0, f"{name}: podgląd pokazuje treść jako tekst")
    tid("notice-save").click(); expect(tid("notice-state")).to_contain_text("jest widoczne")
    _look(page, q, name, "ogloszenie")
    q.go(page, "/?mock=1#/", 900)
    box = page.locator("#main [data-testid=notice]:not([data-testid=notice-preview] *)")  # sam pasek, bez podglądu w ustawieniach
    expect(box).to_be_visible()
    q.check("important" in box.get_attribute("class") and "do niedzieli" in box.inner_text(), f"{name}: ogłoszenie na stronie głównej")
    q.check(name != "telefon" or not page.evaluate("[...document.querySelectorAll('.shop-notice :is(a, button)')].filter(e => { const r = e.getBoundingClientRect(); return r.height < 43.5 || r.width < 43.5; }).length"), f"{name}: pola dotyku co najmniej 44 px")
    _look(page, q, name, "pasek", False)
    tid("notice-link").click(); page.wait_for_timeout(500)
    q.check(page.url.endswith("#/lists") and box.is_visible(), f"{name}: przycisk prowadzi do wybranej strony, pasek zostaje")
    q.go(page, "/?mock=1#/settings/konto", 600); q.check(not box.is_visible(), f"{name}: w ustawieniach paska nie ma")
    q.go(page, "/?mock=1#/t/5", 700); tid("notice-close").click(); page.wait_for_timeout(200)
    q.check(box.count() == 0 and page.evaluate("document.activeElement.id") == "main", f"{name}: zamknięcie chowa pasek, fokus przechodzi na treść")
    page.reload(wait_until="networkidle"); page.wait_for_timeout(500)
    q.check(box.count() == 0, f"{name}: zamknięte nie wraca po odświeżeniu")
    _open(page, q); q.check(tid("notice-text").input_value() == EVIL and tid("notice-until").input_value() != "", f"{name}: formularz otwarty ponownie ma zapisane ogłoszenie")
    tid("notice-text").fill("Nowa treść"); tid("notice-save").click(); expect(tid("toast").last).to_contain_text("Zapisano ogłoszenie")
    q.go(page, "/?mock=1#/", 700); expect(box).to_contain_text("Nowa treść"); q.check(True, f"{name}: po zmianie treści pasek wraca")


def _audience(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _open(page, q); tid("notice-audience").select_option("guests"); tid("notice-save").click(); expect(tid("toast").last).to_contain_text("Zapisano ogłoszenie")
    q.go(page, "/?mock=1#/", 700)
    expect(tid("notice")).to_have_count(0); page.wait_for_timeout(700)
    q.check(tid("notice").count() == 0, f"{name}: zalogowany nie widzi ogłoszenia dla gości")
    page.evaluate("async () => { const { session } = await import(new URL('session.js', document.querySelector('script[type=module]').src).href); await session.logout(); }")
    expect(tid("notice")).to_contain_text("Nowa treść"); q.check(True, f"{name}: po wylogowaniu pojawia się od razu")
    page.evaluate(CALL, ["POST", "/api/auth/login", {"email": "admin@example.com", "password": "admin"}]); page.reload(wait_until="networkidle")
    _open(page, q); tid("notice-delete").click(); tid("confirm-yes").click(); expect(tid("notice-state")).to_contain_text("nie ma żadnego")
    q.check(tid("notice-text").input_value() == "", f"{name}: usunięte ogłoszenie czyści formularz")


def _errors(page, q, name):
    q.go(page, "/?mock=1&fail=api/home#/", 900)
    got = page.evaluate(ORDER)
    q.check(got[:2] == ["featured", "new"], f"{name}: gdy układu nie da się wczytać, zostaje domyślny {got}")
