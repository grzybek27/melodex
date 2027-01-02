"""Porównywanie kopii, podmiana pliku i kosz na dowolny utwór, na atrapie."""
from playwright.sync_api import expect

from qa_limits import ADMIN, _as


def swap(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    _as(page, q, ADMIN, "#/t/5")
    expect(q.tid(page, "product-title")).to_be_visible()
    q.check(q.tid(page, "file-open").count() == 0, f"{name}: bez zapisu w plikach nie ma przycisku „Plik”")
    _hash(page, "#/settings/biblioteka")
    for step in (_listen_only, _on, _compare, _replace, _trash, _bulk, _bin):
        step(page, q, name)
    ctx.close()


def _hash(page, to):
    page.evaluate("h => { location.hash = h; }", to); page.wait_for_timeout(500)


def _look(page, q, name, shot, area):
    for w in ((390, 320) if name == "telefon" else (1440,)):
        page.set_viewport_size({"width": w, "height": 844 if name == "telefon" else 900}); page.wait_for_timeout(200)
        wide = page.evaluate("(s) => { const r = document.querySelector(s); return [r, ...r.querySelectorAll('*')].filter(e => e.getClientRects().length && e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX !== 'hidden' && !['INPUT', 'I', 'svg', 'SPAN', 'CODE', 'B'].includes(e.tagName)).map(e => e.className || e.tagName).slice(0, 4); }", area)
        q.check(q.overflow(page) <= 1 and not q.unnamed(page) and not wide, f"{name}: {shot}, {w}px: nic nie wystaje, przyciski mają nazwy {q.unnamed(page)} {wide}")
        if name == "telefon":
            small = page.evaluate("""(s) => [...document.querySelectorAll(`${s} button, ${s} label`)].filter(e => e.getClientRects().length)
                .filter(e => { const r = e.getBoundingClientRect(); return r.height < 43.5; }).map(e => e.dataset.testid || e.getAttribute('aria-label') || e.textContent)""", area)
            q.check(not small, f"telefon: {shot}, {w}px: pola dotyku ≥ 44 px {small[:4]}")
        page.screenshot(path=q.OUT / f"swap-{name}-{shot}-{w}.png")
    page.set_viewport_size({"width": 390, "height": 844} if name == "telefon" else {"width": 1440, "height": 900})


def _first(page, q):
    q.tid(page, "settings-quality").scroll_into_view_if_needed()
    expect(q.tid(page, "quality-group").first).to_be_visible()


def _listen_only(page, q, name):
    _first(page, q)
    q.tid(page, "quality-compare").first.click()
    expect(q.tid(page, "compare-dialog")).to_be_visible()
    q.check(q.tid(page, "compare-drop").first.is_disabled() and q.tid(page, "compare-off").is_visible(), f"{name}: bez zapisu w plikach można słuchać, ale nie przenosić do kosza")
    page.keyboard.press("Escape")
    expect(q.tid(page, "compare-dialog")).to_have_count(0)
    q.check(page.evaluate("document.activeElement.dataset.testid") == "quality-compare", f"{name}: po zamknięciu fokus wraca na przycisk")


def _on(page, q, name):
    q.tid(page, "settings-files").scroll_into_view_if_needed()
    expect(q.tid(page, "files-on")).to_be_enabled()
    q.tid(page, "files-on").check()
    expect(q.tid(page, "files-row").first).to_be_visible()
    q.check(q.tid(page, "files-tools").is_checked(), f"{name}: usuwanie i podmiana przy utworach są włączone razem z zapisem")


def _compare(page, q, name):
    _first(page, q)
    groups = int(q.tid(page, "quality-duplicates").locator(".quality-n").inner_text())
    q.tid(page, "quality-compare").first.click()
    dialog = q.tid(page, "compare-dialog")
    expect(q.tid(page, "compare-file")).to_have_count(3)
    first = dialog.locator("h2").inner_text()
    picks = q.tid(page, "compare-pick")
    picks.nth(0).click()
    expect(q.tid(page, "compare-now")).to_contain_text("Gra: A")
    page.wait_for_timeout(1300)
    at = float(q.tid(page, "compare-seek").input_value())
    picks.nth(2).click()
    expect(q.tid(page, "compare-now")).to_contain_text("Gra: C")
    page.wait_for_timeout(700)
    then = float(q.tid(page, "compare-seek").input_value())
    q.check(at > 0.5 and at - 0.3 <= then <= at + 3, f"{name}: druga kopia gra od tego samego miejsca ({at:.1f} → {then:.1f})")
    _look(page, q, name, "porownanie", "[data-testid=compare-dialog]")
    for i in range(3):
        q.tid(page, "compare-drop").nth(i).check()
    q.check(q.tid(page, "compare-ok").is_disabled() and "musi zostać" in q.tid(page, "compare-sum").inner_text(), f"{name}: nie da się wyrzucić wszystkich")
    q.tid(page, "compare-keep").nth(0).check()
    q.check("2 pliki" in q.tid(page, "compare-ok").inner_text() and "plik A" in q.tid(page, "compare-sum").inner_text(), f"{name}: przycisk mówi, ile trafi do kosza, a zdanie, kto przejmuje listy")
    q.tid(page, "compare-ok").click()
    expect(q.tid(page, "toast").filter(has_text="Przeniesiono do kosza: 2 pliki")).to_be_visible()
    expect(dialog.locator("h2")).not_to_have_text(first)
    q.check(f"z {groups - 1}" in q.tid(page, "compare-place").inner_text(), f"{name}: od razu otwiera się następne nagranie")
    second = dialog.locator("h2").inner_text()
    q.tid(page, "compare-ok").click()                     # nic do kosza: zostają wszystkie
    expect(dialog.locator("h2")).not_to_have_text(second)
    third = dialog.locator("h2").inner_text()
    q.tid(page, "compare-skip").click()
    expect(dialog.locator("h2")).not_to_have_text(third)
    page.keyboard.press("Escape")
    expect(q.tid(page, "quality-duplicates")).to_contain_text(str(groups - 2))
    q.tid(page, "quality-kept").click()
    expect(q.tid(page, "quality-duplicates")).to_contain_text(str(groups - 1))
    q.check(not q.tid(page, "quality-kept").is_visible(), f"{name}: zostawione w całości da się pokazać znowu")
    q.tid(page, "toast").filter(has_text="Przeniesiono do kosza: 2 pliki").get_by_role("button", name="Cofnij").click()
    expect(q.tid(page, "quality-duplicates")).to_contain_text(str(groups))
    q.check(True, f"{name}: „Cofnij” przywraca pliki i grupę")


WAV = b"RIFF$\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x40\x1f\x00\x00\x40\x1f\x00\x00\x01\x00\x08\x00data\x00\x7d\x00\x00" + b"\x80" * 32000


def _send(page, q, file):
    q.tid(page, "file-input").set_input_files({"name": file, "mimeType": "audio/wav", "buffer": WAV})


def _replace(page, q, name):
    _hash(page, "#/t/5")
    expect(q.tid(page, "file-open")).to_be_visible()
    if name == "komputer":
        page.screenshot(path=q.OUT / "swap-komputer-strona.png")
    before = page.locator(".ph-tech").text_content()
    q.tid(page, "file-open").click()
    _look(page, q, name, "plik", "[data-testid=file-dialog]")
    _send(page, q, "uszkodzony.flac")
    expect(q.tid(page, "file-error")).to_contain_text("nie da się odtworzyć")
    _send(page, q, "gorszy inna-dlugosc.mp3")
    expect(q.tid(page, "file-side")).to_have_count(2)
    q.check(q.tid(page, "file-warn-length").is_visible() and q.tid(page, "file-warn-bitrate").is_visible(), f"{name}: ostrzeżenie o innej długości i gorszej jakości")
    q.check("null" not in q.tid(page, "file-dialog").inner_text(), f"{name}: w oknie nie ma resztek technicznych")
    _look(page, q, name, "podmiana", "[data-testid=file-dialog]")
    _send(page, q, "lepszy.flac")
    expect(q.tid(page, "file-warn-length")).to_have_count(0)
    expect(q.tid(page, "file-replace")).to_be_visible()
    q.tid(page, "compare-pick").nth(1).click()
    expect(q.tid(page, "compare-now")).to_contain_text("Gra: B")
    q.tid(page, "file-replace").click()
    expect(q.tid(page, "file-dialog")).to_have_count(0)
    expect(page.locator(".ph-tech")).to_contain_text("FLAC")
    q.tid(page, "toast").filter(has_text="Podmieniono plik").get_by_role("button", name="Cofnij").click()
    expect(page.locator(".ph-tech")).to_have_text(before)
    q.check(True, f"{name}: podmiana działa i da się ją cofnąć")


def _trash(page, q, name):
    title = q.tid(page, "product-title").inner_text()
    q.tid(page, "file-open").click()
    q.tid(page, "file-trash").click()
    expect(q.tid(page, "confirm-dialog")).to_contain_text(title)
    q.tid(page, "confirm-yes").click()
    expect(q.tid(page, "toast").filter(has_text="Przeniesiono do kosza")).to_be_visible()
    q.check(page.evaluate("location.hash") == "#/", f"{name}: po usunięciu otwiera się strona główna")
    q.tid(page, "toast").filter(has_text=title).get_by_role("button", name="Cofnij").click()
    page.wait_for_url("**#/t/5")
    expect(q.tid(page, "product-title")).to_have_text(title)
    q.check(True, f"{name}: „Cofnij” wraca do utworu")


def _bulk(page, q, name):
    _hash(page, "#/c/new")
    expect(q.tid(page, "select-start")).to_be_visible()
    q.tid(page, "select-start").click()
    boxes = q.tid(page, "select-box")
    for i in (0, 1):  # w kółko w rogu, bo środek kafla na telefonie bywa pod paskiem
        boxes.nth(i).click(position={"x": 22, "y": 22})
    expect(q.tid(page, "select-count")).to_contain_text("2 utwory")
    _look(page, q, name, "zaznaczone", "[data-testid=select-bar]")
    q.tid(page, "select-trash").click()
    expect(q.tid(page, "confirm-dialog")).to_contain_text("2 utwory")
    q.tid(page, "confirm-yes").click()
    expect(q.tid(page, "toast").filter(has_text="Przeniesiono do kosza: 2 utwory")).to_be_visible()
    expect(q.tid(page, "select-bar")).to_have_count(0)


def _bin(page, q, name):
    _hash(page, "#/settings/biblioteka")
    q.tid(page, "settings-files").scroll_into_view_if_needed()
    q.tid(page, "files-tab-trash").click()
    rows = q.tid(page, "files-row")
    expect(rows.filter(has_text="Ten utwór usunięto ze sklepu")).to_have_count(2)
    q.check(rows.filter(has_text="Zastąpił go").count() == 1, f"{name}: w koszu widać, skąd wziął się plik")
    q.tid(page, "files-tools").uncheck()
    expect(q.tid(page, "toast").filter(has_text="Zapisano")).to_be_visible()
    _hash(page, "#/t/5")
    expect(q.tid(page, "product-title")).to_be_visible()
    q.check(q.tid(page, "file-open").count() == 0, f"{name}: wyłącznik chowa przycisk „Plik”")
