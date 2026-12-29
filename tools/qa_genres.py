"""Podpowiedzi gatunku na atrapie: włączenie, pobieranie modelu, liczenie, wybór, cofanie, pomijanie, brak internetu."""
from playwright.sync_api import expect

from qa_ending import looks
from qa_limits import ADMIN, _as, _look

CARD = "[data-testid=settings-genres]"
ALL = 58   # tyle utworów bez gatunku ma atrapa


def genres(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    _as(page, q, ADMIN, "#/settings/biblioteka")
    q.tid(page, "settings-genres").scroll_into_view_if_needed()
    expect(q.tid(page, "genres-on")).to_be_enabled()
    for step in (_turn_on, _pick, _skip, _finish, _offline):
        step(page, q, name)
    ctx.close()


def _toast(page, text):
    expect(page.locator(".toast").last).to_contain_text(text)
    page.locator("#toasts").evaluate("e => e.replaceChildren()")


def _focus(page, testid):
    page.wait_for_function("t => document.activeElement?.dataset.testid === t", arg=testid)


def _turn_on(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.check(not tid("genres-on").is_checked() and tid("genres-state").is_hidden() and tid("genres-row").count() == 0 and tid("genres-count").is_hidden(), f"{name}: domyślnie wyłączone i puste")
    _look(page, q, name, "wyłączone", "genres-1", CARD)
    tid("genres-on").check()
    _toast(page, "Zapisano")
    _focus(page, "genres-on")
    expect(tid("genres-state")).to_contain_text("Pobieranie modelu: 90 z 258 MB", timeout=6000)
    expect(page.locator(f"{CARD} .progress")).to_have_attribute("aria-valuenow", "34")
    expect(tid("genres-state")).to_contain_text(f"Do sprawdzenia: {ALL} utworów. Liczy się w nocy, w godzinach 1:00–6:00.", timeout=9000)
    expect(page.locator(f"{CARD} .progress")).to_be_hidden()
    expect(tid("genres-count")).to_contain_text("Podpowiedzi pojawią się tutaj")
    tid("genres-run").click()
    expect(tid("genres-state")).to_contain_text("Liczy się teraz")
    expect(tid("genres-run")).to_have_text("Poczekaj do nocy")
    tid("genres-run").click()
    expect(tid("genres-run")).to_have_text("Policz teraz")
    _focus(page, "genres-run")
    tid("genres-run").click()
    expect(tid("genres-row")).to_have_count(30, timeout=20000)     # kolejne utwory dochodzą same
    expect(tid("genres-row")).to_have_count(ALL, timeout=20000)
    expect(tid("genres-state")).to_contain_text("Wszystkie utwory bez gatunku są sprawdzone.")
    expect(tid("genres-run")).to_be_hidden()
    q.check(f"Do wyboru: {ALL}" in tid("genres-count").inner_text() and tid("genres-pick").count() == 2 * ALL, f"{name}: każdy utwór ma dwie podpowiedzi, a liczba zgadza się z listą")


def _pick(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _look(page, q, name, "lista", "genres-2", CARD)
    looks(page, q, name, "genres-2-lista", CARD)
    tid("genres-play").first.click()
    expect(tid("genres-play").first).to_have_attribute("aria-pressed", "true")
    tid("genres-play").first.click()
    expect(tid("genres-play").first).to_have_attribute("aria-pressed", "false")
    second = tid("genres-row").nth(1)
    genre, follow = q.tid(second, "genres-pick").nth(1).inner_text(), tid("genres-row").nth(2).inner_text()
    title = second.locator("b").inner_text()
    q.tid(second, "genres-pick").nth(1).click()
    _toast(page, f"{title}: {genre}")
    _focus(page, "genres-pick")
    q.check(tid("genres-row").nth(1).inner_text() == follow and page.evaluate("document.activeElement.closest('li').querySelector('b').textContent") in follow, f"{name}: wiersz znika, a fokus jest na następnym")
    expect(tid("genres-count")).to_contain_text(f"Do wyboru: {ALL - 1}")
    expect(tid("genres-last")).to_contain_text("1 utwór")
    tid("genres-pick").first.click()
    _toast(page, ":")
    expect(tid("genres-count")).to_contain_text(f"Do wyboru: {ALL - 2}")
    for left in (ALL - 1, ALL):
        tid("genres-undo").click()
        _toast(page, "Cofnięto gatunek: 1 utwór")
        expect(tid("genres-count")).to_contain_text(f"Do wyboru: {left}")
    expect(tid("genres-last")).to_be_hidden()
    q.check(tid("genres-row").nth(1).locator("b").inner_text() == title, f"{name}: „Cofnij” przywraca utwory na ich miejsca")


def _skip(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("genres-skip").first.click()
    expect(tid("genres-skipped")).to_contain_text("Pominięte utwory: 1")
    expect(tid("genres-count")).to_contain_text(f"Do wyboru: {ALL - 1}")
    tid("genres-unskip").click()
    expect(tid("genres-skipped")).to_be_hidden()
    expect(tid("genres-count")).to_contain_text(f"Do wyboru: {ALL}")
    tid("genres-more").click()
    expect(tid("genres-row")).to_have_count(ALL); expect(tid("genres-more")).to_be_hidden()
    q.check(True, f"{name}: pominięte wracają, a „Pokaż więcej” dokłada resztę")


def _finish(page, q, name):
    """Gdy zostaje mało utworów, lista kończy się zwykłym zdaniem."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate("""async () => { const m = await import('./js/mock.js'); const r = await (await m.mockFetch('/api/settings/genres?limit=100')).json();
        await m.mockFetch('/api/settings/genres', { method: 'POST', body: JSON.stringify({ items: r.items.slice(1).map((i) => ({ id: i.id, genre: 'Pop' })) }) }); }""")
    q.go(page, "/?mock=1#/", 200)
    q.go(page, "/?mock=1#/settings/biblioteka", 300)
    tid("settings-genres").scroll_into_view_if_needed()
    expect(tid("genres-row")).to_have_count(1)
    tid("genres-pick").first.click()
    expect(tid("genres-count")).to_have_text("Nie ma utworów bez gatunku.")
    _focus(page, "genres-count")
    _look(page, q, name, "pusta lista", "genres-3", CARD)


def _offline(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate("window.__genresOffline(true)")
    tid("genres-on").uncheck(); _toast(page, "Zapisano")
    expect(tid("genres-state")).to_be_hidden()
    tid("genres-on").check(); _toast(page, "Zapisano")
    expect(tid("genres-state")).to_contain_text("Sprawdź, czy serwer ma dostęp do internetu.")
    expect(tid("genres-run")).to_have_text("Spróbuj ponownie")
    _look(page, q, name, "brak internetu", "genres-4", CARD)
    page.evaluate("window.__genresOffline(false)")
    tid("genres-run").click()
    expect(tid("genres-state")).to_contain_text("Pobieranie modelu", timeout=6000)
