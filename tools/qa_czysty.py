"""Bez niepożądanych treści na atrapie: wspólny wybór rodzajów, odsłuch bez pobierania, przełącznik, odmowa z „Odtwórz mimo to”, przygotowanie, pobieranie, mikser, miejsca administratora, ustawienie konta i włączniki."""
from playwright.sync_api import expect

from qa_edits import CALL

MODULE = "await import(performance.getEntriesByType('resource').find(e => e.name.includes('/js/%s.js')).name)"
PLAYER = f"""async () => {{ const {{ player: p }} = {MODULE % 'player'};
    return {{ t: p.time, playing: p.playing, preparing: p.preparing, key: p.current?._key || String(p.current?.id ?? ''), demo: p.demo, src: p.audio.currentSrc, plays: window.qaPlays }} }}"""
# Gra od podanej sekundy; syntetyczny dźwięk ma tylko kilkadziesiąt sekund i w dłuższym teście się kończy.
SEEK = f"async (sec) => {{ const {{ player: p }} = {MODULE % 'player'}; if (!p.active) await p.toggle(); p.seek(sec); }}"
SEEK_ONLY = f"const {{ player: p }} = {MODULE % 'player'}; p.seek(sec);"
# Chwila w całym utworze (miejsce wyciszenia, linijka tekstu), także na stronie przełączonej na „Demo”.
WHOLE = f"async ([t, at]) => {{ const {{ player: p }} = {MODULE % 'player'}; p.playTrack(t, at, {{ anyway: false, whole: true }}); }}"
START = f"async (t) => {{ const {{ player: p }} = {MODULE % 'player'}; p.playTrack(t); }}"
LOGOUT = f"async () => {{ const {{ session }} = {MODULE % 'session'}; await session.logout(); }}"
SESSION = f"async () => {{ const {{ session }} = {MODULE % 'session'}; await session.load(); }}"
# Zamienia odpowiedź serwera: `code` dostaje poprzednią funkcję (old) i licznik wywołań (n).
FAKE = f"async ([name, code]) => {{ const {{ api }} = {MODULE % 'api'}; window.qaReal ??= {{}}; const old = window.qaReal[name] ??= api[name]; let n = 0; const run = eval(code); api[name] = (...a) => run(old, ++n, ...a); }}"
REAL = f"async (name) => {{ const {{ api }} = {MODULE % 'api'}; api[name] = window.qaReal[name]; }}"
SLOW = "async (old, n, ...a) => { await new Promise((r) => { setTimeout(r, 900); }); return old(...a); }"
# Ktoś przewija (także z tekstu albo z klawiatury), gdy wersja się przygotowuje, a potem wstrzymuje.
HURRY = f"async (sec) => {{ const {{ player: p }} = {MODULE % 'player'}; p.seek(sec); p.resume(); p.pause(); }}"
# Kontener separacji wstrzymano albo nie ma w nim miejsca: zlecenie czeka i mówi dlaczego.
HELD = "async (old, n, ...a) => ({ ...await old(...a), status: 'queued', step: 'stems', progress: 0, queue_position: 1, url: null, message: 'Kolejka kontenera separacji jest wstrzymana.' })"
# Plik nie powstał przy poprzednim odsłuchu, a kontener dawno już działa. ▶ robi go jeszcze raz i trwa to kilka sekund.
OLD_ERROR = """async (old, n, ...a) => ({ ...await old(...a), ...(n > 8 ? {} : { url: null, download_url: null, missing: [], can_order: true,
  ...(n < 3 ? { status: 'error', message: 'Nie udało się przetworzyć utworu' } : { status: 'processing', step: 'mix', progress: 0.4, message: null }) }) })"""
# Tagi zaniżają długość: plik gra o minutę dłużej, niż mówi katalog.
LONGER = "async (old, n, ...a) => { const x = await old(...a); return { ...x, length: x.length + 60 }; }"
FAILS = "async (old, n, ...a) => { await new Promise((r) => { setTimeout(r, 1500); }); return { ...await old(...a), status: 'error', url: null, message: 'Nie udało się przygotować pliku.' }; }"
NO_URL = "async (old, n, ...a) => ({ ...await old(...a), url: null, download_url: null })"
BUSY = "(old, n, ...a) => { if (n === 1) throw Object.assign(new Error('Serwer przetwarza już inne utwory. Spróbuj za chwilę.'), { status: 429 }); return old(...a); }"
BROKEN = "(old, n, ...a) => { if (n === 2 || n === 3) throw Object.assign(new Error('Błąd serwera (502)'), { status: 502 }); return old(...a); }"
THEME = "t => { document.documentElement.dataset.theme = t; document.dispatchEvent(new Event('melodex:theme')); }"   # zdarzenie: wykres dźwięku rysuje się w nowych kolorach

KINDS = ("vulgar", "sex", "violence", "drugs", "alcohol", "hate", "selfharm")


def czysty(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    tid = lambda t: q.tid(page, t)  # noqa: E731
    call = lambda method, url, body=None: page.evaluate(CALL, [method, url, body])  # noqa: E731

    def go(url, more=True):
        """`more`: od razu rozwija „Dokładniejsze ustawienia”."""
        q.go(page, f"/?mock=1#{url}", 700)
        if more:
            page.evaluate("document.querySelector('[data-testid=clean-more]')?.setAttribute('open', '')")

    state = lambda: page.evaluate(PLAYER)  # noqa: E731
    fake = lambda what, code: page.evaluate(FAKE, [what, code])  # noqa: E731
    real = lambda what: page.evaluate(REAL, what)  # noqa: E731
    seek = lambda sec: page.evaluate(SEEK, sec)  # noqa: E731
    toast = lambda: page.locator("#toasts .toast").last  # noqa: E731
    label = lambda: tid("clean-play").inner_text().strip()  # noqa: E731
    muted = lambda: "/mixes/" in state()["src"]  # noqa: E731
    switch, always, status = tid("clean-switch"), tid("clean-always"), tid("clean-status")

    def check(ok, what):
        q.check(ok, f"{name}: {what}")

    def look(what, shot, el=None):
        check(q.overflow(page) <= 1 and not q.unnamed(page), f"{what}: bez poziomego przewijania, kontrolki mają nazwy {q.unnamed(page)[:3]}")
        for theme in ("dark", "light"):
            page.evaluate(THEME, theme); page.wait_for_timeout(250)
            if el:
                el.scroll_into_view_if_needed()
            page.screenshot(path=q.OUT / f"czysty-{name}-{shot}-{theme}.png")
        page.evaluate(THEME, "dark")

    def only(*kinds):
        for k in KINDS:
            tid(f"clean-kind-{k}").set_checked(k in kinds)

    def one(query):
        return call("GET", f"/api/tracks?limit=1&q=tre%C5%9B%C4%87:{query}")["items"][0]

    # gość: demo
    go("/")
    rude, quiet, unknown = one("wulgaryzmy%20tre%C5%9B%C4%87:przemoc"), one("czysta"), one("niesprawdzona")
    go(f"/t/{unknown['id']}")
    check(not switch.is_checked() and tid("clean-play").is_enabled() and tid("clean-download").count() == 0 and tid("clean-places-box").count() == 0, "gość ma przełącznik i „Posłuchaj”, bez pobierania i bez listy miejsc")
    switch.check(); expect(status).to_contain_text("Nie wiemy, co jest w tekście")
    tid("product-play").click(); expect(toast()).to_contain_text("Nie wiemy, co jest w tekście")
    check(not state()["playing"], "niesprawdzony utwór nie gra po cichu")
    look("odmowa z powodem", "1-odmowa", tid("clean-panel"))
    go("/"); expect(page.locator("#toasts .toast")).to_have_count(0)
    check(True, "„Odtwórz mimo to” znika po wyjściu ze strony")
    go(f"/t/{unknown['id']}"); check(not switch.is_checked(), "wybór na stronie utworu znika po wyjściu z niej")
    tid("clean-play").click(); expect(toast()).to_contain_text("Nie wiemy, co jest w tekście")
    toast().get_by_role("button", name="Odtwórz mimo to").click(); page.wait_for_timeout(2200)
    s = state(); check(s["playing"] and s["demo"] and "clean=" not in s["src"], "„Odtwórz mimo to” gra demo")
    tid("product-play").click(); page.wait_for_timeout(300); tid("product-play").click(); page.wait_for_timeout(500)
    check(state()["playing"], "pauza nie cofa zgody na oryginał")

    go(f"/t/{rude['id']}", more=False)
    more = tid("clean-more").locator("summary").first
    check(switch.is_visible() and not tid("clean-kind-vulgar").is_visible() and not always.is_visible(), "na wierzchu jest jeden włącznik, a reszta czeka zwinięta")
    check(more.inner_text() == "Dokładniejsze ustawienia · usuwane: wszystkie rodzaje", f"zwinięte ustawienia mówią, co jest usuwane: {more.inner_text()!r}")
    look("jeden włącznik", "0-prosto", tid("clean-panel"))
    more.click(); check(all(tid(f"clean-kind-{k}").is_checked() for k in KINDS), "bez własnego wyboru zaznaczone są wszystkie rodzaje")
    only("vulgar"); check("usuwane: wulgaryzmy" in more.inner_text(), "opis zmienia się razem z wyborem"); always.check()
    check(switch.is_checked(), "„Tak samo dla wszystkich utworów” włącza też tę stronę")
    go(f"/t/{quiet['id']}")
    check(switch.is_checked() and always.is_checked(), "przeglądarka gościa pamięta wybór")
    always.uncheck(); check(switch.is_checked(), "odznaczenie „dla wszystkich” zostawia tę stronę")
    tid("product-play").click(); page.wait_for_timeout(2200)
    s = state(); check(s["playing"] and s["src"].endswith("&kinds=vulgar") and "clean=true" in s["src"], f"▶ gra to, co pokazuje przełącznik ({s['src'][-60:]})")
    expect(status).to_contain_text("coś przeoczyć")
    look("gość", "1-gosc", tid("clean-panel"))
    always.check(); switch.uncheck(); page.wait_for_timeout(900)
    s = state(); check(s["playing"] and "clean=" not in s["src"], "wyłączony przełącznik gra oryginał")
    tid("product-play").click(); go(f"/t/{rude['id']}"); go(f"/t/{quiet['id']}")
    check(switch.is_checked() and label() == "Posłuchaj", "po powrocie obowiązuje ustawienie dla wszystkich utworów")
    tid("product-play").click(); page.wait_for_timeout(900)
    s = state(); check(s["playing"] and "clean=true" in s["src"], "wstrzymany oryginał nie wznawia się pod włączonym przełącznikiem")
    fake("demoInfo", "async (old, n, ...a) => ({ ...await old(...a), present: ['vulgar', 'drugs'] })")
    tid("clean-kind-sex").check(); page.wait_for_timeout(300); go(f"/t/{rude['id']}")
    check(tid("clean-kind-sex").is_checked() and tid("clean-kind-vulgar").is_checked() and not tid("clean-kind-violence").is_checked() and not tid("clean-kind-drugs").is_checked(), "przeglądarka gościa pamięta też rodzaje i nic do nich nie dokłada")
    tid("clean-kind-sex").uncheck(); always.uncheck()
    go(f"/t/{quiet['id']}"); check(not switch.is_checked(), "wybór dla wszystkich utworów da się wyłączyć")
    check(tid("clean-panel").get_by_text("w tym utworze").nth(3).is_visible() and not tid("clean-kind-drugs").is_checked(), "rodzaj znaleziony w utworze jest opisany, a wybór się nie zmienia")
    other = call("GET", "/api/tracks?limit=3&q=tre%C5%9B%C4%87:czysta")["items"][2]
    go(f"/t/{other['id']}"); always.check(); tid("clean-play").click(); page.wait_for_timeout(1500)
    s = state(); check(s["playing"] and not tid("clean-kind-drugs").is_checked(), f"wybór zapamiętany dla wszystkich utworów nie zmienia się sam ({s['src'][-60:]})")
    page.evaluate(START, quiet); page.wait_for_timeout(1500); tid("clean-kind-drugs").check(); page.wait_for_timeout(1800)
    s = state(); check(s["key"] == str(quiet["id"]) and s["playing"] and "kinds=drugs" in s["src"], f"nowy rodzaj dla wszystkich obejmuje też inny utwór, który właśnie gra ({s['src'][-60:]})")
    tid("clean-kind-drugs").uncheck(); always.uncheck(); real("demoInfo")

    # administrator: jedno przygotowanie robi wszystko
    q.mock_as(page, "admin")
    go(f"/t/{rude['id']}")
    fake("play", "(old, n, ...a) => { window.qaPlays = n; return old(...a); }")
    expect(status).to_contain_text("nie jest jeszcze przygotowana")
    check(tid("clean-play").is_disabled() and tid("clean-download").is_disabled() and tid("clean-make").is_visible(), "przed przygotowaniem działa tylko „Przygotuj”")
    notes = tid("clean-panel").get_by_text("w tym utworze")
    check([notes.nth(i).is_visible() for i in range(notes.count())] == [True, False, True, False, False, False, False], "widać, które rodzaje są w utworze")
    only("vulgar", "violence")
    tid("product-play").click(); page.wait_for_timeout(900)
    check(state()["playing"] and not muted(), "bez przełącznika gra oryginał")
    switch.check(); expect(toast()).to_contain_text("nie jest jeszcze przygotowana")
    check(not state()["playing"], "włączenie w trakcie zatrzymuje oryginał, gdy nie ma innej wersji")
    toast().get_by_role("button", name="Odtwórz mimo to").click(); page.wait_for_timeout(700)
    check(state()["playing"] and not state()["demo"], "„Odtwórz mimo to” gra cały utwór")
    fake("orderClean", BUSY); tid("clean-make").click(); expect(status).to_contain_text("Serwer przetwarza już inne utwory")
    check(tid("clean-make").is_visible(), "po odmowie zajętego serwera można spróbować jeszcze raz")
    fake("clean", BROKEN); tid("clean-make").click()
    expect(status).to_contain_text("czasy słów"); expect(status).to_contain_text("Rozdzielam", timeout=20000)
    tid("clean-kind-violence").uncheck(); page.wait_for_timeout(900); check("Rozdzielam" in status.inner_text() and not tid("clean-make").is_visible(), "inny wybór widzi ten sam postęp"); tid("clean-kind-violence").check()
    look("postęp", "2-postep", tid("clean-panel"))
    expect(status).to_contain_text("Wyciszono", timeout=30000)
    text = status.inner_text(); real("clean"); real("orderClean")
    check(True, "postęp przetrwał chwilowe błędy serwera")
    check("Wyciszono 3 miejsca" in text and "nie udało się znaleźć" in text and "mógł coś przeoczyć" in text, f"opis z liczbą i zastrzeżeniem: {text!r}")
    kinds = page.evaluate("""async (id) => {
      const { prepareClean: p } = await import(performance.getEntriesByType('resource').find((e) => e.name.includes('/js/clean.js')).name), out = [];
      for (const key of ['#mixw', '#mix2w', '#mix-2', '#instrumental_level', '#vocals', '#nieznana', '*'])
        out.push(await p({ id, _key: id + key, mix: key.startsWith('#mix') && {} }, () => false).then((r) => (r.src ? 'wyciszona' : 'bez słów'), (e) => (e.message.includes('odmiany') ? 'odmowa' : e.message)));
      return out; }""", rude["id"])
    check(kinds == ["wyciszona"] * 3 + ["bez słów"] + ["odmowa"] * 3, f"żadna wersja utworu nie gra po cichu z wulgaryzmami: {kinds}")
    seek(5); page.wait_for_timeout(400); before, plays = state()["t"], state()["plays"]
    switch.uncheck(); page.wait_for_timeout(900); switch.check(); page.wait_for_timeout(1200)
    s = state(); check(s["playing"] and muted() and before - 0.3 <= s["t"] < before + 6, f"przełączanie zachowuje chwilę ({before:.1f} → {s['t']:.1f})")

    # odsłuch bez pobierania
    files = []
    page.on("download", lambda d: files.append(d))
    check(label() == "Wstrzymaj", "przycisk pokazuje, że gra")
    tid("clean-play").click(); page.wait_for_timeout(400)
    check(not state()["playing"] and label() == "Posłuchaj", "wstrzymanie")
    at = state()["t"]; tid("clean-play").click(); page.wait_for_timeout(500)
    check(state()["playing"] and state()["t"] >= at - 0.2, "wznowienie od tej samej chwili")
    switch.uncheck(); page.wait_for_timeout(600)
    check(state()["playing"] and not muted() and label() == "Posłuchaj", "oryginał gra, a panel dalej proponuje wersję bez treści")
    tid("clean-play").click(); expect(tid("clean-play")).to_have_text("Wstrzymaj"); page.wait_for_timeout(900)
    check(switch.is_checked() and muted(), "„Posłuchaj” włącza przełącznik")
    seek(5); tid("clean-kind-violence").uncheck(); page.wait_for_timeout(1000)
    s = state(); check(s["preparing"] and s["t"] >= 5, "nowa wersja przygotowuje się w trakcie słuchania")
    tid("clean-play").click(); s = state()
    check(not s["preparing"] and not s["playing"] and s["t"] >= 5 and label() == "Posłuchaj", f"wstrzymanie w czasie przygotowywania pamięta chwilę ({s['t']:.1f})")
    tid("product-play").click(); expect(status).to_contain_text("Wyciszono 2 miejsca", timeout=9000); page.wait_for_timeout(500)
    s = state(); check(s["playing"] and "c1/stream" in s["src"] and 5 <= s["t"] < 12, f"rodzaj odznaczony w trakcie grania: nowa wersja od tej samej chwili ({s['t']:.1f})")
    seek(5); fake("clean", SLOW); tid("clean-kind-violence").check(); page.wait_for_timeout(1000); waits = state()["preparing"]; switch.uncheck(); page.wait_for_timeout(700)
    s = state(); check(waits and s["playing"] and not muted() and s["t"] >= 5, f"dwie zmiany pod rząd nie cofają utworu ({s['t']:.1f})")
    switch.check(); page.wait_for_timeout(300); page.evaluate(HURRY, 7); page.wait_for_timeout(300)
    s = state(); check(not s["playing"] and not s["preparing"] and s["t"] == 7 and label() == "Posłuchaj", f"przewinięcie i pauza w trakcie przygotowywania: cisza i ta chwila ({s['t']:.1f})")
    switch.uncheck(); real("clean"); tid("clean-play").click(); page.wait_for_timeout(1200); s = state(); check(s["playing"] and muted() and 7 <= s["t"] < 10, f"jedno kliknięcie wznawia od wybranej chwili ({s['t']:.1f})")
    switch.uncheck(); page.wait_for_timeout(600); tid("loop-start").click(); page.wait_for_timeout(1300); tid("loop-end").click(); fake("clean", FAILS); fake("orderClean", FAILS); switch.check(); page.wait_for_timeout(300); page.evaluate("async (sec) => { " + SEEK_ONLY + " }", 12)
    expect(toast()).to_contain_text("Nie udało się przygotować pliku"); check(tid("loop-off").is_visible(), "pętla została, więc nadal da się ją wyłączyć"); tid("loop-off").click()
    toast().get_by_role("button", name="Odtwórz mimo to").click(); page.wait_for_timeout(700); s = state(); check(s["playing"] and 12 <= s["t"] < 14, f"„Odtwórz mimo to” zaczyna tam, gdzie ktoś przewinął ({s['t']:.1f})")
    real("clean"); real("orderClean"); switch.uncheck(); tid("clean-kind-violence").uncheck(); switch.check(); page.wait_for_timeout(1500); seek(5)
    switch.uncheck(); page.wait_for_timeout(500); fake("clean", HELD); switch.check(); expect(toast()).to_contain_text("jeszcze czeka. Kolejka kontenera separacji jest wstrzymana")
    tid("clean-kind-violence").check(); expect(status).to_have_text("Rozdzielam wokal i podkład: w kolejce (pozycja 1). Kolejka kontenera separacji jest wstrzymana.")
    check(not state()["playing"], "gdy praca stoi, panel i odtwarzacz mówią dlaczego"); look("wstrzymana kolejka", "3-czeka", tid("clean-panel"))
    fake("clean", OLD_ERROR); tid("clean-kind-violence").uncheck(); expect(status).to_contain_text("Nie udało się przetworzyć"); tid("product-play").click(); expect(status).to_contain_text("Przygotowuję plik: 40%")
    check(True, "panel widzi, że ▶ robi plik jeszcze raz"); expect(status).to_contain_text("Wyciszono 2 miejsca", timeout=20000); page.wait_for_timeout(900)
    s = state(); check(s["playing"] and muted(), f"po dawnym błędzie odsłuch próbuje raz jeszcze i gra ({s['src'][-45:]})"); real("clean"); seek(5)
    check(not files, "odsłuch niczego nie pobiera")
    src = state()["src"]; tid("clean-kind-vulgar").uncheck(); page.wait_for_timeout(1200)
    check(state()["playing"] and state()["src"] == src and muted(), "gdy nic nie jest zaznaczone, gra dalej ta sama wersja")
    tid("clean-play").click(); page.wait_for_timeout(200)
    expect(tid("clean-download")).to_be_disabled(); expect(tid("clean-play")).to_be_disabled()
    tid("product-play").click(); page.wait_for_timeout(900)
    check(state()["playing"] and muted() and "Zaznacz" in status.inner_text() and tid("clean-download").is_disabled(), "bez wyboru nie ma czego pobierać, a ▶ dalej gra wyciszoną wersję")
    tid("clean-kind-vulgar").check(); page.wait_for_timeout(1500)
    check(state()["plays"] == plays + 1, f"zmiany wersji nie liczą się jako nowe odsłuchy, a ▶ po zatrzymaniu liczy się raz ({plays} → {state()['plays']})")
    look("odsłuch", "3-odsluch", tid("clean-panel"))

    # pobieranie wybranych rodzajów
    expect(status).to_contain_text("Wyciszono")
    with page.expect_download(timeout=15000):
        tid("clean-download").click()
    fake("clean", SLOW); tid("clean-kind-violence").check(); page.wait_for_timeout(150)
    check(tid("clean-download").is_disabled(), "po zmianie rodzajów nie da się pobrać poprzedniego pliku")
    expect(tid("clean-download")).to_be_enabled(timeout=9000); real("clean")
    only("selfharm"); expect(status).to_contain_text("nie ma czego wyciszać")
    check(tid("clean-download").is_disabled() and tid("clean-play").is_enabled(), "nic do wyciszenia: słuchać można, pliku nie ma")
    switch.uncheck(); only("violence"); expect(status).to_contain_text("Możesz słuchać od razu")
    fake("orderClean", BUSY); tid("clean-download").click(); expect(status).to_contain_text("Serwer przetwarza")
    check(tid("clean-download").is_enabled() and tid("clean-play").is_enabled(), "błąd nie blokuje przycisków")
    with page.expect_download(timeout=20000):
        tid("clean-download").click(); page.wait_for_timeout(300); switch.check()
    check(True, "przełącznik w trakcie przygotowywania nie gubi pobrania"); real("orderClean")
    only("vulgar", "hate"); expect(tid("clean-download")).to_be_enabled()
    with page.expect_download(timeout=20000):
        tid("clean-download").click()
    check(True, "dwa rodzaje w jednym pliku")
    now = lambda: call("GET", f"/api/tracks/{rude['id']}/clean?kinds=vulgar&kinds=hate")["status"]  # noqa: E731
    call("POST", f"/api/tracks/{rude['id']}/stems", {"again": True}); page.wait_for_timeout(300); kept = now(); page.wait_for_timeout(12500); gone = now()
    with page.expect_download(timeout=20000):
        tid("clean-download").click()
    check((kept, gone, now()) == ("ready", "none", "ready"), f"po rozdzieleniu od nowa „Pobierz” na otwartej wcześniej stronie robi nowy plik ({kept}, {gone}, {now()})")
    look("wybór rodzajów", "3-pobieranie", tid("clean-download"))

    # sam wokal i podkład obok wersji bez niepożądanych treści; mikser
    switch.uncheck(); go("/"); go(f"/t/{rude['id']}")
    tid("stem-play-vocals").click(); page.wait_for_timeout(900)
    check(state()["key"].endswith("#vocals") and label() == "Posłuchaj", "gra sam wokal")
    tid("clean-play").click(); page.wait_for_timeout(2600)
    s = state(); check(s["playing"] and s["key"] == str(rude["id"]) and muted(), f"„Posłuchaj” włącza cały utwór, a nie wokal ({s['key']})")
    tid("stem-play-instrumental").click(); page.wait_for_timeout(900)
    check(state()["key"].endswith("#instrumental") and label() == "Posłuchaj", "podkład gra przy włączonym przełączniku i nie udaje wersji bez treści")
    tid("stem-play-vocals").click(); expect(toast()).to_contain_text("nie ma odmiany"); toast().get_by_role("button", name="Odtwórz mimo to").click(); page.wait_for_timeout(900)
    check(state()["key"].endswith("#vocals") and state()["playing"], "zgoda na sam wokal")
    tid("product-play").click(); page.wait_for_timeout(1200)
    check(state()["key"] == str(rude["id"]) and muted(), "zgoda na wokal nie puszcza całego utworu w oryginale")
    tid("mixer").get_by_role("button", name="Sam wokal").click()
    with page.expect_download(timeout=20000):
        tid("mix-download").click()
    expect(tid("mix-note")).to_contain_text("wyciszone: wulgaryzmy, przemoc"); expect(tid("mix-note")).to_contain_text("nie udało się umiejscowić")
    check(True, "własny miks mówi, co wyciszono i czego nie znaleziono")
    fake("mixOrder", "async () => ({ name: 'x', label: 'x', status: 'processing', progress: 0 })"); fake("mixStatus", "async () => ({ name: 'x', label: 'x', status: 'clean', progress: 0 })")
    tid("mix-download").click(); expect(tid("mix-note")).to_contain_text("przerwał"); expect(tid("mix-download")).to_contain_text("Pobierz miks")
    check(True, "mikser nie czeka bez końca na plik, który nie powstanie"); real("mixOrder"); real("mixStatus")
    tid("mixer").get_by_role("button", name="Całość").click()

    # lista miejsc
    past = f"{int(rude['duration'] + 30) // 60}:{int(rude['duration'] + 30) % 60:02d}"
    fake("cleanPlaces", LONGER); tid("clean-places-box").locator("summary").click(); expect(tid("clean-place").first).to_be_visible(); real("cleanPlaces")
    tid("clean-add").click(); tid("clean-from").fill(past); tid("clean-to").fill("0:01"); tid("clean-place-save").click(); expect(tid("clean-to-error")).to_contain_text("Koniec musi być po początku")
    check(tid("clean-from-error").inner_text() == "", f"o końcu utworu decyduje plik, a nie zaniżona długość z tagów ({past})"); tid("clean-from").press("Escape"); expect(tid("clean-form")).to_have_count(0)
    count = tid("clean-place").count()
    check(count >= 2 and tid("clean-lost").count() == 1, "miejsca z czasem i jedno bez czasu")
    tid("clean-listen").first.click(); page.wait_for_timeout(700)
    s = state(); check(s["playing"] and not muted() and 0.9 < s["t"] < 4, f"odsłuch oryginału tuż przed miejscem ({s['t']:.1f})")
    bar = lambda: float(tid("waveform").get_attribute("aria-valuenow"))  # noqa: E731
    tid("mode-demo").click(); page.wait_for_timeout(1200); demo = state()["demo"]; tid("clean-listen").first.click(); page.wait_for_timeout(700)
    s = state(); check(demo and s["playing"] and not s["demo"] and 0.9 < s["t"] < 4 and abs(bar() - s["t"]) < 1.5, f"na stronie przełączonej na „Demo” miejsca słychać w całym utworze, a pasek pokazuje tę chwilę ({s['t']:.1f}, {bar()})")
    fake("clean", NO_URL); page.evaluate(WHOLE, [rude, 6]); expect(toast()).to_contain_text("nie jest jeszcze przygotowana"); toast().get_by_role("button", name="Odtwórz mimo to").click(); page.wait_for_timeout(700)
    s = state(); check(s["playing"] and not s["demo"] and 6 <= s["t"] < 8, f"„Odtwórz mimo to” trzyma się wskazanej chwili ({s['t']:.1f})"); real("clean"); tid("mode-full").click(); page.wait_for_timeout(500)
    tid("clean-remove").first.click(); expect(tid("clean-skipped")).to_have_count(1)
    check(tid("clean-place").count() == count - 1 and not muted(), "usunięte miejsce trafia do pominiętych, a odsłuch oryginału trwa")
    expect(status).to_contain_text("Możesz słuchać od razu")
    tid("clean-restore").click(); expect(tid("clean-skipped")).to_have_count(0)
    tid("clean-place-lost").click(); tid("clean-place-save").click()
    check("Wpisz czas" in tid("clean-from-error").inner_text(), "brak czasu opisany przy polu")
    look("formularz miejsca", "4-formularz", tid("clean-form"))
    tid("clean-from").fill(past); tid("clean-to").fill("99:00"); tid("clean-place-save").click()
    check("po końcu utworu" in tid("clean-from-error").inner_text(), f"czas po końcu utworu opisany przy polu ({past})")
    tid("clean-from").fill("0:20,5"); tid("clean-to").fill("0:21"); tid("clean-place-save").click()
    expect(tid("clean-lost")).to_have_count(0)
    check(tid("clean-place").count() == count + 1 and "dodane ręcznie" in tid("clean-places").inner_text(), "podany czas przenosi treść na listę")
    tid("clean-edit").first.click(); tid("clean-to").fill("0:03,90"); tid("clean-place-save").click()
    expect(tid("clean-place").first).to_contain_text("0:03,00–0:03,90")
    if not switch.is_checked():
        switch.check()
    tid("clean-play").click(); page.wait_for_timeout(2600); seek(5); page.wait_for_timeout(300); old = state()
    tid("clean-add").click(); tid("clean-from").fill("0:09"); tid("clean-to").fill("0:10"); tid("clean-what").select_option("drugs"); tid("clean-place-save").click()
    expect(tid("clean-kind-drugs")).to_be_checked(); page.wait_for_timeout(3500); s = state()
    check(old["src"] != s["src"] and "c13/" in s["src"] and s["playing"] and s["t"] >= 5, f"po poprawce gra od razu nowy plik, także z nowym rodzajem ({s['src'][-45:]}, {s['t']:.1f})")
    small = page.evaluate("[...document.querySelectorAll('[data-testid=clean-panel] :is(button, summary, label.check-line, label.check-row)')].filter(e => e.getClientRects().length && e.getBoundingClientRect().height < 43.5).map(e => e.textContent)")
    check(not mobile or not small, f"cele dotyku ≥ 44 px {small[:4]}")
    look("lista miejsc", "5-miejsca", tid("clean-places-box"))
    page.keyboard.press("Escape")
    seek(5); old, text = state()["src"], status.inner_text(); tid("content-violence").uncheck(); tid("content-save").click(); expect(toast()).to_contain_text("Zapisano oznaczenie"); page.wait_for_timeout(3000)
    s = state(); check(s["playing"] and "c9/" in s["src"] and s["src"] != old and "Wyciszono 4" in status.inner_text() and tid("clean-place").count() == 4, f"zmienione oznaczenie od razu zmienia panel, listę i to, co gra ({text!r} → {status.inner_text()!r}, {s['src'][-45:]})")
    tid("content-auto").click(); expect(status).to_contain_text("Wyciszono 5"); page.wait_for_timeout(900)
    switch.uncheck(); page.wait_for_timeout(500); fake("clean", NO_URL); switch.check(); expect(toast()).to_contain_text("nie jest jeszcze przygotowana")
    check(not state()["playing"], "gotowa wersja bez adresu (dostęp właśnie się skończył) nie zamienia się po cichu w oryginał")
    tid("clean-kind-drugs").uncheck(); page.wait_for_timeout(700); check(tid("clean-download").is_disabled(), "bez adresu nie ma czego pobierać"); real("clean")

    # ustawienie konta
    go("/me/konto")
    box = tid("clean-default")
    check(not box.is_checked() and not tid("clean-default-kind-sex").is_visible(), "domyślnie wyłączone, rodzaje schowane")
    box.check(); expect(toast()).to_contain_text("bez niepożądanych treści"); more = tid("clean-default-more").locator("summary")
    check("wszystkie rodzaje" in more.inner_text() and not tid("clean-default-kind-sex").is_visible(), "sam włącznik wystarczy: usuwa wszystkie rodzaje, a wybór jest zwinięty"); look("konto, prosto", "6-konto-prosto", tid("clean-card"))
    more.click()
    for k in KINDS[1:]:
        tid(f"clean-default-kind-{k}").uncheck(); page.wait_for_timeout(400)
    tid("clean-default-kind-vulgar").click(); page.wait_for_timeout(400)
    check(tid("clean-default-kind-vulgar").is_checked(), "ostatniego rodzaju nie da się odznaczyć")
    tid("clean-default-kind-sex").check(); page.wait_for_timeout(500); check("usuwane: wulgaryzmy, seks" in more.inner_text(), "karta konta mówi, co jest usuwane"); look("konto", "6-konto", tid("clean-card"))
    go(f"/t/{unknown['id']}")
    check(switch.is_checked() and tid("clean-kind-sex").is_checked(), "ustawienie konta działa na stronie utworu, razem z rodzajami")
    go("/"); page.locator("[data-testid=card-play]").first.click(); page.wait_for_timeout(1500)
    check(call("GET", "/api/auth/me")["user"]["clean_kinds"] == ["vulgar", "sex"], "wybór zapisany na koncie")

    # włączniki
    go("/settings/dzwiek")
    for f in ("clean", "cleanmix"):
        tid(f"{f}-enabled").click(); page.wait_for_timeout(500)
    look("włączniki", "7-ustawienia", tid("clean-enabled"))

    def listener(**features):
        """Zwykłe konto z pełnym dostępem. Bez przeładowania strony, bo atrapa trzyma włączniki tylko w pamięci."""
        call("POST", "/api/auth/login", {"email": "admin@example.com", "password": "admin"}); call("PUT", "/api/settings/processing", {"features": features})
        call("PATCH", "/api/users/2", {"can_download": True}); call("POST", "/api/auth/login", {"email": "ola@example.com", "password": "haslo-ola"})
        go("/"); page.evaluate(SESSION); go(f"/t/{rude['id']}")

    listener()
    check(call("GET", "/api/auth/me")["user"]["role"] == "user", "zwykłe konto")
    check(tid("product-play").is_visible() and tid("clean-panel").count() == 0, "po wyłączeniu słuchacz nie widzi panelu")
    listener(cleanmix=True); only("drugs")
    expect(status).to_contain_text("Plik przygotuje się"); expect(tid("clean-download")).to_be_enabled()  # opis poprzedniego wyboru stoi do odpowiedzi serwera, a przycisk na nią czeka
    check(tid("clean-play").count() == 0 and switch.count() == 0, "samo pobieranie: panel nie obiecuje odsłuchu")
    listener(clean=True, cleanmix=False); only("drugs")
    expect(status).to_contain_text("Możesz słuchać od razu"); expect(tid("clean-play")).to_be_enabled()
    check(tid("clean-download").count() == 0, "sam odsłuch: panel nie proponuje pobierania")
    listener(clean=True, demo=False); check(tid("clean-panel").count() == 1, "pełny dostęp działa także bez dem")
    page.evaluate(LOGOUT); go("/"); page.evaluate(SESSION); go(f"/t/{rude['id']}")
    check(tid("product-title").is_visible() and tid("clean-panel").count() == 0, "gość bez dem nie dostaje panelu, w którym nic by nie usłyszał")
    ctx.close()
