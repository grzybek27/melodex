"""Karaoke na telewizorze na atrapie: dwie strony jednej przeglądarki, jedna jest telewizorem, druga pilotem."""
from playwright.sync_api import expect

from qa_ending import looks
from qa_limits import ADMIN, OLA, _as, _look

PLAYER = "import(performance.getEntriesByType('resource').find(e => e.name.includes('/js/player.js')).name)"
SOUND = f"async () => {{ const {{ player: p }} = await {PLAYER}; return {{ t: p.time, playing: p.playing, key: p.current && p.current._key, vocals: p.levels.vocals, demo: p.demo }}; }}"
FITS = """() => [...document.querySelectorAll('.tv *')].filter((e) => !e.closest('.kar-lines') && e.getClientRects().length)
    .filter((e) => { const r = e.getBoundingClientRect(); return r.right > innerWidth + 1 || r.bottom > innerHeight + 1 || r.left < -1 || r.top < -1; }).map((e) => e.className || e.tagName)"""


def tv(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page, screen = ctx.new_page(), None
    q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    _as(page, q, ADMIN, "#/me/karaoke")
    screen = ctx.new_page(); q.attach(screen)
    screen.set_viewport_size({"width": 1920, "height": 1080})
    for step in (_pair, _sing, _key, _end, _entry, _switch):
        step(page, screen, q, name)
    ctx.close()


def _shot(screen, q, name, what):
    screen.screenshot(path=q.OUT / f"tv-{what}-{name}.png")
    q.check(not screen.evaluate(FITS) and not q.unnamed(screen), f"{name}: ekran „{what}” mieści się na telewizorze {screen.evaluate(FITS)[:3]}")


def _pair(page, screen, q, name):
    tid, on = (lambda t: q.tid(page, t)), (lambda t: q.tid(screen, t))
    expect(tid("remote-code")).to_be_visible(); q.check(tid("remote-address-url").input_value().endswith("/tv"), f"{name}: krótki adres do wpisania na telewizorze")
    _look(page, q, name, "łączenie", "tv-laczenie", "[data-testid=remote]")
    tid("remote-pair").click(); expect(tid("remote-error")).to_contain_text("6 cyfr")
    tid("remote-code").fill("000 000"); tid("remote-pair").click(); expect(tid("remote-error")).to_contain_text("Nie ma ekranu z takim kodem")
    q.go(screen, "/?mock=1#/tv", 300)
    expect(on("tv-start")).to_be_focused(); _shot(screen, q, name, "start")
    on("tv-start").press("Enter"); expect(on("tv-code")).to_be_visible(); _shot(screen, q, name, "kod")
    code = on("tv-code").inner_text().replace("\n", "").replace(" ", "")
    q.check(len(code) == 6 and code.isdigit(), f"{name}: kod z 6 cyfr")
    tid("remote-code").fill(f"{code[:3]} {code[3:]}"); tid("remote-code").press("Enter")
    expect(tid("remote-link")).to_have_text("Połączono z telewizorem"); expect(tid("remote-none")).to_be_visible()
    expect(on("tv-who")).to_contain_text("Ekranem steruje"); _shot(screen, q, name, "gotowe")


def _sing(page, screen, q, name):
    tid, on, sound = (lambda t: q.tid(page, t)), (lambda t: q.tid(screen, t)), (lambda: screen.evaluate(SOUND))
    expect(tid("remote-choose").first).to_be_visible(); every = tid("remote-choose").count()
    tid("remote-search").fill("zzzz"); expect(tid("remote-count")).to_contain_text("Nic takiego"); tid("remote-search").fill(""); expect(tid("remote-choose")).to_have_count(every)
    tid("remote-choose").nth(3).click(); expect(on("karaoke-lines")).to_be_visible(); screen.wait_for_timeout(2500)
    s = sound(); q.check(s["playing"] and s["vocals"] == 0 and "#mix" in s["key"] and not s["demo"], f"{name}: telewizor gra podkład bez wokalu {s}")
    q.check(not page.evaluate(SOUND)["playing"], f"{name}: telefon milczy")
    expect(tid("remote-state")).to_have_text("Gra na telewizorze"); q.check(tid("remote-title").inner_text() == on("tv-song").locator("b").inner_text(), f"{name}: ten sam tytuł na obu")
    expect(screen.locator(".kar-line.now")).to_have_count(1); _shot(screen, q, name, "piosenka")
    screen.locator("body").press("Space"); q.check(sound()["playing"], f"{name}: skróty sklepu nie działają na telewizorze")
    tid("remote-play").click(); screen.wait_for_timeout(1600); q.check(not sound()["playing"], f"{name}: pauza z telefonu"); expect(tid("remote-state")).to_have_text("Pauza"); expect(on("tv-note")).to_have_text("Pauza")
    at = sound()["t"]
    screen.reload(wait_until="networkidle"); on("tv-start").click(); expect(on("karaoke-lines")).to_be_visible(); screen.wait_for_timeout(1300)
    q.check(not sound()["playing"], f"{name}: po odświeżeniu telewizora pauza zostaje, bez nowego kodu")
    tid("remote-play").click(); screen.wait_for_timeout(2000); s = sound(); q.check(s["playing"] and at - 1.5 < s["t"] < at + 4, f"{name}: gra dalej od tego samego miejsca ({at:.1f} → {s['t']:.1f})")
    tid("remote-vocals").evaluate("e => { e.value = '40'; e.dispatchEvent(new Event('input')); e.dispatchEvent(new Event('change')); }")
    screen.wait_for_timeout(1600); q.check(abs(sound()["vocals"] - 0.4) < 0.01, f"{name}: głośność wokalu z telefonu")
    tid("remote-seek").evaluate("e => { e.value = '14'; e.dispatchEvent(new Event('input')); e.dispatchEvent(new Event('change')); }")
    screen.wait_for_timeout(1600); q.check(13.5 < sound()["t"] < 17.5, f"{name}: przewijanie z telefonu {sound()['t']:.1f}")
    _look(page, q, name, "pilot", "tv-pilot", "[data-testid=remote]"); looks(page, q, name, "tv-pilot", "[data-testid=remote]")
    page.screenshot(path=q.OUT / f"tv-pilot-strona-{name}.png")


def _key(page, screen, q, name):
    tid, on, sound = (lambda t: q.tid(page, t)), (lambda t: q.tid(screen, t)), (lambda: screen.evaluate(SOUND))
    tid("remote-seek").evaluate("e => { e.value = '3'; e.dispatchEvent(new Event('input')); e.dispatchEvent(new Event('change')); }"); page.wait_for_timeout(1600)
    if not sound()["playing"]:      # zrzuty trwały dłużej niż 24-sekundowy utwór atrapy
        tid("remote-play").click(); page.wait_for_timeout(1600)
    before, own = sound(), int(tid("remote-key").inner_text().split()[0])     # tonacja zapamiętana na koncie włączyła się sama
    q.check(own == 2 and before["key"].endswith("#mix2"), f"{name}: zapamiętana tonacja od razu ({own})")
    tid("remote-key-up").click(); expect(tid("remote-key")).to_contain_text("+3"); tid("remote-key-up").click(); expect(tid("remote-state")).to_contain_text("Przygotowuję tonację")
    q.check(sound()["playing"] and sound()["key"] == before["key"], f"{name}: do czasu gotowości gra stara tonacja")
    expect(on("tv-song")).to_contain_text("+4", timeout=9000); screen.wait_for_timeout(700); s = sound()
    q.check(s["key"].endswith("#mix4") and s["playing"] and s["t"] > before["t"], f"{name}: nowa tonacja gra dalej od tej samej chwili ({before['t']:.1f} → {s['t']:.1f})")


def _end(page, screen, q, name):
    tid, on, sound = (lambda t: q.tid(page, t)), (lambda t: q.tid(screen, t)), (lambda: screen.evaluate(SOUND))
    screen.evaluate(f"async () => {{ const {{ player: p }} = await {PLAYER}; p.seek(p.duration - 1); }}")
    expect(tid("remote-state")).to_have_text("Koniec utworu", timeout=9000); expect(on("tv-note")).to_contain_text("Brawo"); _shot(screen, q, name, "koniec")
    tid("remote-play").click(); screen.wait_for_timeout(2000); s = sound(); q.check(s["playing"] and s["t"] < 4, f"{name}: „Graj” po końcu zaczyna od początku {s['t']:.1f}")


def _entry(page, screen, q, name):
    tid, on = (lambda t: q.tid(page, t)), (lambda t: q.tid(screen, t))
    q.go(page, "/?mock=1#/t/5", 700)
    expect(page.locator("[data-testid=stems-order], [data-testid=karaoke-tv]").first).to_be_visible(timeout=20000)     # sekcja wczytuje się osobno
    if tid("stems-order").count():
        tid("stems-order").click()
    expect(tid("karaoke-tv")).to_be_visible(timeout=20000); title = page.locator(".product-hero h1").inner_text()
    tid("karaoke-tv").click(); expect(tid("remote-title")).to_have_text(title); expect(on("tv-song")).to_contain_text(title)
    q.check("utwor" not in page.url, f"{name}: odświeżenie pilota nie puści utworu drugi raz")
    tid("remote-end").click(); expect(tid("remote-code")).to_be_visible(); expect(on("tv-code")).to_be_visible()
    q.check(not screen.evaluate(SOUND)["playing"], f"{name}: po rozłączeniu cisza i nowy kod")
    on("tv-close").click(); expect(on("tv")).to_have_count(0); q.check(not screen.locator("#app").get_attribute("inert"), f"{name}: po zamknięciu wraca sklep")


def _switch(page, screen, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate("() => { location.hash = '#/settings/dzwiek'; }"); expect(tid("tv-enabled")).to_be_visible(); q.check(tid("tv-enabled").is_checked(), f"{name}: włącznik w ustawieniach dźwięku")
    page.evaluate("""async () => { const { mockFetch } = await import(new URL('mock.js', document.querySelector('script[type=module]').src).href);
        await mockFetch('/api/users/2', { method: 'PATCH', body: JSON.stringify({ can_download: true }) }); }""")
    _as(page, q, OLA, "#/me/ulubione")
    q.check(tid("me-tab-karaoke").count() == 0, f"{name}: bez karaoke dla klientów nie ma zakładki")
