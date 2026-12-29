"""Dostęp na czas, limit pobrań i powiadomienia o problemach na atrapie: administrator ustawia, a konto to widzi."""
import datetime
from pathlib import Path

from playwright.sync_api import expect

from qa_requests import CALL

OLA = ["POST", "/api/auth/login", {"email": "ola@example.com", "password": "haslo-ola"}]
ADMIN = ["POST", "/api/auth/login", {"email": "admin@example.com", "password": "admin"}]
SMTP = {"enabled": True, "host": "smtp.example.com", "port": 587, "security": "starttls", "username": "", "from_address": "m@example.com", "site_url": "https://muzyka.example.com"}


def limits(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    for step in (_defaults, _account, _bulk, _csv, _create, _listener, _expired, _notices):
        step(page, q, name)
    ctx.close()


def _as(page, q, who, route):
    page.evaluate(CALL, who)
    q.go(page, "/?mock=1#/", 100)
    page.reload(wait_until="networkidle")
    q.go(page, f"/?mock=1{route}", 400)


def _day(offset):
    d = datetime.date.today() + datetime.timedelta(days=offset)
    return d.isoformat(), d.strftime("%d.%m.%Y")


def _look(page, q, name, what, shot, root):
    page.wait_for_function("() => document.getAnimations().every((a) => a.playState !== 'running' || a.effect.getComputedTiming().iterations === Infinity)")
    page.locator(root).scroll_into_view_if_needed()
    for w in ((390, 320) if name == "telefon" else (1440,)):
        page.set_viewport_size({"width": w, "height": 844 if name == "telefon" else 900}); page.wait_for_timeout(200)
        q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}, {w}px: {what}: bez poziomego przewijania, kontrolki mają nazwy {q.unnamed(page)[:3]}")
        out = page.evaluate("""root => { const b = document.querySelector(root).getBoundingClientRect(); return [...document.querySelectorAll(`${root} :is(button, input, select)`)]
            .filter(e => e.getClientRects().length && e.getBoundingClientRect().right > b.right + 1).map(e => e.dataset.testid); }""", root)
        q.check(not out, f"{name}, {w}px: {what}: nic nie wystaje {out[:4]}")
        if name == "telefon":
            small = page.evaluate("""root => [...document.querySelectorAll(`${root} :is(button, select, input)`)].filter(e => e.getClientRects().length)
                .map(e => (['checkbox', 'radio'].includes(e.type) && e.closest('label')) || e).filter(e => e.getBoundingClientRect().height < 43.5).map(e => e.dataset.testid || e.className)""", root)
            q.check(not small, f"telefon, {w}px: {what}: cele dotyku ≥ 44 px {small[:4]}")
        page.locator(root).screenshot(path=q.OUT / f"limits-{name}-{shot}-{w}.png")
    if name == "telefon":
        page.set_viewport_size({"width": 390, "height": 844})


def _defaults(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, "#/settings/uzytkownicy")
    full = tid("defaults-full"); expect(full).to_be_visible()
    q.check(not full.is_checked() and not tid("defaults-days").is_visible(), f"{name}: domyślnie nowe konto zaczyna od demo")
    full.check(); tid("defaults-days").fill("0"); tid("defaults-save").click()
    expect(tid("defaults-days-error")).to_contain_text("od 1 do")
    tid("defaults-days").fill("14"); tid("defaults-limit").fill("5")
    _look(page, q, name, "dostęp nowych kont", "1-nowe-konta", "[data-testid=settings-users-defaults]")
    tid("defaults-save").click(); expect(page.locator(".toast").last).to_contain_text("tylko nowych kont")


def _open(page, q, text):
    q.tid(page, "users-search").fill(text)
    row = q.tid(page, "user-row"); expect(row).to_have_count(1); expect(row).to_contain_text(text)
    q.tid(row, "user-manage").click(); expect(q.tid(page, "user-counts")).to_be_visible()
    return row


def _account(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    row = _open(page, q, "ola@")
    iso, shown = _day(30)
    tid("user-until").fill(iso); tid("user-limit").fill("-1"); tid("user-download").click()
    expect(tid("user-limit-error")).to_contain_text("od 1 do")
    q.check(page.evaluate("document.activeElement.dataset.testid") == "user-limit" and "Tylko demo" in tid("user-dialog").inner_text(), f"{name}: zły limit nic nie zapisuje, fokus w polu")
    tid("user-limit").fill("2"); tid("user-limit-period").select_option("month"); tid("user-download").click()
    expect(tid("user-access-save")).to_be_visible()
    expect(tid("user-quota")).to_contain_text("zostało 2 z 2")
    q.check(tid("user-until").input_value() == iso and f"do {shown}, 2 na miesiąc" in tid("user-dialog").inner_text(), f"{name}: dostęp, termin i limit zapisane razem")
    _look(page, q, name, "okno konta", "2-konto", "[data-testid=user-dialog]")
    page.keyboard.press("Escape")
    expect(row).to_contain_text(f"do {shown}"); expect(row).to_contain_text("2 na miesiąc")
    texts = tid("users-log-row").all_inner_texts()
    q.check(any("Ustawiono limit pobrań 2 na miesiąc: Ola" in t for t in texts) and any(f"Dano pełny dostęp do {shown}: Ola" in t for t in texts), f"{name}: dziennik: {texts[:2]}")


def _bulk(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    rows = tid("user-row")
    tid("users-clear").click(); expect(rows).to_have_count(3)
    tid("users-pick-page").check(); tid("bulk-limit").click()
    q.check("2 konta" in tid("confirm-dialog").inner_text() and page.evaluate("document.activeElement.dataset.testid") == "bulk-limit-count", f"{name}: okno zbiorczego limitu zaczyna w polu")
    tid("bulk-limit-count").fill("1.5"); tid("confirm-yes").click(); expect(tid("bulk-limit-count-error")).to_contain_text("od 1 do")
    tid("bulk-limit-count").fill("2")
    _look(page, q, name, "zbiorczy limit", "3-zbiorczy-limit", "[data-testid=confirm-dialog]")
    tid("confirm-yes").click(); expect(tid("confirm-dialog")).to_have_count(0)
    expect(rows.filter(has_text="Marek")).to_contain_text("2 na dzień")
    iso, shown = _day(3)
    tid("users-pick-page").check()
    _look(page, q, name, "pasek zmian zbiorczych", "4-pasek", "[data-testid=users-bulk]")
    tid("bulk-access-on").click(); tid("bulk-until").fill(iso); tid("confirm-yes").click()
    expect(rows.filter(has_text="ola@")).to_contain_text(f"do {shown}"); expect(rows.filter(has_text="Marek")).to_contain_text(f"do {shown}")
    _look(page, q, name, "lista kont", "5-lista", "[data-testid=settings-users]")


def _csv(page, q, name):
    with page.expect_download() as d:
        q.tid(page, "users-export").click()
    lines = Path(d.value.path()).read_text("utf-8-sig").splitlines()
    q.check('"Pełny dostęp do dnia";"Limit pobrań"' in lines[0] and any(f'"{_day(3)[0]}";"2 na dzień"' in x for x in lines), f"{name}: CSV ma termin i limit: {lines[1:3]}")


def _create(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("user-create").click(); expect(tid("new-until")).to_be_visible()
    q.check(tid("new-until").input_value() == _day(14)[0] and tid("new-limit").input_value() == "5", f"{name}: nowe konto podpowiada domyślny dostęp")
    _look(page, q, name, "nowe konto", "6-nowe", "[data-testid=new-dialog]")
    tid("new-role").select_option("admin"); expect(tid("new-until")).to_be_hidden(); tid("new-role").select_option("user")
    tid("new-email").fill("nowa@example.com"); tid("new-name").fill("Nowa"); tid("new-limit").fill(""); tid("new-submit").click()
    expect(tid("new-done")).to_be_visible(); tid("new-close").click()
    tid("users-search").fill("nowa@"); expect(tid("user-row")).to_have_count(1)
    q.check(_day(14)[1] in tid("user-row").inner_text() and "na dzień" not in tid("user-row").inner_text(), f"{name}: wyczyszczony limit znaczy bez limitu")


def _listener(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, OLA, "#/me/konto")
    expect(tid("access-info")).to_contain_text(f"do {_day(3)[1]} włącznie"); expect(tid("quota-info")).to_have_text("Pobrania dzisiaj: zostało 2 z 2.")
    _look(page, q, name, "własne konto", "7-moje", "section.card-panel:has([data-testid=access-info])")
    q.go(page, "/?mock=1#/", 600)
    cta = tid("card-cta")
    for i in (0, 1, 0):  # drugi raz ten sam utwór nie zużywa limitu
        with page.expect_download():
            cta.nth(i).click()
    cta.nth(2).click()
    expect(page.locator(".toast").filter(has_text="Limit pobrań jest wyczerpany (2 na dzień)")).to_be_visible()
    page.screenshot(path=q.OUT / f"limits-{name}-8-wyczerpany.png")
    q.go(page, "/?mock=1#/me/konto", 500)
    expect(tid("quota-info")).to_contain_text("Limit pobrań jest wyczerpany (2 na dzień). Następne od")


def _expired(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate("""day => { const k = 'melodex-mock-accounts', db = JSON.parse(sessionStorage.getItem(k)); db.users.find(u => u.id === 2).access_until = day; sessionStorage.setItem(k, JSON.stringify(db)); }""", _day(-1)[0])
    page.reload(wait_until="networkidle")
    expect(tid("access-info")).to_contain_text(f"Pełny dostęp skończył się po {_day(-1)[1]}. Słuchasz fragmentów demo.")
    q.check(tid("quota-info").count() == 0, f"{name}: po terminie konto dalej zalogowane, z samym demo")
    q.go(page, "/?mock=1#/", 500)
    q.check(tid("card-cta").count() == 0, f"{name}: po terminie nie ma przycisków „Pobierz”")
    _as(page, q, ADMIN, "#/settings/uzytkownicy")
    row = _open(page, q, "ola@")
    expect(tid("user-dialog")).to_contain_text(f"Pełny dostęp skończył się po {_day(-1)[1]}.")
    tid("user-download").click(); expect(tid("user-error")).to_have_text("Ten dzień już minął")
    page.keyboard.press("Escape"); expect(row).to_contain_text("Tylko demo")


def _notices(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/settings/system", 600)
    expect(tid("notices-no-mail")).to_be_visible()
    q.check(tid("notices-enabled").is_disabled() and tid("notices-test").is_disabled(), f"{name}: bez poczty nie da się włączyć")
    _look(page, q, name, "bez poczty", "9-bez-poczty", "[data-testid=settings-notices]")
    tid("notices-mail").click(); expect(tid("mail-host")).to_be_focused()
    page.evaluate(CALL, ["PUT", "/api/settings/mail", SMTP])
    q.cat(page, "system"); expect(tid("notices-no-mail")).to_have_count(0)
    tid("notices-enabled").check(); expect(page.locator(".toast").filter(has_text="Powiadomienia włączone")).to_be_visible()
    tid("notices-to").fill("zly-adres"); tid("notices-save").click(); expect(tid("notices-to-error")).to_contain_text("Nieprawidłowy adres e-mail: zly-adres")
    tid("notices-to").fill("serwis@example.com,  dom@example.com"); tid("notices-save").click(); expect(tid("notices-to")).to_have_value("serwis@example.com, dom@example.com")
    tid("notices-test").click(); expect(tid("notices-result")).to_contain_text("Wysłano na: serwis@example.com, dom@example.com")
    _look(page, q, name, "powiadomienia włączone", "10-powiadomienia", "[data-testid=settings-notices]")
