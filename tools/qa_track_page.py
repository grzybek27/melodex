"""Układ strony utworu na atrapie: kolejność z ustawień administratora na stronie utworu, także u klienta i gościa. Komputer i telefon."""
from playwright.sync_api import expect

from qa_home import _look
from qa_limits import OLA, _as

ROWS = "() => [...document.querySelectorAll('[data-testid=track-order] li')].map(e => e.dataset.id)"
# Sekcje, które coś pokazują, od góry ekranu.
SHOWN = """() => [...document.querySelectorAll('.product-page > [data-part]')].filter(e => e.getBoundingClientRect().height > 0)
    .sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top).map(e => e.dataset.part)"""
GAPS = """() => { const r = [...document.querySelectorAll('.product-page > header, .product-page > [data-part] > *')].map(e => e.getBoundingClientRect()).filter(r => r.height);
    return r.slice(1).map((x, i) => Math.round(x.top - r[i].bottom)); }"""
DEFAULT = ["listen", "demo_versions", "clean", "pitch", "stems", "lyrics", "content", "versions", "artist", "similar", "collection", "comments"]


def track_page(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.mock_as(page, "admin")
    for step in (_default, _change, _others, _reset, _errors):
        step(page, q, name)
    ctx.close()


def _settings(page, q, extra=""):
    q.go(page, f"/?mock=1{extra}#/settings/sklep", 900)


def _track(page, q):
    q.go(page, "/?mock=1#/t/1", 1800)
    expect(q.tid(page, "product-page")).to_be_visible()
    return page.evaluate(SHOWN)


def _shot(page, q, name, shot):
    page.evaluate("document.getElementById('main').scrollTop = 0"); page.wait_for_timeout(300)
    page.screenshot(path=q.OUT / f"home-{name}-{shot}.png")
    page.evaluate("document.querySelector('.product-page > [data-part=listen]').scrollIntoView({block: 'center'})"); page.wait_for_timeout(300)
    page.screenshot(path=q.OUT / f"home-{name}-{shot}-odsluch.png")


def _default(page, q, name):
    got = _track(page, q)
    q.check(len(got) >= 7 and got == [x for x in DEFAULT if x in got] and got[0] == "listen", f"{name}: domyślnie strona utworu wygląda jak dotąd {got}")
    gaps = page.evaluate(GAPS)
    q.check(gaps[0] == (0 if name == "telefon" else -40) and all(g >= 16 for g in gaps[1:]), f"{name}: odstępy między sekcjami {gaps}")
    _shot(page, q, name, "utwor-domyslny")


def _change(page, q, name):
    _settings(page, q)
    expect(q.tid(page, "track-order-form")).to_be_visible()
    q.check(page.evaluate(ROWS) == DEFAULT and q.tid(page, "track-order-reset").is_disabled() and q.tid(page, "track-order-unsaved").inner_text() == "", f"{name}: ustawienia zaczynają od domyślnej kolejności")
    handle = q.tid(q.tid(page, "track-row-comments"), "row-handle"); handle.focus()
    for _ in DEFAULT:
        handle.press("ArrowUp")
    rows = page.evaluate(ROWS)
    q.check(rows[0] == "comments" and handle.evaluate("e => e === document.activeElement") and "niezapisane" in q.tid(page, "track-order-unsaved").inner_text(), f"{name}: strzałki przenoszą sekcję na górę i widać niezapisaną zmianę")
    a, b = q.tid(q.tid(page, "track-row-similar"), "row-handle"), q.tid(page, "track-row-versions")
    b.evaluate("e => e.scrollIntoView({block: 'center'})"); page.wait_for_timeout(200)
    s, t = a.bounding_box(), b.bounding_box()
    page.mouse.move(s["x"] + s["width"] / 2, s["y"] + s["height"] / 2); page.mouse.down()
    page.mouse.move(s["x"] + s["width"] / 2, t["y"] + 5, steps=8); page.mouse.up()
    rows = page.evaluate(ROWS)
    q.check(rows.index("similar") < rows.index("versions"), f"{name}: przeciąganie zmienia kolejność {rows}")
    q.tid(page, "track-order-save").click(); expect(q.tid(page, "toast").last).to_contain_text("Zapisano kolejność")
    q.check(q.tid(page, "track-order-unsaved").inner_text() == "" and q.tid(page, "track-order-save").evaluate("e => e === document.activeElement"), f"{name}: po zapisie nic nie czeka, fokus na przycisku")
    _look(page, q, name, "utwor-ustawienia", full=False)
    q.tid(page, "settings-track-page").screenshot(path=q.OUT / f"home-{name}-utwor-karta.png")
    got = _track(page, q)
    q.check(got[0] == "comments" and got == [x for x in rows if x in got], f"{name}: strona utworu ma nową kolejność {got}")
    gaps = page.evaluate(GAPS)
    q.check(all(g >= 16 for g in gaps), f"{name}: po zmianie sekcje na siebie nie wchodzą {gaps}")
    q.check(q.overflow(page) <= 1, f"{name}: strona utworu bez przewijania w bok")
    _shot(page, q, name, "utwor-zmieniony")


def _others(page, q, name):
    _as(page, q, OLA, "#/")
    got = _track(page, q)
    q.check(got[0] == "comments" and "lyrics" not in got and "content" not in got, f"{name}: klient widzi tę samą kolejność, bez sekcji administratora {got}")


def _reset(page, q, name):
    q.mock_as(page, "admin")
    _settings(page, q)
    q.tid(page, "track-order-reset").click()
    q.check(page.evaluate(ROWS) == DEFAULT and "niezapisane" in q.tid(page, "track-order-unsaved").inner_text(), f"{name}: domyślna kolejność czeka na zapis")
    q.tid(page, "track-order-save").click(); expect(q.tid(page, "track-order-unsaved")).to_have_text("")
    q.check(_track(page, q)[0] == "listen", f"{name}: po zapisie wraca domyślny układ")


def _errors(page, q, name):
    _settings(page, q, "&fail=api/settings/track-page")
    card = q.tid(page, "settings-track-page")
    q.check(card.get_by_role("alert").count() == 1 and q.tid(page, "home-form").is_visible(), f"{name}: błąd wczytania widać w karcie, a reszta ustawień działa")
