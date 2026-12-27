"""Poprawianie opisów na atrapie: okno na stronie utworu, okładka, powrót do pliku i lista w Ustawieniach."""
import base64
import re

from playwright.sync_api import expect

# Zapytanie do atrapy, bez przechodzenia przez interfejs.
CALL = """async ([method, url, body]) => { const { mockFetch } = await import(new URL('mock.js', document.querySelector('script[type=module]').src).href);
    const r = await mockFetch(url, { method, body: body && JSON.stringify(body) }); return r.json(); }"""
# Szeroki obraz większy niż limit boku: interfejs ma go zmniejszyć, zachowując proporcje.
PICTURE = """() => { const c = Object.assign(document.createElement('canvas'), { width: 2000, height: 1000 }); const g = c.getContext('2d');
    g.fillStyle = '#c2185b'; g.fillRect(0, 0, 2000, 1000); return c.toDataURL('image/png').split(',')[1]; }"""


def edits(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 500)
    call = lambda method, url, body=None: page.evaluate(CALL, [method, url, body])  # noqa: E731
    track = call("GET", "/api/tracks?q=yellow&limit=1")["items"][0]
    q.go(page, f"/?mock=1#/t/{track['id']}", 500)
    q.check(q.tid(page, "edit-open").count() == 0, f"{name}: gość nie widzi „Popraw opis”")
    q.mock_as(page, "admin")
    q.go(page, f"/?mock=1#/t/{track['id']}", 500)
    _dialog(page, q, name)
    _cover(page, q, name, base64.b64decode(page.evaluate(PICTURE)))
    _settings(page, q, name)
    ctx.close()


def _look(page, q, name, what, shot, root):
    page.wait_for_function("() => document.getAnimations().every((a) => a.playState !== 'running' || a.effect.getComputedTiming().iterations === Infinity)")
    q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {what}: bez poziomego przewijania, kontrolki mają nazwy {q.unnamed(page)[:3]}")
    small = page.evaluate("""root => [...document.querySelectorAll(`${root} :is(button, input, a.btn)`)].filter(e => e.getClientRects().length)
        .filter(e => (e.closest('label') || e).getBoundingClientRect().height < 44).map(e => e.dataset.testid || e.className)""", root)
    q.check(name != "telefon" or not small, f"{name}: {what}: cele dotyku ≥ 44 px {small[:4]}")
    page.screenshot(path=q.OUT / f"edits-{name}-{shot}.png")


def _focus(page):
    return page.evaluate("document.activeElement.dataset.testid")


def _dialog(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    dialog = tid("edit-dialog")
    tid("edit-open").focus(); page.keyboard.press("Enter")
    expect(dialog).to_be_visible()
    q.check(_focus(page) == "edit-title", f"{name}: fokus w polu tytułu")
    q.check("W pliku: ColdplayVEVO" in dialog.inner_text() and tid("edit-artist-back").is_visible() and not tid("edit-title-back").is_visible(), f"{name}: wartość z pliku obok, „Przywróć” tylko przy poprawionym polu")
    _look(page, q, name, "okno opisu", "1-okno", "[data-testid=edit-dialog]")
    page.keyboard.press("Shift+Tab"); page.keyboard.press("Shift+Tab")
    q.check(page.evaluate("document.querySelector('[data-testid=edit-dialog]').contains(document.activeElement)"), f"{name}: fokus nie wychodzi z okna")
    page.keyboard.press("Escape"); expect(dialog).to_have_count(0)
    q.check(_focus(page) == "edit-open", f"{name}: Esc zamyka, fokus wraca na przycisk")

    tid("edit-open").click()
    tid("edit-title").fill("  "); tid("edit-year").fill("98"); tid("edit-save").click()
    q.check(tid("edit-title-error").inner_text() == "Wpisz tytuł." and "czterema" in tid("edit-year-error").inner_text() and _focus(page) == "edit-title", f"{name}: błędy przy polach, fokus w pierwszym")
    tid("edit-title").fill("Żółty"); tid("edit-year").fill("2000"); tid("edit-artist-back").click()
    q.check(tid("edit-artist").input_value() == "ColdplayVEVO" and _focus(page) == "edit-artist", f"{name}: „Przywróć” wpisuje wartość z pliku")
    tid("edit-artist").fill("Coldplay")
    page.keyboard.press("Enter"); expect(dialog).to_have_count(0)
    expect(tid("product-title")).to_have_text("Żółty")
    expect(tid("edit-open")).to_be_focused()
    q.check("2000" in page.locator(".ph-facts").inner_text(), f"{name}: strona pokazuje nowy opis od razu")


def _cover(page, q, name, picture):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("edit-open").click()
    pick = lambda data, mime="image/png": tid("edit-cover-file").set_input_files({"name": "okladka.png", "mimeType": mime, "buffer": data})  # noqa: E731
    pick(b"to nie jest obraz")
    expect(tid("edit-cover-error")).to_contain_text("Nie można odczytać")
    pick(picture)
    expect(tid("edit-cover-note")).to_contain_text("niezapisana")
    q.check(tid("edit-cover-error").inner_text() == "", f"{name}: dobry obraz kasuje błąd")
    _look(page, q, name, "nowa okładka", "2-okladka", "[data-testid=edit-dialog]")
    tid("edit-save").click(); expect(tid("edit-dialog")).to_have_count(0)
    img = page.locator(".ph-cover img")
    expect(img).to_have_attribute("src", re.compile("^data:image/jpeg"))
    size = img.evaluate("async e => { await e.decode(); return [e.naturalWidth, e.naturalHeight]; }")
    q.check(size == [1400, 700], f"{name}: okładka zmniejszona z zachowaniem proporcji {size}")
    expect(tid("edit-open")).to_be_focused()


def _settings(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.cat(page, "biblioteka") if tid("settings-cat-biblioteka").count() else page.evaluate("location.hash = '#/settings/biblioteka'")
    rows = tid("edits-row")
    expect(rows).to_have_count(2)
    first = rows.first
    q.check(all(x in first.inner_text() for x in ("Żółty", "w pliku: Yellow", "w pliku: ColdplayVEVO", "Okładka: przesłana")), f"{name}: ostatnio poprawiony pierwszy, z wartościami z pliku")
    first.scroll_into_view_if_needed()
    _look(page, q, name, "lista poprawek", "3-lista", "[data-testid=settings-edits]")
    q.tid(first, "edits-undo").click(); tid("confirm-yes").click()
    expect(rows).to_have_count(1); expect(tid("edits-undo")).to_be_focused()
    tid("edits-undo").click(); tid("confirm-yes").click()
    expect(rows).to_have_count(0); expect(tid("edits-count")).to_be_focused()
    expect(tid("edits-count")).to_have_text("Żaden utwór nie ma poprawionego opisu.")
