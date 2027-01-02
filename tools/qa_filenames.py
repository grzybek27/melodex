"""Nazwy plików z opisu na atrapie: dopiero po włączeniu zapisu, lista starych i nowych nazw, zmiana z postępem i błędem, przywracanie, wyłączanie."""
from playwright.sync_api import expect

from qa_ending import looks
from qa_limits import ADMIN, _as, _look

CARD = "[data-testid=settings-filenames]"


def filenames(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    _as(page, q, ADMIN, "#/settings/biblioteka")
    for step in (_switch, _selected, _everything, _undo, _stop, _off):
        step(page, q, name)
    ctx.close()


def _count(page, q, tab):
    return int(q.tid(page, f"filenames-tab-{tab}").locator(".quality-n").inner_text())


def _tall(page, q, name, shot):
    w = 390 if name == "telefon" else 1440
    page.locator("#toasts").evaluate("e => e.replaceChildren()")
    page.set_viewport_size({"width": w, "height": 2200}); page.wait_for_timeout(300)
    q.tid(page, "settings-filenames").scroll_into_view_if_needed()
    page.screenshot(path=q.OUT / f"filenames-wysoki-{name}-{shot}.png")
    page.set_viewport_size({"width": w, "height": 844 if name == "telefon" else 900})


def _confirm(page, q, text):
    expect(q.tid(page, "confirm-dialog")).to_contain_text(text)
    q.tid(page, "confirm-yes").click()
    expect(q.tid(page, "confirm-dialog")).to_have_count(0)


def _done(page, q, text):
    expect(q.tid(page, "filenames-job-text")).to_contain_text(text, timeout=20_000)
    expect(q.tid(page, "filenames-stop")).to_be_hidden()
    expect(q.tid(page, "filenames-on")).to_be_enabled()


def _tab(page, q, tab):
    q.tid(page, f"filenames-tab-{tab}").click()
    expect(q.tid(page, f"filenames-tab-{tab}")).to_have_attribute("aria-pressed", "true")
    expect(q.tid(page, "filenames-info")).not_to_have_text("Wczytywanie…")


def _switch(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("settings-filenames").scroll_into_view_if_needed()
    expect(tid("filenames-need")).to_be_visible()
    q.check(tid("filenames-on").is_disabled() and not tid("filenames-list").is_visible(), f"{name}: bez zapisu w plikach tylko wskazówka, co włączyć")
    _look(page, q, name, "przed włączeniem zapisu", "filenames-0", CARD)
    tid("settings-files").scroll_into_view_if_needed()
    expect(tid("files-on")).to_be_enabled()
    tid("files-on").check()
    expect(tid("filenames-need")).to_be_hidden()
    expect(tid("filenames-on")).to_be_enabled()
    q.check(not tid("filenames-on").is_checked(), f"{name}: włączenie zapisu odblokowuje kartę, ale jej nie włącza")
    tid("filenames-on").check()
    expect(tid("filenames-row")).to_have_count(20)
    expect(tid("filenames-on")).to_be_focused()
    first = tid("filenames-row").first
    q.check("01. " in q.tid(first, "filenames-old").inner_text() and " - " in q.tid(first, "filenames-new").inner_text() and "/mnt/" in first.inner_text(), f"{name}: wiersz pokazuje dawną nazwę, nową i folder")
    q.check(page.locator("[data-testid=filenames-box]:checked").count() == 0 and tid("filenames-some").is_disabled(), f"{name}: nic nie jest zaznaczone z góry")
    _look(page, q, name, "lista", "filenames-1", CARD)
    _tall(page, q, name, "1")
    looks(page, q, name, "filenames-1", CARD)


def _selected(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    n = _count(page, q, "pending")
    for i in range(3):
        tid("filenames-box").nth(i).check()
    expect(tid("filenames-some")).to_have_text("Zmień zaznaczone (3)")
    tid("filenames-some").click()
    _confirm(page, q, "Zmienić nazwy 3 plików?")
    expect(tid("filenames-stop")).to_be_visible()
    q.check(tid("filenames-on").is_disabled() and tid("filenames-box").first.is_disabled(), f"{name}: w trakcie nic innego nie da się zmienić")
    _done(page, q, "Zmieniono nazwy: 2 pliki. Nie udało się: 1.")
    expect(tid("filenames-tab-pending").locator(".quality-n")).to_have_text(f" {n - 2}")
    q.check("otwarty w innym programie" in tid("filenames-errors").inner_text(), f"{name}: przy błędzie jest utwór i powód")
    _look(page, q, name, "po zmianie", "filenames-2", CARD)
    _tall(page, q, name, "2")
    tid("filenames-close").click()
    expect(tid("filenames-job")).to_be_hidden()


def _everything(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    n = _count(page, q, "pending")
    tid("filenames-more").click()
    expect(tid("filenames-row")).to_have_count(n)
    tid("filenames-every").click()
    _confirm(page, q, "także to, czego teraz nie widać")
    _done(page, q, f"Zmieniono nazwy: {n - 1}")
    q.check(_count(page, q, "pending") == 1 and _count(page, q, "history") == n + 1, f"{name}: zmienione znikają z listy")


def _undo(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _tab(page, q, "history")
    before = _count(page, q, "history")
    _look(page, q, name, "zmienione", "filenames-3", CARD)
    _tall(page, q, name, "3")
    tid("filenames-box").first.check()
    tid("filenames-some").click()
    _confirm(page, q, "Przywrócić nazwę 1 pliku?")
    _done(page, q, "Przywrócono nazwy: 1 plik")
    q.check(_count(page, q, "pending") == 2 and _count(page, q, "history") == before - 1, f"{name}: przywrócona nazwa znowu czeka na liście")


def _stop(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("filenames-all").check()
    tid("filenames-some").click()
    _confirm(page, q, "Przywrócić nazwy 20 plików?")
    tid("filenames-stop").click()
    _done(page, q, "Nietknięte")
    tid("filenames-forget").click()
    _confirm(page, q, "nie da się już przywrócić")
    expect(tid("filenames-info")).to_have_text("Nie ma jeszcze zmienionych nazw.")
    q.check(True, f"{name}: zatrzymanie i czyszczenie listy działają")


def _off(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("filenames-on").uncheck()
    expect(tid("filenames-tab-pending")).to_be_hidden()
    expect(tid("filenames-on")).to_be_focused()
    tid("filenames-on").check()
    expect(tid("filenames-tab-pending")).to_be_visible()
    tid("files-on").uncheck()
    expect(tid("filenames-tab-pending")).to_be_hidden()
    expect(tid("filenames-need")).to_be_visible()
    q.check(True, f"{name}: wyłączenie zapisu w plikach zamyka też tę kartę")
