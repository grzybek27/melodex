"""QA kont, ulubionych i list na atrapie serwera (?mock=1). Zastępuje część „account” w qa_ui.py.

Wpięcie w qa_ui.py: `from qa_accounts import accounts`, a na liście części
`("account", "Konta i listy (mock)", lambda b: accounts(b, SimpleNamespace(**globals())))`.
`q` udostępnia pomocników z qa_ui.py: new_ctx, attach, go, tid, check, overflow, unnamed, OUT.
"""
import re
from urllib.parse import quote, urlsplit

from playwright.sync_api import expect

MOCK = "/?mock=1"


def accounts(browser, q):
    for name, fn in (("pierwsza konfiguracja", _setup), ("przejście ze starego hasła", _claim), ("konto i listy", _user), ("administrator", _admin)):
        ctx = q.new_ctx(browser)
        page = ctx.new_page()
        q.attach(page)
        print(f"-- {name}", flush=True)
        try:
            fn(page, q)
            q.check(True, f"konta: {name}")
        finally:
            ctx.close()
    _data(browser, q, False)
    _data(browser, q, True)
    _phone(browser, q)
    _frames(browser, q, False)
    _frames(browser, q, True)


def _route(page, route):
    page.evaluate("r => { location.hash = r }", route)


def _fill(page, q, **values):
    for name, value in values.items():
        q.tid(page, name.replace("_", "-")).fill(value)


def _login(page, q, email, password):
    expect(q.tid(page, "login-form")).to_be_visible()
    _fill(page, q, login_email=email, login_password=password)
    q.tid(page, "login-submit").click()


def _setup(page, q):
    q.go(page, MOCK + "&setup=1#/artists")
    expect(q.tid(page, "setup-screen")).to_be_visible()
    expect(page.locator("#app")).to_be_hidden()
    q.check(not q.unnamed(page), f"konfiguracja: kontrolki bez nazwy: {q.unnamed(page)[:3]}")
    page.screenshot(path=q.OUT / "50-setup.png")
    _fill(page, q, setup_name="Adam", setup_email="a@example.com", setup_password="abc", setup_repeat="abc")
    q.tid(page, "setup-submit").click()
    expect(q.tid(page, "setup-password-error")).to_contain_text("co najmniej 6")
    _fill(page, q, setup_password="haslo-1", setup_repeat="haslo-2")
    q.tid(page, "setup-submit").click()
    expect(q.tid(page, "setup-repeat-error")).to_have_text("Hasła się różnią.")
    q.tid(page, "setup-repeat").fill("haslo-1")
    q.tid(page, "setup-submit").click()
    expect(q.tid(page, "settings-first-steps")).to_be_visible()
    expect(q.tid(page, "account-link")).to_be_visible()
    page.reload(wait_until="networkidle")
    expect(q.tid(page, "settings-first-steps")).to_be_visible()
    expect(q.tid(page, "setup-screen")).to_have_count(0)


def _claim(page, q):
    q.go(page, MOCK + "&claim=1")
    expect(q.tid(page, "product-card").first).to_be_visible()  # sklep działa mimo braku konta administratora
    _route(page, "#/settings")
    _fill(page, q, claim_password="zle", claim_name="Adam", claim_email="a@example.com")
    q.tid(page, "claim-submit").click()
    expect(q.tid(page, "claim-password-error")).to_have_text("Nieprawidłowe obecne hasło.")
    q.tid(page, "claim-password").fill("admin")
    q.tid(page, "claim-submit").click()
    expect(q.tid(page, "settings-dashboard")).to_be_visible()


def _user(page, q):
    q.go(page, MOCK + "#/settings")
    expect(q.tid(page, "settings-login")).to_be_visible()
    _route(page, "#/login?next=" + quote("#/t/5", safe=""))
    q.tid(page, "go-register").click()
    _fill(page, q, register_name="Kasia", register_email="ola@example.com", register_password="haslo-1")
    q.tid(page, "register-submit").click()
    expect(q.tid(page, "register-email-error")).to_have_text("Ten adres ma już konto.")
    q.tid(page, "register-email").fill("kasia@example.com")
    q.tid(page, "register-submit").click()
    product = q.tid(page, "product-page")
    expect(product).to_have_attribute("data-track-id", "5")  # powrót tam, skąd zaczęto
    expect(q.tid(page, "product-cta")).to_have_count(0)  # nowe konto nie może pobierać

    heart = q.tid(product, "favorite").first
    heart.click()
    expect(heart).to_have_attribute("aria-pressed", "true")
    q.tid(product, "add-to-list").first.click()
    q.tid(page, "list-name").fill("Moja lista")
    q.tid(page, "list-create-add").click()
    expect(q.tid(page, "add-dialog")).to_have_count(0)
    _route(page, "#/t/7")
    expect(product).to_have_attribute("data-track-id", "7")
    q.tid(product, "add-to-list").first.click()
    q.tid(page, "list-pick").click()
    expect(q.tid(page, "add-dialog")).to_have_count(0)

    _route(page, "#/me/ulubione")
    expect(q.tid(page, "track-row")).to_have_count(1)
    q.tid(page, "me-tab-listy").click()
    q.tid(page, "list-card").click()
    rows = q.tid(page, "track-row")
    expect(rows).to_have_count(2)
    q.check(not q.unnamed(page), f"lista: kontrolki bez nazwy: {q.unnamed(page)[:3]}")
    page.screenshot(path=q.OUT / "51-list.png")
    q.tid(page, "play-all").click()
    expect(page.locator(".track-row.is-current")).to_have_count(1)
    page.wait_for_function("window.__qaAudio && !window.__qaAudio.paused")  # konto bez dostępu: najpierw powstaje demo
    page.evaluate("window.__qaAudio.dispatchEvent(new Event('ended'))")
    expect(rows.nth(1)).to_have_class(re.compile(r"\bis-current\b"))  # po końcu utworu gra następny z listy
    q.tid(page, "row-remove").nth(1).click()
    expect(rows).to_have_count(1)
    q.check(page.evaluate("window.__qaAudio.paused"), "usunięcie grającego utworu zatrzymuje dźwięk")
    q.tid(page, "list-edit").click()
    q.tid(page, "list-name").fill("Nowa nazwa")
    q.tid(page, "list-save").click()
    expect(q.tid(page, "list-hero")).to_contain_text("Nowa nazwa")
    q.tid(page, "list-delete").click()
    q.tid(page, "confirm-yes").click()
    expect(q.tid(page, "me-listy")).to_be_visible()
    expect(q.tid(page, "list-card")).to_have_count(0)

    q.tid(page, "me-tab-konto").click()
    _fill(page, q, password_current="zle", password_new="haslo-2", password_repeat="haslo-2")
    q.tid(page, "password-save").click()
    expect(q.tid(page, "password-current-error")).to_have_text("Nieprawidłowe obecne hasło.")
    q.tid(page, "password-current").fill("haslo-1")
    q.tid(page, "password-save").click()
    expect(q.tid(page, "password-current")).to_have_value("")
    q.tid(page, "logout").click()
    q.tid(page, "login-link").click()
    _login(page, q, "kasia@example.com", "haslo-1")
    expect(q.tid(page, "login-password-error")).to_have_text("Nieprawidłowy e-mail lub hasło.")
    _login(page, q, "kasia@example.com", "haslo-2")
    expect(q.tid(page, "account-link")).to_be_visible()
    _route(page, "#/settings")
    expect(page.locator("#view")).to_contain_text("nie ma dostępu do ustawień")


def _admin(page, q):
    q.go(page, MOCK + "#/login?next=" + quote("#/settings/uzytkownicy", safe=""))
    _login(page, q, "admin@example.com", "admin")
    rows = q.tid(page, "user-row")
    expect(rows).to_have_count(3)
    ola = rows.filter(has_text="ola@example.com")
    q.tid(ola, "user-manage").click()
    q.tid(page, "user-download").click()
    expect(q.tid(page, "user-download")).to_have_text("Zabierz pełny dostęp")
    expect(ola).to_contain_text("Pełne utwory")
    q.tid(page, "user-reset").click()
    url = q.tid(page, "reset-url").input_value()
    page.screenshot(path=q.OUT / "52-user.png")
    page.keyboard.press("Escape")
    rows.filter(has_text="admin@example.com").locator('[data-testid="user-manage"]').click()
    expect(q.tid(page, "user-self")).to_be_visible()
    expect(q.tid(page, "user-delete")).to_have_count(0)  # własnego konta nie da się tu usunąć
    page.keyboard.press("Escape")

    registration = q.tid(page, "accounts-registration")
    expect(registration).to_be_enabled()
    registration.uncheck()
    expect(registration).to_be_enabled()
    expect(registration).not_to_be_checked()
    q.tid(page, "settings-cat-konto").click()
    q.tid(page, "logout").click()
    expect(q.tid(page, "settings-login")).to_be_visible()  # zalogowanego #/register odsyła do #/me
    _route(page, "#/register")
    expect(page.locator("#view")).to_contain_text("Zakładanie kont jest wyłączone")

    _route(page, "#" + urlsplit(url).fragment)
    _fill(page, q, reset_password="nowe-haslo", reset_repeat="nowe-haslo")
    q.tid(page, "reset-submit").click()
    _login(page, q, "ola@example.com", "nowe-haslo")
    expect(q.tid(page, "account-link")).to_be_visible()
    _route(page, "#/me/konto")
    expect(q.tid(page, "access-info")).to_contain_text("Masz dostęp")
    _route(page, "#/list/10")
    expect(q.tid(page, "track-row")).to_have_count(5)
    expect(page.locator(".track-row.gone")).to_have_count(1)  # utwór bez pliku zostaje na liście
    expect(q.tid(page, "list-zip")).to_be_visible()


def _phone(browser, q):
    ctx = q.new_ctx(browser, mobile=True)
    page = ctx.new_page()
    q.attach(page)
    q.go(page, MOCK + "&setup=1")
    expect(q.tid(page, "setup-screen")).to_be_visible()
    q.check(q.overflow(page) <= 1, "telefon: konfiguracja bez poziomego przewijania")
    ctx.close()
    ctx = q.new_ctx(browser, mobile=True)
    page = ctx.new_page()
    q.attach(page)
    q.go(page, MOCK + "#/login")
    _login(page, q, "admin@example.com", "admin")
    expect(q.tid(page, "me-dla-ciebie")).to_be_visible()  # przekierowanie po zalogowaniu
    for route, ready in (("#/me/ulubione", "me-ulubione"), ("#/me/listy", "me-listy"), ("#/me/konto", "me-konto"), ("#/settings/uzytkownicy", "user-row")):
        _route(page, route)
        expect(q.tid(page, ready).first).to_be_visible()
        q.check(q.overflow(page) <= 1, f"telefon: {route} bez poziomego przewijania")
    page.screenshot(path=q.OUT / "m11-users.png")
    # overflow() nie widzi okna wystającego poza ekran, bo tło okna jest „fixed”.
    q.tid(page, "user-row").filter(has_text="ola@example.com").locator('[data-testid="user-manage"]').click()
    box = q.tid(page, "user-dialog").bounding_box()
    q.check(box["x"] >= 0 and box["x"] + box["width"] <= 390, f"telefon: okno konta mieści się na ekranie ({box['x']:.0f}–{box['x'] + box['width']:.0f} z 390 px)")
    page.screenshot(path=q.OUT / "m12-user-dialog.png")
    ctx.close()


# Najdłuższe tytuły i nazwy, po czym lista tego, co wystaje z ramki w bok.
STICKS_OUT = """() => { document.querySelectorAll('#view .t-title, #view .t-sub a, #view .hb-label').forEach((a) => { a.textContent = 'Bardzo długi tytuł utworu bez żadnego skracania '.repeat(4); });
    document.querySelectorAll('.stats-overview .kpi-value').forEach((v) => { v.textContent = '12 345 godz. 57 min'; });
    const wide = [...document.querySelectorAll('.stats-overview .kpi')].filter((k) => k.scrollWidth > k.clientWidth).map(() => 'kpi');
    return wide.concat([...document.querySelectorAll('#view .chart-card, #view [data-testid=history]')].flatMap((box) => { const b = box.getBoundingClientRect(); const slack = box.matches('.chart-card') ? 0 : 9;
        return [...box.querySelectorAll('ol, li, .t-text, .icon-btn, .rank-v, .hb-row > *, .segmented')].filter((x) => { const r = x.getBoundingClientRect(); return r.width && (r.right > b.right + slack || r.left < b.left - slack); }).map((x) => `${box.dataset.testid}: ${x.className || x.tagName}`); })); }"""


def _frames(browser, q, mobile):
    """Długie tytuły w historii i statystykach skracają się, zamiast wychodzić z ramki."""
    name = "telefon" if mobile else "komputer"
    for user, password, route, ready in (("ola@example.com", "haslo-ola", "#/me/historia", "rank-my-tracks"), ("admin@example.com", "admin", "#/stats", "rank-played")):
        ctx = q.new_ctx(browser, mobile=mobile)
        page = ctx.new_page()
        page.set_default_timeout(8000)
        q.attach(page)
        q.go(page, MOCK + "#/login")
        _login(page, q, user, password)
        expect(q.tid(page, "me-dla-ciebie")).to_be_visible()
        _route(page, route)
        expect(q.tid(page, ready)).to_be_visible()
        for width in ((320, 390) if mobile else (1024, 1440)):
            page.set_viewport_size({"width": width, "height": 900})
            page.wait_for_timeout(200)
            out = page.evaluate(STICKS_OUT)
            q.check(not out and q.overflow(page) <= 1, f"{name}, {width} px: {route}: długie tytuły zostają w ramce {sorted(set(out))}")
        page.screenshot(path=q.OUT / f"frames-{name}-{ready}.png", full_page=True)
        ctx.close()


def _data(browser, q, mobile):
    """„Pobierz moje dane” na koncie i wyłącznik u administratora."""
    name, tid = "telefon" if mobile else "komputer", lambda t: q.tid(page, t)
    ctx = q.new_ctx(browser, mobile=mobile); page = ctx.new_page(); page.set_default_timeout(20000); q.attach(page)
    q.go(page, MOCK + "#/login"); _login(page, q, "ola@example.com", "haslo-ola"); expect(tid("me-dla-ciebie")).to_be_visible()
    _route(page, "#/me/konto"); expect(tid("data-export")).to_be_visible()
    with page.expect_download() as d:
        tid("data-export").click()
    expect(tid("toast").last).to_contain_text("jest gotowy"); tid("my-data").scroll_into_view_if_needed()
    q.check(d.value.suggested_filename == "moje-dane.zip" and q.overflow(page) <= 1, f"{name}: klient pobiera swoje dane jednym przyciskiem")
    page.screenshot(path=q.OUT / f"dane-{name}.png")
    q.go(page, MOCK + "#/me/konto"); tid("logout").click(); expect(tid("toast").last).to_have_text("Wylogowano"); page.wait_for_timeout(300); _route(page, "#/login"); _login(page, q, "admin@example.com", "admin"); expect(tid("me-dla-ciebie")).to_be_visible()
    _route(page, "#/settings/uzytkownicy"); expect(tid("accounts-data-export")).to_be_enabled(); expect(tid("accounts-data-export")).to_be_checked()
    tid("accounts-data-export").uncheck(); expect(tid("toast").last).to_contain_text("wyłączone")
    _route(page, "#/me/konto"); expect(tid("logout")).to_be_visible()
    q.check(tid("my-data").count() == 0, f"{name}: po wyłączeniu przycisk znika od razu")
    ctx.close()
