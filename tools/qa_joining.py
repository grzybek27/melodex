"""Prośby o dostęp i kody dostępu na atrapie: gość, klient i administrator."""
from playwright.sync_api import expect

import qa_limits
from qa_limits import ADMIN, OLA, _as, _day
from qa_requests import CALL

EVIL = "Gram na weselach <img src=x onerror=alert(1)>"


def joining(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    for step in (_guest, _ask, _decline, _declined, _grant, _granted, _codes, _use, _spent, _off):
        step(page, q, name)
    ctx.close()


def _look(page, q, name, what, shot, root):
    qa_limits._look(page, q, name, what, f"dostep-{shot}", root)


def _toast(page, text):
    expect(page.locator(".toast").last).to_contain_text(text)


def _guest(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/kod/ABCD-1234", 500)
    href = tid("access-login").get_attribute("href")
    q.check("kod%2FABCD-1234" in href and "#/register" in tid("access-register").get_attribute("href"), f"{name}: gość wraca z logowania do kodu: {href}")


def _ask(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, OLA, "#/me/konto")
    expect(tid("access-open")).to_have_text("Uzyskaj pełny dostęp"); tid("access-open").click()
    expect(tid("access-state")).to_contain_text("fragmentów demo"); expect(tid("access-code-card")).to_be_visible()
    tid("request-note").fill(EVIL)
    _look(page, q, name, "strona dostępu", "1-strona", ".access-page")
    tid("request-send").click(); expect(tid("request-state")).to_contain_text("czeka na odpowiedź")
    q.check(EVIL in tid("access-request").inner_text(), f"{name}: wysłana prośba pokazuje treść jako tekst")
    tid("request-withdraw").click(); expect(tid("request-form")).to_be_visible()
    tid("request-note").fill(EVIL); tid("request-send").click(); expect(tid("request-state")).to_be_visible()
    q.go(page, "/?mock=1#/t/5", 600)
    note = tid("access-note").first; expect(note).to_have_text("Prośba o dostęp wysłana")
    q.check(note.get_attribute("href") == "#/dostep", f"{name}: przy utworze jest droga do pełnego dostępu")


def _decline(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, "#/settings")
    q.tid(tid("todo-access"), "todo-open").click()
    row = tid("access-request-row"); expect(row).to_have_count(1)
    q.check(EVIL in row.inner_text() and "ola@example.com" in row.inner_text(), f"{name}: prośba u administratora, treść jako tekst")
    _look(page, q, name, "prośby", "2-prosby", "[data-testid=settings-access-requests]")
    tid("request-decline").click(); tid("request-answer").fill("Napisz, skąd jesteś."); tid("confirm-yes").click()
    expect(tid("access-requests-empty")).to_be_visible(); _toast(page, "odmówiono")


def _declined(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, OLA, "#/dostep")
    expect(tid("request-answer")).to_have_text("Napisz, skąd jesteś.")
    q.check(tid("request-form").count() == 0 and _day(7)[0][:4] in tid("access-request").inner_text(), f"{name}: po odmowie widać odpowiedź i kiedy można poprosić ponownie")
    _bell(page, q, name, "Odpowiedź na prośbę o dostęp", "Tym razem odmowa", "Napisz, skąd jesteś.")
    page.evaluate(CALL, ["POST", "/api/me/access-request", {"note": "Jeszcze raz"}])  # atrapa nie pilnuje siedmiu dni


def _bell(page, q, name, title, *texts):
    """Odpowiedź administratora czeka pod dzwonkiem i prowadzi na stronę dostępu."""
    q.tid(page, "bell-open").click()
    row = q.tid(page, "bell-item").filter(has_text=title).first; expect(row).to_be_visible()
    text = row.inner_text()
    q.check(all(t in text for t in texts) and row.get_attribute("href") == "#/dostep", f"{name}: odpowiedź pod dzwonkiem: {text!r}")
    page.keyboard.press("Escape")


def _grant(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, "#/settings/uzytkownicy")
    tid("group-add").click(); tid("group-name").fill("Tylko demo"); tid("group-save").click(); expect(tid("group-row")).to_have_count(1)
    tid("request-grant").click(); q.check(not tid("grant-group").is_visible(), f"{name}: grupa bez pełnego dostępu nie jest podpowiadana")
    page.keyboard.press("Escape"); expect(tid("confirm-dialog")).to_have_count(0)
    tid("group-add").click(); tid("group-name").fill("DJ-e"); tid("group-full").check(); tid("group-save").click(); expect(tid("group-row")).to_have_count(2)
    tid("request-grant").click(); tid("grant-group").select_option(label="DJ-e")
    q.check(not tid("grant-until").is_visible(), f"{name}: nowa grupa jest od razu do wyboru i zastępuje własne zasady")
    tid("grant-group").select_option(""); tid("grant-until").fill(_day(10)[0])
    _look(page, q, name, "zgoda", "3-zgoda", "[data-testid=confirm-dialog]")
    tid("confirm-yes").click(); _toast(page, "ma pełny dostęp")
    expect(tid("user-row").filter(has_text="ola@")).to_contain_text(f"do {_day(10)[1]}")


def _granted(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, OLA, "#/dostep")
    expect(tid("access-state")).to_contain_text(f"do {_day(10)[1]} włącznie")
    q.check(tid("access-request").count() == 0 and tid("access-code-card").is_visible(), f"{name}: z pełnym dostępem zostaje samo pole na kod")
    _bell(page, q, name, "Masz pełny dostęp", f"Do {_day(10)[1]} włącznie")


def _codes(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, "#/settings/uzytkownicy")
    expect(tid("codes-count")).to_contain_text("Nie masz jeszcze"); tid("code-add").click()
    tid("code-count").fill("0"); tid("code-save").click(); expect(tid("code-count-error")).to_contain_text("od 1 do 200")
    tid("code-count").fill("1"); tid("code-own").fill("abc"); tid("code-save").click(); expect(tid("code-own-error")).to_contain_text("od 6 do 30")
    tid("code-own").fill("WESELE2027"); tid("code-note").fill("Wiosna"); tid("code-limit").fill("5")
    _look(page, q, name, "nowy kod", "4-nowy", "[data-testid=code-dialog]")
    tid("code-save").click(); expect(tid("code-made")).to_have_text("WESELE2027"); tid("codes-close").click()
    row = tid("code-row").filter(has_text="WESELE2027")
    text = row.inner_text(); q.check(all(x in text for x in ("30 dni", "5 na dzień", "Wiosna", "0 z 1", "Działa")), f"{name}: kod na liście mówi, co daje: {text!r}")
    tid("code-add").click(); tid("code-count").fill("3"); expect(tid("code-own")).to_be_hidden(); tid("code-group").select_option(label="DJ-e"); expect(tid("code-days")).to_be_hidden()
    tid("code-save").click(); expect(tid("code-made")).to_have_count(3)
    with page.expect_download() as d:
        tid("codes-csv").click()
    lines = open(d.value.path(), encoding="utf-8-sig").read().splitlines()
    q.check(len(lines) == 4 and "#/kod/" in lines[1] and "DJ-e" in lines[1], f"{name}: plik CSV z linkami: {lines[:2]}")
    _look(page, q, name, "utworzone kody", "5-gotowe", "[data-testid=code-dialog]")
    tid("codes-close").click(); expect(tid("code-row")).to_have_count(4)
    first = tid("code-row").first; q.tid(first, "code-switch").click(); expect(q.tid(tid("code-row").first, "code-state")).to_have_text("Wyłączony")
    _look(page, q, name, "lista kodów", "6-lista", "[data-testid=settings-codes]")
    q.tid(tid("code-row").first, "code-delete").click(); tid("confirm-yes").click(); expect(tid("code-row")).to_have_count(3)


def _use(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, OLA, "#/kod/wesele%202027")
    q.check(tid("access-code").input_value() == "wesele 2027" and not tid("code-use").is_visible(), f"{name}: link wpisuje kod, ale go nie używa")
    tid("access-code").fill("NIEMA-KODU"); tid("code-check").click(); expect(tid("access-code-error")).to_contain_text("Nie ma takiego kodu")
    tid("access-code").fill("wesele 2027"); tid("code-check").click()
    expect(tid("code-gives")).to_contain_text(f"do {_day(40)[1]}"); expect(tid("access-state")).to_contain_text(_day(10)[1])
    _look(page, q, name, "sprawdzony kod", "7-kod", ".access-page")
    tid("code-use").click(); expect(tid("access-state")).to_contain_text(_day(40)[1])
    q.check(page.url.endswith("#/dostep") and tid("access-code").input_value() == "", f"{name}: po użyciu kod znika z adresu i pola")
    tid("access-code").fill("WESELE2027"); tid("code-check").click(); expect(tid("access-code-error")).to_contain_text("masz już wykorzystany")


def _spent(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, "#/settings/uzytkownicy")
    row = tid("code-row").filter(has_text="WESELE2027"); expect(q.tid(row, "code-state")).to_have_text("Wykorzystany")
    q.tid(row, "code-uses").click(); expect(tid("code-uses-dialog")).to_contain_text("Ola"); page.keyboard.press("Escape")
    for box in ("joining-requests", "joining-codes"):
        tid(box).uncheck(); expect(tid(box)).to_be_enabled(); _toast(page, "Wyłączono")
    page.reload(wait_until="networkidle"); expect(tid("joining-codes")).to_be_enabled()
    q.check(not tid("joining-codes").is_checked() and not tid("joining-requests").is_checked(), f"{name}: wyłączenie zostaje po odświeżeniu")


def _off(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, OLA, "#/me/konto")
    expect(tid("access-info")).to_be_visible()
    q.check(tid("access-open").count() == 0, f"{name}: po wyłączeniu klient nie widzi ani próśb, ani kodów")
    q.go(page, "/?mock=1#/dostep", 400); q.check(tid("access-code-card").count() == 0, f"{name}: strona dostępu nie ma pola na kod")
