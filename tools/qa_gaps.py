"""Lista braków na atrapie: liczby, uzupełnianie po kolei (podpowiedź, własna wartość, pominięcie, cofnięcie), okładki, teksty, włącznik."""
from playwright.sync_api import expect

from qa_ending import looks
from qa_limits import ADMIN, _as, _look

CARD, BOX = "[data-testid=settings-gaps]", "[data-testid=gap-dialog]"
WORDS = "Pierwszy wers piosenki\nDrugi wers jest inny\nTrzeci kończy całość"


def gaps(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    _as(page, q, ADMIN, "#/settings/biblioteka")
    q.tid(page, "settings-gaps").scroll_into_view_if_needed()
    expect(q.tid(page, "gaps-list")).to_be_visible()
    for step in (_card, _year, _album, _cover, _lyrics, _switch):
        step(page, q, name)
    ctx.close()


def _n(page, q, kind):
    return int("".join(c for c in q.tid(page, f"gaps-row-{kind}").locator("b").inner_text() if c.isdigit()) or 0)


def _open(page, q, kind):
    q.tid(page, f"gaps-open-{kind}").click()
    expect(q.tid(page, "gap-track")).to_be_visible()


def _where(page, q, text):
    expect(q.tid(page, "gap-where")).to_contain_text(text)
    expect(page.locator("[data-testid=gap-stage]:not([inert])")).to_have_count(1)
    expect(q.tid(page, "gap-stage")).not_to_contain_text("null")
    expect(q.tid(page, "gap-track")).to_be_visible()


def _focus(page):
    page.wait_for_timeout(80)
    return page.evaluate("document.activeElement.dataset.testid")


def _card(page, q, name):
    numbers = {k: _n(page, q, k) for k in ("cover", "album", "year", "genre", "lyrics")}
    q.check(all(numbers.values()), f"{name}: liczby braków {numbers}")
    _look(page, q, name, "karta braków", "braki-karta", CARD)
    looks(page, q, name, "braki-karta", CARD)


def _year(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    before = _n(page, q, "year")
    _open(page, q, "year")
    q.check(tid("gap-where").inner_text() == f"1 z {before}" and tid("gap-prev").is_disabled() and _focus(page) == "gap-value", f"{name}: od pierwszego, z fokusem w polu")
    _look(page, q, name, "uzupełnianie roku", "braki-rok", BOX)
    looks(page, q, name, "braki-rok", BOX)
    if name == "telefon":
        size = page.viewport_size; page.set_viewport_size({"width": 320, "height": 640})
        tid("gap-save").focus(); tid("gap-value").focus(); page.wait_for_timeout(300)
        hid = page.evaluate("() => document.querySelector('[data-testid=gap-value]').getBoundingClientRect().bottom - document.querySelector('.gap-foot').getBoundingClientRect().top")
        q.check(hid <= 1, f"{name}, 320px: przyciski nie zasłaniają pola ({hid:.0f})")
        page.set_viewport_size(size)
    first = tid("gap-track").locator("b").inner_text()
    tid("gap-play").click(); page.wait_for_timeout(600)
    q.check(page.evaluate("async () => (await import(new URL('player.js', document.querySelector('script[type=module]').src).href)).player.playing"), f"{name}: utwór gra z okna")
    tid("gap-save").click(); expect(tid("gap-value-error")).to_contain_text("czterema cyframi")
    tid("gap-value").fill("99"); tid("gap-save").click(); expect(tid("gap-value-error")).to_contain_text("czterema cyframi")
    tid("gap-value").fill("1999"); page.keyboard.press("Enter"); _where(page, q, f"2 z {before}")
    q.check(not page.evaluate("async () => (await import(new URL('player.js', document.querySelector('script[type=module]').src).href)).player.playing"), f"{name}: przejście dalej zatrzymuje poprzedni utwór")
    tid("gap-value").fill("2001"); tid("gap-skip").click(); _where(page, q, f"3 z {before}")
    tid("gap-prev").click(); _where(page, q, f"2 z {before}")
    q.check(tid("gap-value").input_value() == "2001", f"{name}: pominięte pole pamięta, co wpisano")
    tid("gap-prev").click(); _where(page, q, f"1 z {before}")
    expect(tid("gap-undo")).to_be_visible()
    q.check(tid("gap-track").locator("b").inner_text() == first and tid("gap-value").input_value() == "1999" and not tid("gap-leave").is_visible(), f"{name}: zapisany utwór ma swoją wartość i „Cofnij zapis”")
    _look(page, q, name, "zapisany utwór", "braki-zapisane", BOX)
    tid("gap-undo").click(); expect(tid("gap-undo")).to_have_count(0); expect(tid("gap-value")).to_have_value("")
    tid("gap-value").fill("1987"); tid("gap-save").click(); _where(page, q, f"2 z {before}")
    tid("gap-leave").click(); _where(page, q, f"3 z {before}")
    page.keyboard.press("Escape"); expect(tid("gap-dialog")).to_have_count(0)
    expect(tid("gaps-row-year").locator("b")).to_contain_text(str(before - 2))
    q.check("uzupełniania: 1" in tid("gaps-skipped-year").inner_text() and _focus(page) == "gaps-open-year", f"{name}: liczba spadła, pominięty na stałe ma swój licznik, fokus wraca na przycisk")
    tid("gaps-unskip-year").click(); expect(tid("gaps-skipped-year")).to_be_hidden()
    q.check(_n(page, q, "year") == before - 1, f"{name}: pominięte wracają na listę")


def _album(page, q, name):
    """Podpowiedzi z biblioteki; po ostatnim utworze jest podsumowanie."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    total = _n(page, q, "album")
    _open(page, q, "album")
    filled = 0
    for i in range(1, total + 1):
        _where(page, q, f"{i} z {total}")
        if tid("gap-hint").count() and not filled:
            _look(page, q, name, "podpowiedzi albumu", "braki-album", BOX)
            tid("gap-hint").first.click()
            q.check(tid("gap-value").input_value() == tid("gap-hint").first.locator("b").inner_text() and _focus(page) == "gap-save", f"{name}: podpowiedź wpisuje się w pole, a fokus czeka na „Zapisz”")
            tid("gap-save").click(); filled = 1
        else:
            tid("gap-skip").click()
    expect(tid("gap-summary")).to_have_text(f"Uzupełnione: {filled}. Pominięte: {total - filled}. Pominięte zostają na liście braków.")
    _look(page, q, name, "podsumowanie", "braki-koniec", BOX)
    tid("gap-done").click(); expect(tid("gap-dialog")).to_have_count(0)
    expect(tid("gaps-row-album").locator("b")).to_contain_text(str(total - filled))
    q.check(filled == 1, f"{name}: były podpowiedzi")


def _cover(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    total = _n(page, q, "cover")
    _open(page, q, "cover")
    i = 1
    while not tid("gap-hint").count() and i < total:
        tid("gap-skip").click(); i += 1; _where(page, q, f"{i} z {total}")
    tid("gap-save").click(); expect(tid("gap-error")).to_have_text("Wybierz obraz.")
    tid("gap-hint").first.click()
    q.check(tid("gap-hint").first.get_attribute("aria-pressed") == "true" and not tid("gap-error").inner_text(), f"{name}: okładka z innego utworu jest wybrana")
    _look(page, q, name, "okładki do wyboru", "braki-okladka", BOX)
    if name == "telefon":
        size = page.viewport_size; page.set_viewport_size({"width": 320, "height": 640})
        tid("gap-file-open").scroll_into_view_if_needed()
        out = page.evaluate("() => document.querySelector('[data-testid=gap-file-open]').getBoundingClientRect().right - document.querySelector('.gap-foot').getBoundingClientRect().right")
        q.check(out <= 0, f"{name}, 320px: „Wybierz obraz” mieści się w oknie ({out:.0f})")
        page.screenshot(path=q.OUT / "braki-obraz-320.png")
        page.set_viewport_size(size)
    tid("gap-save").click(); i += 1; _where(page, q, f"{i} z {total}")
    png = page.evaluate("() => { const c = document.createElement('canvas'); c.width = c.height = 400; const g = c.getContext('2d'); g.fillStyle = '#0a8'; g.fillRect(0, 0, 400, 400); return c.toDataURL('image/png').split(',')[1]; }")
    tid("gap-file").set_input_files({"name": "okladka.png", "mimeType": "image/png", "buffer": __import__("base64").b64decode(png)})
    expect(tid("gap-stage")).to_contain_text("Jeszcze niezapisana")
    tid("gap-save").click(); _where(page, q, f"{i + 1} z {total}")
    page.keyboard.press("Escape"); expect(tid("gaps-row-cover").locator("b")).to_contain_text(str(total - 2))


def _lyrics(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    total = _n(page, q, "lyrics")
    _open(page, q, "lyrics")
    tid("gap-save").click(); expect(tid("gap-error")).to_contain_text("Wklej tekst")
    tid("gap-value").fill("la"); tid("gap-save").click(); expect(tid("gap-error")).to_contain_text("nie wygląda na tekst")
    tid("gap-value").fill(WORDS)
    _look(page, q, name, "wpisywanie tekstu", "braki-tekst", BOX)
    page.keyboard.press("Escape"); expect(tid("gap-dialog")).to_have_count(0)
    _open(page, q, "lyrics")
    q.check(tid("gap-value").input_value() == WORDS, f"{name}: zamknięcie okna nie gubi wpisanego tekstu")
    tid("gap-save").click(); _where(page, q, f"2 z {total}")
    tid("gap-prev").click(); _where(page, q, f"1 z {total}")
    expect(tid("gap-value")).to_have_value(WORDS)
    page.keyboard.press("Escape"); expect(tid("gaps-row-lyrics").locator("b")).to_contain_text(str(total - 1))


def _switch(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("gaps-on").click(); expect(tid("gaps-list")).to_be_hidden(); expect(tid("gaps-note")).to_be_hidden()
    page.wait_for_timeout(200); q.check(_focus(page) == "gaps-on", f"{name}: po wyłączeniu znika lista, fokus zostaje na przełączniku")
    tid("gaps-on").click(); expect(tid("gaps-list")).to_be_visible()
