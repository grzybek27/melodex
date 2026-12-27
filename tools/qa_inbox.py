"""Powiadomienia pod dzwonkiem i e-mail z nowościami, wszystko na atrapie (żadna poczta nie wychodzi)."""
from datetime import date, timedelta

from playwright.sync_api import expect

from qa_requests import CALL
from qa_theme import CONTRAST

OLA, ADMIN = {"email": "ola@example.com", "password": "haslo-ola"}, {"email": "admin@example.com", "password": "admin"}
NOTIFY, SET = "/?mock=1#/me/powiadomienia", "/?mock=1#/settings/konto"
MAIL = {"enabled": True, "host": "smtp.example.com", "port": 587, "security": "starttls", "username": "", "from_address": "sklep@example.com", "site_url": "https://muzyka.example.com"}


def inbox(browser, q, mobile=False):
    _run(browser, q, mobile, (_guest, _list, _agrees, _keyboard, _delete, _answer, _choices, _switches))


def digest(browser, q, mobile=False):
    _run(browser, q, mobile, (_no_mail, _admin, _subscribe, _unsubscribe))


def _run(browser, q, mobile, steps):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    q.go(page, "/?mock=1#/", 700)
    for step in steps:
        step(page, q, "telefon" if mobile else "komputer")
    ctx.close()


def _call(page, method, path, body=None):
    page.evaluate(CALL, [method, path, body])


def _as(page, who):
    _call(page, "POST", "/api/auth/login", who); page.reload(wait_until="networkidle"); page.wait_for_timeout(600)


def _look(page, q, name, shot, touch=None, full=False):
    page.mouse.move(1, 1); page.wait_for_timeout(400)
    page.screenshot(path=q.OUT / f"inbox-{name}-{shot}.png", full_page=full)
    got = page.evaluate(CONTRAST, False)
    q.check(got["n"] > 3 and not got["bad"] and q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {shot}: kontrast {got['n']} tekstów, bez przewijania w bok, kontrolki mają nazwy {got['bad'][:4]} {q.unnamed(page)[:3]}")
    if touch and name == "telefon":
        small = page.evaluate("s => [...document.querySelectorAll(s)].filter(e => { const r = e.getBoundingClientRect(); return r.height && (r.height < 43.5 || r.width < 43.5); }).map(e => e.dataset.testid || e.className)", touch)
        q.check(not small, f"telefon: {shot}: pola dotyku co najmniej 44 px {small[:4]}")


def _count(page, q):
    b = q.tid(page, "bell-count")
    return int(b.inner_text()) if b.is_visible() else 0


def _open(page, q):
    q.tid(page, "bell-open").click(); expect(q.tid(page, "bell-menu")).to_be_visible(); expect(q.tid(page, "bell-row").first).to_be_visible()


# --- dzwonek ------------------------------------------------------------------------

def _guest(page, q, name):
    q.check(not q.tid(page, "bell-open").is_visible(), f"{name}: gość nie ma dzwonka")
    _as(page, OLA)
    expect(q.tid(page, "bell-open")).to_be_visible()


def _list(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    n = _count(page, q)
    q.check(n == 2 and tid("bell-open").get_attribute("aria-label") == f"Powiadomienia, {n} nowe", f"{name}: licznik i nazwa przycisku ({n})")
    q.check(not tid("nav-news").is_visible(), f"{name}: to samo nie świeci drugi raz przy „Moja muzyka”")
    for w in ((390, 360, 320) if name == "telefon" else (1440, 1024)):
        page.set_viewport_size({"width": w, "height": 844}); page.wait_for_timeout(200)
        box = page.locator("#search-input").bounding_box()
        q.check(q.overflow(page) <= 1 and box["width"] > 40, f"{name}: {w}px: górny pasek mieści dzwonek, pole szukania {round(box['width'])} px")
        page.screenshot(path=q.OUT / f"inbox-{name}-pasek-{w}.png")
    if name == "telefon":
        page.locator("#search-input").focus()
        q.check(page.locator("#search-input").bounding_box()["width"] > 150, "telefon: przy pisaniu pole szukania zajmuje cały pasek")
        page.evaluate("document.activeElement.blur()")
    _open(page, q)
    _look(page, q, name, "lista-320" if name == "telefon" else "lista-1024", ".bell-menu :is(a, button)")
    page.set_viewport_size({"width": 390 if name == "telefon" else 1440, "height": 844}); page.wait_for_timeout(200)
    _look(page, q, name, "lista", ".bell-menu :is(a, button)")
    q.check(tid("bell-row").count() == 3 and page.locator(".bell-list .new").count() == n, f"{name}: nieprzeczytane są wyróżnione")
    page.keyboard.press("Escape")


def _agrees(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _open(page, q)
    tid("bell-row").filter(has_text="Coldplay").locator("a").click(); page.wait_for_timeout(900)
    q.check(page.url.endswith("#/artist/Coldplay") and not tid("bell-menu").is_visible() and _count(page, q) == 1, f"{name}: kliknięcie prowadzi do wykonawcy i oznacza wpis")
    q.go(page, "/?mock=1#/me/ulubione", 600)
    q.check(tid("news-dla-ciebie").count() == 0 and tid("news-zgloszenia").count() == 1, f"{name}: w „Mojej muzyce” zgasła ta sama nowość, druga została")
    q.go(page, "/?mock=1#/me/zgloszenia", 1200)
    q.check(_count(page, q) == 0, f"{name}: obejrzane zgłoszenia gaszą dzwonek")


def _keyboard(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("bell-open").focus(); page.keyboard.press("Enter"); expect(tid("bell-row").first).to_be_visible()
    q.check(tid("bell-open").get_attribute("aria-expanded") == "true", f"{name}: klawisz Enter otwiera listę")
    page.keyboard.press("Escape")
    q.check(not tid("bell-menu").is_visible() and page.evaluate("document.activeElement.dataset.testid") == "bell-open", f"{name}: Escape zamyka i wraca na dzwonek")
    page.keyboard.press("Enter"); expect(tid("bell-row").first).to_be_visible(); page.wait_for_timeout(400)
    page.keyboard.press("Shift+Tab"); page.wait_for_timeout(100)
    q.check(not tid("bell-menu").is_visible(), f"{name}: wyjście Tabem zamyka listę")


def _delete(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _open(page, q); page.wait_for_timeout(400)
    tid("bell-delete").first.focus(); page.keyboard.press("Enter"); expect(tid("bell-row")).to_have_count(2)
    q.check(page.evaluate("document.activeElement.dataset.testid") == "bell-delete" and "Usunięto" in tid("bell-live").inner_text(), f"{name}: po usunięciu fokus zostaje na liście")
    tid("bell-clear").click(); expect(tid("bell-empty")).to_be_visible()
    _look(page, q, name, "pusto")
    page.keyboard.press("Escape"); page.reload(wait_until="networkidle"); page.wait_for_timeout(500)
    tid("bell-open").click(); expect(tid("bell-empty")).to_be_visible(); page.keyboard.press("Escape")
    q.check(True, f"{name}: usunięte nie wracają")


def _answer(page, q, name):
    """Odpowiedź na zgłoszenie i kończący się dostęp przychodzą przy otwartej stronie."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _call(page, "POST", "/api/auth/login", ADMIN)
    _call(page, "PATCH", "/api/requests/801", {"status": "talks", "reply": "Pytamy zespół."})
    _call(page, "PATCH", "/api/users/2", {"can_download": True, "access_until": (date.today() + timedelta(days=3)).isoformat()})
    q.go(page, "/?mock=1#/artists", 300); _as(page, OLA)
    q.check(_count(page, q) == 2, f"{name}: dwa nowe powiadomienia")
    _open(page, q); page.wait_for_timeout(300)
    text = tid("bell-list").inner_text()
    q.check("Zgłoszenie: Latarnie" in text and "W rozmowach. Pytamy zespół." in text and "Pełny dostęp się kończy" in text, f"{name}: treść odpowiedzi i terminu")
    _look(page, q, name, "odpowiedz")
    tid("bell-read-all").click(); page.wait_for_timeout(700)
    q.check(_count(page, q) == 0 and page.locator(".bell-list .new").count() == 0 and tid("bell-read-all").is_disabled(), f"{name}: „Oznacz wszystkie” gasi licznik")
    page.keyboard.press("Escape")


def _choices(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/me/konto", 600); tid("notify-open").click(); expect(tid("notify-bell")).to_be_visible()
    q.check(tid("me-tab-konto").get_attribute("aria-current") == "page" and tid("notify-digest").count() == 0, f"{name}: z „Konta” do powiadomień; e-maila nie ma, dopóki sklep go nie włączy")
    _look(page, q, name, "wybory", "[data-testid=notify] label", True)
    tid("notify-access").uncheck(); expect(page.locator("#toasts")).to_contain_text("Zapisano")
    _open(page, q); page.wait_for_timeout(400)
    q.check("Pełny dostęp" not in tid("bell-list").inner_text(), f"{name}: wyłączony rodzaj znika z listy")
    page.keyboard.press("Escape"); page.reload(wait_until="networkidle"); page.wait_for_timeout(500)
    q.check(not tid("notify-access").is_checked() and tid("notify-request").is_checked(), f"{name}: wybór zostaje po odświeżeniu")


def _switches(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, ADMIN); q.go(page, SET, 900)
    tid("settings-inbox").scroll_into_view_if_needed(); expect(tid("inbox-on")).to_be_checked()
    _look(page, q, name, "ustawienia")
    tid("inbox-on").uncheck(); page.wait_for_timeout(900)
    q.check(tid("inbox-followed").is_disabled() and not tid("bell-open").is_visible(), f"{name}: wyłączenie od razu chowa dzwonek, także u administratora")
    _as(page, OLA); q.go(page, "/?mock=1#/", 600)
    q.check(not tid("bell-open").is_visible(), f"{name}: klient nie ma dzwonka")
    q.go(page, NOTIFY, 600)
    q.check(tid("notify-bell").count() == 0, f"{name}: ani wyboru powiadomień")


# --- e-mail -------------------------------------------------------------------------

def _no_mail(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, ADMIN); q.go(page, SET, 900)
    expect(tid("digest-no-mail")).to_be_visible()
    q.check(tid("digest-enabled").is_disabled() and tid("digest-test").is_disabled(), f"{name}: bez poczty nie da się włączyć")
    _call(page, "PUT", "/api/settings/mail", MAIL); page.reload(wait_until="networkidle"); page.wait_for_timeout(900)
    q.check(tid("digest-no-mail").count() == 0 and not tid("digest-enabled").is_checked(), f"{name}: po ustawieniu poczty wysyłka dalej jest wyłączona")


def _admin(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("digest-enabled").check(); expect(page.locator("#toasts")).to_contain_text("włączone")
    tid("digest-weekday").select_option("2"); tid("digest-hour").select_option("9"); tid("digest-count").select_option("5"); tid("digest-intro").fill("Miłego słuchania!")
    tid("digest-save").click(); page.wait_for_timeout(700)
    info = tid("digest-info").inner_text()
    q.check("2 (co tydzień 1, co miesiąc 1)" in info and "środa" in info and "09:00" in info and "41 wiadomości" in info and "550" in info, f"{name}: liczba zapisanych, termin i stan ostatniej wysyłki")
    q.check("@" not in info, f"{name}: bez listy osób")
    tid("settings-digest").scroll_into_view_if_needed(); _look(page, q, name, "digest", ".digest-form :is(.btn, select)")
    tid("digest-test").click(); expect(tid("digest-result")).to_contain_text("admin@example.com")
    tid("digest-preview").click(); expect(tid("digest-dialog")).to_be_visible()
    frame = page.frame_locator("[data-testid=digest-frame]")
    expect(frame.locator("body")).to_contain_text("Miłego słuchania!")
    q.check(tid("digest-frame").get_attribute("sandbox") == "", f"{name}: podgląd bez skryptów")
    _look(page, q, name, "podglad"); page.keyboard.press("Escape")


def _subscribe(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, OLA); q.go(page, NOTIFY, 700)
    q.check(tid("digest-off").is_checked(), f"{name}: domyślnie nikt nie jest zapisany")
    tid("digest-week").check(); expect(tid("digest-next")).to_contain_text("środa")
    _look(page, q, name, "zapis", "[data-testid=notify] label", True)
    page.reload(wait_until="networkidle"); page.wait_for_timeout(600)
    q.check(tid("digest-week").is_checked() and "ola@example.com" in tid("digest-next").inner_text(), f"{name}: zapis trwa")


def _unsubscribe(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/unsubscribe/zly", 500); tid("unsubscribe").click(); expect(tid("unsubscribe-error")).to_contain_text("nie działa")
    _call(page, "POST", "/api/auth/logout"); page.reload(wait_until="networkidle")
    q.go(page, "/?mock=1#/unsubscribe/abc", 500)
    _look(page, q, name, "wypisanie", "[data-testid=unsubscribe-card] .btn")
    tid("unsubscribe").click(); expect(tid("unsubscribe-card")).to_contain_text("nie będziemy już pisać")
    _as(page, OLA); q.go(page, NOTIFY, 700)
    q.check(tid("digest-off").is_checked(), f"{name}: wypisanie z linku działa bez logowania")
