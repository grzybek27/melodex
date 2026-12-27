"""Poprawianie opisów wielu utworów naraz na atrapie: pasek zaznaczania, okno w dwóch krokach, „Cofnij” i Ustawienia."""
import base64

from playwright.sync_api import expect

from qa_edits import PICTURE, _focus, _look

BIG = "/?mock=1#/c/new"


def bulk(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.mock_as(page, "full")
    q.go(page, BIG, 700)
    tid("select-start").click()
    q.check(tid("select-edit").count() == 0, f"{name}: zwykłe konto nie widzi „Popraw opisy”")
    q.mock_as(page, "admin")
    q.go(page, BIG, 700)
    cards = _bar(page, q, name)
    _dialog(page, q, name, cards)
    _settings(page, q, name)
    _list(page, q, name)
    ctx.close()


def _bar(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    before = _cards(page, q)
    tid("select-start").click()
    q.check(tid("select-edit").is_disabled(), f"{name}: bez wyboru „Popraw opisy” jest nieaktywne")
    for i in range(3):
        tid("select-box").nth(i).click()
    size = page.viewport_size
    for w in ((390, 360, 320) if name == "telefon" else (1440, 1100, 800)):
        page.set_viewport_size({"width": w, "height": size["height"]}); page.wait_for_timeout(150)
        bar = tid("select-bar").bounding_box()
        cut = page.evaluate("[...document.querySelectorAll('.select-bar button')].filter(b => b.getClientRects().length && b.scrollWidth > b.clientWidth + 1).map(b => b.dataset.testid)")
        q.check(q.overflow(page) <= 1 and bar["x"] >= 0 and bar["x"] + bar["width"] <= w and not cut, f"{name}: pasek z „Popraw opisy” mieści się przy {w} px {cut}")
        page.screenshot(path=q.OUT / f"bulk-{name}-1-pasek-{w}.png")
    page.set_viewport_size(size)
    return before


def _cards(page, q):
    return [(c.inner_text(), c.locator("img").count() and c.locator("img").first.get_attribute("src")) for c in q.tid(page, "product-card").all()[:3]]


def _dialog(page, q, name, before):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    dialog = tid("bulk-dialog")
    tid("select-edit").focus(); page.keyboard.press("Enter")
    expect(dialog).to_be_visible()
    q.check(_focus(page) == "bulk-artist-on" and "3 utwory" in dialog.inner_text(), f"{name}: okno mówi, ile utworów, fokus na pierwszym polu wyboru")
    q.check("Teraz różne: " in tid("bulk-artist-now").inner_text() and not tid("bulk-artist-value").is_visible(), f"{name}: widać obecne wartości, pola są wyłączone")
    q.check(tid("bulk-title-on").count() == 0, f"{name}: tytułu nie da się zmienić wszystkim naraz")
    _look(page, q, name, "wybór pól", "bulk-2-pola", "[data-testid=bulk-dialog]")
    tid("bulk-next").click()
    expect(tid("bulk-none")).to_have_text("Włącz przynajmniej jedno pole.")
    page.keyboard.press("Escape"); expect(dialog).to_have_count(0)
    q.check(_focus(page) == "select-edit" and tid("select-bar").is_visible(), f"{name}: Esc zamyka okno, zaznaczenie zostaje")

    tid("select-edit").click()
    tid("bulk-artist-on").check(); tid("bulk-next").click()
    expect(tid("bulk-artist-value-error")).to_have_text("Wpisz wykonawcę.")
    tid("bulk-artist-on").uncheck()
    tid("bulk-album-on").check()
    q.check(_focus(page) == "bulk-album-value", f"{name}: po włączeniu fokus w polu")
    tid("bulk-album-value").fill("Wspólny album")
    tid("bulk-year-on").check(); tid("bulk-year-value").fill("1994")
    tid("bulk-cover-on").check(); tid("bulk-next").click()
    expect(tid("bulk-cover-error")).to_have_text("Wybierz obraz.")
    tid("bulk-cover-file").set_input_files({"name": "o.png", "mimeType": "image/png", "buffer": base64.b64decode(page.evaluate(PICTURE))})
    expect(tid("bulk-cover-pic")).to_be_visible()
    tid("bulk-cover-pic").scroll_into_view_if_needed()
    _look(page, q, name, "włączone pola", "bulk-3-wypelnione", "[data-testid=bulk-dialog]")
    tid("bulk-next").click()
    expect(tid("bulk-summary")).to_contain_text("3 utworów")
    changes = tid("bulk-change").all_inner_texts()
    q.check(len(changes) == 3 and "Wspólny album" in changes[0] and "1994" in changes[1] and "Okładka" in changes[2] and _focus(page) == "bulk-summary", f"{name}: podsumowanie tylko włączonych pól {changes}")
    _look(page, q, name, "podsumowanie", "bulk-4-podsumowanie", "[data-testid=bulk-dialog]")
    tid("bulk-back").click()
    q.check(tid("bulk-album-value").input_value() == "Wspólny album", f"{name}: „Wróć” zachowuje wpisane wartości")
    tid("bulk-next").focus(); page.keyboard.press("Tab")
    q.check(page.evaluate("document.querySelector('[data-testid=bulk-dialog]').contains(document.activeElement)"), f"{name}: fokus nie wychodzi z okna")
    tid("bulk-next").click(); tid("bulk-save").click()
    expect(dialog).to_have_count(0); expect(tid("select-bar")).to_have_count(0)
    toast = page.locator(".toast", has_text="Poprawiono opis: 3 utwory")
    expect(toast).to_be_visible()
    expect(page.locator("[data-testid=product-card] img[src^='data:image/jpeg']")).to_have_count(3)
    page.screenshot(path=q.OUT / f"edits-{name}-bulk-5-zapisane.png")
    toast.locator("button").click()
    expect(page.locator(".toast", has_text="Przywrócono poprzednie opisy")).to_be_visible()
    expect(page.locator("[data-testid=product-card] img[src^='data:image/jpeg']")).to_have_count(0)  # strona odświeża się tuż po powiadomieniu
    now = _cards(page, q)
    q.check(now == before, f"{name}: „Cofnij” przywraca opisy i okładki {'' if now == before else [str(x)[:120] for x in (now, before)]}")

    # Drugi raz to samo i bez zmian: zapis nieaktywny.
    tid("select-start").click(); tid("select-box").nth(0).click(); tid("select-box").nth(1).click()
    tid("select-edit").click(); tid("bulk-genre-on").check(); tid("bulk-genre-value").fill("Próbny"); tid("bulk-next").click(); tid("bulk-save").click()
    expect(dialog).to_have_count(0); page.wait_for_timeout(400)
    tid("select-start").click(); tid("select-box").nth(0).click(); tid("select-box").nth(1).click()
    tid("select-edit").click()
    expect(tid("bulk-genre-now")).to_have_text("Teraz: Próbny")
    tid("bulk-genre-on").check(); tid("bulk-next").click()
    expect(tid("bulk-summary")).to_contain_text("Nic się nie zmieni")
    q.check(tid("bulk-save").is_disabled(), f"{name}: nie ma czego zapisać, więc przycisk jest nieaktywny")
    page.keyboard.press("Escape"); tid("select-cancel").click()


def _settings(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate("location.hash = '#/settings/biblioteka'")
    expect(tid("edits-last")).to_contain_text("2 utwory · gatunek")
    marked = page.get_by_text("Gatunek: Próbny")
    q.check(marked.count() == 2, f"{name}: lista pokazuje wspólną zmianę")
    tid("edits-last").scroll_into_view_if_needed()
    _look(page, q, name, "ostatnia wspólna zmiana", "bulk-6-ustawienia", "[data-testid=settings-edits]")
    tid("edits-last-undo").click(); tid("confirm-yes").click()
    expect(tid("edits-last")).to_be_hidden(); expect(tid("edits-count")).to_be_focused()
    q.check(page.locator(".toast-action").count() == 0, f"{name}: nieaktualne „Cofnij” w powiadomieniu znika")
    q.check(marked.count() == 0, f"{name}: cofnięcie z Ustawień odświeża listę")


def _list(page, q, name):
    """Na liście pasek ma najwięcej przycisków: dodaj, ZIP, popraw i usuń."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate("location.hash = '#/list/12'")
    page.wait_for_timeout(700)
    if not tid("select-start").count():
        q.check(False, f"{name}: lista bez „Zaznacz”")
        return
    tid("select-start").click(); tid("select-box").nth(0).click()
    size = page.viewport_size
    for w in ((390, 320) if name == "telefon" else (1440, 800)):
        page.set_viewport_size({"width": w, "height": size["height"]}); page.wait_for_timeout(150)
        cut = page.evaluate("[...document.querySelectorAll('.select-bar button')].filter(b => b.getClientRects().length && b.scrollWidth > b.clientWidth + 1).map(b => b.dataset.testid)")
        q.check(q.overflow(page) <= 1 and not cut and tid("select-edit").is_visible(), f"{name}: pasek na liście mieści się przy {w} px {cut}")
        page.screenshot(path=q.OUT / f"bulk-{name}-7-lista-{w}.png")
    page.set_viewport_size(size)
