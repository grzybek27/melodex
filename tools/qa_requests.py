"""Zgłoszenia brakujących utworów na atrapie: gość, zwykłe konto i administrator."""
from playwright.sync_api import expect

NONE = "/?mock=1#/?q=P%C3%B3%C5%82nocny+Peron+-+Latarnie"
CALL = """async ([method, path, body]) => { const { mockFetch } = await import(new URL('mock.js', document.querySelector('script[type=module]').src).href);
    const r = await mockFetch(path, { method, body: body && JSON.stringify(body) }); if (!r.ok) throw new Error(path + r.status); }"""


LINK = lambda last, first="A": f"https://open.spotify.com/track/{first}{'b' * 20}{last}"  # noqa: E731
LIST = lambda last: LINK(last).replace("track", "playlist")  # noqa: E731


def requests(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    for step in (_guest, _user, _admin):
        step(page, q, name)
    ctx.close()


def _look(page, q, name, what, shot):
    q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {what}: bez poziomego przewijania, przyciski mają nazwy {q.unnamed(page)}")
    if name == "telefon":
        small = page.evaluate("""() => [...document.querySelectorAll('.request button, .request select, .request summary, .request-hint a, .request-hint button, [data-testid=request-dialog] form button')]
            .filter(e => e.getClientRects().length && e.getBoundingClientRect().height < 40).map(e => e.dataset.testid || e.textContent)""")
        q.check(not small, f"telefon: {what}: pola dotyku {small}")
    page.screenshot(path=q.OUT / f"req-{name}-{shot}.png", full_page=False)


def _guest(page, q, name):
    q.go(page, NONE, 700)
    q.check(q.tid(page, "request-login").count() == 1 and q.tid(page, "request-open").count() == 0, f"{name}: gość dostaje zachętę do logowania, nie formularz")
    _look(page, q, name, "puste wyniki gościa", "1-gosc")
    q.tid(page, "request-login").click()
    expect(q.tid(page, "login-form")).to_be_visible()
    q.check("next=" in page.url and "Latarnie" in page.url, f"{name}: po zalogowaniu wraca do wyszukiwania")


def _user(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.mock_as(page, "full")
    q.go(page, "/?mock=1#/?q=a", 700)
    q.check(tid("product-card").count() > 0 and tid("request-hint").is_visible(), f"{name}: zgłoszenie jest też pod wynikami")
    q.go(page, NONE, 700)
    tid("request-open").click()
    q.check(tid("request-title").input_value() == "Latarnie" and tid("request-artist").input_value() == "Północny Peron", f"{name}: fraza rozdzielona na wykonawcę i tytuł")
    expect(tid("request-same").first).to_be_visible()
    q.check("Już na to czekasz" in tid("request-same").first.inner_text() and tid("request-vote").count() == 1, f"{name}: podobne zgłoszenia z głosem")
    q.check("Nie możemy obiecać" in tid("request-dialog").inner_text(), f"{name}: okno nie obiecuje utworu")
    _look(page, q, name, "okno zgłoszenia", "2-okno")
    tid("request-vote").click()
    expect(tid("request-dialog")).to_have_count(0)
    tid("request-open").click()
    tid("request-title").fill(""); tid("request-send").click()
    expect(tid("request-title-error")).to_have_text("Wpisz tytuł utworu.")
    link, info = tid("request-spotify-url"), tid("request-spotify-url-info")
    for bad, why in ((LINK("X"), "nie ma takiego utworu"), (LINK("A").replace("track", "album"), "link do albumu"), ("https://zly.example/track/1", "nie jest link do Spotify")):
        link.fill(bad); expect(tid("request-spotify-url-error")).to_contain_text(why)
    link.fill(LINK("U")); expect(info).to_contain_text("sprawdzimy go później")
    link.fill(LINK("A", "L")); expect(info).to_have_text("Link działa: „Latarnie”.")
    q.check(tid("request-title").input_value() == "Latarnie", f"{name}: tytuł z linku trafia do pustego pola")
    tid("request-title").fill("Zupełnie nowy <b>tytuł</b>"); expect(info).to_contain_text("Uwaga: link prowadzi do „Latarnie”")
    _look(page, q, name, "sprawdzony link", "2-link"); link.scroll_into_view_if_needed(); page.screenshot(path=q.OUT / f"req-{name}-2-link-pole.png")
    link.fill(LINK("X")); tid("request-send").click(); expect(tid("request-spotify-url-error")).to_contain_text("nie ma takiego utworu")
    link.fill(LIST("X")); expect(tid("request-spotify-url-error")).to_contain_text("nie jest prywatna")
    link.fill(LIST("A")); expect(info).to_have_text("Playlista: „Letnie wieczory”.")
    q.check(not tid("request-title").is_visible() and not tid("request-artist").is_visible() and tid("request-same").count() == 0, f"{name}: przy playliście tytuł i wykonawca znikają")
    _look(page, q, name, "link do playlisty", "2-playlista")
    link.fill(""); q.check(tid("request-title").is_visible() and "Zupełnie nowy" in tid("request-title").input_value(), f"{name}: bez linku pola wracają z wpisaną treścią")
    q.check(tid("request-dialog").is_visible(), f"{name}: zgłoszenia ze złym linkiem nie da się wysłać")
    link.fill(LINK("A")); expect(info).to_contain_text("Zupełnie inny utwór")
    tid("request-note").fill("rok 1998"); tid("request-send").click()
    expect(tid("request-dialog")).to_have_count(0)
    # Tytuł, który jest w katalogu, podpowiada istniejący utwór.
    q.go(page, "/?mock=1#/t/5", 600)
    title = page.locator("h1").inner_text().split("\n")[0]
    q.go(page, "/?mock=1#/me/zgloszenia", 600)
    rows = tid("my-request")
    q.check(rows.count() == 5 and "<b>tytuł</b>" in rows.first.inner_text() and "rok 1998" in rows.first.inner_text(), f"{name}: moje zgłoszenia: {rows.count()}, treść jako tekst")
    a = tid("request-spotify").locator("a")
    q.check(a.get_attribute("href") == LINK("A") and a.get_attribute("target") == "_blank" and "noopener" in a.get_attribute("rel") and "Inny tytuł" in tid("request-spotify").inner_text(), f"{name}: link do Spotify w moich zgłoszeniach, z uwagą o innym tytule")
    q.check(tid("request-listen").count() == 1 and tid("request-reply").count() == 1, f"{name}: dodany utwór ma link, odpowiedź administratora jest widoczna")
    _look(page, q, name, "moje zgłoszenia", "3-moje")
    tid("request-new").first.click(); tid("request-title").fill(title)
    expect(tid("request-track").first).to_be_visible()
    q.check(title in tid("request-hints").inner_text(), f"{name}: podpowiada „{title}” z katalogu")
    page.keyboard.press("Escape")
    tid("request-withdraw").first.click(); tid("confirm-yes").click()
    expect(rows).to_have_count(4)
    tid("request-new").first.click(); tid("request-spotify-url").fill(LIST("A")); expect(tid("request-spotify-url-info")).to_contain_text("Letnie wieczory")
    tid("request-send").click(); expect(tid("request-dialog")).to_have_count(0); expect(rows).to_have_count(5)
    q.check(tid("request-playlist").count() == 1 and "Letnie wieczory" in rows.first.inner_text() and "Inny tytuł" not in rows.first.inner_text(), f"{name}: zgłoszona playlista ma nazwę i znaczek")
    page.screenshot(path=q.OUT / f"req-{name}-3-playlista.png")
    tid("request-withdraw").first.click(); tid("confirm-yes").click(); expect(rows).to_have_count(4)
    if name == "telefon":
        for w in (390, 380, 360, 320):
            page.set_viewport_size({"width": w, "height": 844}); page.wait_for_timeout(150)
            hit = page.evaluate("() => { const r = [...document.querySelectorAll('.tab span:last-child')].map(e => { const x = document.createRange(); x.selectNodeContents(e); return x.getBoundingClientRect(); }); return r.some((b, i) => (i && Math.abs(b.top - r[i - 1].top) < 20 && b.left < r[i - 1].right) || b.right > innerWidth); }")
            q.check(not hit and q.overflow(page) <= 1, f"telefon: {w}px: zakładki mieszczą się i nie nachodzą")
            page.screenshot(path=q.OUT / f"req-telefon-3-{w}.png")
        page.set_viewport_size({"width": 390, "height": 844})


def _admin(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate(CALL, ["POST", "/api/auth/login", {"email": "admin@example.com", "password": "admin"}])
    q.go(page, "/?mock=1#/settings/zgloszenia", 300); page.reload(wait_until="networkidle"); page.wait_for_timeout(500)
    rows = tid("request")
    q.check("Północny Peron" in tid("wanted-artist").first.inner_text() and "2 osoby czekają" in tid("wanted-artists").inner_text(), f"{name}: popyt na wykonawcę liczony w osobach")
    q.check(rows.count() == 5 and "2" in rows.first.locator(".request-votes").inner_text(), f"{name}: lista od największej liczby głosów")
    _look(page, q, name, "lista administratora", "4-admin")
    rows.first.scroll_into_view_if_needed(); page.screenshot(path=q.OUT / f"req-{name}-5-lista.png")
    tid("requests-search").fill("na żywo"); expect(rows).to_have_count(1)
    tid("request-merge").click(); expect(tid("pick-item")).to_have_count(2)
    page.screenshot(path=q.OUT / f"req-{name}-6-polacz.png")
    tid("pick-item").filter(has_text="Latarnie").click(); expect(tid("pick-dialog")).to_have_count(0)
    expect(rows).to_have_count(0)
    tid("requests-search").fill("latarnie"); expect(rows).to_have_count(1)
    tid("request-state").select_option("talks"); expect(tid("request-status")).to_have_text("W rozmowach")
    tid("request-edit-open").click(); tid("edit-reply").fill("Pytamy zespół."); tid("edit-spotify").fill(LINK("X")); tid("edit-save").click()
    expect(tid("edit-spotify-error")).to_contain_text("nie ma takiego utworu")
    tid("edit-spotify").fill(LINK("A", "L")); expect(tid("edit-spotify-info")).to_contain_text("Link działa"); tid("edit-save").click()
    expect(rows.first).to_contain_text("Pytamy zespół."); expect(tid("request-spotify")).to_have_text("Spotify: Latarnie")
    _look(page, q, name, "link u administratora", "7-link")
    tid("request-state").select_option("added"); expect(tid("pick-dialog")).to_be_visible()
    page.keyboard.press("Escape")
    q.check(tid("request-state").input_value() == "talks", f"{name}: rezygnacja z wyboru utworu nie zmienia statusu")
    tid("request-state").select_option("added"); tid("pick-search").fill("a"); tid("pick-item").first.click()
    expect(tid("request-status")).to_have_text("Dodane")
    q.check("Utwór:" in rows.first.inner_text(), f"{name}: dodane wskazuje utwór z katalogu")
    page.evaluate(CALL, ["POST", "/api/requests", {"spotify": LIST("B")}])
    tid("requests-search").fill("letnie"); expect(rows).to_have_count(1)
    q.check(tid("request-playlist").count() == 1 and tid("request-candidate").count() == 0, f"{name}: playlista na liście obsługi")
    tid("request-state").select_option("added"); expect(tid("request-status")).to_have_text("Dodane")
    q.check(tid("pick-dialog").count() == 0, f"{name}: playlista „dodana” nie pyta o utwór")
    tid("requests-search").fill(""); tid("requests-filter").select_option("rejected"); expect(rows).to_have_count(1); expect(rows.first).to_contain_text("Orkiestra Miejska")
    tid("request-delete").click(); tid("confirm-yes").click(); expect(rows).to_have_count(0)
    sw = tid("request-links"); sw.uncheck(); expect(sw).to_be_enabled()
    q.go(page, NONE, 700); tid("request-open").click()
    q.check(tid("request-spotify-url").count() == 0 and tid("request-title").is_visible(), f"{name}: po wyłączeniu linków pole znika, zgłaszanie zostaje")
    page.keyboard.press("Escape"); q.go(page, "/?mock=1#/settings/zgloszenia", 500); tid("request-links").check(); expect(tid("request-links")).to_be_enabled()
    box = tid("requests-enabled"); box.uncheck(); expect(box).to_be_enabled()
    q.go(page, NONE, 700)
    q.check(tid("request-open").count() == 0 and tid("empty-state").count() == 1, f"{name}: po wyłączeniu przycisk znika")
    q.go(page, "/?mock=1#/settings/zgloszenia", 500)
    tid("requests-enabled").check(); expect(tid("requests-enabled")).to_be_enabled()
