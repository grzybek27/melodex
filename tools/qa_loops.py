"""Zapisane fragmenty na atrapie: zapis pętli z tempem, powrót po odświeżeniu, zmiana, nazwa, usunięcie z „Cofnij”, włącznik."""
from playwright.sync_api import expect

from qa_ending import looks
from qa_limits import OLA, _as, _look

PANEL = "[data-testid=practice]"
MODULE = "const { player } = await import(new URL('player.js', document.querySelector('script[type=module]').src).href);"
STATE = f"async () => {{ {MODULE} return {{ id: player.current?.id, t: player.audio.currentTime, playing: player.playing, rate: player.audio.playbackRate, loop: player.loop }}; }}"
DO = f"async ([what, x]) => {{ {MODULE} await player[what](x); }}"
ACTIONS = ("save", "update", "copy", "rename", "delete")


def loops(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    _as(page, q, OLA, "#/t/5")
    q.check(q.tid(page, "loops").count() == 0, f"{name}: konto z samym demem nie ma fragmentów")
    q.mock_as(page, "full"); q.go(page, "/?mock=1#/t/5", 700)
    for step in (_save, _return, _change, _many, _delete, _switch):
        step(page, q, name)
    ctx.close()


def _toast(page, text):
    expect(page.locator(".toast").last).to_contain_text(text)
    page.locator("#toasts").evaluate("e => e.replaceChildren()")


def _shown(page, q):
    return [a for a in ACTIONS if q.tid(page, f"loops-{a}").is_visible()]


def _chips(page, q):
    return [x.replace("\n", " ") for x in q.tid(page, "loops-item").all_inner_texts()]


def _pressed(page, q):
    return [x.locator("span").first.inner_text() for x in q.tid(page, "loops-item").all() if x.get_attribute("aria-pressed") == "true"]


def _tempo(page, q, value):
    q.tid(page, "tempo").evaluate("(e, v) => { e.value = v; e.dispatchEvent(new Event('input')); }", str(value))


def _loop(page, q, start, end):
    """Zaznacza pętlę tak jak człowiek, przyciskami; miejsce ustawiamy przewinięciem."""
    page.evaluate(DO, ["seek", start]); q.tid(page, "loop-start").click()
    page.evaluate(DO, ["seek", end]); q.tid(page, "loop-end").click()


def _focused(page):
    return page.evaluate("document.activeElement.dataset.testid")


def _save(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.check(tid("loops").is_hidden(), f"{name}: bez pętli i zapisanych fragmentów nic nie zajmuje miejsca")
    tid("product-play").click(); page.wait_for_timeout(600)
    _tempo(page, q, 80); _loop(page, q, 4, 6)
    q.check(_shown(page, q) == ["save"], f"{name}: po zaznaczeniu pętli można ją zapisać {_shown(page, q)}")
    tid("loops-save").click()
    q.check(_focused(page) == "loops-name" and tid("loops-name").input_value() == "Fragment 1", f"{name}: pole z gotową nazwą dostaje fokus")
    _look(page, q, name, "zapis fragmentu", "fragmenty-1", PANEL)
    page.keyboard.press("Escape")
    q.check(tid("loops-form").is_hidden() and _focused(page) == "loops-save", f"{name}: Esc rezygnuje, fokus wraca na przycisk")
    tid("loops-save").click(); tid("loops-name").fill("  "); tid("loops-ok").click()
    q.check(tid("loops-form").is_visible() and tid("loops-item").count() == 0, f"{name}: pustej nazwy nie da się zapisać")
    tid("loops-name").fill("Refren"); page.keyboard.press("Enter")
    _toast(page, "Zapisano fragment „Refren”")
    s = page.evaluate(STATE)
    q.check(_chips(page, q) == ["Refren 0:04–0:06 · 80%"] and _pressed(page, q) == ["Refren"] and _focused(page) == "loops-item", f"{name}: fragment ma nazwę, czas i tempo {_chips(page, q)}")
    q.check(s["playing"] and _shown(page, q) == ["rename", "delete"], f"{name}: zapis nie przerywa grania {_shown(page, q)}")


def _return(page, q, name):
    """Po ponownym wejściu jedno kliknięcie przywraca pętlę i tempo, a utwór rusza od początku fragmentu."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.reload(wait_until="networkidle"); expect(tid("loops-item")).to_have_count(1)
    q.check(_pressed(page, q) == [] and _shown(page, q) == [], f"{name}: po odświeżeniu fragment czeka na liście")
    tid("loops-item").click(); page.wait_for_timeout(500)
    s = page.evaluate(STATE)
    q.check(s["playing"] and s["rate"] == 0.8 and 3.95 < s["t"] < 6 and abs(s["loop"]["start"] - 4) < 0.1 and tid("tempo-value").inner_text().startswith("80%"), f"{name}: gra od początku fragmentu w zapisanym tempie {s}")
    seen = []
    for _ in range(30):
        seen.append(page.evaluate(STATE)["t"]); page.wait_for_timeout(100)
    q.check(min(seen) > 3.9 and max(seen) < 6.25 and any(b < a for a, b in zip(seen, seen[1:])), f"{name}: powtarza się tylko ten fragment ({min(seen):.2f}–{max(seen):.2f})")
    page.evaluate(DO, ["pause", None]); tid("loops-item").click(); page.wait_for_timeout(300)
    s = page.evaluate(STATE); q.check(s["playing"] and s["t"] < 4.6, f"{name}: ponowne kliknięcie gra od nowa, także po pauzie {s['t']:.2f}")


def _change(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _tempo(page, q, 95)
    q.check(_shown(page, q) == ["update", "copy"] and _pressed(page, q) == ["Refren"], f"{name}: po zmianie tempa można zapisać zmiany albo nowy {_shown(page, q)}")
    _look(page, q, name, "zmieniony fragment", "fragmenty-2", PANEL)
    tid("loops-update").click(); _toast(page, "Zapisano zmiany")
    q.check(_chips(page, q) == ["Refren 0:04–0:06 · 95%"], f"{name}: fragment ma nowe tempo {_chips(page, q)}")
    tid("loops-rename").click(); q.check(tid("loops-name").input_value() == "Refren", f"{name}: zmiana nazwy zaczyna od obecnej")
    tid("loops-name").fill("Refren końcowy"); tid("loops-ok").click(); _toast(page, "Zmieniono nazwę")
    _loop(page, q, 1, 3); _tempo(page, q, 100)
    shown = _shown(page, q)
    tid("loops-copy" if "copy" in shown else "loops-save").click(); tid("loops-name").fill("Wstęp"); tid("loops-ok").click(); _toast(page, "Zapisano fragment „Wstęp”")
    q.check([c.split(" 0:")[0] for c in _chips(page, q)] == ["Wstęp", "Refren końcowy"] and "%" not in _chips(page, q)[0], f"{name}: kolejność jak w utworze, zwykłe tempo bez procentów {_chips(page, q)}")
    tid("loops-item").nth(1).click(); page.wait_for_timeout(300); s = page.evaluate(STATE)
    q.check(s["rate"] == 0.95 and 3.9 < s["t"] < 6.2 and _pressed(page, q) == ["Refren końcowy"], f"{name}: przejście z fragmentu na fragment {s}")
    tid("loop-off").click()
    q.check(_pressed(page, q) == [] and _shown(page, q) == [] and page.evaluate(STATE)["loop"] is None, f"{name}: „Wyłącz” kończy pętlę, fragmenty zostają")


def _many(page, q, name):
    """Dużo fragmentów i długa nazwa mieszczą się na stronie; inny utwór ma własne."""
    page.evaluate("""async () => { const { accounts } = await import(new URL('accounts-api.js', document.querySelector('script[type=module]').src).href);
        for (let i = 0; i < 8; i++) await accounts.addLoop(5, { name: i ? `Zwrotka ${i}` : 'Bardzo długa nazwa fragmentu, którą ktoś wpisał aż do końca', start: 8 + i, end: 9 + i, tempo: 70 }); }""")
    q.go(page, "/?mock=1#/t/6", 500); q.check(q.tid(page, "loops").is_hidden(), f"{name}: inny utwór nie pokazuje tych fragmentów")
    q.go(page, "/?mock=1#/t/5", 700); expect(q.tid(page, "loops-item")).to_have_count(10)
    _look(page, q, name, "dziesięć fragmentów", "fragmenty-3", PANEL)
    looks(page, q, name, "fragmenty", PANEL)


def _delete(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("loops-item").first.click(); page.wait_for_timeout(300)
    tid("loops-delete").click(); expect(tid("loops-item")).to_have_count(9)
    q.check(_focused(page) == "loops-item" and "Wstęp" not in " ".join(_chips(page, q)), f"{name}: usunięty, fokus na następnym")
    page.locator(".toast-action").last.click(); expect(tid("loops-item")).to_have_count(10)
    q.check(_chips(page, q)[0].startswith("Wstęp 0:01"), f"{name}: „Cofnij” przywraca na swoje miejsce")
    page.evaluate("""async () => { const { accounts } = await import(new URL('accounts-api.js', document.querySelector('script[type=module]').src).href);
        const { items } = await accounts.loops(5); for (const l of items.slice(1)) await accounts.removeLoop(5, l.id); }""")
    tid("loops-item").nth(1).click(); _tempo(page, q, 60); tid("loops-update").click(); _toast(page, "już nie ma")
    expect(tid("loops-item")).to_have_count(1); q.check(_shown(page, q) == ["save"], f"{name}: fragment usunięty na innym urządzeniu znika z listy, pętlę można zapisać od nowa {_shown(page, q)}")
    page.evaluate(DO, ["pause", None])


def _switch(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.mock_as(page, "admin"); q.go(page, "/?mock=1#/settings/dzwiek", 700)
    q.check(tid("loops-enabled").is_checked(), f"{name}: włącznik u administratora, domyślnie włączony")
