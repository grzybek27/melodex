"""Podgląd jako klient na atrapie: wybór rodzaju klienta, pasek, to, co widać i czego nie da się zapisać, zmiana i koniec."""
from playwright.sync_api import expect

from qa_ending import looks
from qa_limits import ADMIN, OLA, _as, _look
from qa_visibility import _call

BAR, DIALOG = "[data-testid=preview-bar]", "[data-testid=preview-dialog]"


def preview(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/", 300)
    _as(page, q, OLA, "#/")
    q.check(tid("side-preview").count() == 0 and not tid("preview-bar").is_visible(), f"{name}: zwykłe konto nie ma podglądu")
    q.check(not tid("nav-settings").is_visible(), f"{name}: zwykłe konto nie ma „Ustawień” w menu")
    _as(page, q, ADMIN, "#/settings/uzytkownicy")

    tid("preview-open").click(); expect(tid("preview-guest")).to_be_checked()
    q.check(tid("preview-group").first.is_disabled() and "Nie masz jeszcze" in page.locator(DIALOG).inner_text(), f"{name}: bez grup nie da się wybrać grupy")
    page.keyboard.press("Escape"); expect(tid("preview-open")).to_be_focused()
    _call(page, "POST", "/api/settings/groups", {"name": "Szkoły i domy kultury z bardzo długą nazwą"[:40], "can_download": True, "download_limit": {"count": 5, "period": "day"}, "visible": True})
    tid("preview-open").click()
    page.locator("input[value=group]").check(); tid("preview-start").click(); expect(tid("preview-group-error")).to_have_text("Wybierz grupę.")
    _look(page, q, name, "okno podglądu", "preview-1-okno", DIALOG)

    def choose(kind, group=False):
        page.locator(f"input[name=preview-kind][value={kind}]").check()
        if group:
            page.locator("select[data-testid=preview-group]").select_option(index=1)
        with page.expect_navigation():
            tid("preview-start").click()
        expect(page.locator(BAR)).to_be_visible(); page.wait_for_timeout(700)

    choose("guest")
    q.check(page.evaluate("location.hash") == "#/", f"{name}: z ustawień podgląd prowadzi na stronę główną")
    expect(tid("preview-name")).to_have_text("gość"); expect(tid("login-link")).to_be_visible()
    q.check(tid("side-preview").count() == 0, f"{name}: gość nie widzi narzędzi administratora")
    q.check(not tid("nav-settings").is_visible(), f"{name}: gość nie ma „Ustawień” w menu")
    _look(page, q, name, "pasek podglądu", "preview-2-pasek", BAR)
    looks(page, q, name, "preview-pasek", BAR)
    page.screenshot(path=q.OUT / f"preview-gosc-{name}.png")
    bar, main = page.locator(BAR).bounding_box(), page.locator("#main").bounding_box()
    q.check(bar["y"] + bar["height"] <= main["y"] + 1 and page.evaluate("document.documentElement.scrollHeight <= innerHeight + 1"), f"{name}: pasek nie zasłania strony i jej nie wydłuża")

    q.go(page, "/?mock=1#/settings", 400)
    expect(tid("settings-login")).to_be_visible()
    q.check(True, f"{name}: ustawienia wyglądają jak u gościa")
    q.go(page, "/?mock=1#/t/5", 500)
    tid("preview-change").click(); expect(tid("preview-guest")).to_be_checked()
    choose("demo")
    q.check(page.evaluate("location.hash") == "#/t/5", f"{name}: zmiana klienta zostaje na tej samej stronie")
    expect(tid("preview-name")).to_have_text("konto z samym demem"); expect(tid("account-link")).to_be_visible()
    q.check(tid("labels-open").count() == 0 and tid("visibility-open").count() == 0, f"{name}: na stronie utworu nie ma przycisków administratora")
    code = page.evaluate("async () => { const { req } = await import('./js/api.js'); try { await req('/api/me/favorites/5', { method: 'PUT' }); return 'zapisane'; } catch (e) { return e.message; } }")
    q.check("tylko podgląd" in code, f"{name}: zapis kończy się wyjaśnieniem ({code})")

    tid("preview-change").click(); choose("group", True)
    expect(tid("preview-name")).to_contain_text("grupa „Szkoły")
    _look(page, q, name, "pasek z długą nazwą grupy", "preview-3-grupa", BAR)
    q.go(page, "/?mock=1#/me/konto", 500)
    page.screenshot(path=q.OUT / f"preview-konto-{name}.png")
    tid("preview-change").click()
    q.check(page.locator("input[value=group]").is_checked() and page.locator("select[data-testid=preview-group]").input_value() != "", f"{name}: okno pamięta wybraną grupę")
    choose("full"); expect(tid("preview-name")).to_have_text("konto z pełnym dostępem")

    with page.expect_navigation():
        tid("preview-stop").click()
    page.wait_for_timeout(600)
    expect(page.locator(BAR)).to_be_hidden(); expect(tid("nav-settings")).to_be_visible()
    if not mobile:
        expect(tid("side-preview")).to_be_visible(); tid("side-preview").click(); expect(page.locator(DIALOG)).to_be_visible(); page.keyboard.press("Escape")
        page.locator("#library-status").screenshot(path=q.OUT / "preview-stopka.png")
    q.go(page, "/?mock=1#/settings/uzytkownicy", 600)
    page.locator("[data-testid=settings-preview]").scroll_into_view_if_needed()
    _look(page, q, name, "karta w ustawieniach", "preview-4-karta", "[data-testid=settings-preview]")
    tid("preview-open").click(); choose("demo")
    q.go(page, "/?mock=1#/me/konto", 500); tid("logout").first.click(); page.wait_for_timeout(700)
    expect(page.locator(BAR)).to_be_hidden(); expect(tid("login-link")).to_be_visible()
    q.check(True, f"{name}: wylogowanie kończy podgląd")
    fresh = q.new_ctx(browser, mobile); p2 = fresh.new_page(); q.attach(p2); q.go(p2, "/?mock=1&claim=1#/", 500)
    q.check(q.tid(p2, "nav-settings").is_visible(), f"{name}: bez konta administratora „Ustawienia” są w menu, bo tam się je zakłada"); fresh.close()
    ctx.close()
