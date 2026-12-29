"""Konto pomocnika na atrapie: administrator nadaje rolę i wybiera działy, pomocnik załatwia sprawy klientów, klient widzi „obsługę”."""
from playwright.sync_api import expect

import qa_limits
from qa_limits import ADMIN, OLA, _as
from qa_requests import CALL
from qa_theme import CONTRAST

EVIL = "Plik się nie pobiera <img src=x onerror=alert(1)>"
KASIA = ["POST", "/api/auth/login", {"email": "kasia@example.com", "password": "haslo-kasia"}]
SET, CARD = "#/settings/uzytkownicy", "[data-testid=settings-helpers]"
AREAS = ("wiadomosci", "zgloszenia", "dostep", "komentarze")


def helpers(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    page.on("dialog", lambda d: (q.check(False, "HTML z wiadomości wykonał skrypt"), d.dismiss()))
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    for call in (["POST", "/api/auth/register", {"email": "kasia@example.com", "name": "Kasia", "password": "haslo-kasia"}], OLA,
                 ["POST", "/api/me/support", {"subject": "Pobieranie", "text": EVIL}], ["POST", "/api/me/support", {"subject": "Faktura", "text": "Czy wystawiacie faktury?"}],
                 ["POST", "/api/me/access-request", {"note": "Gram na weselach."}]):
        page.evaluate(CALL, call)
    for step in (_plain, _card, _manage, _nav, _messages, _requests, _access, _comments, _client, _admin, _areas, _create, _contrast):
        step(page, q, name)
    ctx.close()


def _look(page, q, name, what, shot, root):
    page.locator("#toasts").evaluate("e => e.replaceChildren()")
    qa_limits._look(page, q, name, what, f"pomocnik-{shot}", root)


def _toast(page, text):
    expect(page.locator(".toast").last).to_contain_text(text)


def _plain(page, q, name):
    """Zwykłe konto i gość nie mają „Obsługi”, a stary układ menu się nie zmienia."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, KASIA, "#/obsluga")
    q.check("nie zajmuje się teraz" in page.locator("#view").inner_text() and not tid("nav-desk").is_visible() and not tid("nav-settings").is_visible(), f"{name}: zwykłe konto nie ma „Obsługi”")
    page.evaluate(CALL, ["POST", "/api/auth/logout"]); page.reload(wait_until="networkidle"); page.wait_for_timeout(400)
    q.check("obsluga" in tid("desk-login").get_attribute("href"), f"{name}: gość po zalogowaniu wraca do „Obsługi”")


def _card(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, SET)
    expect(tid("helpers-empty")).to_be_visible(); expect(tid("helpers-support")).to_be_checked()
    q.check(not tid("helpers-emails").is_checked(), f"{name}: adresy e-mail domyślnie ukryte przed pomocnikami")
    tid("helper-add").click(); expect(tid("pick-item").first).to_be_visible()
    tid("pick-search").fill("kasia"); expect(tid("pick-item")).to_have_count(1)
    _look(page, q, name, "wybór konta", "1-wybor", "[data-testid=pick-dialog]")
    tid("pick-item").click(); expect(tid("helper-row")).to_contain_text("Kasia"); _toast(page, "Kasia: rola pomocnika")
    expect(tid("users-log-row").first).to_contain_text("Nadano rolę pomocnika: Kasia")
    tid("users-role").select_option("helper"); expect(tid("user-row")).to_have_count(1); expect(tid("user-row")).to_contain_text("Pomocnik"); tid("users-role").select_option("")
    _look(page, q, name, "karta pomocników", "2-karta", CARD)


def _manage(page, q, name):
    """Rolę można odebrać i nadać także w oknie konta; fokus wraca tam, skąd je otwarto."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("helper-manage").click(); expect(tid("user-helper")).to_have_text("Odbierz rolę pomocnika")
    _look(page, q, name, "okno konta", "3-konto", "[data-testid=user-dialog]")
    tid("user-helper").click(); expect(tid("user-helper")).to_have_text("Nadaj rolę pomocnika")
    q.check(page.evaluate("document.activeElement.dataset.testid") == "user-helper", f"{name}: po zmianie fokus zostaje na przycisku")
    expect(tid("helpers-empty")).to_have_count(1); page.keyboard.press("Escape")
    q.check(page.evaluate("document.activeElement.dataset.testid") == "helper-add", f"{name}: gdy wiersz zniknął, fokus trafia na „Dodaj pomocnika”")
    tid("helper-add").click(); tid("pick-search").fill("kasia"); expect(tid("pick-item")).to_have_count(1); tid("pick-item").click(); expect(tid("helper-row")).to_have_count(1)


def _nav(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, KASIA, "#/")
    q.check(tid("nav-desk").is_visible() and not tid("nav-settings").is_visible(), f"{name}: pomocnik ma „Obsługę” zamiast „Ustawień”")
    q.check(page.locator("#nav a:visible").count() == 5, f"{name}: menu ma nadal pięć pozycji")
    expect(tid("nav-desk-count")).to_contain_text("czeka: 6 spraw")
    tid("nav-desk").click(); expect(tid("desk-tab-wiadomosci")).to_have_attribute("aria-current", "page")
    q.check(tid("nav-desk").get_attribute("aria-current") == "page", f"{name}: „Obsługa” zaznaczona w menu")
    q.check([tid(f"desk-count-{a}").inner_text() for a in ("support", "requests", "access", "comments")] == ["2", "2", "1", "1"], f"{name}: liczby przy zakładkach")
    q.go(page, "/?mock=1#/settings", 400); tid("settings-desk").click(); expect(tid("desk-wiadomosci")).to_be_visible()


def _messages(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    expect(tid("support-thread")).to_have_count(2)
    text = tid("settings-support").inner_text()
    q.check("@" not in text and EVIL in text and tid("support-on").count() + tid("support-delete").count() + tid("support-bell-off").count() == 0, f"{name}: rozmowy bez adresów, włącznika i usuwania")
    _look(page, q, name, "rozmowy", "4-rozmowy", ".view-inner")
    row = tid("support-thread").filter(has_text="Pobieranie"); q.tid(row, "support-read").click(); expect(tid("support-dialog")).to_be_visible()
    q.check("@" not in tid("support-dialog").inner_text(), f"{name}: w rozmowie też nie ma adresu")
    tid("support-answer").fill("Poprawione, spróbuj teraz."); _look(page, q, name, "odpowiadanie", "5-odpowiedz", "[data-testid=support-dialog]")
    tid("support-answer-send").click(); _toast(page, "Wysłano"); expect(tid("support-waiting")).to_have_count(1)
    expect(tid("desk-count-support")).to_have_text("1"); expect(tid("nav-desk-count")).to_contain_text("5 spraw")
    expect(row).to_contain_text("Ty: Poprawione")


def _requests(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("desk-tab-zgloszenia").click(); expect(tid("request").first).to_be_visible(); expect(tid("wanted-artist").first).to_be_visible()
    q.check(tid("requests-enabled").count() + tid("request-links").count() == 0, f"{name}: zgłoszenia bez włączników, z wyczekiwanymi wykonawcami")
    _look(page, q, name, "zgłoszenia", "6-zgloszenia", ".view-inner")
    row = tid("request").filter(has_text="na żywo"); q.tid(row, "request-state").select_option("talks"); _toast(page, "Zapisano"); expect(tid("desk-count-requests")).to_have_text("1")
    q.tid(tid("request").filter(has_text="Bardzo długi"), "request-delete").click(); tid("confirm-yes").click(); expect(tid("request").filter(has_text="Bardzo długi")).to_have_count(0)


def _access(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate(CALL, ["POST", "/api/me/access-request", {"note": "Też chcę"}])
    tid("desk-tab-dostep").click(); expect(tid("access-request-row")).to_have_count(2); expect(tid("desk-count-access")).to_have_text("1")
    own = tid("access-request-row").filter(has_text="Kasia")
    q.check("Zdecyduje o niej administrator" in own.inner_text() and q.tid(own, "request-grant").count() == 0, f"{name}: o swojej prośbie pomocnik nie decyduje")
    q.check("@" not in tid("settings-access-requests").inner_text() and tid("joining-requests").count() == 0, f"{name}: prośby bez adresów i włącznika")
    _look(page, q, name, "prośby o dostęp", "7-dostep", ".view-inner")
    q.tid(tid("access-request-row").filter(has_text="Ola"), "request-grant").click(); tid("request-answer").fill("Miłego grania!")
    _look(page, q, name, "dawanie dostępu", "8-zgoda", "[data-testid=confirm-dialog]")
    tid("confirm-yes").click(); _toast(page, "ma pełny dostęp"); expect(tid("access-request-row")).to_have_count(1)
    expect(tid("desk-count-access")).to_be_hidden()  # została tylko własna prośba


def _comments(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("desk-tab-komentarze").click(); expect(tid("reported-delete")).to_have_count(1)
    q.check(tid("comments-enabled").count() == 0, f"{name}: zgłoszone komentarze bez włącznika")
    _look(page, q, name, "zgłoszone komentarze", "9-komentarze", ".view-inner")
    tid("reported-delete").click(); tid("confirm-yes").click(); expect(tid("reported-count")).to_have_text("Nie ma zgłoszonych komentarzy."); expect(tid("desk-count-comments")).to_be_hidden()
    q.go(page, "/?mock=1#/t/12", 700); expect(tid("comment-delete").first).to_be_attached()
    n = int(tid("comments-count").inner_text()); tid("comment-delete").first.click(); tid("confirm-yes").click(); expect(tid("comments-count")).to_have_text(str(n - 1))


def _client(page, q, name):
    """Klient widzi obsługę sklepu, nie osobę."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, OLA, "#/me/wiadomosci"); tid("support-open").filter(has_text="Pobieranie").click(); expect(tid("chat")).to_contain_text("Obsługa sklepu")
    q.check("Kasia" not in page.locator("#main").inner_text(), f"{name}: klient nie widzi, kto odpisał")


def _admin(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, "#/obsluga/zgloszenia"); page.wait_for_url("**#/settings/zgloszenia"); q.check(True, f"{name}: administrator z tego samego adresu trafia do Ustawień")
    q.cat(page, "wiadomosci"); row = tid("support-thread").filter(has_text="Pobieranie"); expect(row).to_contain_text("Kasia: Poprawione"); q.tid(row, "support-read").click()
    expect(tid("chat")).to_contain_text("Kasia (obsługa)"); q.check("ola@example.com" in tid("support-dialog").inner_text(), f"{name}: administrator widzi adres i kto odpisał"); page.keyboard.press("Escape")
    q.cat(page, "uzytkownicy"); log = tid("users-log")
    q.check(all(x in log.inner_text() for x in ("Usunięto komentarz", "Usunięto zgłoszenie utworu", "Kasia")), f"{name}: dziennik pokazuje, co usunął pomocnik")
    tid("settings-users-log").scroll_into_view_if_needed(); page.screenshot(path=q.OUT / f"pomocnik-{name}-10-dziennik.png")


def _areas(page, q, name):
    """Wyłączony dział znika pomocnikowi z otwartej strony; po wyłączeniu wszystkiego to zwykłe konto."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    refresh = "async () => { const { session } = await import(new URL('session.js', document.querySelector('script[type=module]').src).href); const { render } = await import(new URL('router.js', document.querySelector('script[type=module]').src).href); if (await session.refresh()) await render(); }"
    set_ = lambda **kw: (page.evaluate(CALL, ADMIN), page.evaluate(CALL, ["PUT", "/api/settings/helpers", kw]), page.evaluate(CALL, KASIA), page.evaluate(refresh), page.wait_for_timeout(300))  # noqa: E731
    tid("helpers-comments").uncheck(); expect(tid("helpers-comments")).to_be_enabled(); _toast(page, "Zapisano")
    tid("helpers-on").uncheck(); expect(tid("helpers-support")).to_be_hidden(); expect(tid("helpers-on")).to_be_enabled()
    _look(page, q, name, "pomocnicy wyłączeni", "11-wylaczeni", CARD)
    tid("helpers-on").check(); expect(tid("helpers-support")).to_be_visible(); expect(tid("helpers-comments")).not_to_be_checked()
    _as(page, q, KASIA, "#/obsluga/wiadomosci")
    q.check(tid("desk-tab-komentarze").count() == 0 and tid("desk-tab-dostep").count() == 1, f"{name}: wyłączony dział nie ma zakładki")
    set_(requests=False, access=False, emails=True)
    q.check(tid("desk-tab-dostep").count() == 0 and page.locator(".tabs").count() == 0 and tid("support-thread").count() == 2, f"{name}: jeden dział: bez zakładek")
    tid("support-read").first.click(); expect(tid("support-dialog")).to_contain_text("ola@example.com"); page.keyboard.press("Escape")
    q.check(True, f"{name}: za zgodą administratora widać adres")
    page.evaluate(CALL, ADMIN); page.evaluate(CALL, ["PUT", "/api/settings/support", {"on": False}]); set_()
    q.go(page, "/?mock=1#/", 200); q.go(page, "/?mock=1#/obsluga", 500); expect(tid("support-switched-off")).to_be_visible()
    page.evaluate(CALL, ADMIN); page.evaluate(CALL, ["PUT", "/api/settings/support", {"on": True}]); set_(on=False)
    q.check(not tid("nav-desk").is_visible() and not tid("nav-settings").is_visible() and "nie zajmuje się teraz" in page.locator("#view").inner_text(), f"{name}: po wyłączeniu pomocników konto jest zwykłe")
    set_(on=True, support=True, requests=True, access=True, comments=True, emails=False)


def _create(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, SET); tid("helper-add").click(); tid("helper-new").click()
    expect(tid("new-role")).to_have_value("helper"); q.check(tid("pick-dialog").count() == 0, f"{name}: zakładanie konta zastępuje wybór")
    _look(page, q, name, "nowe konto pomocnika", "12-nowe", "[data-testid=new-dialog]")
    tid("new-email").fill("tomek@example.com"); tid("new-name").fill("Tomek"); tid("new-submit").click(); tid("new-close").click()
    expect(tid("helper-row")).to_have_count(2); expect(tid("users-log-row").first).to_contain_text("jako pomocnik: Tomek")
    q.check(page.evaluate("document.activeElement.dataset.testid") == "helper-add", f"{name}: po zamknięciu fokus wraca na „Dodaj pomocnika”")


def _contrast(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate(CALL, OLA); page.evaluate(CALL, ["POST", "/api/me/support", {"subject": "Jeszcze coś", "text": "Halo?"}])
    _as(page, q, KASIA, "#/obsluga"); expect(tid("support-thread")).to_have_count(3)
    for theme, contrast in (("light", None), ("dark", None), ("light", "high"), ("dark", "high")):
        page.evaluate("([t, c]) => { const d = document.documentElement.dataset; d.theme = t; if (c) d.contrast = c; else delete d.contrast; }", [theme, contrast]); page.wait_for_timeout(300)
        got = page.evaluate(CONTRAST, contrast == "high")
        q.check(got["n"] > 3 and not got["bad"], f"{name}: „Obsługa”, {theme} {contrast or ''}: kontrast {got['bad'][:3]}")
        page.screenshot(path=q.OUT / f"pomocnik-{name}-motyw-{theme}-{contrast or 'zwykly'}.png")
