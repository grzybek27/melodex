"""Czego szukają klienci na atrapie: co strona zgłasza podczas pisania, karta administratora, włącznik, usuwanie i przejście do zgłoszeń."""
from playwright.sync_api import expect

from qa_limits import ADMIN, OLA, _as, _look
from qa_requests import CALL

CARD = "[data-testid=settings-missing]"
SPY = """async () => { const { api } = await import(new URL('api.js', document.querySelector('script[type=module]').src).href);
    const was = api.reportMissing; window.__sent = []; api.reportMissing = (q) => { window.__sent.push(q); return was(q); }; }"""


def missing(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    for step in (_typing, _card, _switch, _delete):
        step(page, q, name)
    ctx.close()


def _typing(page, q, name):
    _as(page, q, OLA, "#/")
    page.evaluate(SPY)
    sent = lambda: page.evaluate("window.__sent")  # noqa: E731
    box = page.locator("input[type=search]:visible").first
    if not box.count():
        q.go(page, "/?mock=1#/?q=a", 400); page.evaluate(SPY); box = page.locator("input[type=search]:visible").first
    box.fill(""); box.press_sequentially("qwerty nocny ekspres", delay=70)
    expect(page.locator("main")).to_contain_text("Nic nie znaleziono")
    page.wait_for_timeout(700)
    q.check(sent() == [], f"{name}: podczas pisania nic nie wychodzi {sent()}")
    page.wait_for_timeout(2000)
    q.check(sent() == ["qwerty nocny ekspres"], f"{name}: po przerwie jedna skończona fraza {sent()}")
    box.fill("a"); page.wait_for_timeout(2700)
    box.fill("qwerty nocny ekspres"); page.wait_for_timeout(2700)
    q.check(len(sent()) == 1, f"{name}: fraza z wynikami i powtórka nie są zgłaszane {sent()}")
    box.fill("zagubiona fraza xyz"); page.wait_for_timeout(600)
    page.evaluate("location.hash = '#/artists'"); page.wait_for_timeout(2500)
    q.check(len(sent()) == 1, f"{name}: wyjście z wyników anuluje zgłoszenie {sent()}")


def _settings(page, q):
    _as(page, q, ADMIN, "#/settings/statystyki")
    q.tid(page, "settings-missing").scroll_into_view_if_needed()
    expect(q.tid(page, "missing-row").first).to_be_visible()


def _card(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _settings(page, q)
    rows = tid("missing-row"); expect(rows).to_have_count(6)
    expect(rows.first).to_contain_text("bohemian rhapsody"); expect(rows.first).to_contain_text("6 razy, ostatnio")
    q.check("qwerty nocny ekspres" in tid("missing-list").inner_text() and "Nigdy nie wiadomo, kto szukał" in tid("settings-missing").inner_text(), f"{name}: fraza klienta na liście, opis mówi o prywatności")
    here = rows.filter(has_text="latarnie"); expect(q.tid(here, "missing-found")).to_contain_text("Teraz ta fraza znajduje")
    q.check(q.tid(here, "missing-request").count() == 0 and q.tid(here, "missing-open").get_attribute("href") == "#/?q=latarnie", f"{name}: fraza, która już coś znajduje, prowadzi do wyników")
    _look(page, q, name, "czego szukają klienci", "missing-1-karta", CARD)
    tid("missing-period-90").click(); expect(rows).to_have_count(7); expect(rows.nth(1)).to_contain_text("stary hit z wakacji")
    tid("missing-period-30").click(); expect(rows).to_have_count(6)
    q.tid(rows.filter(has_text="zenek"), "missing-request").click()
    expect(tid("request-title")).to_have_value("przez twe oczy"); expect(tid("request-artist")).to_have_value("zenek martyniuk")
    tid("request-send").click(); expect(page.locator(".toast").last).to_contain_text("Zgłoszono")


def _switch(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("missing-enabled").uncheck(); expect(page.locator(".toast").last).to_contain_text("wyłączone")
    page.evaluate(CALL, OLA)
    page.evaluate(CALL, ["POST", "/api/search/missing", {"q": "nie zapisuj tego"}])
    has = "async () => { const { mockFetch } = await import(new URL('mock.js', document.querySelector('script[type=module]').src).href); return (await (await mockFetch('/api/auth/me')).json()).features.includes('missing-searches'); }"
    q.check(page.evaluate(has) is False, f"{name}: po wyłączeniu strona klienta nie zgłasza")
    _settings(page, q)
    q.check("nie zapisuj" not in tid("missing-list").inner_text() and tid("missing-row").count() == 6 and not tid("missing-enabled").is_checked(), f"{name}: wyłączone nic nie dopisuje i nic nie kasuje")
    tid("missing-enabled").check(); expect(tid("missing-enabled")).to_be_enabled()
    q.check(page.evaluate(has) is False, f"{name}: administrator nie zgłasza swoich wyszukiwań")


def _delete(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    rows = tid("missing-row")
    q.tid(rows.first, "missing-delete").focus(); page.keyboard.press("Enter")
    expect(rows).to_have_count(5); expect(tid("missing-list")).not_to_contain_text("bohemian")
    q.check(page.evaluate("document.activeElement.dataset.testid") == "missing-delete", f"{name}: po usunięciu fokus na następnej frazie")
    tid("missing-clear").click(); expect(tid("confirm-dialog")).to_contain_text("z całego czasu"); tid("confirm-yes").click()
    expect(rows).to_have_count(0); expect(tid("missing-count")).to_contain_text("każde wyszukiwanie coś znalazło"); expect(tid("missing-clear")).to_be_hidden()
