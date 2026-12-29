"""Pulpit w Ustawieniach (atrapa): sprawy, kafle, przejście do ustawienia, odświeżanie bez utraty fokusu."""
from playwright.sync_api import expect

PAGE = "/?mock=1{}#/settings"
CALL = """async ([method, path, body]) => { const { mockFetch } = await import(new URL('mock.js', document.querySelector('script[type=module]').src).href);
    const r = await mockFetch(path, { method, body: JSON.stringify(body) }); if (!r.ok) throw new Error(path + ': ' + r.status); }"""
REFRESH = "document.dispatchEvent(new Event('visibilitychange'))"
KINDS = {"folders": "add-folder", "scan_errors": "scan-now", "scan": "scan-now", "update": "update-log-toggle", "update_stems": "update-log-toggle",
         "queue": "queue-retry-all", "processing": "prepare-now", "access": "access-requests", "ending": "ending-list", "support": "support-threads", "requests": "requests-search", "reports": "reports-count", "visibility": "visibility-count", "comments": "comments-enabled", "mail": "mail-host"}


def dashboard(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.mock_as(page, "admin")
    for step in (_open, _look, _links, _refresh, _empty, _broken):
        step(page, q, name)
    ctx.close()


def _load(page, q, extra=""):
    q.go(page, PAGE.format(extra), 300)
    page.reload(wait_until="networkidle")  # sam znak # w adresie nie wczytuje atrapy od nowa
    expect(q.tid(page, "dash-tiles")).to_be_visible()


def _open(page, q, name):
    _load(page, q)
    q.check(q.tid(page, "settings-cat-pulpit").get_attribute("aria-current") == "page" and not q.tid(page, "settings-library").is_visible(), f"{name}: #/settings otwiera pulpit")
    kinds = [k for k in KINDS if q.tid(page, f"todo-{k}").count()]
    q.check(kinds == ["queue", "requests", "reports", "comments", "mail"], f"{name}: tylko sprawy, które wymagają działania {kinds}")
    expect(q.tid(page, "todo-requests")).to_contain_text("nowe zgłoszenia utworów do rozpatrzenia")
    expect(q.tid(page, "dash-count")).to_contain_text("5 spraw wymaga działania")
    expect(q.tid(page, "dash-accounts")).to_contain_text("Nowe w ostatnich 7 dniach: 1")
    expect(q.tid(page, "dash-queue")).to_contain_text("Czeka: 12")
    q.tid(page, "dash-accounts").click(); expect(q.tid(page, "settings-panel-uzytkownicy")).to_be_visible()
    page.go_back(); expect(q.tid(page, "settings-dashboard")).to_be_visible()


def _look(page, q, name):
    _load(page, q, "&todo=all&server=problems")
    for width in ((390, 320) if name == "telefon" else (1440, 1000)):
        page.set_viewport_size({"width": width, "height": 844}); page.wait_for_timeout(200)
        q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}, {width} px: bez przewijania w bok, kontrolki mają nazwy {q.unnamed(page)[:3]}")
        page.screenshot(path=q.OUT / f"pulpit-{name}-{width}.png", full_page=True)
    if name == "telefon":
        small = page.evaluate("""() => [...document.querySelectorAll('[data-testid=settings-dashboard] a, .set-cat')].filter(e => e.getBoundingClientRect().height < 44).map(e => e.dataset.testid)""")
        q.check(not small, f"telefon: cele dotyku ≥ 44 px {small[:4]}")
    page.set_viewport_size({"width": 390, "height": 844} if name == "telefon" else {"width": 1440, "height": 900})


def _links(page, q, name):
    wrong = []
    for kind, target in KINDS.items():
        _load(page, q, "&todo=all")
        q.tid(q.tid(page, f"todo-{kind}"), "todo-open").press("Enter")
        try:
            page.wait_for_function("t => document.activeElement.dataset.testid === t", arg=target, timeout=6000)
        except Exception:  # noqa: BLE001
            wrong.append(f"{kind} → {page.evaluate('document.activeElement.outerHTML.slice(0, 80)')}")
    q.check(not wrong, f"{name}: każda sprawa prowadzi klawiaturą do właściwego pola {wrong}")


def _refresh(page, q, name):
    _load(page, q)
    link = q.tid(q.tid(page, "todo-comments"), "todo-open")
    link.focus()
    page.evaluate("window.__tile = document.querySelector('[data-testid=dash-library]')")
    page.evaluate(REFRESH); page.wait_for_timeout(900)
    q.check(page.evaluate("window.__tile.isConnected") and link.evaluate("e => e === document.activeElement"), f"{name}: odświeżenie bez zmian niczego nie przerysowuje")
    page.evaluate(CALL, ["PATCH", "/api/requests/801", {"status": "talks"}])
    page.evaluate(CALL, ["PATCH", "/api/requests/804", {"status": "talks"}])
    page.evaluate(REFRESH); expect(q.tid(page, "todo-requests")).to_have_count(0)
    q.check(link.evaluate("e => e === document.activeElement"), f"{name}: załatwiona sprawa znika, a fokus zostaje")
    asked = """async (ms) => { const { api } = await import(new URL('api.js', document.querySelector('script[type=module]').src).href);
        const was = api.dashboard; let n = 0; api.dashboard = (...a) => { n++; return was(...a); }; await new Promise((r) => setTimeout(r, ms)); api.dashboard = was; return n; }"""
    q.check(page.evaluate(asked, 11500) == 1, f"{name}: odświeżanie co 10 s")
    q.cat(page, "statystyki")
    q.check(page.evaluate(asked, 11500) == 0, f"{name}: ukryty pulpit nie pyta serwera")


def _empty(page, q, name):
    _load(page, q, "&todo=none")
    expect(q.tid(page, "dash-count")).to_contain_text("Wszystko gotowe")
    q.check(not q.tid(page, "dash-todo").is_visible(), f"{name}: bez spraw nie ma listy")
    page.screenshot(path=q.OUT / f"pulpit-{name}-pusty.png")


def _broken(page, q, name):
    _load(page, q, "&todo=none&fail=stems/queue")
    expect(q.tid(page, "dash-queue")).to_contain_text("niedostępne")
    text = q.tid(page, "dash-count").inner_text()
    q.check("Wszystko gotowe" not in text and "kolejka separacji" in text and "niedostępne" not in q.tid(page, "dash-accounts").inner_text(), f"{name}: awaria jednego źródła: {text}")
    q.go(page, PAGE.format("&fail=dashboard"), 300); page.reload(wait_until="networkidle")
    expect(q.tid(page, "dash-stale")).to_contain_text("Nie udało się odświeżyć")
