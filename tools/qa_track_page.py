"""Układ strony utworu na atrapie: kolejność i ukrywanie sekcji z ustawień administratora, u administratora, klienta i gościa. Komputer i telefon."""
from playwright.sync_api import expect

from qa_czysty import PLAYER
from qa_edits import CALL
from qa_home import _look
from qa_limits import OLA, _as
from qa_requests import CALL as SEND

ROWS = "() => [...document.querySelectorAll('[data-testid=track-order] li')].map(e => e.dataset.id)"
# Sekcje, które coś pokazują, od góry ekranu.
SHOWN = """() => [...document.querySelectorAll('.product-page > [data-part]')].filter(e => e.getBoundingClientRect().height > 0)
    .sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top).map(e => e.dataset.part)"""
GAPS = """() => { const r = [...document.querySelectorAll('.product-page > header, .product-page > [data-part] > *')].map(e => e.getBoundingClientRect()).filter(r => r.height);
    return r.slice(1).map((x, i) => Math.round(x.top - r[i].bottom)); }"""
DEFAULT = ["listen", "demo_versions", "clean", "pitch", "arrange", "stems", "lyrics", "content", "versions", "artist", "matching", "similar", "collection", "comments"]


def track_page(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.mock_as(page, "admin")
    for step in (_default, _change, _others, _reset, _without_listening, _texts, _guest_choice, _empty, _errors):
        step(page, q, name)
    ctx.close()


def _settings(page, q, extra=""):
    q.go(page, f"/?mock=1{extra}#/settings/sklep", 900)


def _hide(page, *off):
    """Zapis z pominięciem ekranu ustawień, jako administrator."""
    page.evaluate(SEND, ["PUT", "/api/settings/track-page", {"sections": [{"id": s, "on": s not in off} for s in DEFAULT]}])


def _track(page, q, track=1):
    q.go(page, "/?mock=1#/", 200)
    q.go(page, f"/?mock=1#/t/{track}", 1800)
    expect(q.tid(page, "product-page")).to_be_visible()
    return page.evaluate(SHOWN)


def _shot(page, q, name, shot):
    page.evaluate("document.getElementById('main').scrollTop = 0"); page.wait_for_timeout(300)
    page.screenshot(path=q.OUT / f"home-{name}-{shot}.png")


def _default(page, q, name):
    got = _track(page, q)
    q.check(len(got) >= 7 and got == [x for x in DEFAULT if x in got] and got[0] == "listen", f"{name}: domyślnie strona utworu wygląda jak dotąd {got}")
    gaps = page.evaluate(GAPS)
    q.check(gaps[0] == (0 if name == "telefon" else -40) and all(g >= 16 for g in gaps[1:]), f"{name}: odstępy między sekcjami {gaps}")
    _shot(page, q, name, "utwor-domyslny")


def _change(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _settings(page, q)
    expect(tid("track-order-form")).to_be_visible()
    boxes = tid("track-order").locator("input[type=checkbox]")
    q.check(page.evaluate(ROWS) == DEFAULT and boxes.count() == len(DEFAULT) and all(boxes.nth(i).is_checked() for i in range(len(DEFAULT))) and tid("track-order-reset").is_disabled() and tid("track-order-unsaved").inner_text() == "",
            f"{name}: ustawienia zaczynają od domyślnego układu, wszystko widoczne")
    handle = q.tid(tid("track-row-comments"), "row-handle"); handle.focus()
    for _ in DEFAULT:
        handle.press("ArrowUp")
    q.check(page.evaluate(ROWS)[0] == "comments" and handle.evaluate("e => e === document.activeElement") and "niezapisane" in tid("track-order-unsaved").inner_text(), f"{name}: strzałki przenoszą sekcję na górę i widać niezapisaną zmianę")
    a, b = q.tid(tid("track-row-similar"), "row-handle"), tid("track-row-versions")
    b.evaluate("e => e.scrollIntoView({block: 'center'})"); page.wait_for_timeout(200)
    s, t = a.bounding_box(), b.bounding_box()
    page.mouse.move(s["x"] + s["width"] / 2, s["y"] + s["height"] / 2); page.mouse.down()
    page.mouse.move(s["x"] + s["width"] / 2, t["y"] + 5, steps=8); page.mouse.up()
    rows = page.evaluate(ROWS)
    q.check(rows.index("similar") < rows.index("versions"), f"{name}: przeciąganie zmienia kolejność {rows}")
    for off in ("artist", "pitch"):
        tid(f"track-show-{off}").uncheck()
    q.check(all("off" in tid(f"track-row-{off}").get_attribute("class") for off in ("artist", "pitch")) and page.evaluate(ROWS) == rows, f"{name}: ukryte sekcje są przygaszone i zostają na swoich miejscach")
    tid("track-order-save").click(); expect(tid("toast").last).to_contain_text("Zapisano układ strony utworu")
    q.check(tid("track-order-unsaved").inner_text() == "" and tid("track-order-save").evaluate("e => e === document.activeElement"), f"{name}: po zapisie nic nie czeka, fokus na przycisku")
    _look(page, q, name, "utwor-ustawienia", full=False)
    small = page.evaluate("() => [...document.querySelectorAll('[data-testid=track-order] :is(button, label), [data-testid=track-order-form] .btn')].filter(e => e.getBoundingClientRect().height < 44).length")
    q.check(name == "komputer" or not small, f"{name}: uchwyty, pola i przyciski mają co najmniej 44 px ({small})")
    tid("track-row-comments").evaluate("e => e.scrollIntoView({block: 'start'})"); page.wait_for_timeout(5500)  # komunikat o zapisie zdąży zniknąć
    page.screenshot(path=q.OUT / f"home-{name}-utwor-karta.png")
    got = _track(page, q)
    q.check(got[0] == "comments" and got == [x for x in rows if x in got], f"{name}: strona utworu ma nową kolejność {got}")
    q.check(not {"artist", "pitch"} & set(got) and page.locator("[data-part=artist], [data-part=pitch]").count() == 0 and tid("more-artist").count() == 0 and tid("pitch-panel").count() == 0, f"{name}: ukrytych sekcji nie ma, także u administratora")
    gaps = page.evaluate(GAPS)
    q.check(all(g >= 16 for g in gaps) and q.overflow(page) <= 1, f"{name}: po zmianie sekcje na siebie nie wchodzą, bez przewijania w bok {gaps}")
    _shot(page, q, name, "utwor-zmieniony")
    _settings(page, q)
    q.check(page.evaluate(ROWS) == rows and not tid("track-show-artist").is_checked() and tid("track-show-similar").is_checked(), f"{name}: po powrocie do ustawień widać zapisany układ")


def _others(page, q, name):
    _as(page, q, OLA, "#/")
    got = _track(page, q)
    q.check(got[0] == "comments" and not {"lyrics", "content", "artist", "pitch"} & set(got), f"{name}: klient widzi ten sam układ, bez ukrytych i bez sekcji administratora {got}")
    page.evaluate(SEND, ["POST", "/api/auth/logout", None]); page.reload(wait_until="networkidle")
    got = _track(page, q)
    q.check(got[0] == "comments" and "listen" in got and "artist" not in got, f"{name}: gość też {got}")


def _reset(page, q, name):
    q.mock_as(page, "admin")
    _settings(page, q)
    q.tid(page, "track-order-reset").click()
    q.check(page.evaluate(ROWS) == DEFAULT and q.tid(page, "track-show-artist").is_checked() and "niezapisane" in q.tid(page, "track-order-unsaved").inner_text(), f"{name}: domyślny układ czeka na zapis, wszystko znowu widoczne")
    q.tid(page, "track-order-save").click(); expect(q.tid(page, "track-order-unsaved")).to_have_text("")
    got = _track(page, q)
    q.check(got[0] == "listen" and "artist" in got and "pitch" in got, f"{name}: po zapisie wraca domyślny układ {got}")


def _without_listening(page, q, name):
    """Bez „Odsłuchu” utwór dalej gra przyciskiem w nagłówku."""
    _hide(page, "listen", "demo_versions")
    got = _track(page, q)
    q.check("listen" not in got and q.tid(page, "waveform").count() == 0, f"{name}: „Odsłuch” da się ukryć {got}")
    gaps = page.evaluate(GAPS)
    q.check(all(g >= 16 for g in gaps), f"{name}: następna sekcja nie wchodzi na nagłówek {gaps}")
    _shot(page, q, name, "utwor-bez-odsluchu")
    q.tid(page, "product-play").click(); page.wait_for_timeout(1500)
    s = page.evaluate(PLAYER)
    q.check(s["playing"] and not s["demo"] and s["t"] > 0, f"{name}: przycisk na górze gra cały utwór {s['t']:.1f} s")
    q.tid(page, "product-play").click(); page.wait_for_timeout(300)
    q.check(not page.evaluate(PLAYER)["playing"], f"{name}: i go zatrzymuje")


def _texts(page, q, name):
    """Podpowiedź przy karaoke nie odsyła do sekcji, której nie ma. Utwór 3 nie ma tekstu z czasami."""
    note = q.tid(page, "karaoke-missing")
    _hide(page)
    page.evaluate(SEND, ["POST", "/api/tracks/3/stems", {}])
    _track(page, q, 3); expect(note).to_be_visible(timeout=20000)
    q.check(note.inner_text().endswith("w części „Tekst piosenki”."), f"{name}: karaoke wskazuje część z tekstem: {note.inner_text()!r}")
    _hide(page, "lyrics")
    _track(page, q, 3); expect(note).to_be_visible(timeout=5000)
    q.check("teraz ukrytej" in note.inner_text() and q.tid(page, "lyrics-panel").count() == 0, f"{name}: a gdy jest ukryta, mówi o tym: {note.inner_text()!r}")


def _guest_choice(page, q, name):
    """Gość włącza odsłuch bez niepożądanych treści tylko w tej sekcji, więc po jej ukryciu dawny wybór przestaje działać."""
    _hide(page)
    unknown = page.evaluate(CALL, ["GET", "/api/tracks?limit=1&q=tre%C5%9B%C4%87:niesprawdzona", None])["items"][0]["id"]
    playing = lambda: page.evaluate(PLAYER)["playing"]  # noqa: E731
    page.evaluate(SEND, ["POST", "/api/auth/logout", None]); page.reload(wait_until="networkidle")
    _track(page, q, unknown); q.tid(page, "clean-more").locator("summary").first.click(); q.tid(page, "clean-always").check()
    q.tid(page, "product-play").click(); page.wait_for_timeout(2200)
    before = playing()
    q.mock_as(page, "admin"); _hide(page, "clean")
    page.evaluate(SEND, ["POST", "/api/auth/logout", None]); page.reload(wait_until="networkidle")
    got = _track(page, q, unknown)
    q.tid(page, "product-play").click(); page.wait_for_timeout(2200)
    q.check(not before and "clean" not in got and playing(), f"{name}: gość nie zostaje z wyborem, którego nie ma jak cofnąć (przedtem gra: {before}, po ukryciu: {playing()})")
    q.mock_as(page, "admin")


def _empty(page, q, name):
    _hide(page, *DEFAULT)
    q.check(_track(page, q) == [] and q.tid(page, "product-play").is_visible() and q.overflow(page) <= 1, f"{name}: po ukryciu wszystkiego zostaje nagłówek z przyciskami")
    _shot(page, q, name, "utwor-sam-naglowek")
    _hide(page)


def _errors(page, q, name):
    _settings(page, q, "&fail=api/settings/track-page")
    card = q.tid(page, "settings-track-page")
    q.check(card.get_by_role("alert").count() == 1 and q.tid(page, "home-form").is_visible(), f"{name}: błąd wczytania widać w karcie, a reszta ustawień działa")
