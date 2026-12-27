"""„Stan serwera” na atrapie: wszystko działa, kilka problemów naraz, brak danych, znacznik w menu i odpytywanie."""
from playwright.sync_api import expect

from qa_requests import CALL

COUNT = """async () => { const { api } = await import(new URL('api.js', document.querySelector('script[type=module]').src).href);
    const real = api.serverStatus; window.__asked = 0; api.serverStatus = (...a) => { window.__asked++; return real(...a); }; }"""


def _open(browser, q, mobile, mode, who="admin@example.com", password="admin"):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    base = f"/?mock=1{f'&server={mode}' if mode else ''}"
    q.go(page, f"{base}#/", 100)
    if who:
        page.evaluate(CALL, ["POST", "/api/auth/login", {"email": who, "password": password}])
        page.reload(wait_until="networkidle")
    return ctx, page, base


def _look(page, q, name, shot, mobile):
    for w in ((390, 320) if mobile else (1440, 900)):
        page.set_viewport_size({"width": w, "height": 844}); page.wait_for_timeout(200)
        q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}, {w}px: bez poziomego przewijania, przyciski mają nazwy {q.unnamed(page)[:3]}")
        if mobile:
            small = page.evaluate("""() => [...document.querySelectorAll('[data-testid=settings-status] :is(button, summary)')].filter(e => e.offsetParent)
                .filter(e => { const r = e.getBoundingClientRect(); return r.height < 43.5 || r.width < 43.5; }).map(e => e.dataset.testid)""")
            q.check(not small, f"{name}, {w}px: pola dotyku co najmniej 44 px {small}")
        q.tid(page, "settings-status").screenshot(path=q.OUT / f"77-stan-{shot}-{w}.png")


def status(browser, q, mobile=False):
    where = "telefon" if mobile else "komputer"
    tid, check = q.tid, q.check

    ctx, page, base = _open(browser, q, mobile, None)
    page.evaluate("location.hash = '#/settings/biblioteka'"); expect(tid(page, "settings-library")).to_be_visible()
    page.evaluate(COUNT); page.wait_for_timeout(1500)
    check(page.evaluate("window.__asked") == 0, f"{where}: inna kategoria nie pyta o stan serwera")
    check(not tid(page, "nav-alert").is_visible() and not tid(page, "settings-alert").is_visible(), f"{where}: sprawny serwer, bez znacznika")
    q.cat(page, "system"); expect(tid(page, "status-ok")).to_have_text("Wszystko działa.")
    check(page.evaluate("document.querySelector('[data-testid=settings-panel-system]').firstElementChild.dataset.testid") == "settings-status", f"{where}: karta jest pierwsza w kategorii System")
    check("640 MB z 1 GB" in tid(page, "status-memory").inner_text() and "12%" in tid(page, "status-cpu").inner_text(), f"{where}: pamięć i procesor")
    check("2 dni temu" in tid(page, "status-backup").inner_text() or "przedwczoraj" in tid(page, "status-backup").inner_text(), f"{where}: wiek ostatniej kopii bazy")
    asked = page.evaluate("window.__asked"); page.wait_for_timeout(11000)
    check(page.evaluate("window.__asked") == asked + 1, f"{where}: otwarta karta odświeża się co 10 s")
    q.cat(page, "konto"); asked = page.evaluate("window.__asked"); page.wait_for_timeout(11000)
    check(page.evaluate("window.__asked") == asked, f"{where}: po zmianie kategorii odpytywanie ustaje")
    q.cat(page, "system"); expect(tid(page, "status-ok")).to_be_visible()
    _look(page, q, f"{where}: wszystko działa", f"{where}-ok", mobile)
    ctx.close()

    ctx, page, base = _open(browser, q, mobile, "problems")
    check(tid(page, "nav-alert").is_visible() and "problem z serwerem" in tid(page, "nav-settings").text_content(), f"{where}: poważny problem ma znacznik przy „Ustawieniach”")
    q.go(page, f"{base}#/settings/system", 700)
    rows = page.locator('[data-testid^="status-problem-"]')
    check(rows.count() == 6 and "serious" in rows.first.get_attribute("class") and tid(page, "status-ok").count() == 0, f"{where}: lista problemów, najważniejszy pierwszy")
    check(tid(page, "settings-alert").is_visible() or tid(page, "settings-alert").count() == 1, f"{where}: znacznik także przy kategorii System")
    check(page.evaluate("getComputedStyle(document.querySelector('[data-testid=status-problem-folder] b')).whiteSpace") == "normal", f"{where}: długi opis problemu się zawija")
    tid(page, "status-log-toggle").click(); expect(tid(page, "status-log")).to_contain_text("database is locked")
    _look(page, q, f"{where}: problemy", f"{where}-problemy", mobile)
    page.evaluate("document.querySelector('[data-testid=status-problem-disk] button').focus()"); page.wait_for_timeout(11000)
    check(tid(page, "status-log").get_attribute("open") is not None and page.evaluate("!!document.activeElement.closest('[data-testid=status-problem-disk]')"), f"{where}: odświeżenie nie zamyka dziennika i nie zabiera fokusu")
    for problem, target, panel in (("update", "update-log-toggle", "system"), ("disk", "demo-limit", "dzwiek"), ("folder", "add-folder", "biblioteka"), ("stems", "stems-enabled", "dzwiek")):
        q.go(page, f"{base}#/settings/system", 700)
        tid(page, f"status-problem-{problem}").locator("button").click(); page.wait_for_timeout(1200)
        check(tid(page, f"settings-panel-{panel}").is_visible() and page.evaluate("document.activeElement.dataset.testid") == target, f"{where}: problem „{problem}” prowadzi do ustawienia {target}")
    page.evaluate(CALL, ["POST", "/api/auth/logout", None]); page.reload(wait_until="networkidle")
    check(not tid(page, "nav-alert").is_visible(), f"{where}: gość nie widzi znacznika")
    page.evaluate(CALL, ["POST", "/api/auth/login", {"email": "ola@example.com", "password": "haslo-ola"}]); page.reload(wait_until="networkidle")
    check(not tid(page, "nav-alert").is_visible(), f"{where}: zwykłe konto nie widzi znacznika")
    ctx.close()

    ctx, page, base = _open(browser, q, mobile, "empty")
    q.go(page, f"{base}#/settings/system", 700)
    check(all("brak danych" in tid(page, f"status-{x}").inner_text() for x in ("cpu", "memory", "disk", "demo", "backup", "stems")), f"{where}: czego nie da się odczytać, ma opis „brak danych”")
    _look(page, q, f"{where}: brak danych", f"{where}-brak", mobile)
    ctx.close()
