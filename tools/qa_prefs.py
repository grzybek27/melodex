"""Personalizacja na atrapie: zachęta, gatunki, własny układ, kafle, strona startowa, powrót do ustawień sklepu i włączniki administratora."""
from playwright.sync_api import expect

from qa_home import ORDER
from qa_requests import CALL
from qa_theme import CONTRAST

PAGE, SET = "/?mock=1#/me/personalizacja", "/?mock=1#/settings/klienci"
OLA, ADMIN = {"email": "ola@example.com", "password": "haslo-ola"}, {"email": "admin@example.com", "password": "admin"}


def prefs(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 900)
    q.check(q.tid(page, "prefs-hint").count() == 0, f"{name}: gość nie widzi zachęty")
    _as(page, OLA)
    for step in (_hint, _choose, _everywhere, _start, _reset, _switches):
        step(page, q, name)
    ctx.close()


def _as(page, who):
    page.evaluate(CALL, ["POST", "/api/auth/login", who]); page.reload(wait_until="networkidle"); page.wait_for_timeout(700)


def _look(page, q, name, shot, full=True):
    page.mouse.move(1, 1); page.wait_for_timeout(400)
    page.screenshot(path=q.OUT / f"prefs-{name}-{shot}.png", full_page=full)
    got = page.evaluate(CONTRAST, False)
    q.check(got["n"] > 3 and not got["bad"] and q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {shot}: kontrast {got['n']} tekstów, bez przewijania w bok, kontrolki mają nazwy {got['bad'][:4]} {q.unnamed(page)[:3]}")


def _touch(page, q, name, where):
    if name == "telefon":
        small = page.evaluate("s => [...document.querySelectorAll(s)].filter(e => { const r = e.getBoundingClientRect(); return r.height && (r.height < 43.5 || r.width < 43.5); }).map(e => e.dataset.testid || e.className)", where)
        q.check(not small, f"telefon: pola dotyku co najmniej 44 px {small[:4]}")


def _hint(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    expect(tid("prefs-hint")).to_be_visible()
    _look(page, q, name, "zacheta", False)
    _touch(page, q, name, ".prefs-hint :is(a, button)")
    tid("prefs-hint-open").click(); expect(tid("prefs-form")).to_be_visible()
    q.check(page.url.endswith("#/me/personalizacja") and tid("me-tab-konto").get_attribute("aria-current") == "page" and tid("me-tab-personalizacja").count() == 0, f"{name}: zachęta prowadzi do personalizacji w zakładce „Konto”")
    q.go(page, "/?mock=1#/", 900)
    tid("prefs-hint-close").click()
    q.check(tid("prefs-hint").count() == 0 and page.evaluate("document.activeElement.id") == "main", f"{name}: zachętę można zamknąć, fokus przechodzi na treść")
    page.wait_for_timeout(500); page.reload(wait_until="networkidle"); page.wait_for_timeout(700)
    q.check(tid("prefs-hint").count() == 0, f"{name}: zamknięta zachęta nie wraca")
    q.go(page, "/?mock=1#/me/konto", 600); tid("prefs-open").click(); expect(tid("prefs-form")).to_be_visible()
    q.check(True, f"{name}: w „Koncie” jest przycisk do personalizacji")


def _choose(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, PAGE, 700)
    q.check(not tid("prefs-on-mygenres").is_checked() and tid("prefs-unsaved").inner_text() == "", f"{name}: na początku nic nie jest wybrane")
    chips = tid("prefs-genre"); a, b = chips.nth(0), chips.nth(1)
    genres = [a.inner_text().strip(), b.inner_text().strip()]
    a.click(); b.click()
    q.check(a.get_attribute("aria-pressed") == "true" and "2" in tid("prefs-genres-count").inner_text() and tid("prefs-on-mygenres").is_checked() and "niezapisane" in tid("prefs-unsaved").inner_text(),
            f"{name}: wybór gatunków od razu włącza ich półkę")
    handle = q.tid(tid("prefs-row-mygenres"), "row-handle"); handle.focus()
    for _ in range(10):
        handle.press("ArrowUp")
    tid("prefs-on-decade").uncheck(); tid("prefs-on-followed").check()
    tid("prefs-tiles").select_option("large")
    tid("prefs-save").click(); expect(tid("toast").last).to_contain_text("Zapisano")
    q.check(tid("prefs-unsaved").inner_text() == "" and tid("prefs-save").evaluate("e => e === document.activeElement"), f"{name}: po zapisie nic nie czeka, fokus na przycisku")
    _look(page, q, name, "wybor")
    page.evaluate("document.getElementById('main').scrollTop = 0"); _look(page, q, name, "gatunki", False)
    _touch(page, q, name, ".prefs :is(.chip, .btn, .row-handle, .check-row), .back-konto")
    q.go(page, "/?mock=1#/", 1000)
    got = page.evaluate(ORDER)
    q.check(got[0] == "mygenres" and "decade" not in got and "foryou" in got, f"{name}: strona główna ma mój układ {got}")
    shelf = tid("browse-mygenres")
    ids = [int(x) for x in shelf.locator("[data-track-id]").evaluate_all("e => e.map(x => x.dataset.trackId)")]
    own = page.evaluate("""async (ids) => { const { mockFetch } = await import(new URL('mock.js', document.querySelector('script[type=module]').src).href);
        return Promise.all(ids.slice(0, 4).map(async (i) => (await (await mockFetch('/api/tracks/' + i)).json()).genre)); }""", ids)
    q.check(len(ids) > 2 and set(own) == set(genres), f"{name}: na półce są na zmianę oba gatunki {own}")
    _look(page, q, name, "glowna", False)


def _everywhere(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    width = lambda: page.locator(".pgrid .product").first.bounding_box()["width"]  # noqa: E731
    q.go(page, "/?mock=1#/c/new", 900); large = width()
    q.go(page, PAGE, 700); tid("prefs-tiles").select_option("small"); tid("prefs-save").click(); expect(tid("prefs-unsaved")).to_have_text("")
    q.go(page, "/?mock=1#/c/new", 900); small = width()
    q.check(large > small * 1.4 and q.overflow(page) <= 1, f"{name}: duże kafle {large:.0f} px, małe {small:.0f} px, bez przewijania w bok")
    inside = page.evaluate("""() => [...document.querySelectorAll('.pgrid .product')].slice(0, 12).filter(c => { const r = c.getBoundingClientRect();
        return [...c.querySelectorAll('button, .cta')].some(b => { const x = b.getBoundingClientRect(); return x.width && (x.left < r.left - 1 || x.right > r.right + 1); }); }).length""")
    q.check(inside == 0, f"{name}: na małych kaflach przyciski mieszczą się w ramce")
    _look(page, q, name, "male", False)
    q.go(page, "/?mock=1#/me/dla-ciebie", 900)
    q.check("Twój gatunek:" in tid("recommended").inner_text(), f"{name}: „Dla Ciebie” mówi, że utwór jest z mojego gatunku")


def _start(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, PAGE, 700); tid("prefs-start").select_option("favorites"); tid("prefs-save").click(); expect(tid("prefs-unsaved")).to_have_text("")
    page.goto("about:blank"); page.goto(q.URL + "/?mock=1", wait_until="networkidle"); page.wait_for_timeout(700)
    q.check(page.url.endswith("#/me/ulubione") and tid("me-ulubione").is_visible(), f"{name}: goły adres sklepu otwiera wybraną stronę")
    page.goto("about:blank"); q.go(page, "/?mock=1#/", 900)
    q.check(page.url.endswith("#/") and tid("browse-mygenres").is_visible(), f"{name}: strona główna nadal jest pod swoim adresem")
    page.evaluate(CALL, ["POST", "/api/auth/logout", None]); page.goto("about:blank"); q.go(page, "/?mock=1#/login")
    q.fill_login(page, OLA["email"], OLA["password"]); page.wait_for_timeout(900)
    q.check(page.url.endswith("#/me/ulubione"), f"{name}: po zalogowaniu też otwiera się wybrana strona")


def _reset(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, PAGE, 700); tid("prefs-reset").click(); tid("confirm-yes").click(); expect(tid("toast").last).to_contain_text("jak w sklepie")
    q.check(page.locator("[data-testid=prefs-genre][aria-pressed=true]").count() == 0 and tid("prefs-tiles").input_value() == "normal" and tid("prefs-start").input_value() == "home"
            and page.evaluate("document.documentElement.dataset.tiles") is None, f"{name}: „Jak w sklepie” cofa wszystko")
    q.go(page, "/?mock=1#/", 900); got = page.evaluate(ORDER)
    q.check(got[:2] == ["featured", "new"] and "decade" in got and "mygenres" not in got and tid("prefs-hint").count() == 0, f"{name}: strona główna znowu jak w sklepie {got}")


def _switches(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate(CALL, ["PUT", "/api/me/prefs", {"sections": [{"id": "genre", "on": True}, {"id": "new", "on": True}], "tiles": "small"}])
    _as(page, ADMIN)
    q.go(page, SET, 800); expect(tid("personal-on")).to_be_enabled()
    q.check(all(tid(f"personal-{k}").is_checked() for k in ("on", "layout", "genres", "followed", "tiles", "start", "hint")), f"{name}: administrator ma osobny włącznik każdej rzeczy")
    tid("personal-tiles").uncheck(); expect(tid("personal-tiles")).to_be_enabled()
    tid("settings-personal").scroll_into_view_if_needed()
    _look(page, q, name, "ustawienia", False)
    _as(page, OLA); q.go(page, PAGE, 700)
    q.check(tid("prefs-tiles").count() == 0 and tid("prefs-start").count() == 1 and page.evaluate("document.documentElement.dataset.tiles") is None, f"{name}: wyłączona wielkość kafli znika u klienta")
    _as(page, ADMIN); q.go(page, SET, 800); expect(tid("personal-on")).to_be_enabled(); tid("personal-on").uncheck(); expect(tid("personal-on")).to_be_enabled()
    q.check(tid("personal-layout").is_disabled() and tid("personal-layout").is_checked(), f"{name}: główny włącznik blokuje resztę, ale jej nie zmienia")
    _as(page, OLA); q.go(page, "/?mock=1#/", 900)
    q.check(page.evaluate(ORDER)[0] == "featured", f"{name}: po wyłączeniu klient widzi układ sklepu")
    q.go(page, "/?mock=1#/me/konto", 600); q.check(tid("prefs-card").count() == 0, f"{name}: w „Koncie” nie ma personalizacji")
    _as(page, ADMIN); q.go(page, SET, 800); expect(tid("personal-on")).to_be_enabled(); tid("personal-on").check(); expect(tid("personal-layout")).to_be_enabled()
    _as(page, OLA); q.go(page, "/?mock=1#/", 900)
    q.check(page.evaluate(ORDER)[0] == "genre", f"{name}: po włączeniu wraca układ klienta")
