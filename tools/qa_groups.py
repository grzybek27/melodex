"""Grupy kont na atrapie: tworzenie, przypisywanie, zmiana zasad, nowe konta, ogłoszenie dla grupy i widok członka."""
from playwright.sync_api import expect

import qa_limits
from qa_limits import ADMIN, OLA, _as, _day, _open

EVIL = "DJ-e <img src=x onerror=alert(1)>"


def groups(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    for step in (_make, _assign, _account, _defaults, _notice, _member, _delete):
        step(page, q, name)
    ctx.close()


def _look(page, q, name, what, shot, root):
    qa_limits._look(page, q, name, what, f"grupy-{shot}", root)


def _toast(page, text):
    expect(page.locator(".toast").last).to_contain_text(text)


def _make(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, "#/settings/uzytkownicy")
    expect(tid("groups-empty")).to_be_visible(); expect(tid("user-row")).to_have_count(3)
    q.check(not tid("users-group").is_visible() and not tid("defaults-group").is_visible(), f"{name}: bez grup nie ma pustych list wyboru")
    tid("group-add").click()
    q.check(page.evaluate("document.activeElement.dataset.testid") == "group-name" and not tid("group-term").is_visible(), f"{name}: nowa grupa zaczyna od nazwy, terminy dopiero przy pełnym dostępie")
    tid("group-save").click(); expect(tid("group-name-error")).to_contain_text("Wpisz nazwę")
    tid("group-name").fill(EVIL); tid("group-note-text").fill("Faktury co miesiąc"); tid("group-full").check()
    tid("group-term").select_option("days"); tid("group-save").click(); expect(tid("group-days-error")).to_contain_text("Wpisz liczbę dni")
    tid("group-days").fill("30"); tid("group-limit").fill("5")
    _look(page, q, name, "nowa grupa", "1-okno", "[data-testid=group-dialog]")
    tid("group-save").click(); expect(tid("group-row")).to_have_count(1)
    text = tid("group-row").inner_text()
    q.check(EVIL in text and "30 dni od przypisania" in text and "5 na dzień" in text and "Faktury" in text and tid("group-members").is_disabled(), f"{name}: grupa na liście, nazwa jako tekst: {text!r}")
    q.check(page.evaluate("document.activeElement.dataset.testid") == "group-add", f"{name}: po utworzeniu fokus wraca na „Dodaj grupę”")
    tid("group-add").click(); tid("group-name").fill(EVIL.upper()); tid("group-save").click(); expect(tid("group-name-error")).to_contain_text("Jest już grupa")
    tid("group-name").fill("Stali klienci"); tid("group-save").click(); expect(tid("group-row")).to_have_count(2)


def _assign(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    rows = tid("user-row")
    tid("users-pick-page").check(); tid("bulk-group").click()
    tid("bulk-group-id").select_option(label=EVIL); expect(tid("bulk-group-id-hint")).to_contain_text("30 dni od przypisania")
    _look(page, q, name, "przypisywanie", "2-przypisz", "[data-testid=confirm-dialog]")
    tid("confirm-yes").click(); expect(tid("confirm-dialog")).to_have_count(0)
    ola = rows.filter(has_text="ola@")
    expect(ola).to_contain_text(f"grupa: {EVIL}"); expect(ola).to_contain_text(f"do {_day(30)[1]}"); expect(ola).to_contain_text("5 na dzień")
    expect(tid("group-members").first).to_have_text("2 konta")
    tid("users-group").select_option("0"); expect(rows).to_have_count(1)
    tid("group-members").first.click(); expect(rows).to_have_count(2)
    q.check(tid("users-group").input_value() != "0" and page.evaluate("document.activeElement.dataset.testid") == "users-group", f"{name}: liczba kont otwiera listę członków")
    _look(page, q, name, "lista grup", "3-lista", "[data-testid=settings-groups]")
    _look(page, q, name, "lista kont", "4-konta", "[data-testid=settings-users]")
    tid("group-edit").first.click(); expect(tid("group-warning")).to_contain_text("2 konta")
    tid("group-limit").fill("8"); tid("group-save").click()
    expect(ola).to_contain_text("8 na dzień")
    expect(tid("users-log-row").first).to_contain_text("Zmieniono grupę")  # dziennik odświeża się osobno
    log = tid("users-log-row").all_inner_texts()
    q.check("Zmieniono grupę" in log[0] and any("Przypisano do grupy" in x and "Ola" in x for x in log), f"{name}: dziennik: {log[:2]}")
    tid("users-clear").click(); expect(rows).to_have_count(3)


def _account(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    row = _open(page, q, "ola@")
    q.check(not tid("user-until").count() and "Tak ustala grupa" in tid("user-dialog").inner_text() and tid("user-group-save").inner_text() == "Licz dni od nowa", f"{name}: konto w grupie nie ma własnych pól dostępu")
    _look(page, q, name, "okno konta", "5-konto", "[data-testid=user-dialog]")
    tid("user-group").select_option(""); tid("user-group-save").click(); expect(tid("user-until")).to_be_visible()
    q.check(tid("user-until").input_value() == _day(30)[0] and tid("user-limit").input_value() == "8", f"{name}: po wypisaniu zostaje dotychczasowy dostęp")
    tid("user-group").select_option(label="Stali klienci"); tid("user-group-save").click(); expect(tid("user-group-badge")).to_have_text("Stali klienci")
    q.check("Tylko demo" in tid("user-dialog").inner_text(), f"{name}: grupa bez pełnego dostępu zostawia demo")
    page.keyboard.press("Escape"); expect(row).to_contain_text("grupa: Stali klienci")
    tid("users-clear").click()


def _defaults(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("defaults-group").select_option(label=EVIL)
    q.check(not tid("defaults-full").is_visible(), f"{name}: wybrana grupa zastępuje dostęp nowych kont")
    _look(page, q, name, "nowe konta w grupie", "6-nowe", "[data-testid=settings-users-defaults]")
    tid("defaults-save").click(); _toast(page, "tylko nowych kont")
    tid("user-create").click(); expect(tid("new-group")).to_be_visible()
    expect(tid("new-group").locator("option:checked")).to_have_text(EVIL)
    q.check(not tid("new-until").is_visible(), f"{name}: nowe konto podpowiada grupę")
    tid("new-role").select_option("admin"); expect(tid("new-group")).to_be_hidden(); tid("new-role").select_option("user")
    _look(page, q, name, "nowe konto", "7-dodaj", "[data-testid=new-dialog]")
    tid("new-email").fill("dj@example.com"); tid("new-name").fill("Nowy DJ"); tid("new-submit").click(); expect(tid("new-done")).to_be_visible(); tid("new-close").click()
    expect(tid("user-row").filter(has_text="dj@")).to_contain_text("8 na dzień")


def _notice(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("group-edit").nth(1).click(); tid("group-visible").check(); tid("group-save").click(); _toast(page, "Zapisano grupę")
    q.go(page, "/?mock=1#/settings/sklep", 600)
    tid("notice-text").fill("Tylko dla stałych klientów"); q.check(not tid("notice-group").is_visible(), f"{name}: wybór grupy tylko dla ogłoszenia do grupy")
    tid("notice-audience").select_option("group"); tid("notice-save").click(); expect(tid("notice-group-error")).to_contain_text("Wybierz grupę")
    tid("notice-group").select_option(label="Stali klienci")
    _look(page, q, name, "ogłoszenie dla grupy", "8-ogloszenie", "[data-testid=settings-notice]")
    tid("notice-save").click(); _toast(page, "Opublikowano")
    expect(tid("notice-group").locator("option:checked")).to_have_text("Stali klienci")
    q.go(page, "/?mock=1#/", 600); q.check(page.locator("#main .shop-notice").count() == 0, f"{name}: administrator spoza grupy nie widzi ogłoszenia")


def _member(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, OLA, "#/me/konto")
    expect(tid("group-info")).to_have_text("Grupa: Stali klienci")
    q.check("Faktury" not in page.content(), f"{name}: członek nie widzi notatki")
    q.go(page, "/?mock=1#/", 600); expect(page.locator("#main .shop-notice")).to_contain_text("Tylko dla stałych klientów")


def _delete(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, "#/settings/uzytkownicy")
    expect(tid("group-row")).to_have_count(2)
    tid("group-edit").first.click(); tid("group-delete").click()
    q.check("zachowają obecny dostęp" in tid("confirm-dialog").inner_text(), f"{name}: przed usunięciem wiadomo, co z kontami")
    tid("confirm-yes").click(); expect(tid("group-row")).to_have_count(1)
    row = tid("user-row").filter(has_text="Marek")
    expect(row).not_to_contain_text("grupa:"); expect(row).to_contain_text("8 na dzień")
    q.check(tid("defaults-group").input_value() == "", f"{name}: usunięta grupa znika z ustawień nowych kont")
