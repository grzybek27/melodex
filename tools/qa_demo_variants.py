"""Inne wersje dema na atrapie: gość, zwykłe konto, konto z pełnym dostępem i ustawienia administratora."""
from playwright.sync_api import expect

from qa_requests import CALL

OLA = ["POST", "/api/auth/login", {"email": "ola@example.com", "password": "haslo-ola"}]
ADMIN = ["POST", "/api/auth/login", {"email": "admin@example.com", "password": "admin"}]


def demo_variants(browser, q, mobile=False):
    name = "telefon" if mobile else "komputer"
    for step in (_guest, _user, _limits, _full, _admin):
        ctx = q.new_ctx(browser, mobile)  # osobna sesja: atrapa pamięta ustawienia i konto
        page = ctx.new_page(); q.attach(page)
        step(page, q, name)
        ctx.close()


def _sign_in(page, q, who, *calls):
    q.go(page, "/?mock=1#/", 100)
    for call in (*calls, who):
        page.evaluate(CALL, call)
    page.reload(wait_until="networkidle")


def _row(page, version):
    return page.locator(f'[data-testid="version-row"][data-version="{version}"]')


def _look(page, q, name, what, shot, scope):
    for w in ((390, 320) if name == "telefon" else (1440,)):
        page.set_viewport_size({"width": w, "height": 844}); page.wait_for_timeout(150)
        q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {what}, {w}px: bez poziomego przewijania, przyciski mają nazwy {q.unnamed(page)}")
        if name == "telefon":
            small = page.evaluate("""(s) => [...document.querySelectorAll(`${s} button, ${s} select, ${s} .check-row`)].filter(e => e.getClientRects().length)
                .filter(e => { const r = e.getBoundingClientRect(); return r.height < 43.5 || r.width < 43.5; }).map(e => e.dataset.testid || e.textContent)""", scope)
            q.check(not small, f"telefon: {what}, {w}px: pola dotyku ≥ 44 px {small}")
        page.locator(scope).scroll_into_view_if_needed()
        page.screenshot(path=q.OUT / f"dema-{name}-{shot}-{w}.png")


PANEL = '[data-testid="demo-versions"]'


def _guest(page, q, name):
    q.go(page, "/?mock=1#/t/5", 700)
    q.check(q.tid(page, "product-page").count() == 1 and q.tid(page, "demo-versions").count() == 0, f"{name}: gość nie ma innych wersji dema")


def _user(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _sign_in(page, q, OLA)
    q.go(page, "/?mock=1#/t/5", 700)
    expect(tid("demo-versions")).to_be_visible()
    q.check(tid("pitch-panel").count() == 0 and tid("version-vocals").count() == 0, f"{name}: bez całych tonacji i bez samego wokalu")
    expect(tid("key-value")).to_have_text("a-moll (Am)")
    q.check(tid("version-apply").is_disabled(), f"{name}: bez wyboru nie ma czego przygotować")
    tid("version-key").select_option("2")
    tid("version-remember").click(); expect(page.locator("#toasts")).to_contain_text("Zapamiętano: h-moll")
    tid("version-apply").click()
    expect(tid("version-progress")).to_contain_text("h-moll (Bm) · +2 półtony")
    _look(page, q, name, "w kolejce", "1-kolejka", PANEL)
    expect(_row(page, "2~")).to_have_attribute("data-status", "ready")

    tid("version-instrumental").click(); tid("version-key").select_option("0")
    expect(tid("version-hint")).to_contain_text("jeszcze 10 utworów")
    tid("version-apply").click()
    expect(_row(page, "0~instrumental")).to_contain_text("Przygotowuję…")
    q.go(page, "/?mock=1#/artists", 200)  # wyjście ze strony nie przerywa zadania
    page.evaluate("location.hash = '#/t/5'")
    expect(_row(page, "0~instrumental")).to_have_count(1)
    expect(_row(page, "0~instrumental")).to_have_attribute("data-status", "ready")
    _row(page, "0~instrumental").locator("button").first.click(); page.wait_for_timeout(700)
    a = q.audio(page)
    q.check(a and not a["paused"] and not a["err"], f"{name}: instrumental gra {a}")
    q.check("instrumental" in page.locator("body").inner_text().lower() and tid("product-cta").count() == 0, f"{name}: bez pobierania")
    _look(page, q, name, "gotowe wersje", "2-gotowe", PANEL)

    page.set_viewport_size({"width": 390 if name == "telefon" else 1440, "height": 844})
    q.go(page, "/?mock=1#/t/2", 700)  # ten utwór zawsze się nie udaje
    tid("version-instrumental").click(); tid("version-apply").click()
    expect(tid("version-error")).to_be_visible()
    _look(page, q, name, "błąd", "3-blad", PANEL)
    tid("version-retry").click()
    expect(tid("version-progress")).to_be_visible(); expect(tid("version-error")).to_be_visible()
    q.check(True, f"{name}: „Spróbuj ponownie” zleca jeszcze raz")


def _limits(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _sign_in(page, q, OLA, ADMIN, ["PUT", "/api/settings/demo/variants", {"daily_instrumental": 1, "keys": "full", "vocals": True}])
    q.go(page, "/?mock=1#/t/5", 700)
    q.check(not tid("version-key").is_visible() and tid("version-vocals").is_visible(), f"{name}: panel pokazuje tylko to, co wolno temu kontu")
    tid("version-instrumental").click(); tid("version-apply").click(); expect(tid("version-progress")).to_be_visible()
    page.evaluate("location.hash = '#/t/6'"); page.wait_for_timeout(700)
    tid("version-instrumental").click()
    expect(tid("version-hint")).to_contain_text("Dzienny limit")
    tid("version-apply").click()
    expect(tid("version-error")).to_contain_text("Dzienny limit")
    _look(page, q, name, "limit", "4-limit", PANEL)


def _full(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.mock_as(page, "full")
    q.go(page, "/?mock=1#/t/5", 700)
    q.check(tid("pitch-panel").is_visible() and not tid("demo-versions").is_visible(), f"{name}: pełny dostęp: przy całym utworze panel się nie pojawia")
    q.check(tid("key-value").count() == 1, f"{name}: tonacja utworu jest na stronie tylko raz")


def _admin(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.mock_as(page, "admin")
    q.go(page, "/?mock=1#/settings/dzwiek", 700)
    expect(tid("demo-versions-form")).to_be_visible()
    q.check(tid("demo-keys-access").input_value() == "all" and tid("demo-instrumental-daily").input_value() == "10" and not tid("demo-vocals").is_checked(), f"{name}: wartości domyślne")
    _look(page, q, name, "ustawienia", "5-ustawienia", '[data-testid="settings-demo-versions"]')
    tid("demo-keys-access").select_option("off")
    q.check(tid("demo-keys-daily").is_disabled(), f"{name}: limit wyłączonej funkcji jest nieaktywny")
    tid("demo-instrumental-daily").select_option(""); tid("demo-versions-save").click()
    expect(page.locator("#toasts")).to_contain_text("Zapisano ustawienia wersji dema")
    q.go(page, "/?mock=1#/artists", 300); q.go(page, "/?mock=1#/settings/dzwiek", 700)
    expect(tid("demo-versions-form")).to_be_visible()
    q.check(tid("demo-keys-access").input_value() == "off" and tid("demo-instrumental-daily").input_value() == "", f"{name}: zapis zostaje")
