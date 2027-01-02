"""QA interfejsu Melodex (sklep) w headless Chromium (Playwright).

  MELODEX_URL=http://192.168.1.50:8080 MELODEX_EMAIL=admin@... MELODEX_PW=... python qa_ui.py /root/shots [mock|keys|desktop|product|settings|phone|account|stats-reset|update-time|settings-search|search|client|client-phone|requests|requests-phone|news|news-phone|artist|artist-phone|lists|lists-phone|live-lists|live-lists-phone|list_trash|list_trash-phone|watches|watches-phone|theme|theme-phone|users|users-phone|backup|backup-phone|brand|brand-phone|home|home-phone|track-page|track-page-phone|packs|packs-phone|pages|pages-phone|trends|trends-phone|demo-variants|demo-variants-phone|queue|queue-phone|dashboard|dashboard-phone|first_steps|first_steps-phone|link_preview|link_preview-phone|status|status-phone|edits|edits-phone|visibility|visibility-phone|track-groups|track-groups-phone|preview|preview-phone|limits|limits-phone|groups|groups-phone|joining|joining-phone|messages|messages-phone|ending|ending-phone|missing|missing-phone|quality|quality-phone|sound|sound-phone|stems-mock|stems|bulk|bulk-phone|stage|stage-phone|content|content-phone|tempo|tempo-phone|matching|matching-phone|voice|voice-phone|czysty|czysty-phone|uploads|uploads-phone]
Bez drugiego argumentu wykonuje wszystkie części; można je też uruchomić równolegle, każdą osobno. Zrzuty ekranu trafiają do katalogu z argumentu.
Kod wyjścia 0 = wszystko zaliczone. Części poza „mock” zwiększają liczniki odsłuchów i pobrań.
MELODEX_EMAIL i MELODEX_PW to konto z rolą administratora. Bez MELODEX_EMAIL części „desktop”, „product” i „phone” działają bez logowania,
czyli sprawdzają stronę, na której nikt nie założył jeszcze konta administratora.
"""
import os
import re
import sys
import traceback
import zipfile
from pathlib import Path
from types import SimpleNamespace

from playwright.sync_api import expect, sync_playwright

from qa_accounts import accounts
from qa_artist import artist
from qa_backup import backup
from qa_brand import brand
from qa_home import home
from qa_track_page import track_page
from qa_inbox import digest, inbox
from qa_packs import packs
from qa_pages import pages
from qa_live_lists import live_lists
from qa_list_trash import list_trash
from qa_watches import watches
from qa_prefs import prefs
from qa_trends import trends
from qa_bulk import bulk
from qa_client import client
from qa_limits import limits
from qa_groups import groups
from qa_joining import joining
from qa_messages import messages
from qa_helpers import helpers
from qa_ending import ending
from qa_missing import missing
from qa_reports import reports
from qa_loops import loops
from qa_arrange import arrange
from qa_paste import paste
from qa_instruments import instruments
from qa_order import order
from qa_care import care
from qa_lyrics import lyrics
from qa_labels import labels
from qa_metronome import metronome
from qa_dashboard import dashboard
from qa_first_steps import first_steps
from qa_link_preview import link_preview
from qa_lists import lists
from qa_demo_variants import demo_variants
from qa_content import content
from qa_tempo import tempo
from qa_matching import matching
from qa_czysty import czysty
from qa_edits import edits
from qa_files import files
from qa_swap import swap
from qa_filenames import filenames
from qa_tidy import tidy
from qa_genres import genres
from qa_gaps import gaps
from qa_albums import albums
from qa_track_groups import track_groups
from qa_preview import preview
from qa_visibility import visibility
from qa_news import news
from qa_queue import queue
from qa_stems_panel import stems_panel
from qa_quality import quality
from qa_sound import sound
from qa_requests import requests
from qa_stage import stage
from qa_status import status
from qa_theme import theme
from qa_tv import tv
from qa_uploads import uploads
from qa_users import users
from qa_voice import voice

URL = os.environ["MELODEX_URL"].rstrip("/")
PW = os.environ.get("MELODEX_PW", "")
EMAIL = os.environ.get("MELODEX_EMAIL", "")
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
    # Mock celowo podaje okładki, których nie ma (test obrazka zastępczego).
    def no_cover(url):
        return "/cover" in url and "mock=1" in page.url

    page.on("console", lambda m: console_errors.append(f"{m.type}: {m.text}")
            if m.type == "error" and "status of 401" not in m.text and not no_cover(m.location.get("url", "")) else None)
    page.on("pageerror", lambda e: console_errors.append(f"pageerror: {e}"))

    def on_resp(r):
        # 401 przed logowaniem jest oczekiwane; resztę ≥400 zgłaszamy.
        if r.status >= 400 and not (r.status == 401 and re.search(r"/api/(settings|admin|fs|auth/login)", r.url)) and not no_cover(r.url):
            bad_responses.append(f"{r.status} {r.request.method} {r.url}")
    page.on("response", on_resp)
    page.on("request", lambda r: play_posts.append(r.url) if r.method == "POST" and r.url.split("?")[0].endswith("/play") else None)


def go(page, route, wait=500):
    page.goto(URL + route, wait_until="networkidle")
    page.wait_for_timeout(wait)


def audio(page):
    return page.evaluate("""() => { const a = window.__qaAudio;
        return a ? {t: a.currentTime, d: a.duration, paused: a.paused, err: a.error && a.error.code, src: a.currentSrc} : null }""")


def playing(page, other_than="", timeout=40):
    """Czeka, aż dźwięk naprawdę ruszy; pierwsze demo utworu powstaje dopiero teraz."""
    for _ in range(timeout * 5):
        a = audio(page)
        if a and not a["paused"] and a["t"] > 1 and a["src"] != other_than:
            break
        page.wait_for_timeout(200)
    return a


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


def signed_ctx(browser, mobile=False):
    """Kontekst z sesją administratora: pełne utwory i pobieranie."""
    ctx = new_ctx(browser, mobile)
    if EMAIL:
        r = ctx.request.post(f"{URL}/api/auth/login", data={"email": EMAIL, "password": PW})
        assert r.ok, f"logowanie {EMAIL}: {r.status} {r.text()}"
    return ctx


def fill_login(page, email, password):
    expect(tid(page, "login-form")).to_be_visible()
    tid(page, "login-email").fill(email); tid(page, "login-password").fill(password); tid(page, "login-submit").click()


def mock_as(page, who):
    """Sesja na atrapie: "admin" albo "full" (zwykłe konto z dostępem do pełnych utworów)."""
    go(page, "/?mock=1#/", 100)
    page.evaluate("""async (who) => { const { mockFetch } = await import(new URL('mock.js', document.querySelector('script[type=module]').src).href);
        const call = async (method, path, body) => { const r = await mockFetch(path, { method, body: JSON.stringify(body) }); if (!r.ok) throw new Error(`${path}: ${r.status}`); };
        await call('POST', '/api/auth/login', { email: 'admin@example.com', password: 'admin' });
        if (who === 'full') { await call('PATCH', '/api/users/2', { can_download: true }); await call('POST', '/api/auth/login', { email: 'ola@example.com', password: 'haslo-ola' }); } }""", who)
    page.reload(wait_until="networkidle")
    expect(tid(page, "account-link")).to_be_visible()


# ================= Prawdziwy serwer, desktop =================
def desktop(browser):
    ctx = signed_ctx(browser)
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
    tid(page, "card-play").nth(0).click(); a = playing(page)
    check(a and a["t"] > 1 and not a["paused"] and re.search(r"/demo\?", a["src"]), f"kafel puszcza demo także z pełnym dostępem: t={a and round(a['t'], 1)}")
    check(len(play_posts) - before == 1 and play_posts[-1].endswith("?demo=true"), f"POST /play dokładnie raz, policzone jako demo ({play_posts[before:]})")
    check(page.locator(".product.is-playing").count() == 1, "gra dokładnie jeden kafel")
    prog = page.evaluate("getComputedStyle(document.querySelector('.product.is-current .pc-prog')).getPropertyValue('--prog')")
    check(float(prog.strip().rstrip('%') or 0) > 0, f"pasek postępu na kaflu: {prog.strip()}")
    page.screenshot(path=OUT / "04-card-playing.png")
    src1 = a["src"]
    tid(page, "card-play").nth(1).click(); playing(page, src1)
    a = audio(page)
    check(a["src"] != src1 and page.locator(".product.is-playing").count() == 1 and page.evaluate("window.__qaAll.size") == 1,
          "start drugiego utworu zatrzymuje pierwszy")
    tid(page, "card-play").nth(1).click(); page.wait_for_timeout(300)
    check(audio(page)["paused"], "ponowne kliknięcie pauzuje")
    tid(page, "card-play").nth(1).click(); page.wait_for_timeout(600)
    page.evaluate("location.hash = '#/artists'"); page.wait_for_timeout(1500)
    check(audio(page)["paused"], "wyjście na stronę bez tego utworu zatrzymuje dźwięk")
    page.go_back(); expect(tid(page, "card-play").first).to_be_visible()
    tid(page, "card-play").nth(0).click(); a = playing(page)
    tid(page, "product-link").nth(0).click(); expect(tid(page, "product-play")).to_be_visible(); page.wait_for_timeout(500)
    check(audio(page)["paused"] and tid(page, "product-play").get_attribute("aria-pressed") == "false", "wejście na stronę utworu zatrzymuje demo z kafla")
    tid(page, "product-play").click(); b = playing(page, a["src"])
    check("/stream" in b["src"] and b["t"] < 5 and b["d"] > a["d"], f"na stronie utworu gra cały plik od początku (t={b['t']:.1f}, {a['d']:.0f} s → {b['d']:.0f} s)")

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
    expect(page.locator('[data-testid^="chart-"]').nth(2)).to_be_visible(timeout=15000)
    check(tid(page, "kpi").count() >= 4 and page.locator('[data-testid^="chart-"]').count() >= 3, "statystyki: KPI i wykresy")
    page.screenshot(path=OUT / "07-stats.png")
    ctx.close()


def product(browser):
    ctx = signed_ctx(browser)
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
    """Kategoria Ustawień: pulpit | biblioteka | dzwiek | separacja | kolejka | tonacje | statystyki | zgloszenia | uzytkownicy | sklep | system | konto."""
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
    go(page, "/#/settings/biblioteka")
    check(tid(page, "settings-search").count() == 0, "gość nie widzi ustawień")
    tid(page, "settings-login").click()
    fill_login(page, EMAIL, "zle-haslo-qa")
    expect(tid(page, "login-password-error")).to_have_text("Nieprawidłowy e-mail lub hasło.")
    check(True, "złe hasło → komunikat")
    fill_login(page, EMAIL, PW)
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
    cat(page, "statystyki"); expect(tid(page, "settings-overview").locator('[data-testid="kpis"]')).to_be_visible()
    check(tid(page, "chart-top-artists").is_visible() and tid(page, "open-stats").count() == 0, "statystyki: wykresy od razu w Ustawieniach, bez dodatkowego przycisku")
    cat(page, "konto"); tid(page, "logout").click(); page.wait_for_timeout(600)
    check(tid(page, "settings-login").count() == 1 and tid(page, "settings-search").count() == 0, "wylogowanie")
    ctx.close()


def phone(browser):
    ctx = signed_ctx(browser, mobile=True)
    page = ctx.new_page(); attach(page)
    go(page, "/")
    some = page.evaluate("fetch('/api/tracks?q=alone&limit=1').then(r => r.json()).then(j => j.items[0].id)")
    for route, name in (("/#/", "m1-home"), ("/#/c/hifi", "m2-category"), (f"/#/t/{some}", "m3-product"), ("/#/artists", "m4-artists"),
                        ("/#/stats", "m5-stats"), ("/#/settings", "m6-settings"), ("/#/?q=alone", "m7-search")):
        go(page, route, 900)
        check(overflow(page) <= 1, f"{route}: brak poziomego przewijania ({overflow(page)} px)")
        page.screenshot(path=OUT / f"{name}.png")
    check(page.locator('[data-testid^="nav-"]:visible').count() == 5, "dolna nawigacja: 5 pozycji")
    go(page, f"/#/t/{some}", 1000)
    page.evaluate("document.querySelector('[data-testid=pitch-panel]').scrollIntoView({block: 'center'})"); page.wait_for_timeout(400)
    page.screenshot(path=OUT / "m8-pitch.png")
    small = page.evaluate("""() => [...document.querySelectorAll('.product-page button, .product-page .cta, .product-page select')].filter(e => e.offsetParent)
        .filter(e => { const r = e.getBoundingClientRect(); return r.height < 36 || r.width < 36; }).map(e => e.dataset.testid || e.className)""")
    check(not small, f"cele dotykowe ≥ 36 px: {small[:4]}")
    go(page, "/#/c/hifi")
    tid(page, "card-play").first.tap(); a = playing(page)
    check(a and not a["paused"], "odsłuch z kafla na telefonie")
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

    check(tid(page, "pitch-panel").count() == 0 and tid(page, "product-cta").count() == 0, "gość nie widzi zmiany tonacji ani pobierania")
    mock_as(page, "full")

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
    page.evaluate("""async () => { const m = await import(new URL('mock.js', document.querySelector('script[type=module]').src).href); for (let n = 1; n <= 4; n++)
        await m.mockFetch('/api/tracks/9/pitch', {method: 'POST', body: JSON.stringify({semitones: n})}); }""")
    tid(page, "pitch-select").select_option("6"); tid(page, "pitch-apply").click()
    expect(tid(page, "pitch-error")).to_contain_text("serwer jest zajęty")
    check(True, "pełna kolejka → „Serwer jest zajęty”")

    go(page, "/?mock=1&empty=1#/", 900)
    check(tid(page, "empty-state").count() == 1 and tid(page, "empty-go-settings").count() == 0, "pusta biblioteka: gość nie dostaje linku do ustawień")
    mock_as(page, "admin"); go(page, "/?mock=1&empty=1#/", 900)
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


def keys(browser):
    """Menu tonacji po nazwach, niepewny i nieudany wynik, poprawka zwykłego konta i administratora."""
    for mobile in (False, True):
        who = "telefon" if mobile else "komputer"
        shot = lambda name: page.screenshot(path=OUT / f"{'m-' if mobile else ''}{name}.png")  # noqa: E731

        def panel(track):
            go(page, f"/?mock=1#/t/{track}", 600)
            tid(page, "pitch-panel").scroll_into_view_if_needed()
            return tid(page, "key-value")

        def option(n):
            return page.locator(f'[data-testid="pitch-select"] option[value="{n}"]').inner_text()

        ctx = new_ctx(browser, mobile); page = ctx.new_page(); attach(page); mock_as(page, "full")
        value = panel(5)  # mock: a-moll
        expect(value).to_have_text("a-moll (Am)")
        check(option(2) == "h-moll (Bm) · +2 półtony" and option(1) == "b-moll (B♭m) · +1 półton", f"{who}: utwór molowy → tonacje molowe po nazwie")
        check(option(0) == "a-moll (Am) · oryginał" and option(-6) == "es-moll (E♭m) · −6 półtonów", f"{who}: oryginał oznaczony, zakres do −6")
        names = {option(n).split(" · ")[0] for n in range(-6, 7)}
        check(len(names) == 12 and all("moll" in x for x in names), f"{who}: wszystkie 12 tonacji molowych")
        tid(page, "pitch-select").select_option("2"); tid(page, "pitch-apply").click()
        expect(tid(page, "pitch-progress")).to_contain_text("h-moll (Bm) · +2 półtony")
        expect(tid(page, "pitch-download")).to_be_visible()
        check("h-moll (Bm) · +2 półtony" in tid(page, "pitch-row").inner_text() and "✓ gotowa" in option(2), f"{who}: gotowy wiersz z nazwą tonacji")
        check(overflow(page) <= 1, f"{who}: bez poziomego przewijania"); shot("60-key-minor")

        # Zwykłe konto: poprawka tylko u niego, przeżywa przejście na inny utwór i powrót.
        tid(page, "key-edit").click(); page.wait_for_timeout(300)
        check(page.evaluate("document.activeElement.dataset.testid") == "key-mode" and not tid(page, "key-save").is_visible(), f"{who}: zwykłe konto nie widzi zapisu dla wszystkich")
        tid(page, "key-mode").select_option("major"); tid(page, "key-tonic").select_option("6")
        check(overflow(page) <= 1, f"{who}: formularz mieści się na ekranie"); shot("61-key-form")
        tid(page, "key-use").click()
        check(value.inner_text() == "Fis-dur (F♯)" and option(5) == "H-dur (B) · +5 półtonów", f"{who}: poprawka zwykłego konta zmienia menu na durowe")
        check("Gis" not in tid(page, "pitch-row").inner_text() and "As-dur (A♭) · +2 półtony" in tid(page, "pitch-row").inner_text(), f"{who}: gotowy wiersz ma nową nazwę")
        check(page.evaluate("document.activeElement.dataset.testid") == "key-edit", f"{who}: fokus wraca na „Popraw”")
        page.evaluate("location.hash = '#/t/6'"); page.wait_for_timeout(1000)
        page.evaluate("location.hash = '#/t/5'"); expect(value).to_have_text("Fis-dur (F♯)")
        tid(page, "key-edit").click(); tid(page, "key-reset").click()
        expect(value).to_have_text("a-moll (Am)")
        tid(page, "key-edit").click(); page.keyboard.press("Escape")
        check(not tid(page, "key-form").is_visible(), f"{who}: Escape zamyka formularz")

        value = panel(8)
        expect(tid(page, "key-note")).to_contain_text("niepewna, może też")
        check("-dur" in value.inner_text() and "-dur" in option(1), f"{who}: utwór durowy → tonacje durowe, niski wynik oznaczony"); shot("62-key-unsure")
        value = panel(3)
        expect(value).to_have_text("nieznana")
        check(option(2) == "+2 półtony", f"{who}: nierozpoznana tonacja → menu w półtonach")
        if mobile:
            small = page.evaluate("""() => [...document.querySelectorAll('.pitch button, .pitch select')].filter(e => e.offsetParent)
                .filter(e => e.getBoundingClientRect().height < 44).map(e => e.dataset.testid)""")
            check(not small, f"{who}: cele dotyku ≥ 44 px: {small}")
        ctx.close()

        # Administrator: zapis dla wszystkich i powrót do automatu.
        ctx = new_ctx(browser, mobile)
        page = ctx.new_page(); attach(page); mock_as(page, "admin"); value = panel(5); expect(value).to_have_text("a-moll (Am)")
        tid(page, "key-edit").click(); expect(tid(page, "key-save")).to_be_visible()
        tid(page, "key-tonic").select_option("4"); shot("63-key-admin"); tid(page, "key-save").click()
        expect(value).to_have_text("e-moll (Em)")
        tid(page, "key-edit").click(); tid(page, "key-reset").click()
        expect(value).to_have_text("a-moll (Am)")
        check(True, f"{who}: administrator zapisuje poprawkę i przywraca wynik automatyczny")
        ctx.close()


def stems_mock(browser):
    ctx = new_ctx(browser)
    page = ctx.new_page(); attach(page)
    page.on("dialog", lambda d: d.accept())
    go(page, "/?mock=1#/t/5", 1000)
    check(tid(page, "stems-panel").count() == 0, "separacja: gość nie widzi panelu")
    mock_as(page, "full"); go(page, "/?mock=1#/t/5", 1000)
    check(tid(page, "pitch-panel").count() == 1 and tid(page, "stems-panel").count() == 0, "separacja: konto z dostępem nie widzi panelu, gdy zlecać może tylko administrator")
    mock_as(page, "admin"); go(page, "/?mock=1#/settings/separacja")
    expect(tid(page, "stems-threads")).to_be_visible(timeout=12000)
    check("Mel-Band RoFormer" in tid(page, "model-kim").inner_text(), "ustawienia pokazują nazwę modelu")
    check(tid(page, "stems-cache").locator("option").last.get_attribute("value") == "16384", "limit miejsca nie przekracza dysku kontenera")
    tid(page, "stems-minutes").fill("999"); tid(page, "stems-save").click()
    check("od 1 do 60" in tid(page, "stems-settings-error").inner_text(), "zła wartość → komunikat przy formularzu")
    tid(page, "stems-minutes").fill("20"); tid(page, "stems-clear").click(); tid(page, "confirm-yes").click()
    expect(tid(page, "results-summary")).to_have_text("Nie ma jeszcze gotowych ścieżek.", timeout=12000)
    check(not tid(page, "stems-clear").is_visible(), "usunięcie gotowych ścieżek")
    check(tid(page, "stems-minutes").input_value() == "20", "usunięcie ścieżek nie kasuje niezapisanych zmian")
    tid(page, "stems-access").select_option("everyone"); tid(page, "stems-output").select_option("mp3_320"); tid(page, "stems-level").uncheck(); tid(page, "stems-save").click()
    page.wait_for_timeout(600)
    check([tid(page, f"stems-{x}").input_value() for x in ("minutes", "access", "output")] == ["20", "everyone", "mp3_320"] and not tid(page, "stems-level").is_checked(), "ustawienia zapisane")
    page.evaluate("location.hash = '#/t/5'")
    tid(page, "stems-order").click(); expect(tid(page, "stems-progress")).to_be_visible(timeout=12000)
    expect(tid(page, "stem-download-instrumental")).to_be_visible(timeout=20000)  # atrapa liczy 12 s
    check(tid(page, "stem-play-vocals").count() == 1, "zlecenie → postęp → wokal i podkład")
    check(tid(page, "stem-play-instrumental_level").count() == 0, "wyłączone wyrównywanie: jeden podkład")
    page.evaluate("location.hash = '#/settings/separacja'"); tid(page, "stems-level").check(); tid(page, "stems-save").click(); page.wait_for_timeout(600)
    page.evaluate("location.hash = '#/t/5'")
    expect(tid(page, "stem-instrumental_level")).to_contain_text("Podkład wyrównany", timeout=12000)
    check(tid(page, "stem-play-instrumental").count() == 1 and tid(page, "stem-download-instrumental_level").count() == 1, "włączone: oryginalny i wyrównany podkład obok siebie")
    page.set_viewport_size({"width": 390, "height": 800}); page.wait_for_timeout(400)
    check(page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "telefon: oba podkłady mieszczą się na ekranie")
    tid(page, "stem-instrumental_level").scroll_into_view_if_needed(); page.screenshot(path=f"{OUT}/dwa-podklady-telefon.png")
    page.set_viewport_size({"width": 1366, "height": 800})
    page.evaluate("location.hash = '#/t/2'")
    tid(page, "stems-order").click(); expect(tid(page, "stems-error")).to_be_visible(timeout=12000)
    check(tid(page, "stems-retry").count() == 1, "błąd separacji → „Spróbuj ponownie”")
    console_errors[:] = [x for x in console_errors if "status of 404" not in x]
    bad_responses[:] = [x for x in bad_responses if "/cover" not in x]
    ctx.close()


def stems(browser):
    """Wymaga działającego kontenera separacji. MELODEX_STEMS_TRACK = id krótkiego utworu."""
    track = os.environ["MELODEX_STEMS_TRACK"]
    ctx = signed_ctx(browser)
    page = ctx.new_page(); attach(page)
    go(page, "/#/settings/separacja")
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
    ctx = signed_ctx(browser, mobile=True)
    page = ctx.new_page(); attach(page)
    go(page, f"/#/t/{track}", 1200)
    check(tid(page, "stem-download-vocals").count() == 1, "telefon: gotowe ścieżki")
    check(overflow(page) <= 1, "telefon: panel bez poziomego przewijania")
    go(page, "/#/settings/separacja")
    expect(tid(page, "stems-threads")).to_be_visible()
    check(overflow(page) <= 1, "telefon: ustawienia bez poziomego przewijania")
    page.screenshot(path=OUT / "m9-stems-settings.png", full_page=True)
    ctx.close()



def mock_login(page, category, pw="admin"):
    go(page, f"/?mock=1#/settings/{category}")
    tid(page, "settings-login").click(); fill_login(page, "admin@example.com", pw)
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
        popular = page.evaluate("import(new URL('mock.js', document.querySelector('script[type=module]').src).href).then(m => m.mockFetch('/api/tracks?category=popular')).then(r => r.json()).then(j => j.total)")
        expect(tid(page, "rank-downloaded")).to_be_visible()
        check(overflow(page) <= 1 and not unnamed(page), f"{where}: przegląd od razu widoczny, mieści się na ekranie")
        page.screenshot(path=OUT / f"{shot}-stats-panel.png", full_page=True)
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
        expect(tid(page, "rank-downloaded")).to_have_count(0); expect(tid(page, "rank-played")).to_be_visible()  # przegląd odświeżył się sam
        check(after.split()[0] == before.split()[0] and re.search(r"\b0\s+Pobrania", after), f"{where}: wyczyszczone tylko pobrania ({before.split()} → {after.split()})")
        check(tid(page, "stats-reset").count() == 0 and page.evaluate("document.activeElement.dataset.testid") == "stats-undo", f"{where}: okno zamknięte, fokus na „Cofnij czyszczenie”")
        left = page.evaluate("import(new URL('mock.js', document.querySelector('script[type=module]').src).href).then(m => m.mockFetch('/api/tracks?category=popular')).then(r => r.json()).then(j => j.total)")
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


def update_log(browser):
    """Podgląd przebiegu aktualizacji (mock)."""
    for mobile in (False, True):
        where = "telefon" if mobile else "komputer"
        ctx = new_ctx(browser, mobile)
        page = ctx.new_page(); attach(page)
        mock_login(page, "system")
        log, stems_log, toggle = tid(page, "update-log-melodex"), tid(page, "update-log-stems"), tid(page, "update-log-toggle")
        check(not log.is_visible() and toggle.get_attribute("aria-expanded") == "false", f"{where}: podgląd domyślnie schowany")
        toggle.click(); expect(log).to_contain_text("brak nowych zmian")
        toggle.click(); check(not log.is_visible(), f"{where}: „Ukryj przebieg” chowa podgląd")
        tid(page, "update-run").click(); expect(log).to_contain_text("Pobieranie Melodex")
        check("Dane i ustawienia zachowane" not in log.inner_text(), f"{where}: „Aktualizuj teraz” otwiera podgląd w trakcie")
        expect(log).to_contain_text("Dane i ustawienia zachowane", timeout=9000)
        check(log.evaluate("e => e.scrollHeight - e.scrollTop - e.clientHeight < 2"), f"{where}: podgląd dopisuje się na żywo i pokazuje koniec")
        tid(page, "update-log-copy-melodex").click(); expect(tid(page, "update-log-copy-melodex")).not_to_have_text("Kopiuj")
        expect(stems_log).to_contain_text("Pobieranie Melodex Stems")
        check(log.is_visible() and "Podmiana aplikacji" in log.inner_text() and "Podmiana aplikacji" not in stems_log.inner_text(), f"{where}: widać naraz obie konsole, każda ze swoim przebiegiem")
        a, b = log.bounding_box(), stems_log.bounding_box()
        check(b["y"] >= a["y"] + a["height"] if mobile else abs(a["y"] - b["y"]) <= 1 and b["x"] >= a["x"] + a["width"] and abs(a["width"] - b["width"]) <= 1, f"{where}: konsole {'jedna pod drugą' if mobile else 'obok siebie, tej samej szerokości'}")
        # Serwer nie odpowiada w trakcie podmiany: tekst zostaje, a podgląd wraca sam.
        page.evaluate("""async () => { const { api } = await import(new URL('api.js', document.querySelector('script[type=module]').src).href);
            const real = api.updateLog; api.updateLog = async () => { throw Object.assign(new Error('x'), { status: 0 }); }; window.__back = () => { api.updateLog = real; }; }""")
        expect(tid(page, "update-log-note-melodex")).to_contain_text("uruchamia się ponownie", timeout=5000)
        check("Pobieranie" in log.inner_text(), f"{where}: przy przerwie w działaniu strony tekst zostaje")
        page.evaluate("window.__back()"); expect(tid(page, "update-log-note-melodex")).to_contain_text("update --log", timeout=5000)
        expect(tid(page, "update-log-note-melodex")).not_to_contain_text("ponownie", timeout=5000)
        check(overflow(page) <= 1 and not unnamed(page), f"{where}: bez przewijania w bok i pustych przycisków")
        tid(page, "settings-update").screenshot(path=OUT / f"75-przebieg-{where}.png")
        ctx.close()


def update_time(browser):
    """Godzina automatycznych aktualizacji (mock)."""
    for mobile in (False, True):
        where = "telefon" if mobile else "komputer"
        ctx = new_ctx(browser, mobile); page = ctx.new_page(); attach(page)
        mock_login(page, "system")
        at = tid(page, "update-time"); expect(at).to_be_enabled()
        check(at.input_value() == "04:00" and at.locator("option").count() == 48 and not tid(page, "update-enabled").is_checked(), f"{where}: domyślnie 4:00, aktualizacje wyłączone")
        at.select_option("23:30"); expect(tid(page, "toast").last).to_contain_text("są wyłączone"); expect(at).to_be_focused()
        tid(page, "update-enabled").check(); expect(tid(page, "toast").last).to_contain_text("włączone")
        at.select_option("01:00"); expect(tid(page, "toast").last).to_contain_text("będą o 01:00")
        check(tid(page, "update-enabled").is_checked() and "zegar" not in tid(page, "update-clock").inner_text(), f"{where}: zmiana godziny nie wyłącza aktualizacji")
        check(overflow(page) <= 1 and not unnamed(page), f"{where}: bez przewijania w bok i pustych przycisków")
        if mobile:
            check(at.bounding_box()["height"] >= 44, f"{where}: pole ma co najmniej 44 px")
        tid(page, "settings-update").screenshot(path=OUT / f"81-godzina-{where}.png")
        ctx.close()


def practice(browser):
    """Pętla, tempo, mikser i karaoke (mock): działanie, dźwięk i włączniki."""
    MODULE = "import(performance.getEntriesByType('resource').find(e => e.name.includes('/js/player.js')).name)"
    state = lambda p: p.evaluate(f"async () => {{ const {{ player: p }} = await {MODULE}; return {{ t: p.time, rate: p.audio.playbackRate, loop: p.loop, playing: p.playing, key: p.current?._key || String(p.current?.id), levels: p.levels }} }}")
    # Głośność składowej 440 Hz („wokal” atrapy) na wyjściu odtwarzacza.
    tone = lambda p: p.evaluate(f"""async () => {{ const {{ player: p }} = await {MODULE}; const a = p.analyser, x = new Float32Array(a.fftSize); let m = 0;
        for (let n = 0; n < 12; n++) {{ a.getFloatTimeDomainData(x); let s = 0, c = 0; x.forEach((v, i) => {{ const w = 2 * Math.PI * 440 * i / p.ctx.sampleRate; s += v * Math.sin(w); c += v * Math.cos(w); }}); m += Math.hypot(s, c) / x.length; await new Promise((r) => setTimeout(r, 60)); }}
        return m / 12; }}""")
    for mobile in (False, True):
        where = "telefon" if mobile else "komputer"
        ctx = new_ctx(browser, mobile); page = ctx.new_page(); attach(page)
        go(page, "/?mock=1#/t/5", 700)
        check(tid(page, "practice").count() == 0, f"{where}: gość nie ma pętli i tempa")
        mock_as(page, "admin"); go(page, "/?mock=1#/t/5", 700)
        check(tid(page, "loop-start").is_disabled(), f"{where}: bez odtwarzania pętli nie ma z czego zrobić")
        tid(page, "product-play").click(); page.wait_for_timeout(900)
        tid(page, "tempo").evaluate("e => { e.value = '80'; e.dispatchEvent(new Event('input')); }")
        check(state(page)["rate"] == 0.8 and tid(page, "tempo-value").inner_text().startswith("80%"), f"{where}: tempo 80%")
        tid(page, "loop-start").click(); page.wait_for_timeout(1300); tid(page, "loop-end").click()
        s = state(page); loop = s["loop"]
        check(loop and 0.6 < loop["end"] - loop["start"] < 2.5, f"{where}: pętla {loop}")
        seen = []
        for _ in range(30):
            seen.append(state(page)["t"]); page.wait_for_timeout(110)
        check(max(seen) < loop["end"] + 0.25 and min(seen) > loop["start"] - 0.1 and any(b < a for a, b in zip(seen, seen[1:])), f"{where}: fragment się powtarza ({min(seen):.2f}–{max(seen):.2f})")
        page.screenshot(path=OUT / f"77-petla-{where}.png")
        tid(page, "loop-off").click(); tid(page, "tempo-reset").click()
        s = state(page); check(s["loop"] is None and s["rate"] == 1, f"{where}: wyłączenie pętli i normalne tempo")
        tid(page, "stems-order").click(); expect(tid(page, "mixer")).to_be_visible(timeout=20000)
        before = state(page)["t"]; tid(page, "mix-play").click(); page.wait_for_timeout(700)
        s = state(page); check(s["playing"] and s["key"] == "5#mix" and (s["t"] >= min(before, 20) - 0.5), f"{where}: mikser gra dalej od tej samej chwili ({before:.1f} → {s['t']:.1f})")
        both = tone(page); tid(page, "mixer").get_by_role("button", name="Bez wokalu").click(); page.wait_for_timeout(300); without = tone(page)
        check(both > 0.02 and without < both * 0.25, f"{where}: „Bez wokalu” ucisza wokal na żywo ({both:.3f} → {without:.3f})")
        move = lambda v: (tid(page, "mix-balance").evaluate("(e, v) => { e.value = v; e.dispatchEvent(new Event('input')); }", str(v)), page.wait_for_timeout(300))
        now = lambda: tid(page, "mix-now").inner_text()
        move(-1); s = state(page)["levels"]; check(s == {"vocals": 1, "instrumental": 0} and now() == "Sam wokal" and tone(page) > both * 0.75, f"{where}: lewy koniec to sam wokal {s}")
        move(0); s = state(page)["levels"]; check(s == {"vocals": 1, "instrumental": 1} and "po równo" in now(), f"{where}: na środku obie ścieżki na pełnej głośności {s}")
        slider = tid(page, "mix-balance"); slider.scroll_into_view_if_needed(); r = slider.bounding_box()
        page.mouse.click(r["x"] + r["width"] * 0.85, r["y"] + r["height"] / 2); far = state(page)["levels"]
        page.mouse.click(r["x"] + r["width"] * 0.51, r["y"] + r["height"] / 2)
        check(far["vocals"] < 0.45 and far["instrumental"] == 1 and state(page)["levels"] == {"vocals": 1, "instrumental": 1}, f"{where}: kliknięcie w prawo ścisza wokal, blisko środka łapie środek {far}")
        slider.press("ArrowRight"); check(abs(state(page)["levels"]["vocals"] - 0.95) < 0.001, f"{where}: strzałka przesuwa o 5%")
        move(0.5); half = tone(page); check(both * 0.3 < half < both * 0.75 and now() == "Wokal 50%, podkład 100%", f"{where}: w połowie drogi do podkładu wokal ma 50% ({half:.3f})")
        tid(page, "stems-panel").scroll_into_view_if_needed(); page.screenshot(path=OUT / f"78-mikser-{where}.png")
        check(overflow(page) <= 1 and not unnamed(page), f"{where}: bez przewijania w bok i pustych przycisków {unnamed(page)[:2]}")
        check("a-moll (Am) · oryginał" in tid(page, "mix-key").inner_text(), f"{where}: menu tonacji miksera ma nazwy")
        page.evaluate(f"async () => {{ (await {MODULE}).player.seek(1); }}")   # utwór atrapy ma tylko 24 s
        tid(page, "mix-key").select_option("2"); expect(tid(page, "mix-note")).to_contain_text("Przygotowuję"); at = state(page)["t"]
        check(tid(page, "karaoke-open").is_disabled() and state(page)["key"] == "5#mix", f"{where}: do końca przygotowania gra stara tonacja")
        expect(tid(page, "mix-note")).to_contain_text("Gotowe", timeout=9000); page.wait_for_timeout(500); s = state(page)
        check(s["key"] == "5#mix2" and s["playing"] and s["t"] > at and s["levels"]["vocals"] == 0.5, f"{where}: nowa tonacja gra dalej od tej samej chwili ({at:.1f} → {s['t']:.1f})")
        with page.expect_download(timeout=15000):
            tid(page, "mix-download").click(); expect(tid(page, "mix-download")).to_contain_text("Przygotowuję")
        expect(tid(page, "mix-note")).to_contain_text("wokal 50%, podkład 100%, +2 półtony"); check(True, f"{where}: pobranie własnego miksu")
        tid(page, "stems-panel").scroll_into_view_if_needed(); page.screenshot(path=OUT / f"81-miks-{where}.png")
        check(overflow(page) <= 1 and not unnamed(page), f"{where}: mikser z tonacją mieści się")
        page.evaluate(f"async () => {{ const {{ player: p }} = await {MODULE}; p.seek(2); await p.resume(); }}")
        tid(page, "mix-key").select_option("0"); page.wait_for_timeout(500); check(state(page)["key"] == "5#mix", f"{where}: powrót do oryginału od razu")
        tid(page, "mixer").get_by_role("button", name="Całość").click(); check(tid(page, "mix-download").is_disabled(), f"{where}: bez zmian nie ma czego pobierać")
        page.evaluate(f"async () => {{ const {{ player: p }} = await {MODULE}; p.seek(2); await p.resume(); }}"); page.wait_for_timeout(300)
        tid(page, "mix-backing").select_option("w"); page.wait_for_timeout(500); s = state(page)
        check(s["key"] == "5#mixw" and s["playing"] and s["t"] > 2 and tid(page, "mix-download").is_enabled(), f"{where}: wyrównany podkład od razu, od tej samej chwili ({s['t']:.1f})")
        tid(page, "mix-key").select_option("2"); expect(tid(page, "mix-note")).to_contain_text("Gotowe", timeout=9000)
        check(state(page)["key"] == "5#mix2w" and "podkład wyrównany" in tid(page, "mix-note").inner_text(), f"{where}: nowa tonacja zostaje przy wyrównanym podkładzie")
        check(overflow(page) <= 1 and not unnamed(page), f"{where}: mikser z wyborem podkładu mieści się")
        tid(page, "stems-panel").scroll_into_view_if_needed(); page.screenshot(path=OUT / f"82-podklad-{where}.png")
        go(page, "/?mock=1#/t/6", 500); go(page, "/?mock=1#/t/5", 700); expect(tid(page, "mix-backing")).to_be_visible(timeout=20000) if tid(page, "stems-order").count() == 0 else None
        if tid(page, "stems-order").count(): tid(page, "stems-order").click(); expect(tid(page, "mixer")).to_be_visible(timeout=20000)
        check(tid(page, "mix-backing").input_value() == "w", f"{where}: wybór podkładu zapamiętany")
        tid(page, "mix-key").select_option("0")   # atrapa pamięta dla tego utworu +2 i czasem zdąży je włączyć
        tid(page, "mix-backing").select_option(""); tid(page, "mix-play").click(); page.wait_for_timeout(500)
        s = state(page); check(s["key"] == "5#mix" and s["playing"], f"{where}: powrót do oryginalnego podkładu ({s['key']}, menu {tid(page, 'mix-key').input_value()})")
        move(0.5)
        tid(page, "mix-key").select_option("-3"); expect(tid(page, "mix-note")).to_contain_text("Gotowe", timeout=9000)
        tid(page, "karaoke-open").click(); page.wait_for_timeout(600)
        check(state(page)["key"] == "5#mix-3", f"{where}: karaoke w wybranej tonacji")
        check(state(page)["levels"]["vocals"] == 0 and tone(page) < both * 0.25, f"{where}: karaoke zaczyna bez wokalu")
        tid(page, "karaoke-backing").select_option("w"); expect(tid(page, "karaoke-status")).to_contain_text("Przygotowuję")
        expect(tid(page, "karaoke-status")).to_have_text("", timeout=9000); page.wait_for_timeout(300); s = state(page)
        check(s["key"] == "5#mix-3w" and s["playing"] and s["levels"]["vocals"] == 0 and tid(page, "mix-backing").input_value() == "w", f"{where}: wybór podkładu w karaoke, bez zatrzymania ({s['t']:.1f})")
        page.evaluate(f"async () => {{ (await {MODULE}).player.seek(1); }}")
        expect(page.locator(".kar-line.now")).to_have_count(1, timeout=6000)
        box, line = tid(page, "karaoke-lines").bounding_box(), page.locator(".kar-line.now").bounding_box()
        page.wait_for_timeout(500); line = page.locator(".kar-line.now").bounding_box() or line
        check(abs(line["y"] + line["height"] / 2 - box["y"] - box["height"] / 2) < box["height"] * 0.25, f"{where}: śpiewana linijka na środku")
        page.screenshot(path=OUT / f"79-karaoke-{where}.png")
        expect(tid(page, "karaoke-wait")).not_to_have_text("", timeout=9000); check(True, f"{where}: odliczanie w dłuższej przerwie")
        small = page.evaluate("[...document.querySelectorAll('.karaoke button, .karaoke input')].filter(e => e.offsetParent && e.getBoundingClientRect().height < 40).length")
        foot = page.locator(".karaoke .modal-foot").bounding_box()
        check(overflow(page) <= 1 and not unnamed(page) and (not mobile or small == 0) and foot["y"] + foot["height"] <= page.viewport_size["height"] + 1,
              f"{where}: okno karaoke mieści się na ekranie ({small} małych)")
        page.keyboard.press("Escape"); page.wait_for_timeout(200); s = state(page)
        check(tid(page, "karaoke").count() == 0 and not s["playing"] and s["levels"]["vocals"] == 0.5, f"{where}: Esc zamyka, zatrzymuje i przywraca głośność wokalu")
        go(page, "/?mock=1#/settings/dzwiek", 700)
        check([tid(page, f"{x}-enabled").is_checked() for x in ("tempo", "mixer", "karaoke")] == [True, True, False] and tid(page, "mixdown-enabled").is_checked(), f"{where}: przełączniki u administratora")
        tid(page, "settings-features").screenshot(path=OUT / f"80-funkcje-{where}.png")
        ctx.close()
    ctx = new_ctx(browser); page = ctx.new_page(); attach(page)
    mock_as(page, "full"); go(page, "/?mock=1#/t/5", 700)
    check(tid(page, "practice").count() == 1, "konto z pełnym dostępem ma pętlę i tempo")
    ctx.close()


def words(browser):
    """Własny słownik (mock): dodanie, podpowiedź, gdzie słowo jest, błędy i usunięcie."""
    for mobile in (False, True):
        where = "telefon" if mobile else "komputer"
        ctx = new_ctx(browser, mobile)
        page = ctx.new_page(); attach(page)
        mock_login(page, "dzwiek")
        rows = tid(page, "word-row")
        expect(rows).to_have_count(2)
        check("bimb*" in rows.first.inner_text() and "Alkohol" in rows.first.inner_text(), f"{where}: słownik pokazuje słowo i rodzaj")
        tid(page, "word-text").fill("ab*"); tid(page, "word-add").click(); expect(tid(page, "word-text-error")).to_contain_text("3 litery")
        check(page.evaluate("document.activeElement.id") == "word-text", f"{where}: przy błędzie fokus wraca do pola")
        tid(page, "word-text").fill("bimb*"); tid(page, "word-what").select_option("skip"); tid(page, "word-add").click()
        expect(tid(page, "word-text-error")).to_contain_text("obu listach")
        tid(page, "word-text").fill("dynks"); expect(tid(page, "word-found")).to_contain_text("Jest w 4 utworach")
        tid(page, "settings-words").screenshot(path=OUT / f"77-slownik-{where}.png")
        tid(page, "word-what").select_option("vulgar"); tid(page, "word-add").click(); expect(rows).to_have_count(3)
        check(tid(page, "word-text").input_value() == "" and tid(page, "word-found").inner_text() == "", f"{where}: po dodaniu pole jest puste i gotowe na następne")
        page.get_by_role("button", name="Usuń ze słownika: dynks").click(); expect(rows).to_have_count(2)
        check(page.evaluate("document.activeElement.id") == "word-text", f"{where}: po usunięciu fokus nie ginie")
        check(page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{where}: nic nie wystaje poza ekran")
        ctx.close()


def review(browser):
    """Przegląd wyciszeń (mock): odsłuch, ocena, cofnięcie, następne strony i wpis do słownika."""
    for mobile in (False, True):
        where = "telefon" if mobile else "komputer"
        ctx = new_ctx(browser, mobile)
        page = ctx.new_page(); attach(page)
        mock_login(page, "dzwiek")
        tid(page, "settings-review").scroll_into_view_if_needed()
        rows, tracks_ = tid(page, "review-row"), tid(page, "review-track")
        expect(tracks_).to_have_count(2)
        check("dopiero po przygotowaniu" in tid(page, "review-status").inner_text(), f"{where}: wiadomo, ilu utworów jeszcze nie widać")
        first = rows.first
        first.get_by_test_id("review-listen").click()
        expect(first.get_by_test_id("review-listen")).to_have_attribute("aria-label", re.compile("^Zatrzymaj"))
        first.get_by_test_id("review-listen").click()
        expect(first.get_by_test_id("review-listen")).to_have_attribute("aria-label", re.compile("^Posłuchaj"))
        before = rows.count()
        first.get_by_test_id("review-keep").click(); expect(first.get_by_test_id("review-verdict")).to_have_text("Zostaje wyciszone")
        check(rows.count() == before and page.evaluate("document.activeElement.closest('[data-testid=review-row]') === document.querySelectorAll('[data-testid=review-row]')[1]"), f"{where}: oceniony wiersz zostaje, a fokus idzie do następnego")
        first.get_by_test_id("review-undo").click(); expect(first.get_by_test_id("review-keep")).to_be_visible()
        first.get_by_test_id("review-remove").click(); expect(first.get_by_test_id("review-verdict")).to_have_text("Nie będzie wyciszane")
        tid(page, "settings-review").screenshot(path=OUT / f"78-przeglad-{where}.png")
        small = page.evaluate("[...document.querySelectorAll('[data-testid=settings-review] button')].filter(e => e.getClientRects().length && e.getBoundingClientRect().height < 44).map(e => e.textContent)")
        check(not mobile or not small, f"{where}: cele dotyku ≥ 44 px {small[:4]}")
        tid(page, "review-more").click(); expect(tracks_).to_have_count(4)
        check(page.evaluate("document.activeElement.closest('[data-testid=review-track]') === document.querySelectorAll('[data-testid=review-track]')[2]"), f"{where}: pusta strona jest pominięta, a fokus trafia do pierwszego nowego utworu")
        tid(page, "review-kind").select_option("alcohol"); expect(tid(page, "review-list")).not_to_contain_text("Wulgaryzmy"); expect(rows.first).to_contain_text("Alkohol")
        rows.first.get_by_test_id("review-everywhere").click()
        expect(tid(page, "settings-words")).to_contain_text("wódki")
        check(page.evaluate("document.activeElement.id") == "review-kind", f"{where}: po wpisie do słownika fokus nie ginie")
        check(page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{where}: nic nie wystaje poza ekran")
        ctx.close()


def prepare(browser):
    """Przygotowywanie na zapas: liczby, średni czas i przewidywany koniec (mock; przebieg trwa tam 20 s)."""
    for mobile in (False, True):
        where = "telefon" if mobile else "komputer"
        ctx = new_ctx(browser, mobile)
        page = ctx.new_page(); attach(page)
        mock_login(page, "dzwiek")
        row = lambda t: tid(page, f"prepare-task-{t}")  # noqa: E731
        expect(row("lyrics")).to_contain_text("Brakuje 31 z")
        check("Średnio 4 min 28 s na utwór · razem 2 godz. 19 min" in row("lyrics").inner_text() and "średnio 3,4 s" in row("key").inner_text().lower(), f"{where}: średni czas utworu i czas całości przed startem")
        check("poznamy po pierwszych utworach" in row("demo").inner_text(), f"{where}: bez pomiaru nie zgadujemy")
        check("Do przygotowania: 12" in row("clean").inner_text() and "Gotowe zajmują" in row("clean").inner_text() and tid(page, "prepare-space-limit").count() == 0, f"{where}: wersje bez niepożądanych treści z liczbą i zajętym miejscem")
        check(not tid(page, "prepare-clean").is_checked(), f"{where}: droga praca nie jest zaznaczona z góry")
        tid(page, "pitch-kept-limit").fill("0.1"); tid(page, "pitch-save").click(); expect(tid(page, "pitch-cache-status")).to_contain_text("z 0,1 GB")
        tid(page, "prepare-clean").check(); tid(page, "prepare-save").click()
        expect(tid(page, "prepare-space-limit")).to_be_visible()
        check("nie wszystkie się zmieszczą" in tid(page, "prepare-space").inner_text(), f"{where}: za mały limit widać przed startem")
        tid(page, "prepare-space-limit").click(); page.wait_for_timeout(700)
        check(page.evaluate("document.activeElement.id") == "pitch-kept-limit", f"{where}: „Zmień limit” prowadzi do pola z limitem")
        tid(page, "pitch-kept-limit").fill("4"); tid(page, "pitch-save").click(); expect(tid(page, "pitch-cache-status")).to_contain_text("z 4 GB")
        expect(tid(page, "prepare-space-limit")).to_have_count(0)
        tid(page, "settings-pitch").screenshot(path=OUT / f"76-miejsce-{where}.png")
        tid(page, "settings-prepare").screenshot(path=OUT / f"76-przygotowanie-{where}-1.png")
        tid(page, "prepare-now").click(); expect(tid(page, "prepare-finish")).to_contain_text("Przewidywany koniec:")
        tid(page, "prepare-stop").focus(); page.evaluate("() => { window.qaStop = document.activeElement; }"); page.wait_for_timeout(6000)
        check(page.evaluate("!qaStop.isConnected && document.activeElement.dataset.testid === 'prepare-stop'"), f"{where}: odświeżenie postępu nie zabiera fokusu z „Zatrzymaj”")
        text = row("lyrics").inner_text()
        done, total, left = map(int, re.search(r"(\d+) z (\d+) przetworzone · zostało (\d+)", text).groups())
        check(0 < done < total and done + left == total, f"{where}: przetworzone i pozostałe się zgadzają ({done} + {left} = {total})")
        check(row("lyrics").locator("[role=progressbar]").get_attribute("aria-valuenow") == str(done * 100 // total) and "jeszcze" in text, f"{where}: pasek postępu i czas do końca")
        tid(page, "settings-prepare").screenshot(path=OUT / f"76-przygotowanie-{where}-2.png")
        check(overflow(page) <= 1 and not unnamed(page), f"{where}: bez przewijania w bok i pustych przycisków")
        tid(page, "prepare-stop").click(); expect(tid(page, "prepare-now")).to_be_visible()
        ctx.close()


def settings_search(browser):
    """Kategorie i wyszukiwarka ustawień (mock)."""
    ctx = new_ctx(browser)
    page = ctx.new_page(); attach(page)
    go(page, "/?mock=1#/settings/uzytkownicy")
    check(tid(page, "settings-search").count() == 0 and tid(page, "settings-login").count() == 1, "niezalogowany widzi tylko zachętę do logowania")
    tid(page, "settings-login").click(); fill_login(page, "admin@example.com", "admin")
    expect(tid(page, "settings-users")).to_be_visible()
    cards = {"pulpit": ["settings-dashboard"], "biblioteka": ["settings-library", "settings-upload", "settings-scan", "settings-visibility", "settings-edits", "settings-labels", "settings-artist-merges", "settings-tidy", "settings-genres", "settings-gaps", "settings-albums", "settings-files", "settings-filenames", "settings-quality"], "dzwiek": ["settings-features", "settings-prepare", "settings-demo-versions", "settings-pitch", "settings-lyrics", "settings-content", "settings-bpm"],
             "separacja": ["settings-stems-control", "settings-stems-models", "settings-stems", "settings-stems-results"], "kolejka": ["settings-queue", "settings-queue-waiting", "settings-queue-failed", "settings-queue-recent"], "tonacje": ["settings-keys"], "statystyki": ["settings-trends", "settings-overview", "settings-stats", "settings-trends-options", "settings-missing"], "zgloszenia": ["settings-requests", "settings-requests-list", "settings-reports"],
             "wiadomosci": ["settings-support", "settings-broadcast"], "uzytkownicy": ["settings-access-requests", "settings-ending", "settings-sharing", "settings-users-summary", "settings-users-defaults", "settings-groups", "settings-helpers", "settings-codes", "settings-users", "settings-users-log"], "sklep": ["settings-brand", "settings-home", "settings-notice", "settings-link-preview", "settings-track-page", "settings-packs", "settings-pages"], "klienci": ["settings-personal", "settings-live-lists", "settings-list-trash", "settings-watches", "settings-track-links"], "system": ["settings-status", "settings-notices", "settings-update", "settings-backup", "settings-journal"], "konto": ["settings-inbox", "settings-digest", "settings-account"]}
    every = [c for group in cards.values() for c in group]

    def shows(name):
        return [c for c in every if tid(page, c).is_visible()] == cards[name] and tid(page, f"settings-cat-{name}").get_attribute("aria-current") == "page"

    for name in cards:
        go(page, f"/?mock=1#/settings/{name}", 700)
        check(shows(name) and page.locator('#nav a[aria-current="page"]').get_attribute("data-route") == "settings", f"adres #/settings/{name}: tylko jej karty, „Ustawienia” w głównym menu")
        page.screenshot(path=OUT / f"70-settings-{name}.png")
    for route in ("/?mock=1#/settings", "/?mock=1#/settings/nie-ma"):
        go(page, route, 700)
        check(shows("pulpit"), f"{route.split('=1')[1]} → Pulpit")
    size = page.viewport_size
    page.set_viewport_size({"width": 1366, "height": 650}); go(page, "/?mock=1#/settings/uzytkownicy", 700)
    seen = page.evaluate("""() => { const m = document.querySelector('main'); m.scrollTop = m.scrollHeight / 2;
      return [...document.querySelectorAll('.set-cat')].filter((c) => { const r = c.getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight; }).length; }""")
    check(seen == len(cards), f"niskie okno laptopa: po przewinięciu strony widać całe menu ({seen} kategorii)")
    page.set_viewport_size(size)

    # Niezapisane zmiany przeżywają zmianę kategorii i „Wstecz”.
    go(page, "/?mock=1#/settings/biblioteka", 700)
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
    for q, title in (("hasl", "Użytkownicy"), ("HASŁO", "Użytkownicy"), ("rejestracja", "Użytkownicy"), ("bufor", "Limit miejsca na dema"),
                     ("tonacja dysk", "Limit plików tonacji"), ("uvr", "Separacja wokalu i podkładu"), ("karaoke", "Karaoke dla użytkowników"),
                     ("wokal", "Separacja wokalu i podkładu"), ("reset", "Wyczyść statystyki"), ("zakładanie", "Zakładanie kont"), ("excel", "Eksport kont do CSV"), ("pomocnik", "Pomocnicy"), ("zerowanie", "Wyczyść statystyki"), ("interwał", "Automatyczne skanowanie"), ("upload", "Wgrywanie utworów"), ("backup", "Kopia zapasowa"), ("kreator", "Pierwsze kroki"), ("whatsapp", "Podgląd linku do utworu")):
        got = first(q)
        check(got == title, f"„{q}” → {got}")
    for q in ("cache", "bufor", "miejsce", "dysk"):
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
    check(shows("separacja") and page.evaluate(active) == "stems-threads" and page.url.endswith("#/settings/separacja"), "Enter otwiera kategorię i przenosi fokus na pole")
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
    check(page.evaluate("document.activeElement.textContent") == "Ustawienia separacji" and tid(page, "settings-stems").is_visible(), "bez kontenera separacji: pokazana sama karta")
    del console_errors[noise:]  # błąd wywołany celowo
    ctx.close()

    ctx = browser.new_context(reduced_motion="reduce", viewport={"width": 1440, "height": 900}, locale="pl-PL")
    page = ctx.new_page(); attach(page); mock_login(page, "biblioteka")
    page.wait_for_timeout(800)
    tid(page, "settings-search").fill("ile utworów może czekać"); page.keyboard.press("Enter")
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
        .map(e => (e.type === 'checkbox' && e.closest('label')) || e)
        .filter(e => e.getBoundingClientRect().height < 44).map(e => e.dataset.testid || e.className)""")
    check(not small, f"telefon: cele dotyku ≥ 44 px: {small[:4]}")
    tid(page, "settings-search").fill("limit"); page.wait_for_timeout(300)
    check(overflow(page) <= 1 and all(b["height"] >= 44 for b in (found_box.bounding_box() for found_box in tid(page, "settings-result").all())), "telefon: wyniki bez poziomego przewijania, ≥ 44 px")
    page.screenshot(path=OUT / "m13-search.png")
    tid(page, "settings-result").first.tap(); page.wait_for_timeout(900)
    check(page.evaluate(active) == "demo-limit", "telefon: dotknięcie wyniku otwiera ustawienie")
    page.screenshot(path=OUT / "m14-search-target.png")
    ctx.close()


# Odpowiedzi na krótsze zapytania przychodzą później: najgorszy przypadek przy szybkim pisaniu.
SLOW_SEARCH = """(() => { const orig = window.fetch; window.__asked = [];
  window.fetch = async (url, opts) => { const q = new URL(url, location.href).searchParams.get('q');
    if (q == null || !String(url).includes('/api/tracks?')) return orig(url, opts);
    window.__asked.push(q); const r = await orig(url, { ...opts, signal: undefined });
    await new Promise((ok) => setTimeout(ok, Math.max(50, 1100 - 170 * q.length))); return r; }; })();"""
WATCH = """() => { window.__low = 99; window.__spin = 0; const v = document.getElementById('view');
  new MutationObserver(() => { window.__low = Math.min(window.__low, v.querySelectorAll('.product').length);
    window.__spin += v.querySelectorAll('.spinner:not(.sm)').length; }).observe(v, { childList: true, subtree: true }); }"""


def search(browser):
    """Składnia, panel „Filtry” i etykiety (mock) oraz szybkie pisanie na prawdziwym serwerze (tylko odczyt)."""
    ctx = new_ctx(browser)
    page = ctx.new_page(); attach(page)
    page.on("dialog", lambda d: (check(False, "HTML z tekstu piosenki wykonał skrypt"), d.dismiss()))
    box = tid(page, "search-input")
    active = "document.activeElement.dataset.testid"

    def chips():
        return tid(page, "search-chip").all_inner_texts()

    def hash_q():
        return page.evaluate("new URLSearchParams(location.hash.split('?')[1] || '').get('q')")

    def settle(q):
        for _ in range(2):  # hashchange przychodzi chwilę po zmianie adresu, więc sprawdzamy dwa razy
            page.wait_for_function("q => (new URLSearchParams(location.hash.split('?')[1] || '').get('q') || '') === q && !document.getElementById('view').hasAttribute('aria-busy')", arg=q)
            page.wait_for_timeout(60)

    go(page, "/?mock=1#/", 700)
    btn = tid(page, "search-filters")
    btn.click(); expect(tid(page, "filter-panel")).to_be_visible(); page.wait_for_timeout(500)
    check(btn.get_attribute("aria-expanded") == "true" and page.evaluate(active) == "filter-artist", "„Filtry” otwiera panel, fokus w pierwszym polu")
    note = tid(page, "filter-lyrics-note").inner_text()
    check(re.search(r"Tekst ma \d+ z \d+ utworów", note), f"panel mówi, ile utworów ma tekst: {note!r}")
    check(tid(page, "filter-genre").locator("option").count() > 3, "lista gatunków z biblioteki")
    tid(page, "filter-artist").press_sequentially("bass", delay=30); settle("wykonawca:bass")
    names = set(page.locator(".pc-artist").all_inner_texts())
    check(box.input_value() == "wykonawca:bass" and names == {"Basshunter"}, f"pole panelu dopisuje składnię: {box.input_value()!r} → {names}")
    tid(page, "filter-exclude").fill("extended edit"); settle("wykonawca:bass -extended -edit")
    check(chips() == ["Wykonawca: bass", "Bez: extended", "Bez: edit"], f"etykiety pod polem: {chips()}")
    tid(page, "filter-bitrate").select_option(">=256"); settle("wykonawca:bass -extended -edit bitrate:>=256")
    check("Pokaż:" in tid(page, "filter-total").inner_text(), f"przycisk z liczbą: {tid(page, 'filter-total').inner_text()}")
    check(btn.inner_text().split()[-1] == "4", "liczba aktywnych filtrów na przycisku")
    check(not unnamed(page), f"kontrolki bez nazwy: {unnamed(page)[:3]}")
    page.screenshot(path=OUT / "80-filters.png")
    page.keyboard.press("Escape")
    check(not tid(page, "filter-panel").is_visible() and page.evaluate(active) == "search-filters", "Esc zamyka panel, fokus wraca na przycisk")
    page.screenshot(path=OUT / "81-chips.png")

    # Usuwanie etykiet i „Wstecz”
    tid(page, "search-chip").nth(1).click(); settle("wykonawca:bass -edit bitrate:>=256")
    check(page.evaluate(active) == "search-chip", "po usunięciu filtra fokus zostaje przy etykietach")
    page.go_back(); settle("wykonawca:bass -extended -edit bitrate:>=256")
    check(box.input_value() == hash_q() and len(chips()) == 4, "„Wstecz” przywraca usunięty filtr")
    box.focus(); page.go_forward(); settle("wykonawca:bass -edit bitrate:>=256")
    check(box.input_value() == hash_q(), "historia zmienia pole także z fokusem")
    tid(page, "search-clear").click(); page.wait_for_timeout(600)
    check(box.input_value() == "" and tid(page, "category-tile").count() > 3 and not tid(page, "search-chips").is_visible(), "„Wyczyść wszystko” wraca do kategorii")

    # Adres → panel
    q = 'melodia "srebrne guziki" tytuł:"boten anna" rok:1990-2005 czas:<=4 tekst:srebrne tekst:"na dachu" -remix ma:tekst format:flac gatunek:Pop'
    page.evaluate("q => { location.hash = '#/?' + new URLSearchParams({ q }); }", q); page.wait_for_timeout(600)
    btn.click(); page.wait_for_timeout(500)
    got = {k: tid(page, f"filter-{k}").input_value() for k in ("title", "year-from", "year-to", "duration-from", "duration-to", "lyrics", "exclude", "format", "genre")}
    check(got == {"title": "boten anna", "year-from": "1990", "year-to": "2005", "duration-from": "", "duration-to": "4", "lyrics": 'srebrne "na dachu"',
                  "exclude": "remix", "format": "flac", "genre": "Pop"} and tid(page, "filter-hasLyrics").is_checked(), f"panel odczytuje adres: {got}")
    tid(page, "filter-year-to").fill(""); page.wait_for_timeout(600)
    check(box.input_value() == q.replace("rok:1990-2005", "rok:>=1990"), f"zmiana jednego pola nie rusza reszty: {box.input_value()}")
    tid(page, "filter-clear").click(); page.wait_for_timeout(500)
    tid(page, "filter-help").locator("summary").click()
    page.screenshot(path=OUT / "82-help.png")
    for ex, want in (("rok:1990-1999", "rok:1990-1999"), ("-remix", "rok:1990-1999 -remix"), ("rok:1990-1999", "-remix rok:1990-1999")):
        tid(page, "filter-example").filter(has_text=ex).click()
        check(box.input_value() == want, f"przykład {ex} ze ściągi → {box.input_value()}")
    page.mouse.click(1300, 850)
    check(not tid(page, "filter-panel").is_visible(), "kliknięcie obok zamyka panel")

    # Trafienie w tekście piosenki
    go(page, "/?mock=1#/?q=srebrne+guziki", 900)
    m = tid(page, "card-match")
    check(m.count() == 2 and m.first.inner_text().startswith("W tekście:") and m.first.locator("mark").all_inner_texts() == ["srebrne", "guziki"], f"fragment tekstu: {m.first.inner_text()!r}")
    page.screenshot(path=OUT / "83-lyrics.png")
    box.fill("tekst:zazolc"); settle("tekst:zazolc")
    check("<b>zażółć</b>" in m.first.inner_text() and m.locator("b b").count() == 0, "HTML w tekście piosenki pokazany jako tekst")
    box.fill("melodia"); settle("melodia")
    check(tid(page, "product-card").count() >= 1 and m.count() == 0, "trafienie w tytule: bez fragmentu")

    # Uwagi i pusty wynik
    box.fill("boten rok:abc"); settle("boten rok:abc")
    check("rok podaj jako" in tid(page, "search-notes").inner_text() and tid(page, "product-card").count() >= 3, "zła wartość pominięta, z uwagą")
    page.screenshot(path=OUT / "84-note.png")
    box.fill("boten format:wav ma:tekst"); settle("boten format:wav ma:tekst"); page.wait_for_timeout(700)
    check(tid(page, "empty-state").count() == 1 and tid(page, "empty-tip").count() == 0, "nic nie da się uratować jednym filtrem → link do kategorii")
    box.fill("boten format:wav"); settle("boten format:wav")
    expect(tid(page, "empty-tip")).to_have_count(1)
    page.screenshot(path=OUT / "85-empty.png")
    tid(page, "empty-tip").click(); settle("boten")
    check(tid(page, "product-card").count() >= 3 and box.input_value() == "boten", "podpowiedź usuwa winny filtr")
    page.evaluate("document.activeElement.blur()"); page.keyboard.press("/")
    check(page.evaluate(active) == "search-input", "„/” ustawia fokus w polu")
    # Mock celowo podaje okładki, których nie ma (test obrazka zastępczego).
    console_errors[:] = [x for x in console_errors if "status of 404" not in x]
    bad_responses[:] = [x for x in bad_responses if "/cover" not in x]
    ctx.close()

    # Ustawienia: ile utworów ma tekst
    ctx = new_ctx(browser)
    page = ctx.new_page(); attach(page); mock_login(page, "biblioteka")
    expect(tid(page, "settings-scan")).to_contain_text("Ostatnie skanowanie")  # wynik przychodzi po karcie
    check("Z tekstem piosenki" in tid(page, "settings-scan").inner_text() and ".lrc lub .txt" in tid(page, "lyrics-note").inner_text(), "Ustawienia: liczba utworów z tekstem i podpowiedź")
    tid(page, "settings-scan").screenshot(path=OUT / "86-settings-lyrics.png")
    tid(page, "settings-search").fill("lrc"); page.keyboard.press("Enter"); page.wait_for_timeout(500)
    check(page.evaluate(active) == "lyrics-note", "„lrc” w wyszukiwarce ustawień prowadzi do podpowiedzi")
    ctx.close()

    # Prawdziwy serwer: zgodność składni, spóźnione odpowiedzi, brak migania, pamięć ostatnich zapytań
    ctx = new_ctx(browser); ctx.add_init_script(SLOW_SEARCH)
    page = ctx.new_page(); attach(page)
    go(page, "/", 600)
    word = page.evaluate("""async () => { const t = (await (await fetch('/api/tracks?limit=500')).json()).items; const n = {};
        for (const x of t) for (const w of x.title.toLowerCase().split(/[^a-z]+/)) if (w.length >= 5) n[w] = (n[w] || 0) + 1;
        return Object.entries(n).sort((a, b) => b[1] - a[1])[0][0]; }""")
    same = page.evaluate("""async () => { const { chips } = await import(new URL('query.js', document.querySelector('script[type=module]').src).href); const bad = [];
        for (const q of ['abba -remix rok:1990-1999', 'tytuł: "a b" LUB tekst:c', 'Re:Union co:x -"a b"', 'rok: tytuł:x "niedomknięty -y', 'czas:<4:00 ma:okładka „fraza” ARTIST:x', 'a--b --c -a:b']) {
          const s = (await (await fetch('/api/tracks?limit=1&q=' + encodeURIComponent(q))).json()).query.filters.map((f) => f.text);
          const u = chips(q).map((c) => c.raw); if (JSON.stringify(s) !== JSON.stringify(u)) bad.push([q, s, u]); } return bad; }""")
    check(not same, f"UI i serwer dzielą zapytanie tak samo: {same}")
    box = tid(page, "search-input")
    box.click(); box.press_sequentially(word[0], delay=0)
    expect(tid(page, "product-card").first).to_be_visible()
    page.evaluate(WATCH)
    box.press_sequentially(word[1:], delay=190)
    page.wait_for_timeout(1800)
    shown = [x.lower() for x in tid(page, "product-link").all_inner_texts()]
    want = page.evaluate("q => fetch('/api/tracks?limit=60&q=' + q).then(r => r.json()).then(j => j.items.map(t => t.title.toLowerCase()))", word)
    asked = page.evaluate("window.__asked.length")
    check(shown == want and word in page.locator("h1").inner_text(), f"szybkie pisanie „{word}”: na ekranie wynik ostatniego zapytania ({len(shown)} kafli, {asked} zapytań)")
    check(page.evaluate("window.__low > 0 && window.__spin === 0"), "lista nie znika podczas pisania")
    page.evaluate("window.__kept = document.querySelector('.product')")
    before = page.evaluate("window.__asked.length")
    box.press("Backspace"); page.wait_for_timeout(1500); mid = page.evaluate("window.__asked.length")
    box.press_sequentially(word[-1]); page.wait_for_timeout(120)
    check(word in page.locator("h1").inner_text() and page.evaluate("window.__asked.length") == mid, f"właśnie widziane zapytanie od razu, bez serwera ({before}, {mid})")
    ctx.close()

    # Telefon
    ctx = new_ctx(browser, mobile=True)
    page = ctx.new_page(); attach(page)
    go(page, "/?mock=1#/?q=srebrne+rok:%3E1980+-remix+wykonawca:%22bardzo+d%C5%82uga+nazwa+wykonawcy+kt%C3%B3ra+si%C4%99+nie+mie%C5%9Bci%22", 900)
    check(overflow(page) <= 1, "telefon: etykiety bez poziomego przewijania")
    page.screenshot(path=OUT / "m15-chips.png")
    go(page, "/?mock=1#/?q=srebrne", 900)
    page.screenshot(path=OUT / "m16-lyrics.png")
    tid(page, "search-filters").tap(); page.wait_for_timeout(600)
    check(overflow(page) <= 1, "telefon: panel bez poziomego przewijania")
    page.screenshot(path=OUT / "m17-filters.png")
    tid(page, "filter-help").locator("summary").tap(); page.wait_for_timeout(200)
    small = page.evaluate("""() => [...document.querySelectorAll('.topbar button, .topbar summary, .filter-panel input:not([type=checkbox]), .filter-panel select, .filter-panel .check-line, .search-chips button')]
        .filter(e => e.offsetParent).filter(e => { const r = e.getBoundingClientRect(); return r.height < 44 || r.width < 44; }).map(e => e.dataset.testid || e.className)""")
    check(not small, f"telefon: cele dotyku ≥ 44 px: {small[:4]}")
    b = tid(page, "filter-done").bounding_box(); nav = page.locator("#nav").bounding_box()
    check(b["y"] + b["height"] <= nav["y"], "telefon: przycisk „Pokaż” nad dolną nawigacją")
    tid(page, "filter-done").tap()
    check(not tid(page, "filter-panel").is_visible(), "telefon: „Pokaż” zamyka panel")
    ctx.close()


with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/chromium", args=["--autoplay-policy=no-user-gesture-required", "--no-sandbox"])
    for key, name, fn in (("mock", "Tryb mock", mock), ("keys", "Tonacje po nazwie (mock)", keys), ("desktop", "Desktop 1440×900", desktop), ("product", "Strona utworu", product),
                          ("settings", "Ustawienia", settings), ("phone", "Telefon 390×844", phone),
                          ("account", "Konta i listy (mock)", lambda b: accounts(b, SimpleNamespace(**globals()))), ("stats-reset", "Czyszczenie statystyk (mock)", stats_reset),
                          ("stems-panel", "Panel kontenera separacji (mock)", lambda b: stems_panel(b, SimpleNamespace(**globals()))), ("stems-panel-phone", "To samo na telefonie (mock)", lambda b: stems_panel(b, SimpleNamespace(**globals()), mobile=True)),
                          ("genres", "Podpowiedzi gatunku (mock)", lambda b: genres(b, SimpleNamespace(**globals()))), ("genres-phone", "To samo na telefonie (mock)", lambda b: genres(b, SimpleNamespace(**globals()), mobile=True)),
                          ("tv", "Karaoke na telewizorze (mock)", lambda b: tv(b, SimpleNamespace(**globals()))), ("tv-phone", "To samo z pilotem w telefonie (mock)", lambda b: tv(b, SimpleNamespace(**globals()), mobile=True)), ("prepare", "Przygotowywanie na zapas (mock)", prepare), ("words", "Własny słownik (mock)", words), ("review", "Przegląd wyciszeń (mock)", review), ("files", "Zapisywanie w plikach (mock)", lambda b: files(b, SimpleNamespace(**globals()))), ("files-phone", "To samo na telefonie (mock)", lambda b: files(b, SimpleNamespace(**globals()), mobile=True)), ("filenames", "Nazwy plików (mock)", lambda b: filenames(b, SimpleNamespace(**globals()))), ("filenames-phone", "To samo na telefonie (mock)", lambda b: filenames(b, SimpleNamespace(**globals()), mobile=True)), ("tidy", "Porządki w opisach (mock)", lambda b: tidy(b, SimpleNamespace(**globals()))), ("tidy-phone", "To samo na telefonie (mock)", lambda b: tidy(b, SimpleNamespace(**globals()), mobile=True)), ("loops", "Zapisane fragmenty (mock)", lambda b: loops(b, SimpleNamespace(**globals()))), ("loops-phone", "To samo na telefonie (mock)", lambda b: loops(b, SimpleNamespace(**globals()), mobile=True)), ("arrange", "Własny układ utworu (mock)", lambda b: arrange(b, SimpleNamespace(**globals()))), ("arrange-phone", "To samo na telefonie (mock)", lambda b: arrange(b, SimpleNamespace(**globals()), mobile=True)), ("paste", "Lista ze spisu i granie bez przerw (mock)", lambda b: paste(b, SimpleNamespace(**globals()))), ("paste-phone", "To samo na telefonie (mock)", lambda b: paste(b, SimpleNamespace(**globals()), mobile=True)), ("instruments", "Bez perkusji i bez basu (mock)", lambda b: instruments(b, SimpleNamespace(**globals()))), ("instruments-phone", "To samo na telefonie (mock)", lambda b: instruments(b, SimpleNamespace(**globals()), mobile=True)),
                          ("swap", "Porównywanie kopii, podmiana i kosz (mock)", lambda b: swap(b, SimpleNamespace(**globals()))), ("swap-phone", "To samo na telefonie (mock)", lambda b: swap(b, SimpleNamespace(**globals()), mobile=True)),
                          ("gaps", "Lista braków (mock)", lambda b: gaps(b, SimpleNamespace(**globals()))), ("gaps-phone", "To samo na telefonie (mock)", lambda b: gaps(b, SimpleNamespace(**globals()), mobile=True)), ("albums", "Porządek w albumach (mock)", lambda b: albums(b, SimpleNamespace(**globals()))), ("albums-phone", "To samo na telefonie (mock)", lambda b: albums(b, SimpleNamespace(**globals()), mobile=True)),
                          ("care", "Podział na głosy, linki, dzielenie konta, dziennik (mock)", lambda b: care(b, SimpleNamespace(**globals()))), ("care-phone", "To samo na telefonie (mock)", lambda b: care(b, SimpleNamespace(**globals()), mobile=True)), ("order", "Najlepsza kolejność i plik w innym tempie (mock)", lambda b: order(b, SimpleNamespace(**globals()))), ("order-phone", "To samo na telefonie (mock)", lambda b: order(b, SimpleNamespace(**globals()), mobile=True)), ("metronome", "Metronom i odliczanie (mock)", lambda b: metronome(b, SimpleNamespace(**globals()))), ("metronome-phone", "To samo na telefonie (mock)", lambda b: metronome(b, SimpleNamespace(**globals()), mobile=True)), ("reports", "Zgłaszanie pomyłek (mock)", lambda b: reports(b, SimpleNamespace(**globals()))), ("reports-phone", "To samo na telefonie (mock)", lambda b: reports(b, SimpleNamespace(**globals()), mobile=True)), ("lyrics", "Edytor tekstu piosenki (mock)", lambda b: lyrics(b, SimpleNamespace(**globals()))), ("lyrics-phone", "To samo na telefonie (mock)", lambda b: lyrics(b, SimpleNamespace(**globals()), mobile=True)), ("labels", "Etykiety (mock)", lambda b: labels(b, SimpleNamespace(**globals()))), ("labels-phone", "To samo na telefonie (mock)", lambda b: labels(b, SimpleNamespace(**globals()), mobile=True)), ("update-time", "Godzina aktualizacji (mock)", update_time), ("update-log", "Przebieg aktualizacji (mock)", update_log), ("settings-search", "Kategorie i wyszukiwarka ustawień (mock)", settings_search), ("search", "Wyszukiwarka i filtry", search), ("inbox", "Powiadomienia pod dzwonkiem (mock)", lambda b: inbox(b, SimpleNamespace(**globals()))), ("inbox-phone", "To samo na telefonie (mock)", lambda b: inbox(b, SimpleNamespace(**globals()), mobile=True)), ("digest", "E-mail z nowościami (mock)", lambda b: digest(b, SimpleNamespace(**globals()))), ("digest-phone", "To samo na telefonie (mock)", lambda b: digest(b, SimpleNamespace(**globals()), mobile=True)), ("helpers", "Pomocnicy (mock)", lambda b: helpers(b, SimpleNamespace(**globals()))), ("helpers-phone", "Pomocnicy na telefonie (mock)", lambda b: helpers(b, SimpleNamespace(**globals()), mobile=True)), ("messages", "Wiadomości do obsługi i do klientów (mock)", lambda b: messages(b, SimpleNamespace(**globals()))), ("messages-phone", "To samo na telefonie (mock)", lambda b: messages(b, SimpleNamespace(**globals()), mobile=True)), ("prefs", "Personalizacja (mock)", lambda b: prefs(b, SimpleNamespace(**globals()))), ("prefs-phone", "To samo na telefonie (mock)", lambda b: prefs(b, SimpleNamespace(**globals()), mobile=True)), ("client", "Zaznaczanie, półki i udostępnianie (mock)", lambda b: client(b, SimpleNamespace(**globals()))), ("client-phone", "To samo na telefonie (mock)", lambda b: client(b, SimpleNamespace(**globals()), mobile=True)), ("requests", "Zgłoszenia brakujących utworów (mock)", lambda b: requests(b, SimpleNamespace(**globals()))), ("requests-phone", "To samo na telefonie (mock)", lambda b: requests(b, SimpleNamespace(**globals()), mobile=True)), ("news", "Nowości, wyszukiwarka i aplikacja (mock)", lambda b: news(b, SimpleNamespace(**globals()))), ("news-phone", "To samo na telefonie (mock)", lambda b: news(b, SimpleNamespace(**globals()), mobile=True)), ("artist", "Strona wykonawcy i filtry kategorii (mock)", lambda b: artist(b, SimpleNamespace(**globals()))), ("artist-phone", "To samo na telefonie (mock)", lambda b: artist(b, SimpleNamespace(**globals()), mobile=True)), ("lists", "Długie listy i ulubione (mock)", lambda b: lists(b, SimpleNamespace(**globals()))), ("lists-phone", "To samo na telefonie (mock)", lambda b: lists(b, SimpleNamespace(**globals()), mobile=True)), ("live-lists", "Listy, które same się uzupełniają (mock)", lambda b: live_lists(b, SimpleNamespace(**globals()))), ("live-lists-phone", "To samo na telefonie (mock)", lambda b: live_lists(b, SimpleNamespace(**globals()), mobile=True)), ("watches", "Obserwowanie gatunków i wyszukiwań (mock)", lambda b: watches(b, SimpleNamespace(**globals()))), ("watches-phone", "To samo na telefonie (mock)", lambda b: watches(b, SimpleNamespace(**globals()), mobile=True)), ("theme", "Jasny motyw (mock)", lambda b: theme(b, SimpleNamespace(**globals()))), ("theme-phone", "To samo na telefonie (mock)", lambda b: theme(b, SimpleNamespace(**globals()), mobile=True)), ("users", "Panel użytkowników (mock)", lambda b: users(b, SimpleNamespace(**globals()))), ("users-phone", "To samo na telefonie (mock)", lambda b: users(b, SimpleNamespace(**globals()), mobile=True)), ("list_trash", "Kosz na usunięte listy (mock)", lambda b: list_trash(b, SimpleNamespace(**globals()))), ("list_trash-phone", "To samo na telefonie (mock)", lambda b: list_trash(b, SimpleNamespace(**globals()), mobile=True)), ("backup", "Kopia zapasowa (mock)", lambda b: backup(b, SimpleNamespace(**globals()))), ("backup-phone", "To samo na telefonie (mock)", lambda b: backup(b, SimpleNamespace(**globals()), mobile=True)), ("brand", "Wygląd sklepu (mock)", lambda b: brand(b, SimpleNamespace(**globals()))), ("brand-phone", "To samo na telefonie (mock)", lambda b: brand(b, SimpleNamespace(**globals()), mobile=True)), ("home", "Układ strony głównej i ogłoszenie (mock)", lambda b: home(b, SimpleNamespace(**globals()))), ("home-phone", "To samo na telefonie (mock)", lambda b: home(b, SimpleNamespace(**globals()), mobile=True)), ("track-page", "Układ strony utworu (mock)", lambda b: track_page(b, SimpleNamespace(**globals()))), ("track-page-phone", "To samo na telefonie (mock)", lambda b: track_page(b, SimpleNamespace(**globals()), mobile=True)), ("demo-variants", "Inne wersje dema (mock)", lambda b: demo_variants(b, SimpleNamespace(**globals()))), ("demo-variants-phone", "To samo na telefonie (mock)", lambda b: demo_variants(b, SimpleNamespace(**globals()), mobile=True)), ("dashboard", "Pulpit administratora (mock)", lambda b: dashboard(b, SimpleNamespace(**globals()))), ("dashboard-phone", "To samo na telefonie (mock)", lambda b: dashboard(b, SimpleNamespace(**globals()), mobile=True)), ("first_steps", "Pierwsze kroki (mock)", lambda b: first_steps(b, SimpleNamespace(**globals()))), ("first_steps-phone", "To samo na telefonie (mock)", lambda b: first_steps(b, SimpleNamespace(**globals()), mobile=True)), ("link_preview", "Podgląd linku do utworu (mock)", lambda b: link_preview(b, SimpleNamespace(**globals()))), ("link_preview-phone", "To samo na telefonie (mock)", lambda b: link_preview(b, SimpleNamespace(**globals()), mobile=True)), ("trends", "Statystyki w czasie (mock)", lambda b: trends(b, SimpleNamespace(**globals()))), ("trends-phone", "To samo na telefonie (mock)", lambda b: trends(b, SimpleNamespace(**globals()), mobile=True)), ("queue", "Kolejka separacji (mock)", lambda b: queue(b, SimpleNamespace(**globals()))), ("queue-phone", "To samo na telefonie (mock)", lambda b: queue(b, SimpleNamespace(**globals()), mobile=True)), ("practice", "Pętla, tempo, mikser i karaoke (mock)", practice), ("edits", "Poprawianie opisów (mock)", lambda b: edits(b, SimpleNamespace(**globals()))), ("edits-phone", "To samo na telefonie (mock)", lambda b: edits(b, SimpleNamespace(**globals()), mobile=True)), ("visibility", "Ukrywanie i premiery (mock)", lambda b: visibility(b, SimpleNamespace(**globals()))), ("visibility-phone", "To samo na telefonie (mock)", lambda b: visibility(b, SimpleNamespace(**globals()), mobile=True)), ("track-groups", "Utwory tylko dla grup (mock)", lambda b: track_groups(b, SimpleNamespace(**globals()))), ("track-groups-phone", "To samo na telefonie (mock)", lambda b: track_groups(b, SimpleNamespace(**globals()), mobile=True)), ("preview", "Podgląd jako klient (mock)", lambda b: preview(b, SimpleNamespace(**globals()))), ("preview-phone", "To samo na telefonie (mock)", lambda b: preview(b, SimpleNamespace(**globals()), mobile=True)), ("status", "Stan serwera (mock)", lambda b: status(b, SimpleNamespace(**globals()))), ("status-phone", "To samo na telefonie (mock)", lambda b: status(b, SimpleNamespace(**globals()), mobile=True)), ("limits", "Dostęp na czas, limity i powiadomienia (mock)", lambda b: limits(b, SimpleNamespace(**globals()))), ("limits-phone", "To samo na telefonie (mock)", lambda b: limits(b, SimpleNamespace(**globals()), mobile=True)), ("groups", "Grupy kont (mock)", lambda b: groups(b, SimpleNamespace(**globals()))), ("groups-phone", "To samo na telefonie (mock)", lambda b: groups(b, SimpleNamespace(**globals()), mobile=True)), ("packs", "Paczki utworów (mock)", lambda b: packs(b, SimpleNamespace(**globals()))), ("packs-phone", "To samo na telefonie (mock)", lambda b: packs(b, SimpleNamespace(**globals()), mobile=True)), ("pages", "Własne podstrony (mock)", lambda b: pages(b, SimpleNamespace(**globals()))), ("pages-phone", "To samo na telefonie (mock)", lambda b: pages(b, SimpleNamespace(**globals()), mobile=True)), ("joining", "Prośby o dostęp i kody (mock)", lambda b: joining(b, SimpleNamespace(**globals()))), ("joining-phone", "To samo na telefonie (mock)", lambda b: joining(b, SimpleNamespace(**globals()), mobile=True)), ("ending", "Kończące się dostępy (mock)", lambda b: ending(b, SimpleNamespace(**globals()))), ("ending-phone", "To samo na telefonie (mock)", lambda b: ending(b, SimpleNamespace(**globals()), mobile=True)), ("missing", "Czego szukają klienci (mock)", lambda b: missing(b, SimpleNamespace(**globals()))), ("missing-phone", "To samo na telefonie (mock)", lambda b: missing(b, SimpleNamespace(**globals()), mobile=True)), ("quality", "Duplikaty i jakość (mock)", lambda b: quality(b, SimpleNamespace(**globals()))), ("quality-phone", "To samo na telefonie (mock)", lambda b: quality(b, SimpleNamespace(**globals()), mobile=True)), ("sound", "Podobne nagrania i fałszywa jakość (mock)", lambda b: sound(b, SimpleNamespace(**globals()))), ("sound-phone", "To samo na telefonie (mock)", lambda b: sound(b, SimpleNamespace(**globals()), mobile=True)), ("bulk", "Poprawianie wielu opisów naraz (mock)", lambda b: bulk(b, SimpleNamespace(**globals()))), ("bulk-phone", "To samo na telefonie (mock)", lambda b: bulk(b, SimpleNamespace(**globals()), mobile=True)), ("stage", "Lista na występ (mock)", lambda b: stage(b, SimpleNamespace(**globals()))), ("stage-phone", "To samo na telefonie (mock)", lambda b: stage(b, SimpleNamespace(**globals()), mobile=True)), ("content", "Oznaczanie treści (mock)", lambda b: content(b, SimpleNamespace(**globals()))), ("content-phone", "To samo na telefonie (mock)", lambda b: content(b, SimpleNamespace(**globals()), mobile=True)), ("tempo", "Tempo utworów (mock)", lambda b: tempo(b, SimpleNamespace(**globals()))), ("tempo-phone", "To samo na telefonie (mock)", lambda b: tempo(b, SimpleNamespace(**globals()), mobile=True)), ("matching", "Co pasuje do tego utworu (mock)", lambda b: matching(b, SimpleNamespace(**globals()))), ("matching-phone", "To samo na telefonie (mock)", lambda b: matching(b, SimpleNamespace(**globals()), mobile=True)), ("voice", "Tonacja do mojego głosu (mock)", lambda b: voice(b, SimpleNamespace(**globals()))), ("voice-phone", "To samo na telefonie (mock)", lambda b: voice(b, SimpleNamespace(**globals()), mobile=True)), ("czysty", "Bez wulgaryzmów (mock)", lambda b: czysty(b, SimpleNamespace(**globals()))), ("czysty-phone", "To samo na telefonie (mock)", lambda b: czysty(b, SimpleNamespace(**globals()), mobile=True)), ("uploads", "Wgrywanie utworów (mock)", lambda b: uploads(b, SimpleNamespace(**globals()))), ("uploads-phone", "To samo na telefonie (mock)", lambda b: uploads(b, SimpleNamespace(**globals()), mobile=True)), ("stems-mock", "Separacja (mock)", stems_mock), ("stems", "Separacja", stems)):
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
