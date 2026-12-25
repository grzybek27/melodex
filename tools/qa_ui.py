"""QA interfejsu Melodex (sklep) w headless Chromium (Playwright).

  MELODEX_URL=http://192.168.1.50:8080 MELODEX_PW=... python qa_ui.py /root/shots [mock|desktop|product|settings|phone|account|stats-reset|settings-search|stems-mock|stems]
Bez drugiego argumentu wykonuje wszystkie części; można je też uruchomić równolegle, każdą osobno. Zrzuty ekranu trafiają do katalogu z argumentu.
Kod wyjścia 0 = wszystko zaliczone. Części poza „mock” zwiększają liczniki odsłuchów i pobrań.
"""
import os
import re
import sys
import traceback
import zipfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

URL = os.environ["MELODEX_URL"].rstrip("/")
PW = os.environ.get("MELODEX_PW", "")
OUT = Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
PART = sys.argv[2] if len(sys.argv) > 2 else "all"
results: list[tuple[bool, str]] = []
console_errors: list[str] = []
bad_responses: list[str] = []
play_posts: list[str] = []

# Odsłuch używa `new Audio()` (poza DOM) — zapamiętujemy element przy pierwszym play().
AUDIO_HOOK = """(() => { const orig = HTMLMediaElement.prototype.play; window.__qaAll = new Set();
  HTMLMediaElement.prototype.play = function (...a) { window.__qaAudio = this; window.__qaAll.add(this); return orig.apply(this, a); }; })();"""


def check(cond, label):
    results.append((bool(cond), label))
    print(("  ✔ " if cond else "  ✖ ") + label, flush=True)


def part(name, fn, *args):
    """Wyjątek w jednej części nie ukrywa wyników pozostałych."""
    print(f"== {name}", flush=True)
    try:
        fn(*args)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check(False, f"{name}: przerwane — {str(e).splitlines()[0]}")


def tid(root, name):
    return root.locator(f'[data-testid="{name}"]')


def attach(page):
    page.on("console", lambda m: console_errors.append(f"{m.type}: {m.text}")
            if m.type == "error" and "status of 401" not in m.text else None)
    page.on("pageerror", lambda e: console_errors.append(f"pageerror: {e}"))

    def on_resp(r):
        # 401 przed logowaniem jest oczekiwane; resztę ≥400 zgłaszamy.
        if r.status >= 400 and not (r.status == 401 and re.search(r"/api/(settings|admin|fs)", r.url)):
            bad_responses.append(f"{r.status} {r.request.method} {r.url}")
    page.on("response", on_resp)
    page.on("request", lambda r: play_posts.append(r.url) if r.method == "POST" and r.url.endswith("/play") else None)


def go(page, route, wait=500):
    page.goto(URL + route, wait_until="networkidle")
    page.wait_for_timeout(wait)


def audio(page):
    return page.evaluate("""() => { const a = window.__qaAudio;
        return a ? {t: a.currentTime, d: a.duration, paused: a.paused, err: a.error && a.error.code, src: a.currentSrc} : null }""")


def overflow(page):
    return page.evaluate("document.documentElement.scrollWidth - window.innerWidth")


def broken_images(page):
    return page.evaluate("""() => [...document.images].filter(i => i.complete && i.naturalWidth === 0 && i.src && !i.src.startsWith('data:')).map(i => i.src)""")


def unnamed(page):
    return page.evaluate("""() => [...document.querySelectorAll('button, a[href], select, input:not([type=hidden])')]
        .filter(e => e.offsetParent !== null)
        .filter(e => !(e.getAttribute('aria-label') || e.textContent.trim() || e.getAttribute('title') || (e.labels && e.labels.length)))
        .map(e => e.outerHTML.slice(0, 90))""")


def new_ctx(browser, mobile=False):
    opts = dict(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True) if mobile \
        else dict(viewport={"width": 1440, "height": 900})
    ctx = browser.new_context(accept_downloads=True, locale="pl-PL", **opts)
    ctx.set_default_timeout(15000)
    ctx.add_init_script(AUDIO_HOOK)
    return ctx


# ================= Prawdziwy serwer, desktop =================
def desktop(browser):
    ctx = new_ctx(browser)
    page = ctx.new_page(); attach(page)

    go(page, "/", 800)
    tiles = tid(page, "category-tile").count()
    check(tiles >= 5, f"strona główna: {tiles} kafli kategorii")
    check(tid(page, "browse-featured").count() == 1 and tid(page, "browse-new").count() == 1, "sekcje „Polecane” i „Nowości”")
    check(tid(page, "player").count() == 0 and tid(page, "queue").count() == 0, "brak globalnego odtwarzacza i kolejki")
    check(not broken_images(page), f"brak niezaładowanych obrazków {broken_images(page)[:2]}")
    page.screenshot(path=OUT / "01-home.png")
    page.evaluate("document.getElementById('main').scrollTop = 700"); page.wait_for_timeout(600)
    page.screenshot(path=OUT / "02-home-scrolled.png")

    # Kategoria
    go(page, "/#/c/hifi")
    n = tid(page, "product-card").count()
    total = int(re.sub(r"\D", "", tid(page, "category-count").inner_text()))
    check(n == min(60, total), f"kategoria Hi-Fi: {n} kafli na start z {total}")
    page.screenshot(path=OUT / "03-category.png")
    api_total = page.evaluate("fetch('/api/tracks?category=hifi&limit=1').then(r => r.json()).then(j => j.total)")
    check(api_total == total, f"licznik kategorii zgodny z API ({total}/{api_total})")
    if total > 60:
        for _ in range(4):
            page.evaluate("(() => { const m = document.getElementById('main'); m.scrollTop = m.scrollHeight; })()")
            page.wait_for_timeout(700)
        more = tid(page, "product-card").count()
        ids = page.evaluate("[...document.querySelectorAll('.product')].map(e => e.dataset.trackId)")
        check(more > 60 and len(set(ids)) == len(ids), f"doładowanie przy przewijaniu: {more} kafli, bez duplikatów")
        # Wejście w utwór i powrót: ta sama pozycja listy
        page.evaluate("document.getElementById('main').scrollTop -= 900"); page.wait_for_timeout(400)
        top = page.evaluate("document.getElementById('main').scrollTop")
        page.evaluate("""() => { const m = document.getElementById('main').getBoundingClientRect();
            [...document.querySelectorAll('.pc-title')].find(a => { const r = a.getBoundingClientRect(); return r.top > m.top + 150 && r.bottom < m.bottom; }).click(); }""")
        expect(tid(page, "product-page")).to_be_visible()
        page.go_back(); expect(tid(page, "product-card").first).to_be_visible(); page.wait_for_timeout(500)
        back = page.evaluate("document.getElementById('main').scrollTop")
        check(abs(back - top) < 60, f"„Wstecz” wraca w to samo miejsce listy ({top:.0f} → {back:.0f})")
    tid(page, "category-sort").select_option("duration:desc"); page.wait_for_timeout(900)
    first_two = page.evaluate("[...document.querySelectorAll('.pc-meta > span:first-child')].slice(0, 2).map(e => e.textContent)")
    secs = [sum(int(x) * 60 ** i for i, x in enumerate(reversed(v.split(":")))) for v in first_two]
    check(secs[0] >= secs[1] and "sort=duration" in page.url, f"sortowanie po czasie: {first_two}")

    # Odsłuch z kafla
    before = len(play_posts)
    tid(page, "card-play").nth(0).click(); page.wait_for_timeout(3000)
    a = audio(page)
    check(a and a["t"] > 1 and not a["paused"], f"odsłuch z kafla gra: t={a and round(a['t'], 1)}")
    check(len(play_posts) - before == 1, f"POST /play dokładnie raz ({len(play_posts) - before})")
    check(page.locator(".product.is-playing").count() == 1, "gra dokładnie jeden kafel")
    prog = page.evaluate("getComputedStyle(document.querySelector('.product.is-current .pc-prog')).getPropertyValue('--prog')")
    check(float(prog.strip().rstrip('%') or 0) > 0, f"pasek postępu na kaflu: {prog.strip()}")
    page.screenshot(path=OUT / "04-card-playing.png")
    src1 = a["src"]
    tid(page, "card-play").nth(1).click(); page.wait_for_timeout(1800)
    a = audio(page)
    check(a["src"] != src1 and page.locator(".product.is-playing").count() == 1 and page.evaluate("window.__qaAll.size") == 1,
          "start drugiego utworu zatrzymuje pierwszy")
    tid(page, "card-play").nth(1).click(); page.wait_for_timeout(300)
    check(audio(page)["paused"], "ponowne kliknięcie pauzuje")
    tid(page, "card-play").nth(1).click(); page.wait_for_timeout(600)
    page.evaluate("location.hash = '#/artists'"); page.wait_for_timeout(1500)
    check(audio(page)["paused"], "wyjście na stronę bez tego utworu zatrzymuje dźwięk")

    # Kafel → strona utworu; pobranie z kafla
    go(page, "/#/c/hifi")
    with page.expect_download(timeout=30000) as dl:
        tid(page, "card-cta").first.click()
    d = dl.value; path = OUT / "dl.bin"; d.save_as(path)
    check(path.stat().st_size > 100_000 and "#/c/hifi" in page.url, f"„Pobierz” na kaflu: {d.suggested_filename} ({path.stat().st_size / 1e6:.1f} MB), bez zmiany strony")
    box = page.locator(".product").first.bounding_box()
    page.mouse.click(box["x"] + 30, box["y"] + 30)  # róg okładki, poza ▶ i CTA
    expect(tid(page, "product-page")).to_be_visible()
    check("#/t/" in page.url, "kliknięcie okładki otwiera stronę utworu")

    # Wyszukiwanie
    go(page, "/")
    box_in = tid(page, "search-input")
    box_in.click(); box_in.press_sequentially("zycie", delay=60); page.wait_for_timeout(1200)
    found = tid(page, "product-link").all_inner_texts()
    check(any("Życie" in r for r in found), f"szukaj „zycie” → {len(found)} kafli, jest „Życie”")
    check(box_in.input_value() == "zycie" and page.evaluate("document.activeElement.id") == "search-input", "pole zachowuje tekst i fokus podczas pisania")
    page.screenshot(path=OUT / "05-search.png")
    box_in.fill("qqqxxyyzz"); page.wait_for_timeout(1000)
    check(tid(page, "product-card").count() == 0 and tid(page, "empty-state").count() == 1, "brak wyników → pusty stan")
    box_in.press("Escape"); page.wait_for_timeout(900)
    check(tid(page, "category-tile").count() == tiles, "Esc czyści wyszukiwanie i wraca do kategorii")
    go(page, "/#/search?q=alone", 900)
    check("#/?q=alone" in page.url and tid(page, "product-card").count() >= 2, "stary link #/search?q= przekierowany")
    go(page, "/#/library", 900)
    check(tid(page, "category-tile").count() == tiles, "stary link #/library przekierowany")

    # Wykonawcy, statystyki
    go(page, "/#/?q=dressman", 900)
    page.locator(".pc-artist").first.click(); page.wait_for_timeout(1200)
    check("Nie znaleziono" not in page.locator("main").inner_text() and tid(page, "product-card").count() >= 1, "link wykonawcy z „feat.” działa")
    page.screenshot(path=OUT / "06-artist.png")
    go(page, "/#/stats", 900)
    check(tid(page, "kpi").count() >= 4 and page.locator('[data-testid^="chart-"]').count() >= 3, "statystyki: KPI i wykresy")
    page.screenshot(path=OUT / "07-stats.png")
    ctx.close()


def product(browser):
    ctx = new_ctx(browser)
    page = ctx.new_page(); attach(page)
    go(page, "/")
    # Utwór, który ma wersje u tego samego i u innych wykonawców
    tid_ = page.evaluate("""async () => { const r = await (await fetch('/api/tracks?q=alone&limit=50')).json();
        for (const t of r.items) { const v = (await (await fetch(`/api/tracks/${t.id}/versions`)).json()).items;
          if (v.some(x => x.same_artist) && v.some(x => !x.same_artist)) return t.id; } return r.items[0].id; }""")
    go(page, f"/#/t/{tid_}", 1500)
    title = tid(page, "product-title").inner_text()
    check(title and title in page.title(), f"strona utworu: {title!r}, tytuł karty przeglądarki ustawiony")
    check(tid(page, "versions-same").count() == 1 and tid(page, "versions-other").count() == 1, "inne wersje: osobno ten sam wykonawca i inne wykonania")
    shown = tid(page, "versions").locator('[data-testid="product-card"]').count()
    api_n = page.evaluate(f"fetch('/api/tracks/{tid_}/versions').then(r => r.json()).then(j => j.items.length)")
    check(shown == api_n, f"liczba wersji zgodna z API ({shown}/{api_n})")
    check(tid(page, "more-artist").count() == 1, "sekcja „Więcej od wykonawcy”")
    page.screenshot(path=OUT / "10-product.png")
    page.evaluate("document.querySelector('[data-testid=versions]').scrollIntoView()"); page.wait_for_timeout(600)
    page.screenshot(path=OUT / "11-versions.png")
    page.evaluate("document.getElementById('main').scrollTop = 0")

    tid(page, "product-play").click(); page.wait_for_timeout(3000)
    a = audio(page)
    check(a["t"] > 1 and not a["paused"], "odsłuch na stronie utworu")
    lit = page.evaluate("""() => { const c = document.querySelector('[data-testid="visualizer"]');
        const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0, top = c.height;
        for (let i = 3; i < d.length; i += 4) if (d[i] > 0) { n++; top = Math.min(top, Math.floor(i / 4 / c.width)); } return {n, h: c.height - top, H: c.height}; }""")
    check(lit["n"] > 100 and lit["h"] > lit["H"] * 0.25, f"wizualizer reaguje na dźwięk (wysokość {lit['h']}/{lit['H']} px)")
    page.screenshot(path=OUT / "12-product-playing.png")
    w = tid(page, "waveform").bounding_box()
    page.mouse.click(w["x"] + w["width"] * 0.5, w["y"] + w["height"] / 2); page.wait_for_timeout(500)
    a = audio(page)
    check(abs(a["t"] / a["d"] - 0.5) < 0.05, f"kliknięcie w środek waveformu przewija do {a['t'] / a['d']:.0%}")
    page.mouse.click(700, 15); page.evaluate("document.activeElement.blur()")
    page.keyboard.press("Space"); page.wait_for_timeout(300)
    check(audio(page)["paused"], "Spacja pauzuje")
    page.keyboard.press("m"); page.wait_for_timeout(200)
    check(page.evaluate("window.__qaAudio.muted") and tid(page, "product-volume").input_value() == "0", "M wycisza, suwak głośności to pokazuje")
    page.keyboard.press("m")

    # Zmiana tonacji na prawdziwym serwerze: trwała lista „Gotowe tonacje”
    sel, ap = tid(page, "pitch-select"), tid(page, "pitch-apply")

    def row(n):
        return page.locator(f'[data-testid="pitch-row"][data-semitones="{n}"]')

    check(sel.locator("option").count() == 13 and sel.input_value() == "0" and ap.is_disabled(), "menu tonacji: 13 pozycji, „Oryginał” na start, „Zatwierdź” nieaktywne")
    for n in ("3", "-2"):  # druga zlecona, zanim pierwsza się skończy
        sel.select_option(n)
        if tid(row(n), "pitch-download").count() == 0:
            check(ap.is_enabled(), f"tonacja {n}: „Zatwierdź” aktywne")
            ap.click(); page.wait_for_timeout(300)
    check(row(3).count() == 1 and row(-2).count() == 1, "dwie zlecone tonacje mają osobne wiersze")
    page.screenshot(path=OUT / "13-pitch-two.png")
    expect(tid(row(3), "pitch-download")).to_be_visible(timeout=120000)
    expect(tid(row(-2), "pitch-download")).to_be_visible(timeout=120000)
    order = page.evaluate("[...document.querySelectorAll('[data-testid=pitch-row]')].map(e => Number(e.dataset.semitones))")
    check(order == sorted(order, reverse=True), f"kolejność jak w menu: {order}")
    with page.expect_download(timeout=30000) as dl:
        tid(row(3), "pitch-download").click()
    check("+3 półtony" in dl.value.suggested_filename, f"pobrano w nowej tonacji: {dl.value.suggested_filename}")
    tid(row(3), "pitch-play").click(); page.wait_for_timeout(2500)
    a = audio(page)
    check("/pitch/3/stream" in a["src"] and a["t"] > 1 and not a["paused"], "odsłuch w nowej tonacji")
    check(page.evaluate("document.querySelector('[data-testid=product-play]').getAttribute('aria-pressed')") == "false", "przycisk oryginału nie udaje, że gra")
    sel.select_option("5"); page.wait_for_timeout(400)
    check(tid(page, "pitch-download").count() >= 2 and not audio(page)["paused"], "zmiana wyboru zostawia gotowe na liście i nie przerywa odsłuchu")
    sel.select_option("3")
    check(ap.is_disabled() and "już gotowa" in tid(page, "pitch-hint").inner_text() and "gotowa" in sel.locator('option[value="3"]').inner_text(),
          "gotowa tonacja oznaczona w menu, bez ponownego zlecania")
    page.evaluate("document.querySelector('[data-testid=pitch-panel]').scrollIntoView({block: 'center'})"); page.wait_for_timeout(300)
    page.screenshot(path=OUT / "14-pitch-ready.png")
    page.reload(wait_until="networkidle"); page.wait_for_timeout(1000)
    check(tid(row(3), "pitch-download").count() == 1 and tid(row(-2), "pitch-download").count() == 1, "po odświeżeniu strony gotowe tonacje są od razu na liście")

    # Kolekcja (utwór z podfolderu)
    coll = page.evaluate("""async () => { const c = (await (await fetch('/api/categories')).json()).items.find(x => x.kind === 'collection');
        if (!c) return null; return (await (await fetch('/api/tracks?limit=1&category=' + encodeURIComponent(c.id))).json()).items[0].id; }""")
    if coll:
        go(page, f"/#/t/{coll}", 1500)
        tid(page, "collection-link").click(); page.wait_for_timeout(1000)
        check("#/c/folder" in page.url and tid(page, "product-card").count() >= 3, "„Z kolekcji” prowadzi do kategorii")
        with page.expect_download(timeout=120000) as dl:
            tid(page, "category-zip").click()
        zp = OUT / "z.zip"; dl.value.save_as(zp)
        check(zipfile.is_zipfile(zp) and len(zipfile.ZipFile(zp).namelist()) >= 3, f"ZIP całej kategorii: {len(zipfile.ZipFile(zp).namelist())} plików")
        zp.unlink()
    check(not unnamed(page), f"kontrolki bez nazwy: {unnamed(page)[:3]}")
    ctx.close()


def cat(page, name):
    """Kategoria Ustawień: biblioteka | dzwiek | statystyki | konto."""
    tid(page, f"settings-cat-{name}").click()
    expect(tid(page, f"settings-panel-{name}")).to_be_visible()


def pitch_settings(page, folder, shot):
    """Limit i folder plików tonacji. Na końcu przywraca stan początkowy."""
    cat(page, "dzwiek")
    box = tid(page, "settings-pitch")
    expect(tid(page, "pitch-limit")).to_be_visible()
    before, default = tid(page, "pitch-limit").input_value(), tid(page, "pitch-location").inner_text()
    check("GB" in tid(page, "pitch-cache-status").inner_text(), "tonacje: zajęte miejsce i limit")
    tid(page, "pitch-limit").fill("0"); tid(page, "pitch-save").click()
    check("Podaj limit" in tid(page, "pitch-settings-error").inner_text(), "tonacje: zły limit odrzucony")
    tid(page, "pitch-limit").fill("3.5"); tid(page, "pitch-save").click(); page.wait_for_timeout(700)
    check("z 3,5 GB" in tid(page, "pitch-cache-status").inner_text(), "tonacje: nowy limit zapisany")

    def pick(path):
        tid(page, "pitch-choose").click(); expect(tid(page, "folder-picker")).to_be_visible()
        for step in path:
            tid(page, "fs-item").filter(has_text=step).first.click(); page.wait_for_timeout(500)
        tid(page, "fs-pick").click(); page.wait_for_timeout(300)
        tid(page, "pitch-save").click(); page.wait_for_timeout(700)
    pick(["/music"])
    check("odczytu" in tid(page, "pitch-settings-error").inner_text(), f"tonacje: folder tylko do odczytu: {tid(page, 'pitch-settings-error').inner_text()!r}")
    pick(folder)
    check(tid(page, "pitch-location").inner_text() == "/".join(folder[:1] + folder[1:]), f"tonacje: folder zmieniony: {tid(page, 'pitch-location').inner_text()}")
    box.screenshot(path=OUT / shot)
    page.reload(); expect(tid(page, "pitch-limit")).to_be_visible()
    check(tid(page, "pitch-limit").input_value() == "3.5" and tid(page, "pitch-location").inner_text() != default, "tonacje: ustawienia trwałe po odświeżeniu")
    page.wait_for_timeout(2500)
    tid(page, "pitch-default").click(); tid(page, "pitch-limit").fill(before); tid(page, "pitch-save").click(); page.wait_for_timeout(1000)
    check(tid(page, "pitch-location").inner_text() == default and tid(page, "pitch-limit").input_value() == before, "tonacje: powrót do domyślnych")


def settings(browser):
    ctx = new_ctx(browser)
    page = ctx.new_page(); attach(page)
    go(page, "/#/settings")
    tid(page, "login-password").fill("zle-haslo-qa"); tid(page, "login-submit").click()
    expect(tid(page, "login-error")).to_have_text("Nieprawidłowe hasło.")
    check(True, "złe hasło → komunikat")
    tid(page, "login-password").fill(PW); tid(page, "login-submit").click()
    expect(tid(page, "settings-library")).to_be_visible()
    check("/music" in tid(page, "library-dirs").inner_text(), "po zalogowaniu: lista folderów zawiera /music")
    tid(page, "add-folder").click(); expect(tid(page, "folder-picker")).to_be_visible(); page.wait_for_timeout(500)
    check(tid(page, "fs-item").count() >= 1, "przeglądarka folderów działa")
    page.keyboard.press("Escape"); page.wait_for_timeout(300)
    check(tid(page, "folder-picker").count() == 0, "Esc zamyka okno")
    if os.environ.get("MELODEX_PITCH_DIR"):  # zapisywalny folder w kontenerze, np. /mnt/tonacje
        root, _, rest = os.environ["MELODEX_PITCH_DIR"].strip("/").partition("/")
        pitch_settings(page, ["/" + root, *filter(None, rest.split("/"))], "21-pitch-settings.png")
        bad_responses[:] = [x for x in bad_responses if "/settings/pitch" not in x]  # celowe 422
        console_errors[:] = [x for x in console_errors if "status of 422" not in x]
    page.screenshot(path=OUT / "20-settings.png")
    check(not unnamed(page), f"kontrolki bez nazwy: {unnamed(page)[:3]}")
    cat(page, "statystyki"); tid(page, "open-stats").click(); expect(tid(page, "kpis")).to_be_visible()
    check(True, "statystyki dostępne z ustawień")
    page.go_back(); cat(page, "konto"); tid(page, "logout").click(); page.wait_for_timeout(600)
    check(tid(page, "login-form").count() == 1, "wylogowanie")
    ctx.close()


def phone(browser):
    ctx = new_ctx(browser, mobile=True)
    page = ctx.new_page(); attach(page)
    go(page, "/")
    some = page.evaluate("fetch('/api/tracks?q=alone&limit=1').then(r => r.json()).then(j => j.items[0].id)")
    for route, name in (("/#/", "m1-home"), ("/#/c/hifi", "m2-category"), (f"/#/t/{some}", "m3-product"), ("/#/artists", "m4-artists"),
                        ("/#/stats", "m5-stats"), ("/#/settings", "m6-settings"), ("/#/?q=alone", "m7-search")):
        go(page, route, 900)
        check(overflow(page) <= 1, f"{route}: brak poziomego przewijania ({overflow(page)} px)")
        page.screenshot(path=OUT / f"{name}.png")
    check(page.locator('[data-testid^="nav-"]:visible').count() == 3, "dolna nawigacja: 3 pozycje")
    go(page, f"/#/t/{some}", 1000)
    page.evaluate("document.querySelector('[data-testid=pitch-panel]').scrollIntoView({block: 'center'})"); page.wait_for_timeout(400)
    page.screenshot(path=OUT / "m8-pitch.png")
    small = page.evaluate("""() => [...document.querySelectorAll('.product-page button, .product-page .cta, .product-page select')].filter(e => e.offsetParent)
        .filter(e => { const r = e.getBoundingClientRect(); return r.height < 36 || r.width < 36; }).map(e => e.dataset.testid || e.className)""")
    check(not small, f"cele dotykowe ≥ 36 px: {small[:4]}")
    go(page, "/#/c/hifi")
    tid(page, "card-play").first.tap(); page.wait_for_timeout(2000)
    check(audio(page) and not audio(page)["paused"], "odsłuch z kafla na telefonie")
    with page.expect_download(timeout=30000) as dl:
        tid(page, "card-cta").first.tap()
    check(bool(dl.value.suggested_filename), f"pobieranie na telefonie: {dl.value.suggested_filename}")
    ctx.close()


# ================= Tryb mock: stany trudne do wywołania na serwerze =================
def mock(browser):
    ctx = new_ctx(browser)
    page = ctx.new_page(); attach(page)
    page.on("dialog", lambda d: (check(False, "HTML z tytułu wykonał skrypt"), d.dismiss()))
    go(page, "/?mock=1#/", 1200)
    check(tid(page, "category-tile").count() >= 8, f"mock: {tid(page, 'category-tile').count()} kafli kategorii")
    page.screenshot(path=OUT / "30-mock-home.png")

    go(page, "/?mock=1#/?q=onerror", 1200)
    check("<img src=x" in tid(page, "product-link").first.inner_text() and page.locator('img[src="x"]').count() == 0, "HTML w tytule pokazany jako tekst")
    tid(page, "product-link").first.click(); page.wait_for_timeout(1200)
    check(page.locator('img[src="x"]').count() == 0 and "<img" in tid(page, "product-title").inner_text(), "HTML w tytule na stronie utworu też jako tekst")

    def pitch(track, n):
        go(page, f"/?mock=1#/t/{track}", 1000)
        tid(page, "pitch-select").select_option(str(n)); tid(page, "pitch-apply").click()

    pitch(5, 2)
    page.wait_for_timeout(1500)
    txt = tid(page, "pitch-progress").inner_text()
    check("+2 półtony" in txt and "%" in txt, f"postęp zmiany tonacji: {txt!r}")
    page.screenshot(path=OUT / "31-pitch-progress.png")
    expect(tid(page, "pitch-download")).to_be_visible()
    check("+2 półtony" in tid(page, "pitch-row").inner_text(), "gotowe: wiersz z nazwą tonacji")

    pitch(2, 1)  # utwór 2 w mocku zawsze kończy się błędem
    expect(tid(page, "pitch-error")).to_be_visible()
    page.screenshot(path=OUT / "32-pitch-error.png")
    tid(page, "pitch-retry").click(); page.wait_for_timeout(700)
    check(tid(page, "pitch-progress").count() == 1 and tid(page, "pitch-error").count() == 0, "„Spróbuj ponownie” zleca od nowa")

    # Zmiana wyboru w trakcie nie gubi zlecenia ani nie zmienia listy
    pitch(6, 4); page.wait_for_timeout(600)
    tid(page, "pitch-select").select_option("-1"); page.wait_for_timeout(4000)
    check(tid(page, "pitch-download").count() == 1 and tid(page, "pitch-apply").is_enabled(), "zlecona tonacja kończy się mimo zmiany wyboru, można zlecić następną")
    tid(page, "pitch-apply").click(); page.wait_for_timeout(700)
    page.evaluate("location.hash = '#/t/7'"); page.wait_for_timeout(700)
    check(tid(page, "pitch-row").count() == 0, "inny utwór nie dziedziczy listy")
    page.evaluate("location.hash = '#/t/6'"); page.wait_for_timeout(700)
    check(tid(page, "pitch-row").count() == 2, "po powrocie widać gotową tonację i tę w przygotowaniu")
    expect(tid(page, "pitch-download")).to_have_count(2)
    check(True, "przygotowywana tonacja dokańcza się po powrocie na stronę")

    # Kolejka pełna (4 zadania) → 429
    page.evaluate("""async () => { const m = await import('/js/mock.js'); for (let n = 1; n <= 4; n++)
        await m.mockFetch('/api/tracks/9/pitch', {method: 'POST', body: JSON.stringify({semitones: n})}); }""")
    tid(page, "pitch-select").select_option("6"); tid(page, "pitch-apply").click()
    expect(tid(page, "pitch-error")).to_contain_text("serwer jest zajęty")
    check(True, "pełna kolejka → „Serwer jest zajęty”")

    go(page, "/?mock=1&empty=1#/", 900)
    check(tid(page, "empty-go-settings").count() == 1, "pusta biblioteka → wskazówka z linkiem do ustawień")
    go(page, "/?mock=1#/t/99999", 900)
    check("Nie ma takiego utworu" in page.locator("main").inner_text(), "nieistniejący utwór → komunikat")
    go(page, "/?mock=1#/c/brak", 900)
    check("Nie ma takiej kategorii" in page.locator("main").inner_text(), "nieistniejąca kategoria → komunikat")
    noise = len(console_errors)
    go(page, "/?mock=1&fail=categories#/", 1200)
    check(tid(page, "retry").count() == 1, "awaria API → „Spróbuj ponownie”")
    del console_errors[noise:]  # błąd wywołany celowo
    # Mock celowo podaje okładki, których nie ma (test obrazka zastępczego).
    console_errors[:] = [x for x in console_errors if "status of 404" not in x]
    bad_responses[:] = [x for x in bad_responses if "/cover" not in x]
    ctx.close()


def stems_mock(browser):
    ctx = new_ctx(browser)
    page = ctx.new_page(); attach(page)
    page.on("dialog", lambda d: d.accept())
    go(page, "/?mock=1#/t/5", 1000)
    check(tid(page, "stems-panel").count() == 0, "separacja: gość nie widzi panelu, gdy zlecać może tylko administrator")
    go(page, "/?mock=1#/settings/dzwiek")
    tid(page, "login-password").fill("admin"); tid(page, "login-submit").click()
    expect(tid(page, "stems-threads")).to_be_visible(timeout=12000)
    check("Mel-Band RoFormer" in tid(page, "stems-model-info").inner_text(), "ustawienia pokazują nazwę modelu")
    check(tid(page, "stems-cache").locator("option").last.get_attribute("value") == "16384", "limit miejsca nie przekracza dysku kontenera")
    tid(page, "stems-minutes").fill("999"); tid(page, "stems-save").click()
    check("od 1 do 60" in tid(page, "stems-settings-error").inner_text(), "zła wartość → komunikat przy formularzu")
    tid(page, "stems-minutes").fill("20"); tid(page, "stems-clear").click()
    expect(tid(page, "stems-status")).to_contain_text("0 (0 GB)", timeout=12000)
    check(tid(page, "stems-clear").is_disabled(), "usunięcie gotowych ścieżek")
    check(tid(page, "stems-minutes").input_value() == "20", "usunięcie ścieżek nie kasuje niezapisanych zmian")
    tid(page, "stems-access").select_option("everyone"); tid(page, "stems-output").select_option("mp3_320"); tid(page, "stems-save").click()
    page.wait_for_timeout(600)
    check([tid(page, f"stems-{x}").input_value() for x in ("minutes", "access", "output")] == ["20", "everyone", "mp3_320"], "ustawienia zapisane")
    page.evaluate("location.hash = '#/t/5'")
    tid(page, "stems-order").click(); expect(tid(page, "stems-progress")).to_be_visible(timeout=12000)
    expect(tid(page, "stem-download-instrumental")).to_be_visible(timeout=12000)
    check(tid(page, "stem-play-vocals").count() == 1, "zlecenie → postęp → wokal i podkład")
    page.evaluate("location.hash = '#/t/2'")
    tid(page, "stems-order").click(); expect(tid(page, "stems-error")).to_be_visible(timeout=12000)
    check(tid(page, "stems-retry").count() == 1, "błąd separacji → „Spróbuj ponownie”")
    console_errors[:] = [x for x in console_errors if "status of 404" not in x]
    bad_responses[:] = [x for x in bad_responses if "/cover" not in x]
    ctx.close()


def stems(browser):
    """Wymaga działającego kontenera separacji. MELODEX_STEMS_TRACK = id krótkiego utworu."""
    track = os.environ["MELODEX_STEMS_TRACK"]
    ctx = new_ctx(browser)
    page = ctx.new_page(); attach(page)
    go(page, "/#/settings/dzwiek")
    tid(page, "login-password").fill(PW); tid(page, "login-submit").click()
    expect(tid(page, "stems-threads")).to_be_visible()
    check("Działa" in tid(page, "stems-status").inner_text(), f"kontener: {tid(page, 'stems-status').inner_text()!r}")
    tid(page, "settings-stems").screenshot(path=OUT / "40-stems-settings.png")
    go(page, f"/#/t/{track}", 1000)
    if tid(page, "stems-order").count():
        tid(page, "stems-order").click()
        page.wait_for_timeout(15000)
        page.screenshot(path=OUT / "41-stems-progress.png")
    expect(tid(page, "stem-download-instrumental")).to_be_visible(timeout=900000)
    tid(page, "stems-panel").screenshot(path=OUT / "42-stems-ready.png")
    with page.expect_download(timeout=30000) as dl:
        tid(page, "stem-download-instrumental").click()
    check("(podkład)" in dl.value.suggested_filename, f"pobrano: {dl.value.suggested_filename}")
    tid(page, "stem-play-vocals").click(); page.wait_for_timeout(2500)
    a = audio(page)
    check("/stems/vocals/stream" in a["src"] and a["t"] > 1 and not a["paused"], "odsłuch wokalu")
    check(not unnamed(page), f"kontrolki bez nazwy: {unnamed(page)[:3]}")
    ctx.close()
    ctx = new_ctx(browser, mobile=True)
    page = ctx.new_page(); attach(page)
    go(page, f"/#/t/{track}", 1200)
    check(tid(page, "stem-download-vocals").count() == 1, "gość widzi gotowe ścieżki")
    check(overflow(page) <= 1, "telefon: panel bez poziomego przewijania")
    go(page, "/#/settings/dzwiek"); tid(page, "login-password").fill(PW); tid(page, "login-submit").click()
    expect(tid(page, "stems-threads")).to_be_visible()
    check(overflow(page) <= 1, "telefon: ustawienia bez poziomego przewijania")
    page.screenshot(path=OUT / "m9-stems-settings.png", full_page=True)
    ctx.close()


def account(browser):
    """Pierwsza konfiguracja administratora i zmiana hasła (mock, bez wpływu na serwer)."""
    ctx = new_ctx(browser)
    page = ctx.new_page(); attach(page)
    go(page, "/?mock=1&setup=1#/artists")
    expect(tid(page, "setup-screen")).to_be_visible()
    check(not page.locator("#app").is_visible(), "świeża instalacja: zamiast sklepu ekran konfiguracji")
    check(not unnamed(page), f"konfiguracja: kontrolki bez nazwy: {unnamed(page)[:3]}")
    page.screenshot(path=OUT / "50-setup.png")
    tid(page, "setup-password").fill("abc"); tid(page, "setup-submit").click()
    check("co najmniej 6" in tid(page, "setup-password-error").inner_text(), "za krótkie hasło → błąd przy polu")
    tid(page, "setup-password").fill("haslo-1"); tid(page, "setup-repeat").fill("haslo-2"); tid(page, "setup-submit").click()
    check("różnią" in tid(page, "setup-repeat-error").inner_text(), "różne hasła → błąd przy polu")
    tid(page, "setup-repeat").fill("haslo-1"); tid(page, "setup-submit").click()
    expect(tid(page, "settings-library")).to_be_visible()
    check(tid(page, "setup-screen").count() == 0 and page.url.endswith("#/settings"), "po konfiguracji: zalogowany, wybór folderów")

    def change(current, new, repeat):
        for name, value in (("current", current), ("new", new), ("repeat", repeat)):
            tid(page, f"password-{name}").fill(value)
        tid(page, "password-save").click()

    cat(page, "konto")
    change("zle-haslo", "haslo-3", "haslo-3")
    expect(tid(page, "password-current-error")).to_have_text("Nieprawidłowe obecne hasło.")
    change("haslo-1", "haslo-3", "haslo-4")
    expect(tid(page, "password-repeat-error")).to_have_text("Hasła się różnią.")
    tid(page, "settings-password").screenshot(path=OUT / "51-password.png")
    change("haslo-1", "haslo-3", "haslo-3")
    expect(tid(page, "password-current")).to_have_value("")
    tid(page, "logout").click()
    tid(page, "login-password").fill("haslo-1"); tid(page, "login-submit").click()
    expect(tid(page, "login-error")).to_have_text("Nieprawidłowe hasło.")
    tid(page, "login-password").fill("haslo-3"); tid(page, "login-submit").click()
    expect(tid(page, "settings-password")).to_be_visible()
    check(True, "po zmianie działa tylko nowe hasło")
    page.reload(wait_until="networkidle")
    check(tid(page, "setup-screen").count() == 0, "konfiguracja pojawia się tylko raz")
    ctx.close()
    ctx = new_ctx(browser, mobile=True)
    page = ctx.new_page(); attach(page)
    go(page, "/?mock=1&setup=1")
    expect(tid(page, "setup-screen")).to_be_visible()
    check(overflow(page) <= 1, "telefon: konfiguracja bez poziomego przewijania")
    page.screenshot(path=OUT / "m10-setup.png")
    ctx.close()


def mock_login(page, category, pw="admin"):
    go(page, f"/?mock=1#/settings/{category}")
    tid(page, "login-password").fill(pw); tid(page, "login-submit").click()
    expect(tid(page, f"settings-panel-{category}")).to_be_visible()


def stats_reset(browser):
    """Czyszczenie statystyk z hasłem i cofnięcie (mock, bez wpływu na serwer)."""
    for mobile in (False, True):
        where, shot = ("telefon", "m11") if mobile else ("komputer", "60")
        ctx = new_ctx(browser, mobile)
        page = ctx.new_page(); attach(page)
        mock_login(page, "statystyki")
        expect(tid(page, "stats-clear")).to_be_enabled()
        before = tid(page, "stats-totals").inner_text()
        popular = page.evaluate("import('/js/mock.js').then(m => m.mockFetch('/api/tracks?category=popular')).then(r => r.json()).then(j => j.total)")
        tid(page, "stats-clear").click(); expect(tid(page, "stats-reset")).to_be_visible()
        submit = tid(page, "stats-reset-submit")
        check(submit.is_disabled(), f"{where}: bez hasła przycisk nieaktywny")
        tid(page, "stats-password").fill("zle")
        tid(page, "stats-reset-plays").uncheck(); tid(page, "stats-reset-downloads").uncheck()
        check(submit.is_disabled(), f"{where}: nic nie wybrano → przycisk nieaktywny")
        tid(page, "stats-reset-downloads").check(); submit.click()
        expect(tid(page, "stats-password-error")).to_have_text("Nieprawidłowe hasło administratora")
        check(tid(page, "stats-reset").count() == 1, f"{where}: złe hasło → błąd przy polu, okno zostaje")
        check(not unnamed(page), f"{where}: okno, kontrolki bez nazwy: {unnamed(page)[:3]}")
        check(overflow(page) <= 1, f"{where}: okno bez poziomego przewijania")
        page.screenshot(path=OUT / f"{shot}-stats-dialog.png")
        tid(page, "stats-password").fill("admin"); page.keyboard.press("Enter")
        expect(tid(page, "stats-cleared")).to_contain_text("Wyczyszczono")
        after = tid(page, "stats-totals").inner_text()
        check(after.split()[0] == before.split()[0] and re.search(r"\b0\s+Pobrania", after), f"{where}: wyczyszczone tylko pobrania ({before.split()} → {after.split()})")
        check(tid(page, "stats-reset").count() == 0 and page.evaluate("document.activeElement.dataset.testid") == "stats-undo", f"{where}: okno zamknięte, fokus na „Cofnij czyszczenie”")
        left = page.evaluate("import('/js/mock.js').then(m => m.mockFetch('/api/tracks?category=popular')).then(r => r.json()).then(j => j.total)")
        check(popular > 0 and left == 0, f"{where}: „Najczęściej pobierane” puste po czyszczeniu ({popular} → {left})")
        page.wait_for_timeout(4500)  # powiadomienie znika
        tid(page, "settings-stats").screenshot(path=OUT / f"{shot}-stats-section.png")
        check(overflow(page) <= 1, f"{where}: sekcja bez poziomego przewijania")
        tid(page, "stats-clear").click()
        check(tid(page, "stats-reset-downloads").is_disabled() and "przepadnie na stałe" in tid(page, "stats-reset-replaces").inner_text(), f"{where}: ponowne czyszczenie ostrzega o utracie poprzedniej kopii")
        page.wait_for_timeout(300)
        page.screenshot(path=OUT / f"{shot}-stats-dialog-again.png")
        page.keyboard.press("Escape")
        tid(page, "stats-undo").click(); expect(tid(page, "stats-cleared")).to_have_count(0)
        check(tid(page, "stats-totals").inner_text() == before, f"{where}: cofnięcie przywraca liczby")
        ctx.close()


def settings_search(browser):
    """Kategorie i wyszukiwarka ustawień (mock)."""
    ctx = new_ctx(browser)
    page = ctx.new_page(); attach(page)
    go(page, "/?mock=1#/settings/konto")
    check(tid(page, "settings-search").count() == 0 and tid(page, "login-form").count() == 1, "niezalogowany widzi tylko logowanie")
    tid(page, "login-password").fill("admin"); tid(page, "login-submit").click()
    expect(tid(page, "settings-password")).to_be_visible()
    cards = {"biblioteka": ["settings-library", "settings-scan"], "dzwiek": ["settings-pitch", "settings-stems"],
             "statystyki": ["settings-stats"], "konto": ["settings-password", "settings-account"]}
    every = [c for group in cards.values() for c in group]

    def shows(name):
        return [c for c in every if tid(page, c).is_visible()] == cards[name] and tid(page, f"settings-cat-{name}").get_attribute("aria-current") == "page"

    for name in cards:
        go(page, f"/?mock=1#/settings/{name}", 700)
        check(shows(name) and page.locator('#nav a[aria-current="page"]').get_attribute("data-route") == "settings", f"adres #/settings/{name}: tylko jej karty, „Ustawienia” w głównym menu")
        page.screenshot(path=OUT / f"70-settings-{name}.png")
    for route in ("/?mock=1#/settings", "/?mock=1#/settings/nie-ma"):
        go(page, route, 700)
        check(shows("biblioteka"), f"{route.split('=1')[1]} → Biblioteka")

    # Niezapisane zmiany przeżywają zmianę kategorii i „Wstecz”.
    go(page, "/?mock=1#/settings", 700)
    page.evaluate("window.__same = document.querySelector('[data-testid=settings-panel-dzwiek]')")
    tid(page, "scan-interval").select_option("15")
    check(not tid(page, "settings-unsaved").is_visible(), "w Bibliotece wystarcza pasek zapisu")
    cat(page, "dzwiek"); tid(page, "pitch-limit").fill("7.5")
    check(tid(page, "settings-unsaved").is_visible() and "niezapisane zmiany" in tid(page, "settings-cat-biblioteka").text_content(), "inna kategoria: Biblioteka oznaczona")
    page.screenshot(path=OUT / "71-settings-unsaved.png")
    cat(page, "konto"); page.go_back(); page.wait_for_timeout(300)
    check(shows("dzwiek") and tid(page, "pitch-limit").input_value() == "7.5", "„Wstecz” → poprzednia kategoria z wpisanym limitem")
    page.go_back(); page.wait_for_timeout(300)
    check(shows("biblioteka") and tid(page, "scan-interval").input_value() == "15" and tid(page, "settings-save").is_visible(), "drugie „Wstecz” → Biblioteka z niezapisaną zmianą")
    check(page.evaluate("window.__same === document.querySelector('[data-testid=settings-panel-dzwiek]')"), "sekcje nie są budowane od nowa")

    # Wyszukiwanie
    box, found = tid(page, "settings-search"), tid(page, "settings-result")

    def first(q):
        box.fill(q)
        return found.first.locator("b").inner_text() if found.count() else None
    for q, title in (("hasl", "Hasło administratora"), ("HASŁO", "Hasło administratora"), ("login", "Hasło administratora"), ("bufor", "Limit plików tonacji"),
                     ("tonacja dysk", "Limit plików tonacji"), ("uvr", "Separacja wokalu i podkładu"), ("karaoke", "Separacja wokalu i podkładu"),
                     ("wokal", "Separacja wokalu i podkładu"), ("reset", "Wyczyść statystyki"), ("zerowanie", "Wyczyść statystyki"), ("interwał", "Automatyczne skanowanie")):
        got = first(q)
        check(got == title, f"„{q}” → {got}")
    for q in ("cache", "miejsce", "dysk"):
        box.fill(q)
        check("Limit plików tonacji" in found.locator("b").all_inner_texts(), f"„{q}” obejmuje limit plików tonacji")
    check(first("hasło karaoke") is None, "każde słowo musi pasować")
    check("Nic nie znaleziono" in tid(page, "settings-results").inner_text() and tid(page, "settings-count").inner_text() == "Brak wyników", "brak wyników → pusty stan")
    page.screenshot(path=OUT / "73-search-empty.png")
    box.fill("limit"); n = found.count()
    check(n > 1 and tid(page, "settings-count").inner_text().startswith(str(n)) and tid(page, "settings-count").get_attribute("role") == "status", f"liczba wyników ogłaszana: {tid(page, 'settings-count').inner_text()}")
    check(not any(tid(page, c).is_visible() for c in every), "wyniki zamiast kategorii")
    page.screenshot(path=OUT / "72-search-results.png")

    # Klawiatura
    active = "document.activeElement.dataset.testid"
    box.focus(); page.keyboard.press("ArrowDown"); page.keyboard.press("ArrowDown"); page.keyboard.press("ArrowUp")
    check(found.first.evaluate("e => e === document.activeElement"), "strzałki chodzą po wynikach")
    page.keyboard.press("ArrowUp")
    check(page.evaluate(active) == "settings-search", "strzałka w górę wraca do pola")
    page.keyboard.press("ArrowDown"); page.keyboard.press("Escape")
    check(box.input_value() == "" and page.evaluate(active) == "settings-search" and shows("biblioteka"), "Esc czyści i wraca do kategorii")
    box.fill("rdzenie"); page.keyboard.press("Enter")
    page.wait_for_timeout(700)
    page.screenshot(path=OUT / "74-search-target.png")
    check(shows("dzwiek") and page.evaluate(active) == "stems-threads" and page.url.endswith("#/settings/dzwiek"), "Enter otwiera kategorię i przenosi fokus na pole")
    check(page.locator(".set-hit").count() == 1, "ustawienie podświetlone")
    in_view = page.evaluate("(() => { const r = document.activeElement.getBoundingClientRect(); return r.top > 68 && r.bottom < innerHeight; })()")
    check(in_view, "ustawienie widoczne na ekranie")
    page.wait_for_timeout(2600)
    check(page.locator(".set-hit").count() == 0, "podświetlenie znika")
    box.fill("limit tonacji"); found.first.click(); page.wait_for_timeout(500)
    check(page.evaluate(active) == "pitch-limit" and tid(page, "pitch-limit").input_value() == "7.5", "klik w tej samej kategorii: fokus na polu, zmiana zachowana")
    page.evaluate("document.activeElement.blur()"); page.keyboard.press("/")
    check(page.evaluate(active) == "search-input", "„/” należy do wyszukiwarki utworów")
    check(not unnamed(page), f"kontrolki bez nazwy: {unnamed(page)[:3]}")

    # Sekcja jeszcze się wczytuje (slow=1): najpierw karta, potem pole. Bez kontenera separacji zostaje karta.
    go(page, "/?mock=1&slow=1#/settings", 200); expect(tid(page, "settings-search")).to_be_visible()
    tid(page, "settings-search").fill("rdzenie"); page.keyboard.press("Enter")
    check(tid(page, "stems-threads").count() == 0, "pole separacji jeszcze niewczytane")
    page.wait_for_function(f"{active} === 'stems-threads'", timeout=10000)
    check(True, "po wczytaniu fokus przechodzi na pole")
    noise = len(console_errors)
    go(page, "/?mock=1&fail=settings/stems#/settings", 700)
    tid(page, "settings-search").fill("rdzenie"); page.keyboard.press("Enter"); page.wait_for_timeout(600)
    check(page.evaluate("document.activeElement.textContent") == "Kontener separacji" and tid(page, "settings-stems").is_visible(), "bez kontenera separacji: pokazana sama karta")
    del console_errors[noise:]  # błąd wywołany celowo
    ctx.close()

    ctx = browser.new_context(reduced_motion="reduce", viewport={"width": 1440, "height": 900}, locale="pl-PL")
    page = ctx.new_page(); attach(page); mock_login(page, "biblioteka")
    page.wait_for_timeout(800)
    tid(page, "settings-search").fill("kolejka"); page.keyboard.press("Enter")
    page.wait_for_function(f"{active} === 'stems-queue'")
    tops = page.evaluate("""async () => { const m = document.getElementById('main'), a = m.scrollTop; await new Promise(r => setTimeout(r, 400)); return [a, m.scrollTop]; }""")
    check(tops[0] == tops[1] and tops[0] > 0, f"ograniczony ruch: przewinięcie bez animacji {tops}")
    ctx.close()

    ctx = new_ctx(browser, mobile=True)
    page = ctx.new_page(); attach(page); mock_login(page, "biblioteka")
    for name in cards:
        cat(page, name); page.wait_for_timeout(500)
        check(overflow(page) <= 1, f"telefon, {name}: bez poziomego przewijania")
        page.screenshot(path=OUT / f"m12-settings-{name}.png")
    small = page.evaluate("""() => [...document.querySelectorAll('.set-layout a.set-cat, .set-layout button, .set-layout a.btn, .set-layout input, .set-layout select')].filter(e => e.offsetParent)
        .filter(e => e.getBoundingClientRect().height < 44).map(e => e.dataset.testid || e.className)""")
    check(not small, f"telefon: cele dotyku ≥ 44 px: {small[:4]}")
    tid(page, "settings-search").fill("limit"); page.wait_for_timeout(300)
    check(overflow(page) <= 1 and all(b["height"] >= 44 for b in (found_box.bounding_box() for found_box in tid(page, "settings-result").all())), "telefon: wyniki bez poziomego przewijania, ≥ 44 px")
    page.screenshot(path=OUT / "m13-search.png")
    tid(page, "settings-result").first.tap(); page.wait_for_timeout(900)
    check(page.evaluate(active) in ("pitch-limit", "stems-cache", "stems-minutes"), "telefon: dotknięcie wyniku otwiera ustawienie")
    page.screenshot(path=OUT / "m14-search-target.png")
    ctx.close()


with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/chromium", args=["--autoplay-policy=no-user-gesture-required", "--no-sandbox"])
    for key, name, fn in (("mock", "Tryb mock", mock), ("desktop", "Desktop 1440×900", desktop), ("product", "Strona utworu", product),
                          ("settings", "Ustawienia", settings), ("phone", "Telefon 390×844", phone),
                          ("account", "Konto administratora (mock)", account), ("stats-reset", "Czyszczenie statystyk (mock)", stats_reset),
                          ("settings-search", "Kategorie i wyszukiwarka ustawień (mock)", settings_search), ("stems-mock", "Separacja (mock)", stems_mock), ("stems", "Separacja", stems)):
        if PART == key or (PART == "all" and (key != "stems" or os.environ.get("MELODEX_STEMS_TRACK"))):
            part(name, fn, b)
    b.close()

print("== Konsola i sieć")
check(not console_errors, f"błędy JS w konsoli: {len(console_errors)} {console_errors[:5]}")
check(not bad_responses, f"nieoczekiwane odpowiedzi ≥400: {len(bad_responses)} {bad_responses[:5]}")
passed = sum(ok for ok, _ in results)
print(f"\nWynik UI: {passed}/{len(results)} zaliczonych")
for ok, label in results:
    if not ok:
        print("  ✖ " + label)
sys.exit(0 if passed == len(results) else 1)
