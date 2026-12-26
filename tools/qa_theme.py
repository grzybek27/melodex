"""Motyw jasny, ciemny i systemowy (atrapa): wybór, zapamiętanie, brak mignięcia, zrzuty i kontrast tekstu w jasnym."""
import json

from playwright.sync_api import expect

DARK, LIGHT = "rgb(12, 11, 18)", "rgb(236, 234, 243)"  # --bg

# Motyw w chwili powstania <body>, przy DOMContentLoaded i w pierwszej klatce.
SEEN = """(() => { const seen = window.__theme = {}, root = () => document.documentElement?.dataset.theme;
  new MutationObserver((_, o) => { if (document.body) { seen.body = root(); o.disconnect(); } }).observe(document, { childList: true, subtree: true });
  addEventListener('DOMContentLoaded', () => { seen.dom = root(); });
  requestAnimationFrame(function first() { if (document.body) seen.frame = getComputedStyle(document.body).backgroundColor; else requestAnimationFrame(first); }); })();"""

NOW = """() => ({ theme: document.documentElement.dataset.theme, bg: getComputedStyle(document.body).backgroundColor, scheme: getComputedStyle(document.documentElement).colorScheme,
  meta: document.querySelector('meta[name=theme-color]').content })"""

# Widoczny tekst na jednolitym tle: kolor złożony z półprzezroczystych warstw. Gradienty, okładki i wyłączone kontrolki pomijamy.
CONTRAST = """() => {
  const rgba = (c) => { const m = c.match(/[\\d.]+/g).map(Number); return m.length > 3 ? m : [...m, 1]; };
  const over = (a, b) => [0, 1, 2].map((i) => a[i] * a[3] + b[i] * (1 - a[3])).concat(1);
  const lum = (c) => { const [r, g, b] = c.map((v) => { v /= 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
  const bad = []; let n = 0;
  for (const el of document.querySelectorAll('body *')) {
    if (![...el.childNodes].some((x) => x.nodeType === 3 && x.data.trim()) || !el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
    if (el.closest('.cover, .cat-tile, .avatar, svg, option, .sr-only, .skip-link, :disabled, .toasts')) continue;
    const layers = []; let solid = false;
    for (let p = el; p; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (s.backgroundImage !== 'none' || Number(s.opacity) < 1) break;
      const c = rgba(s.backgroundColor); if (c[3]) layers.push(c);
      if (c[3] === 1) { solid = true; break; }
    }
    if (!solid) continue;
    const bg = layers.reverse().reduce((b, a) => over(a, b)), s = getComputedStyle(el), px = parseFloat(s.fontSize);
    const [hi, lo] = [lum(over(rgba(s.color), bg)), lum(bg)].sort((a, b) => b - a), ratio = (hi + .05) / (lo + .05);
    n++;
    if (ratio < (px >= 24 || (px >= 18.66 && s.fontWeight >= 700) ? 3 : 4.5)) bad.push(`${ratio.toFixed(2)} ${el.tagName.toLowerCase()}.${el.className} "${el.textContent.trim().slice(0, 24)}"`);
  }
  return { n, bad: [...new Set(bad)] }; }"""


def theme(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    ctx.add_init_script(SEEN)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    for step in (_default, _toggle, _canvas, _account, _system, _light_guest, _light_user):
        step(page, q, name)
    ctx.close()


def _toggle_id(name):
    return "theme-toggle-phone" if name == "telefon" else "theme-toggle"


def _is(page, q, light, label):
    page.wait_for_timeout(350)  # przejścia kolorów
    got = page.evaluate(NOW)
    want = {"theme": "light", "bg": LIGHT, "scheme": "light", "meta": "#eceaf3"} if light else {"theme": "dark", "bg": DARK, "scheme": "dark", "meta": "#0c0b12"}
    q.check(got == want, f"{label} {'' if got == want else json.dumps(got)}")


def _default(page, q, name):
    page.emulate_media(color_scheme="light")
    q.go(page, "/?mock=1#/", 600)
    _is(page, q, False, f"{name}: bez wyboru zostaje ciemny, także gdy system jest jasny")
    q.check(page.evaluate("localStorage.getItem('melodex.theme')") is None, f"{name}: samo wejście niczego nie zapisuje")


def _toggle(page, q, name):
    b = q.tid(page, _toggle_id(name))
    b.scroll_into_view_if_needed(); expect(b).to_be_visible()
    q.check(b.get_attribute("aria-pressed") == "false" and b.get_attribute("aria-label") == "Jasny motyw", f"{name}: przełącznik dla gościa ma nazwę i stan")
    b.focus(); page.keyboard.press("Enter")
    _is(page, q, True, f"{name}: przełącznik z klawiatury włącza jasny")
    q.check(b.get_attribute("aria-pressed") == "true" and page.evaluate("e => document.activeElement === e", b.element_handle()), f"{name}: stan przełącznika i fokus po zmianie")
    page.reload(wait_until="networkidle")
    _is(page, q, True, f"{name}: jasny zostaje po odświeżeniu")
    seen = page.evaluate("window.__theme")
    q.check(seen == {"body": "light", "dom": "light", "frame": LIGHT}, f"{name}: motyw ustawiony przed pierwszym rysowaniem {seen}")
    if name == "telefon":
        for w in (390, 360, 320):
            page.set_viewport_size({"width": w, "height": 844}); page.wait_for_timeout(150)
            box = q.tid(page, _toggle_id(name)).bounding_box()
            q.check(q.overflow(page) <= 1 and box["height"] >= 44, f"telefon: {w}px: przełącznik mieści się i ma 44 px")
        page.set_viewport_size({"width": 390, "height": 844})


def _canvas(page, q, name):
    q.go(page, "/?mock=1#/t/5", 1200)
    shot = "() => document.querySelector('.wave canvas').toDataURL()"
    light = page.evaluate(shot)
    q.tid(page, _toggle_id(name)).click(); page.wait_for_timeout(200)
    dark = page.evaluate(shot)
    q.tid(page, _toggle_id(name)).click(); page.wait_for_timeout(200)
    q.check(light != dark and page.evaluate(shot) == light, f"{name}: wykres dźwięku rysuje się od nowa po zmianie motywu")


def _account(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.mock_as(page, "full")
    q.go(page, "/?mock=1#/me/konto", 700)
    pressed = lambda: [m for m in ("system", "dark", "light") if tid(f"theme-{m}").get_attribute("aria-pressed") == "true"]  # noqa: E731
    q.check(tid("theme-card").count() == 1 and pressed() == ["light"], f"{name}: karta „Wygląd” pokazuje wybór")
    tid("theme-dark").click()
    _is(page, q, False, f"{name}: „Ciemny” w karcie")
    q.check(pressed() == ["dark"] and tid(_toggle_id(name)).get_attribute("aria-pressed") == "false", f"{name}: karta i przełącznik są zgodne")
    if name == "telefon":
        page.set_viewport_size({"width": 320, "height": 844}); page.wait_for_timeout(150)
        q.check(q.overflow(page) <= 1 and page.evaluate("() => { const e = document.querySelector('.theme-pick'); return e.scrollWidth <= e.clientWidth && e.getBoundingClientRect().right <= e.parentElement.getBoundingClientRect().right; }"),
                "telefon: 320px: wybór motywu mieści się w karcie")
        page.set_viewport_size({"width": 390, "height": 844})


def _system(page, q, name):
    q.tid(page, "theme-system").click()
    _is(page, q, True, f"{name}: „Systemowy” przy jasnym systemie")
    page.emulate_media(color_scheme="dark")
    _is(page, q, False, f"{name}: zmiana systemu działa od razu")
    page.reload(wait_until="networkidle")
    q.check(page.evaluate("window.__theme.body") == "dark", f"{name}: „Systemowy” po odświeżeniu, bez mignięcia")
    # Druga karta tej samej przeglądarki
    other = page.context.new_page(); q.attach(other)
    q.go(other, "/?mock=1#/", 300)
    other.evaluate("window.localStorage.setItem('melodex.theme', '\"light\"')")
    _is(page, q, True, f"{name}: wybór z innej karty przechodzi do otwartej strony")
    other.close()


def _look(page, q, name, shot):
    page.wait_for_timeout(350)
    page.screenshot(path=q.OUT / f"theme-{name}-{shot}.png")
    got = page.evaluate(CONTRAST)
    q.check(got["n"] > 3 and not got["bad"], f"{name}: {shot}: kontrast {got['n']} tekstów {got['bad'][:6]}")


def _light_guest(page, q, name):
    page.evaluate("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('melodex.theme', '\"light\"')")
    page.goto("about:blank")
    for i, (shot, route) in enumerate((("glowna", "/"), ("kategoria", "/c/hifi"), ("utwor", "/t/5"), ("wykonawcy", "/artists"), ("logowanie", "/login")), 1):
        q.go(page, f"/?mock=1#{route}", 1000)
        _look(page, q, name, f"{i}-{shot}")
    q.go(page, "/?mock=1#/?q=boten+-remix", 900)
    q.tid(page, "search-filters").click(); expect(q.tid(page, "filter-panel")).to_be_visible()
    _look(page, q, name, "6-filtry")
    page.keyboard.press("Escape")


def _light_user(page, q, name):
    q.mock_as(page, "full")
    q.go(page, "/?mock=1#/me/konto", 900)
    _look(page, q, name, "7-konto")
    q.tid(page, "account-delete").click(); expect(q.tid(page, "delete-dialog")).to_be_visible()
    _look(page, q, name, "8-okno")
    page.keyboard.press("Escape")
    q.go(page, "/?mock=1#/t/5", 1200)
    _look(page, q, name, "9-utwor-konto")
    q.mock_as(page, "admin")
    q.go(page, "/?mock=1#/settings", 900)
    _look(page, q, name, "10-ustawienia")
    q.go(page, "/?mock=1#/stats", 1000)
    _look(page, q, name, "11-statystyki")
