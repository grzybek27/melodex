"""„Co pasuje do tego utworu” na atrapie: powody na kafelkach, dobór po jednej cesze, brak sekcji bez danych, poprawki administratora, liczba utworów i włącznik. Komputer i telefon."""
from playwright.sync_api import expect

from qa_czysty import LOGOUT, PLAYER, SESSION
from qa_edits import CALL
from qa_limits import ADMIN
from qa_theme import CONTRAST
from qa_track_page import GAPS, SHOWN

TILES = """() => [...document.querySelectorAll('[data-testid=matching] .product')].map(e => ({ id: Number(e.dataset.trackId), artist: e.querySelector('.pc-artist').textContent, note: e.querySelector('.pc-note').textContent }))"""
# Ile utworów ma pewną tonację i pewne tempo, policzone z tego, co pokazują ich strony. Pierwsze pytanie o tonację tylko ją zleca.
KNOWN = """async () => { const { mockFetch } = await import(new URL('mock.js', document.querySelector('script[type=module]').src).href);
    const get = async (url) => (await mockFetch(url)).json(), all = (await get('/api/tracks?limit=200')).items;
    const sure = await Promise.all(all.map(async (t) => { await get(`/api/tracks/${t.id}/key`); return (await get(`/api/tracks/${t.id}/key`)).confidence >= 0.6 && !!t.bpm?.sure; }));
    return [sure.filter(Boolean).length, all.length]; }"""
BOTH = "Mają zgodną tonację i podobne tempo, więc dobrze brzmią zaraz po tym utworze."
# Utwory atrapy: oba wyniki pewne; tonacja niepewna albo nieznana; tempo niepewne, nieznane albo jeszcze liczone; nic pewnego.
SURE, KEY_UNSURE, KEY_UNKNOWN, TEMPO_UNSURE, TEMPO_UNKNOWN, TEMPO_LATER, NOTHING = 38, 8, 3, 5, 7, 9, 20


def matching(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    for step in (_guest, _one_feature, _nothing, _full, _corrections, _settings, _switched_off):
        step(page, q, name)
    ctx.close()


def _call(page, method, url, body=None):
    return page.evaluate(CALL, [method, url, body])


def _track(page, q, track):
    """Bez przeładowania strony, bo atrapa trzyma włączniki i poprawki tylko w pamięci."""
    q.go(page, "/?mock=1#/", 150)
    q.go(page, f"/?mock=1#/t/{track}", 1500)
    expect(q.tid(page, "product-page")).to_have_attribute("data-track-id", str(track))
    return page.evaluate(TILES)


def _facts(page, track):
    """Tonacja i tempo ze strony utworu."""
    _call(page, "GET", f"/api/tracks/{track}/key")
    return _call(page, "GET", f"/api/tracks/{track}/key")["key"], _call(page, "GET", f"/api/tracks/{track}")["bpm"]["value"]


def _look(page, q, name, what, shot, root):
    """Każdy wygląd i szerokość: nic nie wystaje, tekst jest czytelny, w telefonie da się trafić palcem."""
    here = CONTRAST.replace("'body *'", f"'{root} *'")
    for width in ((390, 320) if name == "telefon" else (1440,)):
        page.set_viewport_size({"width": width, "height": 844 if name == "telefon" else 900})
        page.locator(root).evaluate("e => e.scrollIntoView({ block: 'center' })")
        for theme, high in (("dark", False), ("light", False), ("dark", True), ("light", True)):
            page.evaluate("([t, c]) => window.melodexTheme({ theme: t, contrast: c })", [theme, high]); page.wait_for_timeout(400)
            bad = page.evaluate(here, high)
            q.check(bad["n"] and not bad["bad"], f"{name}, {width}px: {what}: czytelny tekst ({theme}{', duży kontrast' if high else ''}) {bad['bad'][:3]}")
            page.screenshot(path=q.OUT / f"matching-{name}-{shot}-{width}-{theme}{'-kontrast' if high else ''}.png")
        page.evaluate("() => window.melodexTheme({ theme: 'dark', contrast: false })")
        q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}, {width}px: {what}: bez przewijania w bok, kontrolki mają nazwy {q.unnamed(page)[:3]}")
        small = page.evaluate("root => [...document.querySelectorAll(`${root} a`)].filter(e => !e.closest('.product') && e.getClientRects().length && e.getBoundingClientRect().height < 44).map(e => e.textContent)", root)
        q.check(name == "komputer" or not small, f"{name}, {width}px: {what}: odnośniki mają co najmniej 44 px {small}")
    if name == "telefon":
        page.set_viewport_size({"width": 390, "height": 844})


def _guest(page, q, name):
    q.go(page, "/?mock=1#/", 300)
    tiles = _track(page, q, SURE)
    key, tempo = _facts(page, SURE)
    q.check(q.tid(page, "matching").locator("h2").inner_text() == "Co pasuje do tego utworu" and q.tid(page, "matching-why").inner_text() == BOTH, f"{name}: gość widzi podpowiedzi i jedno zdanie, skąd się wzięły")
    wrong = []
    for x in tiles:
        k, b = _facts(page, x["id"])
        if not (x["note"].startswith("Ta sama tonacja, " if k == key else "Zgodna tonacja: ") and x["note"].endswith(f", {round(b)} BPM") and abs(b / tempo - 1) <= 0.06):
            wrong.append(x)
    q.check(len(tiles) == 5 and not wrong, f"{name}: notki zgadzają się z tonacją i tempem na stronach tych utworów {wrong or [x['note'] for x in tiles]}")
    broken = page.evaluate("[...document.querySelectorAll('[data-testid=matching] .pc-note span')].filter(e => e.getClientRects().length !== 1).map(e => e.textContent)")
    q.check(not broken, f"{name}: nazwa tonacji i liczba nie łamią się na dwie linijki {broken}")
    same = [x["note"].startswith("Ta sama") for x in tiles]
    q.check(same == sorted(same, reverse=True) and True in same and False in same, f"{name}: ta sama tonacja jest przed zgodną {same}")
    q.check(max(sum(x["artist"] == y["artist"] for y in tiles) for x in tiles) <= 2, f"{name}: najwyżej dwa utwory jednego wykonawcy")
    parts = page.evaluate(SHOWN)
    q.check(parts.index("matching") + 1 == parts.index("similar"), f"{name}: sekcja stoi tuż przed „Podobne utwory” {parts}")
    _look(page, q, name, "podpowiedzi", "1-gosc", "[data-testid=matching]")
    q.tid(page, "matching").get_by_test_id("card-play").first.click(); page.wait_for_timeout(1800)
    s = page.evaluate(PLAYER)
    q.check(s["playing"] and s["demo"] and s["key"].split("~")[0] == str(tiles[0]["id"]), f"{name}: ▶ na kafelku gra demo ({s['key']})")
    q.tid(page, "matching").get_by_test_id("card-play").first.click()
    q.tid(page, "matching").get_by_test_id("product-link").first.click()
    expect(q.tid(page, "product-page")).to_have_attribute("data-track-id", str(tiles[0]["id"]))
    expect(q.tid(page, "matching")).to_be_visible(); page.wait_for_timeout(600)
    q.check(SURE in [x["id"] for x in page.evaluate(TILES)], f"{name}: kafelek prowadzi do utworu, do którego pasuje też ten pierwszy")
    q.check(_track(page, q, SURE) == tiles, f"{name}: po powrocie kolejność jest ta sama")


def _one_feature(page, q, name):
    why = q.tid(page, "matching-why")
    for track, text, starts, bpm in (
            (KEY_UNSURE, "Nie mamy pewności co do tonacji tego utworu, więc dobieramy po tempie.", ("Podobne tempo, ", "Połowa tempa, "), True),
            (KEY_UNKNOWN, "Nie znamy jeszcze tonacji tego utworu, więc dobieramy po tempie.", ("Podobne tempo, ", "Podwójne tempo, "), True),
            (TEMPO_UNSURE, "Nie mamy pewności co do tempa tego utworu, więc dobieramy po tonacji.", ("Ta sama tonacja", "Zgodna tonacja: "), False),
            (TEMPO_UNKNOWN, "Nie znamy tempa tego utworu, więc dobieramy po tonacji.", ("Ta sama tonacja",), False)):
        notes = [x["note"] for x in _track(page, q, track)]
        q.check(why.inner_text() == text and len(notes) > 2 and all(n.startswith(starts) and n.endswith(" BPM") == bpm for n in notes), f"{name}: utwór {track}: {why.inner_text()} {notes[:4]}")
        if track == KEY_UNSURE:
            q.check([n[:3] for n in notes] == sorted((n[:3] for n in notes), key=("Pod", "Poł").index) and len(set(n[:3] for n in notes)) == 2, f"{name}: takie samo tempo przed połową")
            _look(page, q, name, "samo tempo", "2-tempo", "[data-testid=matching]")
    _track(page, q, TEMPO_LATER)
    q.check(why.inner_text() == "Nie znamy tempa tego utworu, więc dobieramy po tonacji.", f"{name}: zanim policzy się tempo, dobieramy po tonacji")
    expect(why).to_have_text(BOTH, timeout=15000)
    q.check(all(x["note"].endswith(" BPM") for x in page.evaluate(TILES)), f"{name}: gdy tempo się policzy, podpowiedzi zmieniają się same")


def _nothing(page, q, name):
    tiles = _track(page, q, NOTHING)
    gaps = page.evaluate(GAPS)
    q.check(not tiles and q.tid(page, "matching").count() == 0 and "matching" not in page.evaluate(SHOWN) and all(g >= 16 for g in gaps[1:]), f"{name}: bez pewnej tonacji i tempa nie ma sekcji ani pustego miejsca {gaps}")


def _full(page, q, name):
    q.mock_as(page, "full")
    tiles = _track(page, q, SURE)
    q.tid(page, "matching").get_by_test_id("card-play").first.click(); page.wait_for_timeout(1800)
    s = page.evaluate(PLAYER)
    q.check(len(tiles) == 5 and s["playing"] and s["demo"] and s["key"] == f"{tiles[0]['id']}~demo", f"{name}: ▶ na kafelku gra demo także z pełnym dostępem ({s['key']})")
    q.tid(page, "matching").get_by_test_id("card-play").first.click()
    _track(page, q, NOTHING)
    q.check(q.tid(page, "matching").count() == 0, f"{name}: klient nie dowiaduje się o brakujących danych")


def _corrections(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.mock_as(page, "admin")
    _track(page, q, NOTHING)
    text = tid("matching-empty").inner_text()
    q.check("ani tonacji, ani tempa" in text and "Klienci nie widzą tej części, dopóki jest pusta." in text, f"{name}: administrator widzi, czego brakuje: {text!r}")
    _look(page, q, name, "brak danych", "3-pusto", "[data-testid=matching]")
    tid("matching-prepare-link").click()
    expect(tid("settings-prepare")).to_be_visible()
    q.check(page.url.endswith("#/settings/dzwiek"), f"{name}: odnośnik prowadzi do przygotowywania na zapas")

    _track(page, q, TEMPO_UNSURE)
    tid("bpm-edit").click(); tid("bpm-input").fill("144"); tid("bpm-save").click()
    expect(tid("matching-why")).to_have_text(BOTH)
    notes = [x["note"] for x in page.evaluate(TILES)]
    q.check(all(n.endswith(" BPM") for n in notes) and page.evaluate("document.activeElement.dataset.testid") == "bpm-edit", f"{name}: poprawione tempo od razu zmienia podpowiedzi, fokus zostaje {notes}")

    _track(page, q, KEY_UNSURE)
    expect(tid("key-value")).to_have_text("Fis-dur (F♯)", timeout=10000)      # formularz podpowiada tonację dopiero po rozpoznaniu
    tid("key-edit").click(); tid("key-save").click()
    expect(tid("matching-why")).to_have_text(BOTH)
    notes = [x["note"] for x in page.evaluate(TILES)]
    q.check(notes and all(n.startswith("Zgodna tonacja: es-moll (E♭m), ") for n in notes), f"{name}: potwierdzenie rozpoznanej tonacji wystarcza {notes}")
    tid("key-edit").click(); tid("key-mode").select_option("major"); tid("key-tonic").select_option("0"); tid("key-save").click()
    expect(tid("matching").locator(".pc-note").first).to_contain_text("Ta sama tonacja, ")
    notes = [x["note"] for x in page.evaluate(TILES)]
    q.check(len(notes) > 1 and not any("es-moll" in n for n in notes), f"{name}: poprawiona tonacja też od razu zmienia podpowiedzi {notes}")

    _call(page, "PUT", "/api/tracks/1/bpm", {"value": 400})
    _track(page, q, 1)
    q.check(tid("matching-empty").inner_text().startswith("Na razie nic tu nie pasuje."), f"{name}: znane dane, ale nic nie pasuje: {tid('matching-empty').inner_text()!r}")


def _settings(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    known, total = page.evaluate(KNOWN)
    q.go(page, "/?mock=1#/settings/dzwiek", 900)
    ready, link = tid("matching-ready"), tid("matching-prepare")
    q.check(0 < known < total and f"znamy na pewno w {known} z {total} utworów" in ready.inner_text() and tid("matching-enabled").is_checked(), f"{name}: pod włącznikiem widać, ile utworów się do tego nadaje: {ready.inner_text()!r}")
    left = page.evaluate("[document.querySelector('#matching-enabled + span'), document.querySelector('[data-testid=matching-ready]')].map(e => Math.round(e.getBoundingClientRect().left))")
    q.check(left[0] == left[1] and link.evaluate("e => e.getClientRects().length") == 1, f"{name}: liczba stoi równo z opisem włącznika, a odnośnik się nie łamie {left}")
    _look(page, q, name, "włącznik", "4-ustawienia", "[data-testid=matching-ready]")
    link.click(); page.wait_for_timeout(900)
    q.check(page.evaluate("document.activeElement.dataset.testid") == "prepare-now" and page.evaluate("(() => { const r = document.activeElement.getBoundingClientRect(); return r.top > 0 && r.bottom < innerHeight; })()"), f"{name}: odnośnik przenosi do „Przygotuj całą bibliotekę teraz”")
    tid("settings-search").fill("wodzirej")
    q.check(tid("settings-result").locator("b").all_inner_texts() == ["Co pasuje do tego utworu"], f"{name}: wyszukiwarka ustawień zna włącznik")
    page.keyboard.press("Enter"); page.wait_for_timeout(900)
    q.check(page.evaluate("document.activeElement.dataset.testid") == "matching-enabled", f"{name}: i do niego przenosi")

    def switch(feature, says, hint):
        """Wyłączenie jednej z dwóch cech widać i tutaj, i na stronie utworu."""
        q.go(page, "/?mock=1#/settings/dzwiek", 700)
        tid(f"{feature}-enabled").click(); expect(ready).to_contain_text(says)
        q.check(link.is_visible() == hint, f"{name}: {ready.inner_text()!r}")
        return [x["note"] for x in _track(page, q, SURE)]

    notes = switch("bpm", "Tempo utworów jest wyłączone, więc dobieramy tylko po tonacji.", True)
    q.check(tid("matching-why").inner_text() == "Mają zgodną tonację, więc dobrze brzmią zaraz po tym utworze." and len(notes) > 5 and not any("BPM" in n for n in notes), f"{name}: bez funkcji tempa: {tid('matching-why').inner_text()} {notes[:3]}")
    switch("pitch", "nie mamy po czym dobierać", False)
    q.check(tid("matching").count() == 0, f"{name}: bez obu funkcji sekcji nie ma, także u administratora")
    notes = switch("bpm", "Zmiana tonacji jest wyłączona, więc dobieramy tylko po tempie.", False)
    q.check(tid("matching-why").inner_text() == "Mają podobne tempo, więc łatwo zagrać je zaraz po tym utworze." and all("tonacja" not in n for n in notes), f"{name}: bez zmiany tonacji: {tid('matching-why').inner_text()} {notes[:3]}")
    switch("pitch", "znamy na pewno", True)


def _switched_off(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/settings/dzwiek", 700)
    tid("matching-enabled").click(); expect(tid("toast").last).to_contain_text("Co pasuje do tego utworu: wyłączone")
    q.check(len(_track(page, q, SURE)) == 5, f"{name}: administrator ma podpowiedzi także po wyłączeniu")

    def guest():
        page.evaluate(LOGOUT); q.go(page, "/?mock=1#/", 200); page.evaluate(SESSION)
        return len(_track(page, q, SURE))

    q.check(guest() == 0 and tid("matching").count() == 0 and "wyłączone" in _call(page, "GET", f"/api/tracks/{SURE}/matches")["detail"], f"{name}: gość nie widzi sekcji, a serwer odmawia")
    page.evaluate(CALL, ADMIN); _call(page, "PUT", "/api/settings/processing", {"features": {"matching": True}})
    q.check(guest() == 5, f"{name}: po włączeniu wraca")
