"""Strona wykonawcy (popularne, albumy, podobni, sortowanie, udostępnianie) i szybkie filtry kategorii (atrapa)."""
from playwright.sync_api import expect

ITALO = "/?mock=1#/artist/ItaloBrothers"
ALT = "/?mock=1#/c/genre%3AAlternatywa"
# Identyfikatory z API dla podanych parametrów: wzorzec dla tego, co ma być na ekranie.
IDS = """async (p) => (await (await import(new URL('api.js', document.querySelector('script[type=module]').src).href)).api.tracks({ limit: 500, ...p })).items.map((t) => String(t.id))"""


def artist(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    for step in (_guest, _page, _album, _similar, _filters, _narrow):
        step(page, q, name)
    ctx.close()


def _ids(root):
    return root.locator("[data-track-id]").evaluate_all("(els) => els.map((e) => e.dataset.trackId)")


def _guest(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, ITALO, 900)
    q.check(tid("artist-zip").count() == 0 and tid("select-start").count() == 0 and tid("artist-top").count() == 1, f"{name}: gość widzi stronę wykonawcy bez ZIP i zaznaczania")
    q.go(page, ALT, 900)
    q.check(tid("quick-filters").is_visible() and tid("category-zip").count() == 0, f"{name}: gość może filtrować kategorię")


def _page(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.mock_as(page, "full")
    q.go(page, ITALO, 900)
    grid = tid("artist-tracks")
    q.check(_ids(grid) == page.evaluate(IDS, {"artist": "ItaloBrothers", "sort": "title", "order": "asc"}), f"{name}: wszystkie utwory A–Z ({len(_ids(grid))})")
    top = page.evaluate("""async () => (await (await import(new URL('api.js', document.querySelector('script[type=module]').src).href)).api.tracks({ artist: 'ItaloBrothers', limit: 500 })).items
        .map((t) => [t.plays + t.downloads, String(t.id)]).sort((a, b) => b[0] - a[0]).slice(0, 5)""")
    shown = _ids(tid("artist-top"))
    q.check(len(shown) == 5 and shown[:3] == [i for _, i in top[:3]], f"{name}: „Najpopularniejsze” od najczęściej słuchanych i pobieranych {shown}")
    tiles = tid("album-tile").all_inner_texts()
    q.check(len(tiles) == 2 and "Kwadrat" in tiles[0] and "3 utwory" in tiles[0] and "Trójkąt & „Koło”" in tiles[1], f"{name}: albumy bez „Unknown Album” i bez dubli {tiles}")
    page.screenshot(path=q.OUT / f"ar-{name}-1-wykonawca.png")

    sort = tid("artist-sort")
    sort.scroll_into_view_if_needed(); before = page.evaluate("document.getElementById('main').scrollTop")
    sort.focus(); sort.select_option("duration:desc"); page.wait_for_timeout(700)
    want = page.evaluate(IDS, {"artist": "ItaloBrothers", "sort": "duration", "order": "desc"})
    q.check(_ids(grid) == want and "sort=duration" in page.url, f"{name}: sortowanie utworów wykonawcy")
    after = page.evaluate("document.getElementById('main').scrollTop")
    q.check(abs(after - before) < 40 and page.evaluate("document.activeElement.id") == "artist-sort", f"{name}: po zmianie sortowania zostaje miejsce i fokus ({before:.0f} → {after:.0f})")
    page.reload(wait_until="networkidle"); page.wait_for_timeout(700)
    q.check(_ids(grid) == want and sort.input_value() == "duration:desc", f"{name}: sortowanie przetrwa odświeżenie")
    q.check(page.title().startswith("ItaloBrothers"), f"{name}: tytuł karty")

    page.evaluate("Object.defineProperty(navigator, 'share', { value: undefined, configurable: true })")
    tid("share-artist").click(); expect(tid("share-artist-dialog")).to_be_visible()
    q.check(tid("artist-link-url").input_value().endswith("#/artist/ItaloBrothers"), f"{name}: okno z linkiem do wykonawcy")
    page.keyboard.press("Escape"); expect(tid("share-artist-dialog")).to_have_count(0)
    tid("select-start").click(); tid("select-all").click(); page.wait_for_timeout(400)
    q.check(tid("select-count").inner_text().startswith(f"Zaznaczono {len(want)} "), f"{name}: utwór z półki i z siatki liczy się raz")
    page.keyboard.press("Escape")

    q.go(page, "/?mock=1#/artist/Coldplay", 900)
    q.check(tid("artist-top").count() == 0 and tid("artist-albums").count() == 0 and len(_ids(tid("artist-tracks"))) == 3, f"{name}: przy kilku utworach same utwory")
    q.go(page, "/?mock=1#/artist/Nieznany%20wykonawca", 900)
    q.check(len(_ids(tid("artist-tracks"))) == 2 and tid("similar-artists").count() == 0 and tid("share-artist").count() == 0 and tid("follow").count() == 0, f"{name}: „Nieznany wykonawca” to tylko utwory")
    q.go(page, "/?mock=1#/artist/Nie%20ma%20takiego", 700)
    q.check(tid("empty-state").count() == 1, f"{name}: nieistniejący wykonawca")


def _album(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, ITALO, 900)
    tid("album-tile").first.click(); expect(tid("album-hero")).to_be_visible()
    titles = tid("product-link").all_inner_texts()
    q.check(titles == ["Radio Hello", "My Life Is A Party", "Summer Air"], f"{name}: album w kolejności ścieżek {titles}")
    q.check("album=" in page.url and tid("artist-top").count() == 0, f"{name}: album ma własny adres")
    page.screenshot(path=q.OUT / f"ar-{name}-2-album.png")
    page.reload(wait_until="networkidle"); page.wait_for_timeout(600)
    q.check(tid("product-card").count() == 3, f"{name}: album po odświeżeniu")
    page.go_back(); expect(tid("artist-hero")).to_be_visible()
    tid("album-tile").nth(1).click(); expect(tid("album-hero")).to_contain_text("Trójkąt & „Koło”")
    q.check(tid("product-card").count() == 2, f"{name}: znaki specjalne w nazwie albumu")
    tid("album-back").click(); expect(tid("artist-hero")).to_be_visible()
    q.go(page, ITALO + "?album=Unknown+Album", 700)
    q.check(tid("empty-state").count() == 1, f"{name}: śmieciowy tag nie jest albumem")


def _similar(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    for mode in ("", "&similar=0"):
        q.go(page, f"/?mock=1{mode}#/artist/ItaloBrothers", 1200)
        names = tid("similar-artists").locator(".card-title").all_inner_texts()
        q.check(len(names) >= 2 and len(set(names)) == len(names) and not {"ItaloBrothers", "Nieznany wykonawca"} & set(names), f"{name}: podobni wykonawcy {mode or 'z brzmienia'}: {names}")
    tid("similar-artists").locator("a").first.click(); page.wait_for_timeout(700)
    q.check(page.locator("h1").inner_text() == names[0], f"{name}: kafel prowadzi do wykonawcy")


def _filters(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    cat = "genre:Alternatywa"
    q.go(page, "/?mock=1#/", 500)
    q.go(page, ALT, 900)
    whole = page.evaluate(IDS, {"category": cat})
    q.check(tid("category-count").inner_text().startswith(str(len(whole))) and tid("category-count").get_attribute("role") == "status", f"{name}: licznik kategorii")
    page.screenshot(path=q.OUT / f"ar-{name}-3-filtry.png")
    tid("filter-256").click(); page.wait_for_timeout(500)
    good = page.evaluate(IDS, {"category": cat, "q": "bitrate:>=256 LUB format:flac,wav"})
    q.check(_ids(page) == good and 0 < len(good) < len(whole), f"{name}: „Od 256 kb/s” ({len(good)} z {len(whole)})")
    q.check(tid("category-count").inner_text().endswith(f"z {len(whole)}") and tid("category-count").inner_text().startswith(f"{len(good)} "), f"{name}: licznik „{tid('category-count').inner_text()}”")
    q.check(tid("filter-256").get_attribute("aria-pressed") == "true" and page.evaluate("document.activeElement.dataset.testid") == "filter-256", f"{name}: przycisk wciśnięty i dalej ma fokus")
    tid("filter-lossless").click(); page.wait_for_timeout(500)
    q.check(_ids(page) == page.evaluate(IDS, {"category": cat, "q": "format:flac,wav"}) and tid("filter-256").get_attribute("aria-pressed") == "false", f"{name}: „Bezstratne” zastępuje próg bitrate")
    tid("filter-lossless").click(); tid("filter-256").click(); page.wait_for_timeout(500)

    year = tid("filter-year")
    decade = year.locator("option").evaluate_all("(els) => els.map((e) => e.value).filter(Boolean)")
    q.check(decade == sorted(decade, reverse=True) and "1990-1999" in decade, f"{name}: lata, które są w kategorii {decade}")
    year.select_option("1990-1999"); page.wait_for_timeout(500)
    tid("category-sort").select_option("duration:desc"); page.wait_for_timeout(500)
    want = page.evaluate(IDS, {"category": cat, "q": "rok:1990-1999 bitrate:>=256 LUB format:flac,wav", "sort": "duration", "order": "desc"})
    q.check(_ids(page) == want and all(x in page.url for x in ("year=1990-1999", "quality=256", "sort=duration")), f"{name}: filtry i sortowanie razem ({len(want)})")
    page.reload(wait_until="networkidle"); page.wait_for_timeout(700)
    q.check(_ids(page) == want and year.input_value() == "1990-1999" and tid("filter-256").get_attribute("aria-pressed") == "true", f"{name}: filtry przetrwają odświeżenie")
    if want:
        tid("product-link").first.click(); expect(tid("product-page")).to_be_visible()
        page.go_back(); expect(tid("quick-filters")).to_be_visible(); page.wait_for_timeout(400)
        q.check(_ids(page) == want and year.input_value() == "1990-1999", f"{name}: „Wstecz” wraca do przefiltrowanej listy")
    tid("filter-clear").click(); page.wait_for_timeout(500)
    q.check(len(_ids(page)) == len(whole) and "year=" not in page.url and "sort=duration" in page.url and not tid("filter-clear").is_visible(), f"{name}: „Wyczyść filtry” zostawia sortowanie")

    tid("filter-lyrics").click(); page.wait_for_timeout(500)
    have = page.evaluate(IDS, {"category": cat, "q": "ma:tekst"})
    q.check(_ids(page) == have and have, f"{name}: „Z tekstem” ({len(have)})")
    tid("select-start").click(); tid("select-all").click(); page.wait_for_timeout(500)
    q.check(tid("select-count").inner_text().startswith(f"Zaznaczono {len(have)} "), f"{name}: „Zaznacz wszystkie” respektuje filtry")
    page.keyboard.press("Escape")
    with page.expect_download() as dl:
        tid("category-zip").click()
    q.check(f"-{len(have)}-" in dl.value.suggested_filename, f"{name}: ZIP tylko z przefiltrowanych: {dl.value.suggested_filename}")

    q.go(page, ALT + "?quality=lossless&lyrics=1&year=1901", 700)
    q.check(tid("empty-state").count() == 1 and not tid("category-zip").is_visible() and tid("filter-year").input_value() == "1901", f"{name}: brak wyników, filtr z linku widoczny")
    tid("filter-reset").click(); page.wait_for_timeout(500)
    q.check(len(_ids(page)) == len(whole), f"{name}: „Wyczyść filtry” z pustej listy")

    # Domyślna kolejność kategorii zostaje mimo filtra; opcje bez sensu się nie pokazują.
    q.go(page, "/?mock=1#/c/popular?quality=256", 800)
    downloads = page.evaluate("""async (ids) => { const { api } = await import(new URL('api.js', document.querySelector('script[type=module]').src).href);
        const by = new Map((await api.tracks({ limit: 500 })).items.map((t) => [String(t.id), t.downloads])); return ids.map((i) => by.get(i)); }""", _ids(page))
    q.check(len(downloads) > 3 and downloads == sorted(downloads, reverse=True), f"{name}: „Najczęściej pobierane” z filtrem dalej od najczęściej pobieranych")
    q.go(page, "/?mock=1#/c/hifi", 800)
    q.check(not tid("filter-256").is_visible() and tid("filter-lossless").is_visible(), f"{name}: w Hi-Fi nie ma „Od 256 kb/s”")
    q.go(page, "/?mock=1#/c/genre%3AElektronika", 800)
    q.check(not tid("filter-lossless").is_visible() and not tid("filter-lyrics").is_visible(), f"{name}: bez plików bezstratnych i tekstów nie ma tych filtrów")


def _narrow(page, q, name):
    size = page.viewport_size
    for route, key in ((ITALO, "wykonawca"), (ALT + "?quality=256&year=1990-1999", "filtry"), (ITALO + "?album=Kwadrat", "album")):
        q.go(page, route, 1000)
        for w in ((390, 360, 320) if name == "telefon" else (1440, 800)):
            page.set_viewport_size({"width": w, "height": size["height"]}); page.wait_for_timeout(150)
            q.check(q.overflow(page) <= 1 and page.evaluate("(() => { const m = document.getElementById('main'); return m.scrollWidth - m.clientWidth; })()") <= 1, f"{name}: {key} {w}px bez przewijania w bok")
            page.screenshot(path=q.OUT / f"ar-{name}-4-{key}-{w}.png")
        page.set_viewport_size(size)
        q.check(not q.unnamed(page), f"{name}: {key}: kontrolki mają nazwy {q.unnamed(page)[:3]}")
        if name == "telefon":
            small = page.evaluate("""() => [...document.querySelectorAll('.quick-filters button, .quick-filters select, .sort-label select, .toolbar button, .actions button, .actions a, .hero a')].filter((e) => e.offsetParent)
                .filter((e) => { const r = e.getBoundingClientRect(); return r.height < 44 || r.width < 44; }).map((e) => e.dataset.testid)""")
            q.check(not small, f"telefon: {key}: cele dotyku ≥ 44 px {small}")
