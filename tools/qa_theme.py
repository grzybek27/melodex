"""Wygląd (atrapa): motyw ciemny, jasny i systemowy, duży kontrast, menu w górnym pasku, brak mignięcia, zrzuty i kontrast tekstu."""
import json

from playwright.sync_api import expect

# Tło strony (--bg) i kolor paska przeglądarki: (jasny, duży kontrast)
BG = {(False, False): ("rgb(12, 11, 18)", "#0c0b12"), (True, False): ("rgb(236, 234, 243)", "#eceaf3"),
      (False, True): ("rgb(0, 0, 0)", "#000000"), (True, True): ("rgb(255, 255, 255)", "#ffffff")}

# Wygląd w chwili powstania <body>, przy DOMContentLoaded i w pierwszej klatce.
SEEN = """(() => { const seen = window.__theme = {}, root = () => { const d = document.documentElement?.dataset; return d && `${d.theme} ${d.contrast || ''}`.trim(); };
  new MutationObserver((_, o) => { if (document.body) { seen.body = root(); o.disconnect(); } }).observe(document, { childList: true, subtree: true });
  addEventListener('DOMContentLoaded', () => { seen.dom = root(); });
  requestAnimationFrame(function first() { if (document.body) seen.frame = getComputedStyle(document.body).backgroundColor; else requestAnimationFrame(first); }); })();"""

NOW = """() => ({ theme: document.documentElement.dataset.theme, high: document.documentElement.dataset.contrast === 'high', bg: getComputedStyle(document.body).backgroundColor,
  scheme: getComputedStyle(document.documentElement).colorScheme, meta: document.querySelector('meta[name=theme-color]').content })"""

# Widoczny tekst: kolor złożony z półprzezroczystych warstw, na gradiencie najgorszy z jego kolorów. Obrazy i wyłączone kontrolki pomijamy.
# Inicjały na okładkach i kafle liczymy tylko przy dużym kontraście (tam mają jednolite tło).
CONTRAST = """(high) => {
  const rgba = (c) => { const m = c.match(/[\\d.]+/g).map(Number); return m.length > 3 ? m : [...m, 1]; };
  const over = (a, b) => [0, 1, 2].map((i) => a[i] * a[3] + b[i] * (1 - a[3])).concat(1);
  const lum = (c) => { const [r, g, b] = c.map((v) => { v /= 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
  const skip = 'svg, option, .sr-only, .skip-link, :disabled, .toasts, .avatar:has(img)' + (high ? '' : ', .cover, .cat-tile, .avatar');
  const bad = []; let n = 0;
  for (const el of document.querySelectorAll('body *')) {
    if (![...el.childNodes].some((x) => x.nodeType === 3 && x.data.trim()) || !el.checkVisibility({ opacityProperty: true, visibilityProperty: true }) || el.closest(skip)) continue;
    const layers = []; let base = null;
    for (let p = el; p && !base; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (Number(s.opacity) < 1 || s.backgroundImage.includes('url(')) break;
      if (s.backgroundImage !== 'none') { base = s.backgroundImage.match(/rgba?\\([^)]+\\)/g).map(rgba); break; }
      const c = rgba(s.backgroundColor);
      if (c[3] === 1) base = [c]; else if (c[3]) layers.push(c);
    }
    if (!base) continue;
    const s = getComputedStyle(el), px = parseFloat(s.fontSize);
    const ratio = Math.min(...base.map((b) => { const bg = layers.reduceRight((x, a) => over(a, x), b), [hi, lo] = [lum(over(rgba(s.color), bg)), lum(bg)].sort((x, y) => y - x); return (hi + .05) / (lo + .05); }));
    n++;
    if (ratio < (high ? 7 : px >= 24 || (px >= 18.66 && s.fontWeight >= 700) ? 3 : 4.5)) bad.push(`${ratio.toFixed(2)} ${el.tagName.toLowerCase()}.${el.className} "${el.textContent.trim().slice(0, 24)}"`);
  }
  return { n, bad: [...new Set(bad)] }; }"""

# Górny pasek: nic nie wystaje, nic na siebie nie zachodzi, w polu wyszukiwania da się pisać.
BAR = """() => { const els = [...document.querySelectorAll('.topbar-nav, .search-box, .filter-btn, .look > button, .account-btn')].filter((e) => e.getClientRects().length), r = els.map((e) => e.getBoundingClientRect());
  return [r.some((x, i) => i && x.left < r[i - 1].right) && 'nakładanie', r.some((x) => x.left < 0 || x.right > innerWidth) && 'poza ekranem',
    document.querySelector('.search-box input').getBoundingClientRect().width < 60 && 'wąskie pole'].filter(Boolean).join(); }"""


def theme(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    ctx.add_init_script(SEEN)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    for step in (_default, _menu, _fit, _canvas, _account, _system, _forced, _guest, _user):
        step(page, q, name)
    ctx.close()


def _is(page, q, light, high, label):
    page.wait_for_timeout(350)  # przejścia kolorów
    got, (bg, meta) = page.evaluate(NOW), BG[light, high]
    want = {"theme": "light" if light else "dark", "high": high, "bg": bg, "scheme": "light" if light else "dark", "meta": meta}
    q.check(got == want, f"{label} {'' if got == want else json.dumps(got)}")


def _set(page, mode, high):
    """Zapisany wybór i odświeżenie strony."""
    page.evaluate("([t, c]) => { localStorage.setItem('melodex.theme', JSON.stringify(t)); localStorage.setItem('melodex.contrast', JSON.stringify(c)); }", [mode, high])
    page.reload(wait_until="networkidle")


def _more(page, on):
    value = "more" if on else "no-preference"
    try:
        page.emulate_media(contrast=value)
    except TypeError:  # starszy Playwright
        scheme = "dark" if page.evaluate("matchMedia('(prefers-color-scheme: dark)').matches") else "light"
        page.context.new_cdp_session(page).send("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-contrast", "value": value}, {"name": "prefers-color-scheme", "value": scheme}]})
    page.wait_for_timeout(100)


def _default(page, q, name):
    page.emulate_media(color_scheme="light"); _more(page, True)
    q.go(page, "/?mock=1#/", 600)
    _is(page, q, False, False, f"{name}: bez wyboru ciemny i zwykły kontrast, także przy innych ustawieniach systemu")
    q.check(page.evaluate("localStorage.getItem('melodex.theme') ?? localStorage.getItem('melodex.contrast')") is None, f"{name}: samo wejście niczego nie zapisuje")
    _more(page, False)
    for raw in ('"high"', "1", "{zly", "null"):
        page.evaluate("v => { localStorage.setItem('melodex.theme', '\"rozowy\"'); localStorage.setItem('melodex.contrast', v); }", raw)
        page.reload(wait_until="networkidle")
        got = page.evaluate(NOW)
        q.check(got["theme"] == "dark" and not got["high"], f"{name}: nieznany zapis {raw} znaczy ciemny i zwykły kontrast")
    page.evaluate("localStorage.clear()"); page.reload(wait_until="networkidle")


def _menu(page, q, name):
    b, menu = q.tid(page, "theme-open"), q.tid(page, "theme-menu")
    active = lambda t: page.evaluate("t => document.activeElement?.dataset.testid === t", t)  # noqa: E731
    q.check(b.get_attribute("aria-label").startswith("Wygląd") and b.get_attribute("aria-expanded") == "false" and not menu.is_visible(), f"{name}: gość ma ikonę „Wygląd” z nazwą i stanem")
    q.check(page.evaluate("() => [...document.querySelector('.topbar').children].filter((e) => e.getClientRects().length).slice(-2).map((e) => e.classList[0]).join() === 'look,account-btn'") and page.locator("#library-status [data-testid^=theme]").count() == 0, f"{name}: ikona stoi obok konta, a stopka jest bez przycisku")
    b.focus(); page.keyboard.press("Enter")
    q.check(menu.is_visible() and b.get_attribute("aria-expanded") == "true", f"{name}: Enter otwiera panel")
    page.keyboard.press("Tab"); page.keyboard.press("Tab"); page.keyboard.press("Tab")
    q.check(active("theme-light"), f"{name}: Tab przechodzi po motywach")
    page.keyboard.press("Enter")
    _is(page, q, True, False, f"{name}: „Jasny” z klawiatury")
    page.keyboard.press("Tab"); page.keyboard.press("Space")
    _is(page, q, True, True, f"{name}: „Duży kontrast” z klawiatury")
    q.check(menu.is_visible() and active("theme-contrast") and menu.get_by_test_id("theme-contrast").is_checked(), f"{name}: po zmianach panel zostaje otwarty")
    page.keyboard.press("Escape")
    q.check(not menu.is_visible() and active("theme-open") and b.get_attribute("aria-expanded") == "false", f"{name}: Esc zamyka panel, fokus wraca na ikonę")
    b.click(); page.mouse.click(20, 500)
    q.check(not menu.is_visible(), f"{name}: kliknięcie obok zamyka panel")
    q.go(page, "/?mock=1#/", 300)
    q.tid(page, "search-filters").click(); b.click()
    q.check(menu.is_visible() and not q.tid(page, "filter-panel").is_visible(), f"{name}: panele filtrów i wyglądu nie leżą na sobie")
    page.keyboard.press("Escape")
    page.reload(wait_until="networkidle")
    _is(page, q, True, True, f"{name}: oba wybory zostają po odświeżeniu")
    seen = page.evaluate("window.__theme")
    q.check(seen == {"body": "light high", "dom": "light high", "frame": BG[True, True][0]}, f"{name}: wygląd ustawiony przed pierwszym rysowaniem {seen}")


def _fit(page, q, name):
    """Pasek i panel na wszystkich szerokościach, w zwykłym i dużym kontraście, dla gościa."""
    size = page.viewport_size
    for high in (True, False):
        _set(page, "dark", high)
        for w in ((390, 360, 320) if name == "telefon" else (1440, 1000, 900, 768)):
            page.set_viewport_size({"width": w, "height": size["height"]}); page.wait_for_timeout(200)
            bar = page.evaluate(BAR)
            q.tid(page, "theme-open").click(); page.wait_for_timeout(200)
            m = q.tid(page, "theme-menu").bounding_box()
            inside = m["x"] >= 0 and m["x"] + m["width"] <= w and m["y"] + m["height"] <= size["height"]
            cut = page.evaluate("() => [...document.querySelectorAll('.look-menu, .look-menu .theme-pick, .look-menu .theme-pick button')].some((e) => e.scrollWidth > e.clientWidth + 1)")
            q.check(not bar and inside and not cut and q.overflow(page) <= 1, f"{name}: {w}px{', duży kontrast' if high else ''}: pasek i panel mieszczą się {bar}")
            if name == "telefon":
                small = page.evaluate("""() => [...document.querySelectorAll('.look > button, .look-menu button, .look-menu label')].filter((e) => { const r = e.getBoundingClientRect(); return r.width && (r.height < 44 || r.width < 44); }).map((e) => e.dataset.testid || e.className)""")
                q.check(not small, f"telefon: {w}px: cele dotyku co najmniej 44 px {small}")
            page.screenshot(path=q.OUT / f"theme-{name}-menu-{w}{'-kontrast' if high else ''}.png")
            page.keyboard.press("Escape")
        page.set_viewport_size(size)


def _canvas(page, q, name):
    q.go(page, "/?mock=1#/t/5", 1200)
    q.tid(page, "theme-open").click()
    menu, shots = q.tid(page, "theme-menu"), []
    for t in ("theme-dark", "theme-light", "theme-contrast", "theme-dark", "theme-contrast"):
        menu.get_by_test_id(t).click(); page.wait_for_timeout(200)
        shots.append(page.evaluate("() => document.querySelector('.wave canvas').toDataURL()"))
    page.keyboard.press("Escape")
    q.check(len(set(shots)) == 4 and shots[0] == shots[4], f"{name}: wykres dźwięku rysuje się od nowa po każdej zmianie wyglądu")


def _account(page, q, name):
    q.mock_as(page, "full"); _set(page, "light", False)
    q.go(page, "/?mock=1#/me/konto", 700)
    card = q.tid(page, "theme-card")
    pressed = lambda root: [m for m in ("system", "dark", "light") if root.get_by_test_id(f"theme-{m}").get_attribute("aria-pressed") == "true"]  # noqa: E731
    q.check(card.count() == 1 and pressed(card) == ["light"] and not card.get_by_test_id("theme-contrast").is_checked(), f"{name}: karta „Wygląd” pokazuje wybór")
    card.get_by_test_id("theme-dark").click(); card.get_by_test_id("theme-contrast").click()
    _is(page, q, False, True, f"{name}: wybór w karcie działa od razu")
    q.tid(page, "theme-open").click(); menu = q.tid(page, "theme-menu")
    q.check(pressed(menu) == ["dark"] and menu.get_by_test_id("theme-contrast").is_checked(), f"{name}: karta i panel w pasku są zgodne")
    page.keyboard.press("Escape")
    if name == "telefon":
        page.set_viewport_size({"width": 320, "height": 844}); page.wait_for_timeout(150)
        q.check(q.overflow(page) <= 1 and page.evaluate("() => { const c = document.querySelector('[data-testid=theme-card]'); return c.scrollWidth <= c.clientWidth; }"), "telefon: 320px: karta mieści się")
        page.set_viewport_size({"width": 390, "height": 844})


def _system(page, q, name):
    page.evaluate("localStorage.clear(); localStorage.setItem('melodex.theme', '\"system\"')")
    page.emulate_media(color_scheme="light"); _more(page, False)
    page.reload(wait_until="networkidle")
    _is(page, q, True, False, f"{name}: „Systemowy” przy jasnym systemie")
    page.emulate_media(color_scheme="dark")
    _is(page, q, False, False, f"{name}: zmiana systemu działa od razu")
    _more(page, True)
    _is(page, q, False, True, f"{name}: „Systemowy” przejmuje duży kontrast systemu")
    page.reload(wait_until="networkidle")
    q.check(page.evaluate("window.__theme.body") == "dark high", f"{name}: „Systemowy” po odświeżeniu, bez mignięcia")
    card = q.tid(page, "theme-card")
    card.get_by_test_id("theme-dark").click()
    _is(page, q, False, False, f"{name}: poza trybem „Systemowy” kontrast systemu się nie liczy")
    card.get_by_test_id("theme-system").click(); card.get_by_test_id("theme-contrast").click()
    _is(page, q, False, False, f"{name}: własny wybór kontrastu wygrywa z systemem")
    _more(page, False)
    # Druga karta tej samej przeglądarki
    other = page.context.new_page(); q.attach(other)
    q.go(other, "/?mock=1#/", 300)
    other.evaluate("localStorage.setItem('melodex.theme', '\"light\"'); localStorage.setItem('melodex.contrast', 'true')")
    _is(page, q, True, True, f"{name}: wybór z innej karty przechodzi do otwartej strony")
    other.close()


def _forced(page, q, name):
    """Kolory wymuszone przez Windows: wybrane pozycje i fokus dalej widać."""
    page.emulate_media(color_scheme="dark", forced_colors="active")
    q.go(page, "/?mock=1#/", 500)
    got = page.evaluate("""() => { const bg = (s) => getComputedStyle(document.querySelector(s)).backgroundColor; const a = document.querySelector('#nav a:not(.active)'); a.focus({ focusVisible: true });
        return { nav: bg('#nav a.active') !== bg('#nav a:not(.active)'), focus: getComputedStyle(a).outlineStyle }; }""")
    q.check(got == {"nav": True, "focus": "solid"}, f"{name}: kolory wymuszone: wybrana pozycja i fokus widoczne {got}")
    page.screenshot(path=q.OUT / f"theme-{name}-wymuszone.png")
    page.emulate_media(color_scheme="light", forced_colors="none")


def _look(page, q, name, shot, high):
    page.mouse.move(1, 1); page.wait_for_timeout(350)
    page.screenshot(path=q.OUT / f"theme-{name}-{shot}.png")
    got = page.evaluate(CONTRAST, high)
    q.check(got["n"] > 3 and not got["bad"] and q.overflow(page) <= 1, f"{name}: {shot}: kontrast {got['n']} tekstów, próg {7 if high else 4.5} {got['bad'][:6]}")


VARIANTS = (("jasny", "light", False), ("ciemny-kontrast", "dark", True), ("jasny-kontrast", "light", True))


def _guest(page, q, name):
    page.evaluate("localStorage.clear(); sessionStorage.clear()")
    page.goto("about:blank")
    q.go(page, "/?mock=1#/", 300)
    for v, mode, high in VARIANTS:
        _set(page, mode, high)
        for shot, route in (("glowna", "/"), ("kategoria", "/c/hifi"), ("utwor", "/t/5"), ("wykonawcy", "/artists"), ("wykonawca", "/artist/Basshunter"), ("lista", "/shared/mock-public"), ("logowanie", "/login")):
            q.go(page, f"/?mock=1#{route}", 1000)
            _look(page, q, name, f"{v}-{shot}", high)
        q.go(page, "/?mock=1#/?q=boten+-remix", 900)
        q.tid(page, "search-filters").click(); expect(q.tid(page, "filter-panel")).to_be_visible()
        _look(page, q, name, f"{v}-filtry", high)
        page.keyboard.press("Escape")


def _user(page, q, name):
    q.mock_as(page, "full")
    for v, mode, high in VARIANTS:
        _set(page, mode, high)
        q.go(page, "/?mock=1#/me/konto", 900)
        _look(page, q, name, f"{v}-konto", high)
        q.tid(page, "account-delete").click(); expect(q.tid(page, "delete-dialog")).to_be_visible()
        _look(page, q, name, f"{v}-okno", high)
        page.keyboard.press("Escape")
        q.go(page, "/?mock=1#/t/5", 1200)
        _look(page, q, name, f"{v}-utwor-konto", high)
    q.mock_as(page, "admin")
    for v, mode, high in VARIANTS:
        _set(page, mode, high)
        for shot, route in (("pulpit", "/settings"), ("ustawienia", "/settings/biblioteka"), ("uzytkownicy", "/settings/uzytkownicy"), ("statystyki", "/stats")):
            q.go(page, f"/?mock=1#{route}", 1000)
            _look(page, q, name, f"{v}-{shot}", high)
