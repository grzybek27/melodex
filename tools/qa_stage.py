"""Lista na występ na atrapie: notatki i tonacje, wydruk, widok na scenę (klawiatura, pedał, gest), brak internetu, cofnięcie i kopia."""
import re

from playwright.sync_api import expect

from qa_edits import CALL

# Blokada wygaszania ekranu: liczymy prośby i zwolnienia.
AWAKE = """window.__awake = { asked: 0, freed: 0 };
  Object.defineProperty(navigator, 'wakeLock', { value: { request: async () => { window.__awake.asked++; return { release: async () => { window.__awake.freed++; } }; } } });
  window.__printed = 0; window.print = () => { window.__printed++; };"""
# Kontrolki widoku: mieszczą się na ekranie, nie zachodzą na siebie i dają się trafić palcem.
FIT = """() => { const all = [...document.querySelectorAll('.stage button, .stage select')].filter((e) => e.getClientRects().length), r = all.map((e) => e.getBoundingClientRect()), bad = [];
  r.forEach((x, i) => { if (x.left < 0 || x.right > innerWidth + 1 || x.top < 0 || x.bottom > innerHeight + 1) bad.push(`poza ekranem ${all[i].dataset.testid}`); if (x.height < 44 || x.width < 44) bad.push(`małe ${all[i].dataset.testid || all[i].ariaLabel}`);
    r.forEach((y, j) => { if (j > i && x.left < y.right - 1 && y.left < x.right - 1 && x.top < y.bottom - 1 && y.top < x.bottom - 1) bad.push(`nakładanie ${all[i].dataset.testid} ${all[j].dataset.testid}`); }); });
  const box = document.querySelector('.stage-text'); if (box && !box.hidden && box.getBoundingClientRect().height < 90) bad.push(`tekst ma ${Math.round(box.getBoundingClientRect().height)} px`);
  return bad; }"""


def stage(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    ctx.add_init_script(AWAKE)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/shared/mock-public", 500)
    q.check(q.tid(page, "list-stage").count() == 0, f"{name}: na liście z publicznego linku nie ma występu")
    q.mock_as(page, "full")
    _prepare(page, q, name)
    _print(page, q, name)
    _live(page, q, name)
    _keep(page, q, name)
    _files(page, q, name)
    _errors(page, q, name)
    q.mock_as(page, "admin")
    _words(page, q, name, ctx if mobile else None)
    _looks(page, q, name, mobile)
    _settings(page, q, name)
    ctx.close()


def _items(page, list_id=10):
    return page.evaluate(CALL, ["GET", f"/api/lists/{list_id}", None])["items"]


def _title(page, q):
    return q.tid(page, "stage-title").inner_text()


def _prepare(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/list/10", 600)
    tid("list-stage").click(); expect(tid("stage-row")).to_have_count(5)
    q.check(tid("stage-row").nth(4).inner_text().find("Stare nagranie") >= 0, f"{name}: okno ma wszystkie pozycje, także utwór bez pliku")
    tid("stage-note").nth(0).fill("  wejście po 4 taktach, potem cisza ")
    tid("stage-key").nth(1).select_option("-2")
    expect(tid("stage-saved")).to_have_text("Zapisano", timeout=5000)
    got = _items(page)
    q.check(got[0]["note"] == "wejście po 4 taktach, potem cisza" and got[1]["semitones"] == -2 and got[1]["note"] is None, f"{name}: notatka i tonacja zapisują się same")
    page.wait_for_function("() => document.querySelector('[data-testid=stage-key] option').textContent.includes('moll') || document.querySelector('[data-testid=stage-key] option').textContent.includes('dur')", timeout=12000)
    label = tid("stage-key").nth(1).evaluate("s => s.selectedOptions[0].textContent")
    q.check("(" in label and "−2 półtony" in label, f"{name}: po rozpoznaniu tonacje mają nazwy: {label}")
    small = page.evaluate("[...document.querySelectorAll('.stage-prep :is(button, select, input)')].filter((e) => e.getClientRects().length && e.getBoundingClientRect().height < 44).length") if name == "telefon" else 0
    q.check(q.overflow(page) <= 1 and not q.unnamed(page) and not small, f"{name}: okno przygotowania mieści się, kontrolki mają nazwy i rozmiar ({small} małych)")
    page.screenshot(path=q.OUT / f"stage-{name}-1-przygotowanie.png")


def _print(page, q, name):
    q.tid(page, "stage-print").click()
    page.emulate_media(media="print")
    seen = page.evaluate("[...document.body.children].filter((e) => e.getClientRects().length).map((e) => e.className)")
    sheet = q.tid(page, "print-sheet").inner_text()
    q.check(page.evaluate("window.__printed") == 1 and seen == ["print-sheet"], f"{name}: drukuje się tylko czysta lista {seen}")
    q.check("wejście po 4 taktach" in sheet and "Stare nagranie" in sheet and "świt otwiera" not in sheet and q.tid(page, "print-sheet").locator("tbody tr").count() == 5, f"{name}: na kartce są tytuły, tonacje i notatki, bez tekstów")
    colors = page.evaluate("(() => { const s = getComputedStyle(document.querySelector('.print-sheet')); return [s.color, s.backgroundColor]; })()")
    q.check(colors == ["rgb(0, 0, 0)", "rgb(255, 255, 255)"], f"{name}: wydruk jest czarno-biały także w ciemnym motywie")
    page.screenshot(path=q.OUT / f"stage-{name}-2-wydruk.png")
    page.emulate_media(media="screen")


def _live(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("stage-start").click(); expect(tid("stage-title")).to_be_visible()
    first = _title(page, q)
    q.check(page.url.endswith("#/list/10/stage") and tid("stage-now-note").inner_text().startswith("wejście") and "(" in tid("stage-now-key").inner_text(), f"{name}: widok na scenę: {first}, {tid('stage-now-key').inner_text()}")
    q.check(tid("stage-text").count() == 1 and not tid("stage-text").is_visible() and not tid("stage-larger").is_visible() and not page.evaluate("document.querySelector('.stage-text').textContent.includes('świt')"), f"{name}: bez zgody administratora nie ma tekstu piosenki")
    q.check(page.evaluate("window.__awake.asked") == 1 and page.evaluate("document.activeElement.dataset.testid") == "stage-forward", f"{name}: ekran nie gaśnie, a fokus jest na „Dalej”")
    page.screenshot(path=q.OUT / f"stage-{name}-3-bez-tekstu.png")
    # Od tego miejsca bez internetu.
    page.context.set_offline(True)
    expect(tid("stage-net")).to_contain_text("już wczytana")
    page.keyboard.press("PageDown"); second = _title(page, q)
    q.check(second != first and "na ten występ · −2 półtony" in tid("stage-about").inner_text(), f"{name}: PageDown przechodzi dalej: {second}, {tid('stage-about').inner_text()}")
    page.keyboard.press("PageUp"); up = _title(page, q)
    page.keyboard.press("ArrowRight"); right = _title(page, q)
    page.keyboard.press("ArrowLeft"); left = _title(page, q)
    page.keyboard.press("ArrowDown"); down = _title(page, q)
    q.check([up, right, left, down] == [first, second, first, second], f"{name}: strzałki i PageUp chodzą po liście")
    page.evaluate("for (let n = 0; n < 5; n++) document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'PageDown', repeat: true, bubbles: true }))")
    q.check(_title(page, q) == second, f"{name}: przytrzymany pedał nie przeskakuje utworów")
    q.check(tid("stage-live").inner_text().startswith("2 z 5"), f"{name}: czytnik ekranu słyszy zmianę")
    tid("stage-prev").click(); q.check(_title(page, q) == first and tid("stage-prev").get_attribute("aria-disabled") == "true", f"{name}: przycisk „Wstecz”")
    tid("stage-pick").select_option("4")
    q.check(_title(page, q) == "Stare nagranie" and "ostatni" in tid("stage-next").inner_text() and page.evaluate("document.activeElement.dataset.testid") == "stage-forward", f"{name}: wybór z listy, także utwór bez pliku")
    page.keyboard.press("PageDown"); q.check(_title(page, q) == "Stare nagranie", f"{name}: za ostatnim utworem nic się nie dzieje")
    if name == "telefon":
        _swipe(page, 60, 300); a = _title(page, q)
        _swipe(page, 300, 60); b = _title(page, q)
        _swipe(page, 200, 180); c = _title(page, q)
        _swipe(page, 5, 300); d = _title(page, q)
        q.check(a != "Stare nagranie" and [b, c, d] == ["Stare nagranie"] * 3, f"{name}: gest w prawo cofa, w lewo idzie dalej, krótki i od krawędzi nic nie robi")
    tid("stage-pick").select_option("2")
    third = _title(page, q)
    page.go_back(); page.wait_for_timeout(300)
    q.check(tid("stage").count() == 0 and page.url.endswith("#/list/10") and q.tid(page, "track-row").count() == 5, f"{name}: „Wstecz” przeglądarki wraca na listę, także bez internetu")
    page.go_forward(); expect(tid("stage-title")).to_have_text(third)
    q.check(True, f"{name}: ponowne wejście wraca do tego samego utworu")
    page.context.set_offline(False)
    expect(tid("stage-net")).to_be_hidden()
    page.reload(wait_until="networkidle"); expect(tid("stage-title")).to_have_text(third)
    page.keyboard.press("Escape"); page.wait_for_timeout(300)
    q.check(tid("stage").count() == 0 and page.url.endswith("#/list/10") and page.evaluate("window.__awake.freed") == 1, f"{name}: odświeżenie zostaje w miejscu, Esc zamyka i zwalnia ekran")
    page.evaluate("Object.defineProperty(document, 'hidden', { value: false, configurable: true })")
    q.go(page, "/?mock=1#/list/10/stage", 500)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))"); page.wait_for_timeout(100)
    q.check(page.evaluate("window.__awake.asked") >= 2, f"{name}: po powrocie do karty blokada ekranu jest odnawiana")
    page.locator(".stage .modal-head [aria-label=Zamknij]").click()


def _swipe(page, x1, x2, y=400):
    cdp = page.context.new_cdp_session(page)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x1, "y": y}]})
    for n in range(1, 6):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x1 + (x2 - x1) * n / 5, "y": y + n}]})
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    page.wait_for_timeout(100)


def _keep(page, q, name):
    """Usunięcie z cofnięciem i kopia listy zachowują notatki."""
    q.go(page, "/?mock=1#/list/10", 500)
    q.tid(page, "row-remove").nth(0).click(); expect(q.tid(page, "track-row")).to_have_count(4)
    q.check(all(not i["note"] for i in _items(page)), f"{name}: usunięcie zabiera notatkę")
    page.locator("#toasts .toast:not(.out)").get_by_role("button", name="Cofnij").last.click(); expect(q.tid(page, "track-row")).to_have_count(5)
    page.wait_for_timeout(300); got = _items(page)
    q.check(got[0]["note"] == "wejście po 4 taktach, potem cisza" and got[1]["semitones"] == -2, f"{name}: „Cofnij” oddaje notatkę i miejsce")
    q.tid(page, "list-duplicate").click(); page.wait_for_url(re.compile(r"/list/1\d\d$"))
    page.wait_for_timeout(400)
    copy = _items(page, page.url.rsplit("/", 1)[1])
    q.check([(i["note"], i["semitones"]) for i in copy] == [(i["note"], i["semitones"]) for i in got[:4]], f"{name}: kopia listy ma te same notatki i tonacje")


def _files(page, q, name):
    """Eksport CSV i import tego samego pliku."""
    q.go(page, "/?mock=1#/list/10", 500)
    q.tid(page, "list-export").click()
    with page.expect_download() as d:
        q.tid(page, "export-csv").click()
    path = q.OUT / f"stage-{name}.csv"; d.value.save_as(path)
    q.go(page, "/?mock=1#/me/listy", 500)
    q.tid(page, "import-list").click(); q.tid(page, "import-file").set_input_files(path); q.tid(page, "import-save").click()
    page.wait_for_url(re.compile(r"/list/1\d\d$")); page.wait_for_timeout(300)
    got = _items(page, page.url.rsplit("/", 1)[1])
    q.check((got[0]["note"], got[1]["semitones"]) == ("wejście po 4 taktach, potem cisza", -2), f"{name}: eksport i import CSV zachowują notatki i tonacje")


def _errors(page, q, name):
    q.go(page, "/?mock=1&fail=/items/#/list/10", 600)
    q.tid(page, "list-stage").click(); q.tid(page, "stage-note").nth(2).fill("bez zasięgu")
    expect(q.tid(page, "stage-retry")).to_be_visible(timeout=5000)
    q.tid(page, "stage-start").click(); q.tid(page, "stage-pick").select_option("2")
    q.check(q.tid(page, "stage-now-note").inner_text() == "bez zasięgu", f"{name}: nieudany zapis: jest komunikat z ponowieniem, a na scenie i tak widać nową notatkę")
    q.go(page, "/?mock=1&fail=/stage#/list/10/stage", 600)
    q.check(q.tid(page, "stage-reload").is_visible(), f"{name}: bez danych jest komunikat i „Spróbuj ponownie”")
    page.keyboard.press("Escape")


def _words(page, q, name, phone):
    """Administrator ma teksty: pedał najpierw przewija, potem zmienia utwór."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/list/12/stage", 700)
    first, top = _title(page, q), lambda: page.evaluate("document.querySelector('.stage-text').scrollTop")
    q.check("świt" in tid("stage-text").inner_text() and top() == 0, f"{name}: administrator widzi tekst")
    before = page.evaluate("parseFloat(getComputedStyle(document.querySelector('.stage-text')).fontSize)")
    for _ in range(3):
        tid("stage-larger").click()
    after = page.evaluate("parseFloat(getComputedStyle(document.querySelector('.stage-text')).fontSize)")
    page.keyboard.press("PageDown"); page.wait_for_timeout(600)
    q.check(after > before and top() > 50 and _title(page, q) == first, f"{name}: większy tekst ({before:.0f} → {after:.0f} px), pedał go przewija")
    presses = 1
    while _title(page, q) == first and presses < 40:
        page.keyboard.press("PageDown"); page.wait_for_timeout(450); presses += 1
    q.check(1 < presses < 40 and top() == 0, f"{name}: na końcu tekstu pedał przechodzi dalej (naciśnięć: {presses}), a nowy tekst jest od góry")
    page.reload(wait_until="networkidle"); expect(tid("stage-title")).to_be_visible()
    q.check(page.evaluate("parseFloat(getComputedStyle(document.querySelector('.stage-text')).fontSize)") == after, f"{name}: rozmiar tekstu jest pamiętany")
    for _ in range(3):
        tid("stage-smaller").click()
    if phone:
        t = _title(page, q); _swipe(page, 300, 60, 600)
        q.check(_title(page, q) != t, f"{name}: gest działa też na tekście")


def _looks(page, q, name, mobile):
    page.evaluate(CALL, ["PATCH", "/api/lists/12/items/20", {"note": "Kapodaster na 2. progu, wejście po 4 taktach, zwrotka bez perkusji", "semitones": 3}])
    size, tid = page.viewport_size, lambda t: q.tid(page, t)
    page.reload(wait_until="networkidle"); tid("stage-pick").select_option("0")
    sizes = [(390, 844), (320, 568), (844, 390), (667, 375), (768, 1024), (1024, 768)] if mobile else [(1440, 900), (1000, 700), (1920, 1080)]
    for w, h in sizes:
        page.set_viewport_size({"width": w, "height": h}); page.wait_for_timeout(200)
        bad = page.evaluate(FIT)
        q.check(not bad and q.overflow(page) <= 1, f"{name}: {w}×{h}: wszystko się mieści {bad}")
        page.screenshot(path=q.OUT / f"stage-{name}-4-{w}x{h}.png")
    page.set_viewport_size(size)
    q.check(not q.unnamed(page), f"{name}: kontrolki mają nazwy {q.unnamed(page)[:3]}")
    from qa_theme import CONTRAST
    contrast = CONTRAST.replace("'body *'", "'[data-testid=stage] *'")  # strona pod spodem jest zasłonięta; pilnuje jej qa_theme
    assert contrast != CONTRAST
    for mode, high in (("light", ""), ("dark", "high"), ("light", "high"), ("dark", "")):
        page.evaluate("([t, c]) => window.melodexTheme({ theme: t, contrast: c })", [mode, bool(high)]); page.wait_for_timeout(350)
        got = page.evaluate(contrast, bool(high))
        bad = [b for b in got["bad"] if "Wstecz" not in b]  # przygaszony przycisk na początku listy
        q.check(got["n"] > 8 and not bad, f"{name}: {mode} {high}: kontrast tekstu {bad[:3]}")
        page.screenshot(path=q.OUT / f"stage-{name}-5-{mode}{'-' + high if high else ''}.png")
    page.keyboard.press("Escape"); page.wait_for_timeout(200)


def _settings(page, q, name):
    q.go(page, "/?mock=1#/settings/dzwiek", 700)
    q.check(q.tid(page, "stage-enabled").is_checked() and not q.tid(page, "stage_text-enabled").is_checked(), f"{name}: występ jest włączony, teksty na nim osobno i domyślnie nie")
    q.tid(page, "stage_text-enabled").check(); expect(page.locator("#toasts")).to_contain_text("włączone")
    q.go(page, "/?mock=1#/list/12", 500)
    page.screenshot(path=q.OUT / f"stage-{name}-6-lista.png")
