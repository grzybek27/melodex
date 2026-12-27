"""Bez wybranych treści na atrapie: wspólny wybór rodzajów, odsłuch bez pobierania, przełącznik, odmowa z „Odtwórz mimo to”, przygotowanie, pobieranie, miejsca administratora, ustawienie konta i włączniki."""
from playwright.sync_api import expect

from qa_edits import CALL

PLAYER = """async () => { const { player: p } = await import(performance.getEntriesByType('resource').find(e => e.name.includes('/js/player.js')).name);
    return { t: p.time, playing: p.playing, key: p.current?._key || String(p.current?.id ?? ''), demo: p.demo, src: p.audio.currentSrc } }"""


def czysty(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    tid = lambda t: q.tid(page, t)  # noqa: E731
    call = lambda method, url, body=None: page.evaluate(CALL, [method, url, body])  # noqa: E731
    go = lambda url: q.go(page, f"/?mock=1#{url}", 700)  # noqa: E731
    state = lambda: page.evaluate(PLAYER)  # noqa: E731
    toast = lambda: page.locator("#toasts .toast").last  # noqa: E731

    def look(what, shot, el=None):
        q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {what}: bez poziomego przewijania, kontrolki mają nazwy {q.unnamed(page)[:3]}")
        for theme in ("dark", "light"):
            page.evaluate("t => { document.documentElement.dataset.theme = t }", theme); page.wait_for_timeout(250)
            if el:
                el.scroll_into_view_if_needed()
            page.screenshot(path=q.OUT / f"czysty-{name}-{shot}-{theme}.png")
        page.evaluate("document.documentElement.dataset.theme = 'dark'")

    def one(query):
        return call("GET", f"/api/tracks?limit=1&q=tre%C5%9B%C4%87:{query}")["items"][0]

    # gość: demo
    go("/")
    rude, quiet, unknown = one("wulgaryzmy%20tre%C5%9B%C4%87:przemoc"), one("czysta"), one("niesprawdzona")
    go(f"/t/{unknown['id']}")
    switch = tid("clean-switch")
    q.check(not switch.is_checked() and tid("clean-play").is_enabled() and tid("clean-download").count() == 0 and tid("clean-places-box").count() == 0, f"{name}: gość ma przełącznik i „Posłuchaj”, bez pobierania i bez listy miejsc")
    switch.check(); expect(tid("clean-status")).to_contain_text("Nie wiemy, co jest w tekście")
    tid("product-play").click(); expect(toast()).to_contain_text("Nie wiemy, co jest w tekście")
    q.check(not state()["playing"], f"{name}: niesprawdzony utwór nie gra po cichu")
    look("odmowa z powodem", "1-odmowa", tid("clean-panel"))
    toast().get_by_role("button", name="Odtwórz mimo to").click(); page.wait_for_timeout(2200)
    s = state(); q.check(s["playing"] and s["demo"], f"{name}: „Odtwórz mimo to” gra demo")
    go(f"/t/{rude['id']}")
    q.check(not tid("clean-switch").is_checked(), f"{name}: przełącznik dotyczy tylko jednej strony")
    q.check(tid("clean-kind-vulgar").is_checked() and tid("clean-kind-violence").is_checked() and not tid("clean-kind-sex").is_checked(), f"{name}: na starcie zaznaczone jest to, co jest w utworze")
    tid("clean-kind-violence").uncheck(); tid("clean-always").check()
    q.check(tid("clean-switch").is_checked(), f"{name}: „Tak samo dla wszystkich utworów” włącza też tę stronę")
    go(f"/t/{quiet['id']}")
    q.check(tid("clean-switch").is_checked() and tid("clean-always").is_checked(), f"{name}: przeglądarka gościa pamięta wybór")
    tid("product-play").click(); page.wait_for_timeout(2200)
    q.check(state()["playing"], f"{name}: sprawdzony utwór bez wulgaryzmów gra")
    expect(tid("clean-status")).to_contain_text("coś przeoczyć")
    look("gość", "1-gosc", tid("clean-panel"))
    tid("clean-kind-sex").check(); page.wait_for_timeout(300); go(f"/t/{rude['id']}")
    q.check(tid("clean-kind-sex").is_checked() and tid("clean-kind-vulgar").is_checked() and not tid("clean-kind-violence").is_checked(), f"{name}: przeglądarka gościa pamięta też rodzaje")
    tid("clean-kind-sex").uncheck(); tid("clean-always").uncheck()
    go(f"/t/{quiet['id']}"); q.check(not tid("clean-switch").is_checked(), f"{name}: wybór dla wszystkich utworów da się wyłączyć")

    # administrator: jedno przygotowanie robi wszystko
    q.mock_as(page, "admin")
    go(f"/t/{rude['id']}")
    expect(tid("clean-status")).to_contain_text("nie jest jeszcze przygotowana")
    q.check(tid("clean-play").is_disabled() and tid("clean-download").is_disabled() and tid("clean-make").is_visible(), f"{name}: przed przygotowaniem działa tylko „Przygotuj”")
    notes = tid("clean-panel").get_by_text("jest w tekście")
    q.check([notes.nth(i).is_visible() for i in range(notes.count())] == [True, False, True, False, False, False, False], f"{name}: widać, które rodzaje są w utworze")
    tid("product-play").click(); page.wait_for_timeout(900)
    q.check(state()["playing"], f"{name}: bez przełącznika gra oryginał")
    tid("clean-switch").check(); expect(toast()).to_contain_text("nie jest jeszcze przygotowana")
    q.check(not state()["playing"], f"{name}: włączenie w trakcie zatrzymuje oryginał, gdy nie ma innej wersji")
    toast().get_by_role("button", name="Odtwórz mimo to").click(); page.wait_for_timeout(700)
    q.check(state()["playing"] and not state()["demo"], f"{name}: „Odtwórz mimo to” gra cały utwór")
    tid("clean-make").click()
    expect(tid("clean-status")).to_contain_text("czasy słów"); expect(tid("clean-status")).to_contain_text("Rozdzielam", timeout=9000)
    look("postęp", "2-postep", tid("clean-panel"))
    expect(tid("clean-status")).to_contain_text("Wyciszono", timeout=30000)
    text = tid("clean-status").inner_text()
    q.check("Wyciszono 3 miejsca" in text and "nie udało się znaleźć" in text and "mógł coś przeoczyć" in text, f"{name}: opis z liczbą i zastrzeżeniem: {text!r}")
    kinds = page.evaluate("""async (id) => {
      const { prepareClean: p } = await import(performance.getEntriesByType('resource').find((e) => e.name.includes('/js/clean.js')).name), out = [];
      for (const key of ['#mixw', '#mix2w', '#mix-2', '#instrumental_level', '#vocals', '#nieznana', '*'])
        out.push(await p({ id, _key: id + key, mix: key.startsWith('#mix') && {} }, () => false).then((r) => (r.src ? 'wyciszona' : 'bez słów'), (e) => (e.message.includes('odmiany') ? 'odmowa' : e.message)));
      return out; }""", rude["id"])
    q.check(kinds == ["wyciszona"] * 3 + ["bez słów"] + ["odmowa"] * 3, f"{name}: żadna wersja utworu nie gra po cichu z wulgaryzmami: {kinds}")
    page.evaluate("async () => { const { player: p } = await import(performance.getEntriesByType('resource').find(e => e.name.includes('/js/player.js')).name); if (!p.playing) await p.playTrack(p.current); p.seek(5); }")
    page.wait_for_timeout(400); before = state()["t"]
    tid("clean-switch").uncheck(); page.wait_for_timeout(900); tid("clean-switch").check(); page.wait_for_timeout(1200)
    s = state(); q.check(s["playing"] and before - 0.3 <= s["t"] < before + 6, f"{name}: przełączanie zachowuje chwilę ({before:.1f} → {s['t']:.1f})")

    # odsłuch bez pobierania
    files = []
    page.on("download", lambda d: files.append(d))
    q.check(tid("clean-play").inner_text().strip() == "Wstrzymaj", f"{name}: przycisk pokazuje, że gra")
    tid("clean-play").click(); page.wait_for_timeout(400)
    q.check(not state()["playing"] and tid("clean-play").inner_text().strip() == "Posłuchaj", f"{name}: wstrzymanie")
    at = state()["t"]; tid("clean-play").click(); page.wait_for_timeout(500)
    q.check(state()["playing"] and state()["t"] >= at - 0.2, f"{name}: wznowienie od tej samej chwili")
    tid("clean-switch").uncheck(); page.wait_for_timeout(600)
    q.check(state()["playing"] and tid("clean-play").inner_text().strip() == "Posłuchaj", f"{name}: oryginał gra, a panel dalej proponuje wersję bez treści")
    tid("clean-play").click(); expect(tid("clean-play")).to_have_text("Wstrzymaj")
    q.check(tid("clean-switch").is_checked(), f"{name}: „Posłuchaj” włącza przełącznik")
    tid("clean-kind-violence").uncheck(); expect(tid("clean-status")).to_contain_text("Wyciszono 2 miejsca", timeout=9000); page.wait_for_timeout(500)
    q.check(state()["playing"], f"{name}: rodzaj odznaczony w trakcie grania")
    q.check(not files, f"{name}: odsłuch niczego nie pobiera")
    tid("clean-kind-vulgar").uncheck(); page.wait_for_timeout(1200)
    q.check(state()["playing"] and "/clean" not in state()["src"], f"{name}: gdy nic nie jest zaznaczone, gra dalej ta sama wersja"); tid("clean-kind-vulgar").check(); page.wait_for_timeout(1500)
    look("odsłuch", "3-odsluch", tid("clean-panel"))

    # pobieranie wybranych rodzajów
    expect(tid("clean-status")).to_contain_text("Wyciszono")
    with page.expect_download(timeout=15000):
        tid("clean-download").click()
    q.check(True, f"{name}: pobranie gotowego pliku")
    tid("clean-kind-vulgar").uncheck(); expect(tid("clean-download")).to_be_disabled(); expect(tid("clean-play")).to_be_disabled()
    q.check("Zaznacz" in tid("clean-status").inner_text(), f"{name}: bez wyboru nie ma czego słuchać ani pobierać")
    tid("clean-kind-selfharm").check(); expect(tid("clean-status")).to_contain_text("nic nie znalazł")
    q.check(tid("clean-download").is_disabled() and tid("clean-play").is_enabled(), f"{name}: nic do wyciszenia: słuchać można, pliku nie ma")
    tid("clean-switch").uncheck()
    tid("clean-kind-selfharm").uncheck(); tid("clean-kind-vulgar").check(); tid("clean-kind-hate").check(); page.wait_for_timeout(900)
    with page.expect_download(timeout=20000):
        tid("clean-download").click()
    expect(tid("clean-status")).to_contain_text("Wyciszono")
    q.check(True, f"{name}: dwa rodzaje przygotowane i pobrane jednym przyciskiem")
    look("wybór rodzajów", "3-pobieranie", tid("clean-download"))
    tid("clean-kind-hate").uncheck(); page.wait_for_timeout(500); tid("clean-switch").check()

    # lista miejsc
    tid("clean-places-box").locator("summary").click(); expect(tid("clean-place").first).to_be_visible()
    count = tid("clean-place").count()
    q.check(count >= 2 and tid("clean-lost").count() == 1, f"{name}: miejsca z czasem i jedno bez czasu")
    tid("clean-listen").first.click(); page.wait_for_timeout(700)
    q.check(state()["playing"] and 0.9 < state()["t"] < 4, f"{name}: odsłuch tuż przed miejscem ({state()['t']:.1f})")
    tid("clean-remove").first.click(); expect(tid("clean-skipped")).to_have_count(1)
    q.check(tid("clean-place").count() == count - 1, f"{name}: usunięte miejsce trafia do pominiętych")
    expect(tid("clean-status")).to_contain_text("Możesz słuchać od razu")
    tid("clean-restore").click(); expect(tid("clean-skipped")).to_have_count(0)
    tid("clean-place-lost").click(); tid("clean-place-save").click()
    q.check("Wpisz czas" in tid("clean-from-error").inner_text(), f"{name}: brak czasu opisany przy polu")
    look("formularz miejsca", "4-formularz", tid("clean-form"))
    tid("clean-from").fill("0:20,5"); tid("clean-to").fill("0:21"); tid("clean-place-save").click()
    expect(tid("clean-lost")).to_have_count(0)
    q.check(tid("clean-place").count() == count + 1 and "dodane ręcznie" in tid("clean-places").inner_text(), f"{name}: podany czas przenosi treść na listę")
    tid("clean-edit").first.click(); tid("clean-to").fill("0:03,90"); tid("clean-place-save").click()
    expect(tid("clean-place").first).to_contain_text("0:03,00–0:03,90")
    small = page.evaluate("[...document.querySelectorAll('[data-testid=clean-panel] :is(button, summary, label.check-line, label.check-row)')].filter(e => e.getClientRects().length && e.getBoundingClientRect().height < 43.5).map(e => e.textContent)")
    q.check(not mobile or not small, f"{name}: cele dotyku ≥ 44 px {small[:4]}")
    look("lista miejsc", "5-miejsca", tid("clean-places-box"))
    page.keyboard.press("Escape")

    # ustawienie konta
    go("/me/konto")
    box = tid("clean-default")
    q.check(not box.is_checked() and not tid("clean-default-kind-sex").is_visible(), f"{name}: domyślnie wyłączone, rodzaje schowane")
    box.check(); expect(toast()).to_contain_text("bez wybranych treści"); tid("clean-default-kind-sex").check(); page.wait_for_timeout(500)
    tid("clean-default-kind-sex").uncheck(); page.wait_for_timeout(400); tid("clean-default-kind-vulgar").click(); page.wait_for_timeout(400)
    q.check(tid("clean-default-kind-vulgar").is_checked(), f"{name}: ostatniego rodzaju nie da się odznaczyć")
    tid("clean-default-kind-sex").check(); page.wait_for_timeout(500); look("konto", "6-konto", tid("clean-card"))
    go(f"/t/{unknown['id']}")
    q.check(tid("clean-switch").is_checked() and tid("clean-kind-sex").is_checked(), f"{name}: ustawienie konta działa na stronie utworu, razem z rodzajami")
    go("/"); page.locator("[data-testid=card-play]").first.click(); page.wait_for_timeout(1500)
    q.check(call("GET", "/api/auth/me")["user"]["clean_kinds"] == ["vulgar", "sex"], f"{name}: wybór zapisany na koncie")

    # włączniki
    go("/settings/dzwiek")
    for f in ("clean", "cleanmix"):
        tid(f"{f}-enabled").click(); page.wait_for_timeout(500)
    look("włączniki", "7-ustawienia", tid("clean-enabled"))
    # Bez przeładowania strony, bo atrapa trzyma włączniki tylko w pamięci.
    call("PATCH", "/api/users/2", {"can_download": True}); call("POST", "/api/auth/login", {"email": "ola@example.com", "password": "haslo-ola"})
    page.evaluate("document.activeElement?.blur(); window.dispatchEvent(new Event('melodex:forbidden'))"); page.wait_for_timeout(1200)
    go(f"/t/{rude['id']}")
    q.check(call("GET", "/api/auth/me")["user"]["role"] == "user", f"{name}: zwykłe konto")
    q.check(tid("product-play").is_visible() and tid("clean-panel").count() == 0, f"{name}: po wyłączeniu słuchacz nie widzi panelu")
    ctx.close()
