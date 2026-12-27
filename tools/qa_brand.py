"""Wygląd sklepu na atrapie: podgląd przed zapisem, nazwa, logo, kolor w obu motywach, powitanie, przywracanie. Komputer i telefon."""
import base64

from playwright.sync_api import expect

from qa_theme import CONTRAST

EVIL = "<b>Sklep</b> & Żółw"
VAR = "n => getComputedStyle(document.documentElement).getPropertyValue(n).trim()"
# Prawdziwy PNG z płótna: szerokie, wysokie albo kwadratowe logo.
PNG = """([w, h]) => { const c = Object.assign(document.createElement('canvas'), { width: w, height: h }), g = c.getContext('2d');
  g.fillStyle = '#dc2626'; g.beginPath(); g.ellipse(w / 2, h / 2, w / 2, h / 2, 0, 0, 7); g.fill(); return c.toDataURL('image/png').split(',')[1]; }"""


def brand(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.mock_as(page, "admin")
    for step in (_preview, _save, _logo, _themes, _reset):
        step(page, q, name)
    ctx.close()


def _open(page, q):
    q.go(page, "/?mock=1#/settings/sklep", 700)
    expect(q.tid(page, "brand-form")).to_be_visible()


def _look(page, q, name, shot):
    page.mouse.move(1, 1); page.wait_for_timeout(400)
    page.screenshot(path=q.OUT / f"brand-{name}-{shot}.png", full_page=True)
    got = page.evaluate(CONTRAST, False)
    q.check(got["n"] > 3 and not got["bad"] and q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {shot}: kontrast {got['n']} tekstów, bez przewijania w bok, kontrolki mają nazwy {got['bad'][:5]} {q.unnamed(page)[:3]}")


def _preview(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _open(page, q)
    before = page.evaluate(VAR, "--accent-soft")
    dark, light = tid("brand-preview-dark"), tid("brand-preview-light")
    page.wait_for_function("() => document.querySelector('[data-testid=brand-preview-light]').style.getPropertyValue('--surface')")
    tid("brand-name").fill(EVIL); tid("brand-title").fill("Dzień dobry"); tid("brand-text").fill("Pierwsza linia\nDruga linia")
    tid("brand-color-ca8a04").click(); page.wait_for_timeout(700)
    for box in (dark, light):
        expect(box).to_contain_text(EVIL); expect(box).to_contain_text("Dzień dobry"); expect(box).to_contain_text("Druga linia")
    q.check(tid("brand-color-ca8a04").get_attribute("aria-pressed") == "true" and tid("brand-color-default").get_attribute("aria-pressed") == "false", f"{name}: wybrany kolor jest zaznaczony")
    tones = [b.evaluate("e => e.style.getPropertyValue('--accent-soft')") for b in (dark, light)]
    q.check(tones[0] != tones[1] and "" not in tones, f"{name}: podgląd ma osobny odcień dla każdego motywu {tones}")
    q.check(page.title() == "Melodex" and page.evaluate(VAR, "--accent-soft") == before, f"{name}: przed zapisem strona się nie zmienia")
    expect(tid("brand-unsaved")).to_contain_text("tylko w podglądzie")
    if name == "telefon":
        small = page.evaluate("""() => [...document.querySelectorAll('[data-testid=settings-brand] :is(button, label.btn, input.field, textarea), .set-cat')].filter((e) => e.getClientRects().length)
            .filter((e) => { const r = e.getBoundingClientRect(); return r.height < 44 || r.width < 44; }).map((e) => e.dataset.testid || e.className)""")
        q.check(not small, f"telefon: cele dotyku ≥ 44 px {small[:4]}")
    _look(page, q, name, "1-podglad")
    tid("brand-name").fill(" "); tid("brand-save").click()
    expect(tid("brand-name-error")).to_have_text("Wpisz nazwę sklepu.")
    tid("brand-name").fill(EVIL)


def _save(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    default = page.evaluate(VAR, "--accent-soft")
    tid("brand-save").focus(); page.keyboard.press("Enter")
    page.wait_for_function("t => document.title === t", arg=EVIL)
    page.wait_for_function("([n, was]) => getComputedStyle(document.documentElement).getPropertyValue(n).trim() !== was", arg=["--accent-soft", default])
    q.check(page.locator(".sidebar .brand-name").text_content() == EVIL and page.locator(".brand-name b").count() == 0, f"{name}: po zapisie nazwa na pasku, znaczniki HTML są zwykłym tekstem")
    q.check(page.evaluate("() => [...document.querySelectorAll('link[rel=stylesheet]')].at(-1).href.includes('contrast.css')"), f"{name}: contrast.css zostaje ostatni")
    q.go(page, "/?mock=1#/", 700)
    hello = tid("welcome")
    q.check(hello.locator("h2").inner_text() == "Dzień dobry" and "Druga linia" in hello.inner_text() and page.title() == EVIL, f"{name}: powitanie na stronie głównej")
    _look(page, q, name, "2-glowna")
    q.go(page, "/?mock=1#/genres", 500)
    q.check(page.title() == f"Gatunki — {EVIL}", f"{name}: tytuł karty: {page.title()}")
    guest = page.context.browser.new_context(viewport=page.viewport_size)
    other = guest.new_page(); q.attach(other)
    q.go(other, "/?mock=1#/login", 400)
    q.check("Melodex" in q.tid(other, "shop-head").inner_text(), f"{name}: logowanie pokazuje nazwę sklepu")
    guest.close()
    # Po ponownym otwarciu formularz ma to, co zapisane, więc zapis innej rzeczy niczego nie kasuje.
    _open(page, q)
    q.check(tid("brand-text").input_value() == "Pierwsza linia\nDruga linia" and tid("brand-unsaved").inner_text() == "", f"{name}: otwarty ponownie formularz ma zapisany opis i żadnych zmian")
    tid("brand-title").fill("Witaj"); tid("brand-save").click(); expect(tid("brand-unsaved")).to_have_text("")
    q.go(page, "/?mock=1#/", 700); expect(tid("welcome")).to_contain_text("Witaj")
    q.check("Druga linia" in tid("welcome").inner_text(), f"{name}: zmiana samego tytułu nie kasuje opisu")


def _upload(page, q, size, file="logo.png", mime="image/png", data=None):
    raw = data if data is not None else base64.b64decode(page.evaluate(PNG, list(size)))
    q.tid(page, "brand-logo-file").set_input_files({"name": file, "mimeType": mime, "buffer": raw})


def _logo(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _open(page, q)
    _upload(page, q, None, data=b"x" * (2 * 1024 * 1024 + 1))
    expect(tid("brand-logo-error")).to_contain_text("2 MB")
    for shot, size in (("szerokie", (800, 200)), ("wysokie", (200, 500)), ("kwadrat", (300, 300))):
        _upload(page, q, size)
        img = tid("brand-preview-dark").locator("img.brand-logo")
        expect(img).to_have_attribute("width", str(size[0]))
        boxes = [tid(f"brand-preview-{t}").locator("img.brand-logo").bounding_box() for t in ("dark", "light")]
        q.check(all(abs(b["width"] / b["height"] - size[0] / size[1]) < .1 and b["height"] <= 56 for b in boxes), f"{name}: logo {shot} zachowuje proporcje {boxes[0]}")
        tid("brand-save").click(); expect(tid("brand-unsaved")).to_have_text("")
        page.wait_for_function("w => document.querySelector('.sidebar .brand-logo')?.getAttribute('width') === w", arg=str(size[0]))
        if name == "komputer":
            b, side = page.locator(".sidebar .brand-logo").bounding_box(), page.locator(".sidebar").bounding_box()
            q.check(b["x"] >= side["x"] and b["x"] + b["width"] <= side["x"] + side["width"] and b["height"] <= 56, f"{name}: logo {shot} mieści się na pasku {b}")
        _look(page, q, name, f"3-logo-{shot}")
    q.check(page.evaluate("() => document.querySelector('link[rel=icon]').type") == "image/png", f"{name}: logo jest też ikoną karty")
    tid("brand-logo-delete").click()
    q.check(tid("brand-preview-dark").locator("img.brand-mark").count() == 1 and page.locator(".sidebar .brand-logo").count() == 1, f"{name}: usunięcie logo najpierw tylko w podglądzie")
    tid("brand-save").click(); expect(page.locator(".sidebar img.brand-mark")).to_have_count(1)


def _themes(page, q, name):
    """Kolor sklepu w jasnym motywie; duży kontrast ma własne kolory."""
    seen = {}
    for mode in ("dark", "light"):
        for high in (False, True):
            page.evaluate("([t, c]) => { localStorage.setItem('melodex.theme', JSON.stringify(t)); localStorage.setItem('melodex.contrast', JSON.stringify(c)); }", [mode, high])
            page.reload(wait_until="networkidle")
            seen[mode, high] = page.evaluate(VAR, "--accent-soft")
            if not high:
                _look(page, q, name, f"4-{mode}")
    q.check(seen["dark", True] == "#e2d6ff" and seen["light", True] == "#3b0a91" and seen["dark", False] != seen["light", False], f"{name}: duży kontrast zostaje przy swoich kolorach {seen}")
    page.evaluate("localStorage.clear()"); page.reload(wait_until="networkidle")


def _reset(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _open(page, q)
    tid("brand-reset").click(); tid("confirm-yes").click()
    page.wait_for_function("() => document.title === 'Melodex'")
    expect(tid("brand-name")).to_have_value("Melodex"); expect(tid("brand-title")).to_have_value("")
    page.wait_for_function("() => !document.getElementById('brand-style') && getComputedStyle(document.documentElement).getPropertyValue('--accent-soft').trim() === '#a78bfa'")
    q.go(page, "/?mock=1#/", 500)
    q.check(tid("welcome").count() == 0 and page.locator(".sidebar .brand-name").text_content() == "Melodex", f"{name}: „Przywróć domyślne” cofa nazwę, kolor i powitanie")
