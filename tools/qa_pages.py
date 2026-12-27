"""Własne podstrony na atrapie: szablony tytułów, edytor z podglądem, bezpieczna treść, szkic, stopka, zakładanie konta, włącznik. Komputer i telefon."""
from playwright.sync_api import expect

from qa_requests import CALL
from qa_theme import CONTRAST

expect.set_options(timeout=20000)  # kontener testowy bywa zajęty

BODY = """## Zasady <script>alert(1)</script>

Pierwszy akapit z **ważnym słowem**.
Druga linia i <img src=x onerror=alert(1)>

- jeden
- dwa z [linkiem](https://example.com/a?b=1)

3. trzy
4. cztery

### Kontakt
[E-mail](mailto:sklep@example.com), [nowości](#/c/new), [zły](javascript:alert(1)), [dane](data:text/html,x), [//](//example.com)"""
SHAPE = """(sel) => { const b = document.querySelector(sel); return { tags: [...b.children].map(e => e.tagName).join(' '), text: b.textContent,
    links: [...b.querySelectorAll('a')].map(a => a.getAttribute('href')), rel: b.querySelector('a[target=_blank]')?.rel, bad: b.querySelectorAll('img, script, iframe, [onerror]').length, start: b.querySelector('ol')?.start, strong: b.querySelector('strong')?.textContent }; }"""
FOOT = """() => { const f = document.getElementById('shop-foot').getBoundingClientRect(), m = document.getElementById('main'); m.scrollTop = m.scrollHeight; const g = document.getElementById('shop-foot').getBoundingClientRect(), n = document.querySelector('.sidebar').getBoundingClientRect();
    const a = document.querySelector('#shop-foot a'), r = a.getBoundingClientRect(), hit = document.elementFromPoint(r.left + 5, r.top + r.height / 2); return { bottom: g.bottom, nav: n.top, side: n.left, inside: hit === a, h: r.height }; }"""


def _ready(page):
    """Czeka, aż widok się wczyta: na zajętym kontenerze stała przerwa nie wystarcza."""
    page.wait_for_function("() => document.querySelector('#view')?.children.length && ![...document.querySelectorAll('#view [role=status]')].some(e => e.offsetParent && /^(Ładowanie|Wczytywanie)…$/.test(e.textContent.trim()))")


def _go(page, q, route, wait=500):
    q.go(page, route, wait); _ready(page); page.wait_for_timeout(200)


def _reload(page):
    page.reload(wait_until="networkidle"); _ready(page)


def pages(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page); page.set_default_timeout(60000)
    name = "telefon" if mobile else "komputer"
    q.mock_as(page, "admin")
    for step in (_templates, _write, _reader, _signup, _several, _switch, _delete):
        step(page, q, name)
    ctx.close()


def _look(page, q, name, shot):
    page.mouse.move(1, 1); page.wait_for_timeout(500)
    page.screenshot(path=q.OUT / f"pages-{name}-{shot}.png")
    got = page.evaluate(CONTRAST, False)
    q.check(got["n"] > 3 and not got["bad"] and q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {shot}: kontrast, bez przewijania w bok, kontrolki mają nazwy {got['bad'][:4]} {q.unnamed(page)[:3]}")


def _settings(page, q):
    _go(page, q, "/?mock=1#/settings/sklep", 800); expect(q.tid(page, "page-new")).to_be_visible()


def _templates(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _go(page, q, "/?mock=1#/", 700)
    q.check(not page.locator("#shop-foot").is_visible(), f"{name}: bez podstron nie ma stopki")
    _settings(page, q)
    q.check(tid("pages-empty").is_visible() and tid("page-template").all_inner_texts() == ["Regulamin", "Polityka prywatności", "Kontakt", "O nas"], f"{name}: cztery gotowe tytuły")
    tid("page-template").nth(1).click()
    q.check((tid("page-title").input_value(), tid("page-slug").input_value(), tid("page-text").input_value()) == ("Polityka prywatności", "polityka-prywatnosci", "") and not tid("page-visible").is_checked() and tid("page-signup").is_checked(),
            f"{name}: szablon to sam tytuł i adres, treść jest pusta, strona zaczyna jako szkic")
    tid("page-cancel").click(); expect(tid("page-new")).to_be_focused()
    tid("page-new").click(); tid("page-title").fill("Żółty  „Regulamin” (2026)")
    q.check(tid("page-slug").input_value() == "zolty-regulamin-2026", f"{name}: adres powstaje z tytułu")
    tid("page-cancel").click(); expect(tid("confirm-dialog")).to_be_visible(); page.keyboard.press("Escape")
    q.check(tid("page-title").input_value() != "", f"{name}: niezapisana treść nie przepada bez pytania")
    tid("page-cancel").click(); tid("confirm-yes").click(); expect(tid("page-new")).to_be_visible()


def _write(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("page-template").first.click(); tid("page-visible").check(); tid("page-save").click()
    expect(tid("page-text-error")).to_contain_text("Napisz treść"); tid("page-slug").fill("O nas!"); tid("page-save").click(); expect(tid("page-slug-error")).to_contain_text("małych liter")
    tid("page-slug").fill("regulamin")
    box = tid("page-text")
    box.fill("pierwszy\ndrugi"); box.evaluate("e => e.setSelectionRange(0, e.value.length)"); tid("page-list").click()
    q.check(box.input_value() == "- pierwszy\n- drugi" and tid("page-preview").locator("li").count() == 2, f"{name}: przycisk „Lista” działa na zaznaczonych wierszach")
    box.fill("słowo"); box.evaluate("e => e.setSelectionRange(0, 5)"); tid("page-bold").click()
    q.check(box.input_value() == "**słowo**" and box.evaluate("e => e.value.slice(e.selectionStart, e.selectionEnd)") == "słowo", f"{name}: „Pogrubienie” zostawia zaznaczony tekst")
    box.fill("x"); box.evaluate("e => e.setSelectionRange(0, 1)"); tid("page-link").click(); page.keyboard.type("example.com")
    q.check(box.input_value() == "[x](https://example.com)", f"{name}: „Link” ustawia kursor w miejscu adresu {box.input_value()}")
    box.fill("Tytuł"); tid("page-heading").click(); q.check(box.input_value() == "## Tytuł", f"{name}: „Nagłówek”")
    box.fill(BODY)
    got = page.evaluate(SHAPE, "[data-testid=page-preview]")
    q.check(got["tags"] == "H2 P UL OL H3 P" and got["bad"] == 0 and got["start"] == 3 and got["strong"] == "ważnym słowem" and "<script>alert(1)</script>" in got["text"] and "<img src=x" in got["text"], f"{name}: podgląd buduje elementy, a HTML zostaje tekstem {got}")
    q.check(got["links"] == ["https://example.com/a?b=1", "mailto:sklep@example.com", "#/c/new"] and "noopener" in got["rel"] and "[zły](javascript:alert(1))" in got["text"], f"{name}: linki tylko http(s), mailto i strony sklepu {got['links']}")
    tid("page-form").scroll_into_view_if_needed(); _look(page, q, name, "edytor")
    tid("page-visible").uncheck(); tid("page-save").click(); expect(tid("toast").last).to_contain_text("Zapisano szkic")
    q.check("Szkic" in tid("page-row").inner_text() and not page.locator("#shop-foot").is_visible(), f"{name}: szkic nie trafia do stopki")
    tid("page-open").click(); expect(tid("page-hidden")).to_contain_text("szkic")
    page.go_back(); expect(tid("page-edit")).to_be_visible(); tid("page-edit").click(); tid("page-visible").check(); tid("page-save").click(); expect(tid("toast").last).to_contain_text("Zapisano stronę")
    expect(tid("foot-link")).to_have_text("Regulamin"); q.check(True, f"{name}: po zapisie link jest w stopce od razu")


def _reader(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate(CALL, ["POST", "/api/auth/logout", None])
    for route in ("#/", "#/t/5", "#/artists", "#/login"):
        _go(page, q, f"/?mock=1{route}", 800)
        got = page.evaluate(FOOT)
        edge = got["nav"] if name == "telefon" else page.viewport_size["height"]
        q.check(got["inside"] and got["bottom"] <= edge + 1 and (name != "telefon" or got["h"] >= 43.5), f"{name}: {route}: stopka na dole strony, nic jej nie zasłania {got}")
    _go(page, q, "/?mock=1#/", 800); page.evaluate(FOOT); _look(page, q, name, "stopka")
    tid("foot-link").click(); expect(tid("text-page")).to_be_visible(); page.wait_for_timeout(300)
    got = page.evaluate(SHAPE, "[data-testid=page-body]")
    q.check(page.url.endswith("#/strona/regulamin") and got["bad"] == 0 and got["tags"] == "H2 P UL OL H3 P" and page.title().startswith("Regulamin") and tid("page-hidden").count() == 0 and page.evaluate("document.getElementById('main').scrollTop") == 0,
            f"{name}: gość czyta stronę od góry {page.title()}")
    _look(page, q, name, "strona")
    _go(page, q, "/?mock=1#/strona/nie-ma", 600); q.check("Nie ma takiej strony" in page.locator("#view").inner_text(), f"{name}: zły adres → komunikat")


def _signup(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _go(page, q, "/?mock=1#/register", 800)
    a = tid("register-pages").locator("a")
    q.check(a.count() == 1 and a.get_attribute("href") == "#/strona/regulamin" and a.get_attribute("target") == "_blank", f"{name}: regulamin przy zakładaniu konta, w nowej karcie")
    _look(page, q, name, "konto")
    page.evaluate(CALL, ["POST", "/api/auth/login", {"email": "admin@example.com", "password": "admin"}]); _reload(page)


def _several(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _settings(page, q)
    q.check(tid("page-template").count() == 3, f"{name}: użyty tytuł znika z podpowiedzi")
    tid("page-template").nth(1).click(); tid("page-slug").fill("regulamin"); tid("page-text").fill("Napisz do nas."); tid("page-visible").check(); tid("page-save").click()
    expect(tid("page-slug-error")).to_contain_text("ma już inna strona"); tid("page-slug").fill("kontakt"); tid("page-save").click()
    expect(tid("page-row")).to_have_count(2)
    tid("page-row").nth(1).locator("[data-testid=row-handle]").press("ArrowUp"); page.wait_for_timeout(700)
    q.check(tid("foot-link").all_inner_texts() == ["Kontakt", "Regulamin"], f"{name}: kolejność w stopce jak na liście")
    tid("settings-pages").scroll_into_view_if_needed(); _look(page, q, name, "ustawienia")
    q.check("null" not in tid("settings-pages").inner_text(), f"{name}: w wierszach ustawień nie ma śmieci w rodzaju null")
    tid("page-edit").first.click(); tid("page-footer").uncheck(); tid("page-save").click(); expect(tid("foot-link")).to_have_count(1)
    _go(page, q, "/?mock=1#/strona/kontakt", 600); q.check("Napisz do nas." in tid("page-body").inner_text(), f"{name}: strona bez linku w stopce działa pod swoim adresem")


def _switch(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _settings(page, q); tid("pages-on").uncheck(); expect(tid("toast").last).to_contain_text("wyłączone")
    expect(page.locator("#shop-foot")).to_be_hidden()
    q.check(tid("page-row").count() == 2, f"{name}: po wyłączeniu stopka znika, a strony zostają w ustawieniach")
    page.evaluate(CALL, ["POST", "/api/auth/logout", None]); _go(page, q, "/?mock=1#/strona/kontakt", 700)
    _reload(page); page.wait_for_timeout(500)
    q.check("Nie ma takiej strony" in page.locator("#view").inner_text(), f"{name}: wyłączonej strony klient nie otworzy")
    page.evaluate(CALL, ["POST", "/api/auth/login", {"email": "admin@example.com", "password": "admin"}]); _reload(page)
    _settings(page, q); tid("pages-on").check(); expect(tid("foot-link")).to_have_count(1)


def _delete(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("page-edit").nth(1).click(); tid("page-delete").click(); tid("confirm-yes").click(); expect(tid("page-row")).to_have_count(1)
    expect(page.locator("#shop-foot")).to_be_hidden(); q.check(True, f"{name}: usunięta strona znika ze stopki")
