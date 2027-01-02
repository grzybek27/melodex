"""Podział na głosy, pełny utwór z linku, dzielenie konta i dziennik zmian na atrapie."""
from playwright.sync_api import expect

from qa_limits import ADMIN, OLA, _as, _look


def care(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1&sharing=1#/", 300)
    _as(page, q, ADMIN, "#/t/5")
    for step in (_duet, _links, _listener, _switch, _sharing, _journal):
        step(page, q, name)
    ctx.close()


def _open(page, q, route, wait=500):
    q.go(page, f"/?mock=1&sharing=1#/{route}", 100); page.reload(wait_until="networkidle"); page.wait_for_timeout(wait)


def _quiet(page):
    page.locator("#toasts").evaluate("e => e.replaceChildren()")


def _duet(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    def ready(label):
        """Atrapa zapomina rozdzielony utwór po odświeżeniu strony."""
        _open(page, q, "t/5")
        expect(page.locator("[data-testid=stems-order], [data-testid=duet-open]").first).to_be_visible(timeout=20000)
        if tid("stems-order").count():
            tid("stems-order").click()
        expect(tid("duet-open")).to_have_text(label, timeout=30000)
    ready("Podziel na głosy")
    tid("duet-open").click(); expect(tid("duet-line")).to_have_count(4)
    q.check(tid("duet-save").is_disabled(), f"{name}: pustego podziału nie ma po co zapisywać")
    tid("duet-name-1").fill("Ola"); tid("duet-turns").click()
    q.check(tid("duet-line").locator("b").all_inner_texts() == ["Ola", "Osoba 2"] * 2, f"{name}: na zmianę co wers")
    tid("duet-brush-3").click(); tid("duet-line").nth(3).click()
    tid("duet-brush-0").click(); tid("duet-line").nth(2).click()
    tid("duet-name-2").fill("Tomek")
    q.check(tid("duet-line").locator("b").all_inner_texts() == ["Ola", "Tomek", "", "Razem"], f"{name}: pojedyncze wersy {tid('duet-line').locator('b').all_inner_texts()}")
    q.check("bez podpisu: 1" in tid("duet-count").inner_text() and "Śpiewa: Tomek" in tid("duet-line").nth(1).get_attribute("aria-label"), f"{name}: liczby i opis dla czytnika ekranu")
    _look(page, q, name, "podział na głosy", "podzial", "[data-testid=duet]")
    tid("duet-save").click(); expect(tid("duet")).to_have_count(0); expect(tid("duet-open")).to_have_text("Zmień podział na głosy"); _quiet(page)
    def sung():
        tid("karaoke-open").click(); expect(page.locator(".kar-line")).to_have_count(4)
        q.check(page.locator(".kar-who").all_inner_texts() == ["Ola", "Tomek", "Razem"], f"{name}: karaoke podpisuje, kto śpiewa {page.locator('.kar-who').all_inner_texts()}")
        seen = page.evaluate("[...document.querySelectorAll('.kar-line')].map(e => getComputedStyle(e).color)")
        q.check(len(set(seen)) == 4, f"{name}: każdy głos ma swój kolor")
        page.wait_for_timeout(900); page.screenshot(path=q.OUT / f"care-karaoke-{name}.png"); page.keyboard.press("Escape")
    sung()
    ready("Zmień podział na głosy"); sung()
    lines = page.evaluate("async () => { const { accounts } = await import(new URL('accounts-api.js', document.querySelector('script[type=module]').src).href); return accounts.tvLines(5); }")
    q.check(lines["duet"]["parts"] == [1, 2, 0, 3], f"{name}: telewizor dostaje ten sam podział")
    tid("duet-open").click(); tid("duet-delete").click(); expect(tid("duet-open")).to_have_text("Podziel na głosy")


def _links(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _quiet(page); tid("track-link-open").click(); expect(tid("track-link-row")).to_have_count(1)
    tid("track-link-plays").fill("0"); tid("track-link-make").click(); expect(tid("track-link-plays-error")).to_contain_text("od 1 do 1000")
    tid("track-link-plays").fill("1"); tid("track-link-note").fill("Pan Jan"); tid("track-link-make").click()
    expect(tid("track-link-new-url")).to_have_value(__import__("re").compile("#/pelny/nowy")); expect(tid("track-link-row")).to_have_count(2)
    q.check("odsłuchy: 0 z 1" in tid("track-link-row").first.inner_text() and "Pan Jan" in tid("track-link-row").first.inner_text(), f"{name}: {tid('track-link-row').first.inner_text()!r}")
    _look(page, q, name, "okno linku", "link", "[data-testid=track-link]")
    page.evaluate("v => { window.__link = v }", tid("track-link-new-url").input_value()); page._full = tid("track-link-new-url").input_value().split("#/")[1]
    page.keyboard.press("Escape"); expect(tid("track-link-open")).to_be_focused()


def _sound(page):
    return page.evaluate("() => { const a = window.__qaAudio; return a && { t: a.currentTime, paused: a.paused } }")


def _listener(page, q, name):
    """Gość z linkiem: jeden odsłuch, odświeżenie go nie zużywa, a nieważny link mówi dlaczego."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate("async () => { const { session } = await import(new URL('session.js', document.querySelector('script[type=module]').src).href); await session.logout(); }")
    _open(page, q, page._full)
    expect(tid("full-title")).to_be_visible(); q.check("Zostało jeszcze: 1 odsłuch" in tid("full-left").inner_text(), f"{name}: {tid('full-left').inner_text()}")
    _look(page, q, name, "strona z linku", "pelny", "[data-testid=full-track]")
    tid("full-play").click(); expect(tid("full-play")).to_have_attribute("aria-label", "Wstrzymaj"); page.wait_for_timeout(1200)
    q.check("To ostatni odsłuch" in tid("full-left").inner_text() and not tid("full-time").inner_text().startswith("0:00"), f"{name}: gra ({tid('full-time').inner_text()})")
    tid("full-seek").evaluate("e => { e.value = '0.5'; e.dispatchEvent(new Event('input')); e.dispatchEvent(new Event('change')); }"); page.wait_for_timeout(400)
    q.check(not tid("full-time").inner_text().startswith("0:0"), f"{name}: przewijanie ({tid('full-time').inner_text()})")
    tid("full-play").click(); expect(tid("full-play")).to_have_attribute("aria-label", "Odtwórz")
    page.reload(wait_until="networkidle"); q.check(tid("full-play").is_enabled(), f"{name}: odświeżenie strony nie zabiera odsłuchu")
    tid("full-play").click(); expect(tid("full-play")).to_have_attribute("aria-label", "Wstrzymaj"); q.check(tid("full-error").inner_text() == "", f"{name}: po odświeżeniu gra dalej")
    page.evaluate("sessionStorage.removeItem(Object.keys(sessionStorage).find(k => k.startsWith('full:')))"); page.reload(wait_until="networkidle")
    expect(tid("full-left")).to_contain_text("są już wykorzystane"); q.check(tid("full-play").is_disabled(), f"{name}: zużytego linku nie da się odtworzyć")
    for token, why in (("dawny", "Termin tego linku minął"), ("nie-ma", "już nie działa")):
        _open(page, q, f"pelny/{token}", 200); expect(tid("empty-state")).to_contain_text(why)
    q.check(q.overflow(page) <= 1, f"{name}: wyjaśnienie mieści się")


def _switch(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, "#/settings/klienci"); _open(page, q, "settings/klienci")
    expect(tid("track-link-row")).to_have_count(4); q.check("<b>Radio</b>" in tid("track-links-list").inner_text(), f"{name}: opis linku to zwykły tekst")
    _look(page, q, name, "karta linków", "linki", "[data-testid=settings-track-links]")
    tid("track-links-clear").click(); expect(tid("track-link-row")).to_have_count(1)
    tid("track-links-on").uncheck(); expect(page.locator(".toast").last).to_contain_text("Zapisano")
    _open(page, q, "pelny/wazny", 200); expect(tid("empty-state")).to_contain_text("już nie działa")
    _open(page, q, "t/5"); tid("track-link-open").click(); expect(tid("track-link-off")).to_be_visible(); q.check(not tid("track-link-form").is_visible(), f"{name}: wyłączone linki: okno mówi o tym")
    page.keyboard.press("Escape")


def _sharing(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _open(page, q, "settings"); expect(tid("todo-sharing")).to_be_visible()
    q.tid(tid("todo-sharing"), "todo-open").click(); expect(tid("sharing-list")).to_be_focused()
    n = tid("sharing-row").count(); q.check(n >= 1 and "Naraz 6 urządzeń z 4 miejsc" in tid("sharing-row").first.inner_text(), f"{name}: {tid('sharing-row').first.inner_text()!r}")
    _look(page, q, name, "dzielenie konta", "dzielenie", "[data-testid=settings-sharing]")
    tid("sharing-open").first.click(); expect(tid("user-dialog")).to_be_visible(); page.keyboard.press("Escape"); expect(tid("user-dialog")).to_have_count(0)
    page.wait_for_timeout(300); tid("sharing-limit").fill("25"); tid("sharing-limit").press("Tab"); expect(tid("sharing-limit-error")).to_contain_text("od 1 do 20")
    tid("sharing-limit").fill("10"); tid("sharing-limit").press("Tab"); expect(tid("sharing-empty")).to_contain_text("nie wygląda na dzielone")
    tid("sharing-limit").fill("3"); tid("sharing-limit").press("Tab"); expect(tid("sharing-row")).to_have_count(n); _quiet(page)
    tid("sharing-fine").first.click(); expect(tid("sharing-row")).to_have_count(n - 1)
    tid("sharing-on").uncheck(); expect(tid("sharing-empty")).to_contain_text("wyłączone"); q.check(tid("sharing-limit").is_disabled(), f"{name}: bez ostrzeżeń limit jest nieaktywny")


def _journal(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _open(page, q, "settings/system"); expect(tid("journal-row")).to_have_count(20)
    text = tid("journal").inner_text()
    q.check("Poprawiono opis: Nocny Zespół – Świt, tytuł, gatunek" in text and "Kasia (pomocnik)" in text and "<i>Regulamin</i>" in text, f"{name}: wpisy czytelne: {text[:120]!r}")
    _look(page, q, name, "dziennik", "dziennik", "[data-testid=settings-journal]")
    tid("journal-more").click(); expect(tid("journal-more")).to_be_hidden(); q.check(tid("journal-row").count() > 20, f"{name}: starsze wpisy")
    tid("journal-area").select_option("service"); expect(tid("journal-count")).to_have_text("1 wpis")
    tid("journal-area").select_option(""); tid("journal-actor").select_option("Kasia"); expect(tid("journal-count")).not_to_have_text("1 wpis")
    q.check(all("Kasia" in x for x in tid("journal-row").all_inner_texts()), f"{name}: filtr osoby")
    tid("journal-actor").select_option(""); tid("journal-search").fill("swit nocny"); expect(tid("journal-row")).to_have_count(1)
    tid("journal-search").fill("nie ma"); expect(tid("journal-count")).to_contain_text("Nic nie pasuje"); tid("journal-search").fill("")
    tid("journal-on").uncheck(); expect(tid("journal-row").first).to_contain_text("wyłączono")
