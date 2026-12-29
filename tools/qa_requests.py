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
    for step in (_guest, _user, _admin, _listen, _speaker):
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
    tid("requests-search").fill("letnie"); expect(rows.first).to_contain_text("Letnie wieczory"); expect(rows).to_have_count(1)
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


# Ramka Spotify na niby: melduje to, co prawdziwa; koniec utworu wywołuje test.
FRAME = """<!doctype html><body style="background:#222;color:#fff"><p id=t></p><script>
  const song = (i) => location.pathname + '#' + i, say = (type, payload) => parent.postMessage({ type, payload }, '*');
  let i = 0, list = location.pathname.includes('playlist'), dead = location.pathname.endsWith('E');
  const at = (position, isPaused = false) => say('playback_update', { isPaused, position, duration: 30000, playingURI: song(i) });
  const start = () => { say('playback_started', { playingURI: song(i) }); at(0); at(900); };
  window.finish = () => { at(30000); if (list && i < 2) { i++; start(); } };
  addEventListener('message', (e) => { const c = e.data.command; (window.got ||= []).push(c); if (c === 'play') { if (dead) say('error', { code: 'playback_error' }); else start(); } if (c === 'pause') at(1200, true); if (c === 'resume') at(1300); });
  document.getElementById('t').textContent = location.pathname; say('ready');
</script>"""


def _listen(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.route("https://open.spotify.com/embed/**", lambda r: r.fulfill(content_type="text/html", body=FRAME))
    q.mock_as(page, "full"); q.go(page, "/?mock=1#/", 300)
    for title, url in (("Utwór pierwszy", LINK("A")), ("Utwór drugi", LINK("E")), ("", LIST("C")), ("Utwór trzeci", LINK("D"))):
        page.evaluate(CALL, ["POST", "/api/requests", {"title": title, "spotify": url}])
    q.mock_as(page, "admin"); q.go(page, "/?mock=1#/settings/zgloszenia", 600)
    sw, title, where = tid("spotify-queue"), tid("spotify-queue-name"), tid("spotify-queue-where")
    q.check(tid("spotify-queue-frame").count() == 0 and not tid("spotify-queue-box").is_visible(), f"{name}: bez włączenia nic nie łączy się ze Spotify")
    tid("requests-sort").select_option("newest")
    finish = lambda: page.locator("iframe[data-testid=spotify-queue-frame]").element_handle().content_frame().evaluate("finish()")  # noqa: E731
    playing = lambda: page.locator("[data-testid=request][aria-current]").inner_text()  # noqa: E731
    sw.check(); expect(title).to_have_text("Utwór trzeci")
    total = int(where.inner_text().split(" z ")[1])
    q.check(where.inner_text().startswith("1 z ") and total >= 4 and "Utwór trzeci" in playing() and tid("spotify-queue-prev").is_disabled(), f"{name}: włączenie gra pierwsze zgłoszenie z listy ({where.inner_text()})")
    _look(page, q, name, "odtwarzanie zgłoszeń", "8-sluchanie"); tid("spotify-queue-box").scroll_into_view_if_needed(); page.screenshot(path=q.OUT / f"req-{name}-8-sluchanie-panel.png")
    pause = tid("spotify-queue-pause"); pause.click(); expect(pause).to_have_text("Wznów"); pause.click(); expect(pause).to_have_text("Pauza")
    finish(); expect(title).to_have_text("Letnie wieczory")
    page.wait_for_timeout(300); finish(); page.wait_for_timeout(300); finish(); page.wait_for_timeout(300)
    q.check(title.inner_text() == "Letnie wieczory", f"{name}: playlista gra w całości")
    finish(); expect(title).to_have_text("Utwór pierwszy", timeout=9000)  # „Utwór drugi” nie działa, więc sam odpada
    q.check(where.inner_text().startswith("4 z "), f"{name}: niedziałający utwór jest pomijany")
    page.evaluate(CALL, ["POST", "/api/requests", {"title": "Dopisany w trakcie", "spotify": LINK("F")}])
    page.wait_for_timeout(300); finish(); expect(title).to_have_text("Dopisany w trakcie")
    tid("spotify-queue-prev").click(); expect(title).to_have_text("Utwór pierwszy")
    q.check(page.evaluate("history.length") < 40, f"{name}: ramka nie zaśmieca historii")
    q.tid(page.locator("[data-testid=request]").filter(has_text="Utwór trzeci"), "request-play").click(); expect(title).to_have_text("Utwór trzeci")
    tid("requests-search").fill("dopisany"); page.wait_for_timeout(600); tid("spotify-queue-again").uncheck()
    tid("spotify-queue-next").click(); expect(title).to_have_text("Dopisany w trakcie")
    tid("spotify-queue-next").click(); expect(tid("spotify-queue-box")).to_be_hidden()
    q.check(not sw.is_checked() and tid("spotify-queue-frame").count() == 0, f"{name}: po ostatnim bez powtarzania odtwarzanie się kończy")
    tid("spotify-queue-again").evaluate("e => { e.checked = true; e.dispatchEvent(new Event('change')); }")
    sw.check(); expect(title).to_have_text("Dopisany w trakcie"); page.wait_for_timeout(300); finish(); page.wait_for_timeout(300)
    q.check(title.inner_text() == "Dopisany w trakcie" and where.inner_text() == "1 z 1", f"{name}: jedno zgłoszenie gra od nowa")
    sw.uncheck(); q.check(tid("spotify-queue-frame").count() == 0, f"{name}: wyłączenie od razu ucisza")
    sw.check(); expect(tid("spotify-queue-frame")).to_have_count(1); q.go(page, "/?mock=1#/", 400); q.check(tid("spotify-queue-frame").count() == 0, f"{name}: wyjście z działu kończy odtwarzanie")


def _status(page, q, name):
    """Ten sam status jest w karcie „Nagłośnienie” i przy liście zgłoszeń."""
    from qa_ending import looks  # tamten moduł pośrednio importuje ten
    tid = lambda t: q.tid(page, t)  # noqa: E731
    title, card = tid("speaker-status-title"), page.locator("[data-testid=settings-speaker]")
    expect(title).to_have_text(["Nagłośnienie połączone"] * 2); expect(tid("speaker-status-where").first).to_have_text("Biuro · Głośniki (tył serwera)")
    box = q.tid(card, "speaker-status")
    for state, text in (("unplugged", "Nie wykryto kabla"), ("elsewhere", "innym urządzeniu"), ("no_spotify", "nie działa"), ("refused", "odrzucił login"), ("offline", "Brak połączenia")):
        page.evaluate("s => sessionStorage.setItem('mock-speaker', s)", state)
        q.tid(card, "speaker-check").click(); expect(box).to_contain_text(text)
        box.screenshot(path=q.OUT / f"naglosnienie-{name}-{state}.png")
    q.check("Ostatnio odpowiedział" in box.inner_text() and q.tid(card, "speaker-status-where").is_hidden(), f"{name}: brak połączenia mówi, kiedy odtwarzacz ostatnio odpowiadał")
    _look(page, q, name, "status nagłośnienia", "9-status")
    looks(page, q, name, "naglosnienie", "[data-testid=settings-speaker] [data-testid=speaker-status]")
    page.evaluate("() => sessionStorage.removeItem('mock-speaker')"); q.tid(card, "speaker-check").click(); expect(box).to_contain_text("Gotowe do grania")
    q.check(box.get_attribute("data-kind") == "ok", f"{name}: po naprawie status wraca do normy")


def _speaker(page, q, name):
    """Nagłośnienie: gra serwer, a strona jest pilotem. Zgłoszenia z linkami dodał _listen."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/settings/zgloszenia", 600)
    tid("speaker-connect").click(); page.wait_for_timeout(300)
    q.check(page.evaluate("document.activeElement.dataset.testid") == "speaker-url", f"{name}: podpowiedź prowadzi do połączenia nagłośnienia")
    tid("speaker-save").click(); expect(tid("speaker-url-error")).to_be_visible()
    tid("speaker-url").fill("http://odtwarzacz.example:8080/"); tid("speaker-user").fill("biuro"); tid("speaker-password").fill("zle"); tid("speaker-save").click()
    expect(tid("speaker-form")).to_contain_text("odrzucił login lub hasło")
    _look(page, q, name, "połączenie nagłośnienia", "9-polaczenie")
    tid("speaker-password").fill("glosnik"); tid("speaker-save").click(); expect(tid("speaker-at")).to_contain_text("odtwarzacz.example"); _status(page, q, name)
    expect(tid("speaker-hint")).to_have_count(0)
    q.check(tid("speaker-password").input_value() == "", f"{name}: po połączeniu hasła nie widać, a podpowiedź znika")
    tid("requests-sort").select_option("newest"); page.wait_for_timeout(300)
    sw, title, where = tid("spotify-queue"), tid("spotify-queue-name"), tid("spotify-queue-where")
    q.check("przez nagłośnienie" in tid("settings-requests-list").inner_text() and not sw.is_checked(), f"{name}: przełącznik mówi, że gra nagłośnienie")
    sw.check(); expect(title).to_be_visible(); expect(tid("speaker-song")).to_contain_text("Teraz gra")
    tid("speaker-check").first.click(); expect(tid("speaker-status-title").first).to_have_text("Nagłośnienie gra")
    first = title.inner_text()
    q.check(tid("spotify-queue-frame").count() == 0 and page.locator("[data-testid=request][aria-current]").count() == 1 and where.inner_text().startswith("1 z "), f"{name}: strona sama nic nie odtwarza, a zgłoszenie jest zaznaczone")
    tid("spotify-queue-box").scroll_into_view_if_needed(); _look(page, q, name, "nagłośnienie gra", "9-naglosnienie")
    pause = tid("spotify-queue-pause"); pause.click(); expect(pause).to_have_text("Wznów"); pause.click(); expect(pause).to_have_text("Pauza")
    tid("spotify-queue-next").click(); expect(title).not_to_have_text(first)
    tid("spotify-queue-prev").click(); expect(title).to_have_text(first)
    q.tid(page.locator("[data-testid=request]").filter(has_text="Letnie wieczory").first, "request-play").click(); expect(where).to_contain_text("utwór 1 z 48 z playlisty")
    q.tid(page.locator("[data-testid=request]").filter(has_text=first).first, "request-play").click(); expect(title).to_have_text(first)
    q.go(page, "/?mock=1#/", 400); q.go(page, "/?mock=1#/settings/zgloszenia", 600)
    q.check(sw.is_checked() and title.inner_text() == first, f"{name}: po wyjściu ze strony gra dalej")
    q.tid(page.locator("[data-testid=request]").filter(has_text="Utwór pierwszy"), "request-play").click(); expect(title).to_have_text("Utwór pierwszy")
    sw.uncheck(); expect(tid("spotify-queue-box")).to_be_hidden()
    q.check(page.locator("[data-testid=request][aria-current]").count() == 0, f"{name}: wyłączenie zdejmuje zaznaczenie")
    tid("speaker-off").click(); page.get_by_role("button", name="Odłącz", exact=True).last.click(); expect(tid("speaker-hint")).to_be_visible()
    q.check(tid("speaker-url").input_value() == "", f"{name}: odłączenie usuwa dane i wraca granie w przeglądarce")
