"""Ustawienia → „Duplikaty i jakość” na atrapie: trzy listy, sprawdzanie plików z zatrzymaniem i pobranie CSV."""
from playwright.sync_api import expect

AREA = '[data-testid="settings-quality"]'


def quality(browser, q, mobile=False):
    name = "telefon" if mobile else "komputer"
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page); q.mock_as(page, "admin")
    for step in (_duplicates, _low, _damaged, _search, _merge, _artists):
        step(page, q, name)
    ctx.close()


def _look(page, q, name, shot):
    for w in ((390, 320) if name == "telefon" else (1440,)):
        page.set_viewport_size({"width": w, "height": 844}); page.wait_for_timeout(150)
        q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {shot}, {w}px: bez poziomego przewijania, przyciski mają nazwy {q.unnamed(page)}")
        q.check(page.evaluate("() => { const t = document.querySelector('.quality-tabs'), r = t.parentElement.getBoundingClientRect(); return [t, ...t.children].every(e => e.scrollWidth <= e.clientWidth + 1 && e.getBoundingClientRect().right <= r.right + 1); }"), f"{name}: {shot}, {w}px: zakładki mieszczą się w ramce")
        if name == "telefon":
            small = page.evaluate("""(s) => [...document.querySelectorAll(`${s} button, ${s} select`)].filter(e => e.getClientRects().length)
                .filter(e => { const r = e.getBoundingClientRect(); return r.height < 43.5 || r.width < 43.5; }).map(e => e.dataset.testid || e.textContent)""", AREA)
            q.check(not small, f"telefon: {shot}, {w}px: pola dotyku ≥ 44 px {small[:4]}")
        page.locator(AREA).evaluate("e => e.scrollIntoView({ block: 'start' })")
        page.screenshot(path=q.OUT / f"jakosc-{name}-{shot}-{w}.png")


def _open(page, q):
    q.go(page, "/?mock=1#/settings/biblioteka", 600)
    page.locator(AREA).scroll_into_view_if_needed()
    expect(q.tid(page, "quality-group").first).to_be_visible()


def _duplicates(page, q, name):
    _open(page, q)
    groups = q.tid(page, "quality-group")
    first, second = groups.nth(0), groups.nth(1)
    q.check(q.tid(page, "quality-duplicates").get_attribute("aria-pressed") == "true" and groups.count() == 20, f"{name}: na początku powtórzone nagrania, pierwsza strona")
    q.check(q.tid(first, "quality-file").count() == 3 and q.tid(first, "quality-best").count() == 1 and "FLAC" in q.tid(first, "quality-file").first.inner_text(), f"{name}: trzy pliki, najlepszy to FLAC")
    q.check(q.tid(second, "quality-best").count() == 0 and "identycznej zawartości" in second.inner_text(), f"{name}: przy identycznych plikach żaden nie jest lepszy")
    text = first.inner_text()
    q.check(all(x in text for x in ("/music/", "kb/s", "MB", "128")), f"{name}: ścieżka, bitrate i rozmiar widoczne")
    _look(page, q, name, "powtorzone")
    q.tid(page, "quality-more").click(); expect(groups).to_have_count(26)
    q.check(not q.tid(page, "quality-more").is_visible(), f"{name}: „Pokaż więcej” dopisuje resztę i znika")
    q.tid(first, "quality-copy").first.click(); expect(q.tid(page, "toast").last).to_contain_text("ścieżk")
    with page.expect_download() as d:
        q.tid(page, "quality-csv").click()
    q.check(d.value.suggested_filename == "melodex-duplikaty.csv", f"{name}: lista CSV się pobiera ({d.value.suggested_filename})")
    q.check(not page.locator(AREA).get_by_text("Usuń").count(), f"{name}: nie ma żadnego usuwania")


def _low(page, q, name):
    q.tid(page, "quality-low").click()
    rows = q.tid(page, "quality-row"); expect(rows.first).to_be_visible()
    q.check(q.tid(page, "quality-below").input_value() == "192" and "128 kb/s" in rows.first.inner_text(), f"{name}: domyślny próg 192 kb/s")
    before = rows.count()
    q.tid(page, "quality-below").select_option("320"); page.wait_for_timeout(400)
    q.check(rows.count() > before and "FLAC" not in q.tid(page, "quality-list").inner_text(), f"{name}: wyższy próg pokazuje więcej, bez formatów bezstratnych ({before} → {rows.count()})")
    _look(page, q, name, "bitrate")


def _damaged(page, q, name):
    q.tid(page, "quality-damaged").click()
    rows = q.tid(page, "quality-row"); expect(rows).to_have_count(1)
    q.check(not q.tid(page, "quality-stop").is_visible() and "Sprawdzone: 0 z" in q.tid(page, "quality-status").inner_text(), f"{name}: sprawdzanie nie rusza samo")
    q.tid(page, "quality-start").click(); expect(q.tid(page, "quality-stop")).to_be_focused()
    expect(rows).not_to_have_count(1, timeout=8000)
    now = int(page.locator(f"{AREA} [data-testid=quality-check] [role=progressbar]").get_attribute("aria-valuenow"))
    q.check(0 < now < 100, f"{name}: postęp widoczny, lista rośnie w trakcie ({now}%)")
    _look(page, q, name, "sprawdzanie")
    q.tid(page, "quality-stop").click(); expect(q.tid(page, "quality-status")).to_contain_text("zatrzymane")
    expect(q.tid(page, "quality-start")).to_be_visible(); expect(q.tid(page, "quality-start")).to_contain_text("Sprawdź pozostałe")
    q.check("zatrzymane" in q.tid(page, "quality-status").inner_text(), f"{name}: zatrzymanie zostawia wyniki")
    q.tid(page, "quality-start").click(); expect(q.tid(page, "quality-status")).to_contain_text("zakończone", timeout=15000)
    expect(rows).to_have_count(3)
    q.check("zakończone" in q.tid(page, "quality-status").inner_text() and not q.tid(page, "quality-start").is_visible(), f"{name}: po całości zostaje tylko „od nowa”")
    q.check("Ucięty" in q.tid(page, "quality-list").inner_text(), f"{name}: opis problemu przy pliku")
    _look(page, q, name, "uszkodzone")


def _search(page, q, name):
    q.go(page, "/?mock=1#/settings/dzwiek", 600)
    for words, target in (("duplikaty", "quality-duplicates"), ("uszkodzone pliki", "quality-damaged"), ("niski bitrate", "quality-low")):
        q.tid(page, "settings-search").fill(words); q.tid(page, "settings-result").first.click()
        page.wait_for_function("(t) => document.activeElement.dataset.testid === t", arg=target, timeout=8000)
        q.check(q.tid(page, target).is_visible(), f"{name}: „{words}” w wyszukiwarce ustawień prowadzi do karty")


def _count(page):
    return int("".join(c for c in page.evaluate("document.querySelector('[data-testid=quality-duplicates] .quality-n').textContent") if c.isdigit()))


def _merge(page, q, name):
    q.tid(page, "quality-duplicates").click(); expect(q.tid(page, "quality-group").first).to_be_visible()
    groups, n, toast = q.tid(page, "quality-group"), _count(page), q.tid(page, "toast").last
    first = groups.nth(0)
    q.check(q.tid(first, "quality-keep").nth(0).is_checked() and q.tid(first, "quality-keep").count() == 3, f"{name}: na starcie zostaje najlepszy plik")
    title = first.locator(".quality-name").inner_text()
    q.tid(first, "quality-keep").nth(1).check(); q.tid(first, "quality-merge").click(); expect(toast).to_contain_text("Scalono")
    expect(q.tid(page, "quality-duplicates")).to_contain_text(str(n - 1))
    q.check(title not in q.tid(page, "quality-list").inner_text() and page.evaluate("document.activeElement.dataset.testid") == "quality-merge", f"{name}: scalone nagranie znika z listy, a fokus idzie dalej")
    toast.get_by_role("button", name="Cofnij").click(); expect(q.tid(page, "toast").last).to_contain_text("Cofnięto"); expect(q.tid(page, "quality-duplicates")).to_contain_text(str(n))
    q.check(title in q.tid(page, "quality-list").inner_text(), f"{name}: „Cofnij” oddaje wszystkie kopie")
    q.tid(groups.nth(0), "quality-keep").nth(1).check(); q.tid(groups.nth(0), "quality-merge").click(); expect(q.tid(page, "quality-duplicates")).to_contain_text(str(n - 1))
    every = q.tid(page, "quality-merge-identical"); q.check("(1)" in every.inner_text(), f"{name}: wiadomo, ile nagrań ma identyczne pliki")
    every.click(); expect(q.tid(page, "confirm-dialog")).to_contain_text("identycznej zawartości"); page.screenshot(path=q.OUT / f"jakosc-{name}-pytanie.png")
    q.tid(page, "confirm-yes").click(); expect(q.tid(page, "confirm-dialog")).to_have_count(0); expect(q.tid(page, "quality-duplicates")).to_contain_text(str(n - 2))
    q.check(not every.is_visible(), f"{name}: po scaleniu identycznych przycisk znika")
    page.locator("button[data-testid=quality-merged]").click(); rows = page.locator("li[data-testid=quality-merged]"); expect(rows).to_have_count(2)
    text = page.locator(f"{AREA} .quality-list").inner_text()
    q.check("2 kopie" in text and "1 kopia" in text and "W sklepie" in text and "320" in rows.nth(1).locator(".quality-specs").first.inner_text(), f"{name}: widać, co zostało i co jest kopią")
    _look(page, q, name, "scalone")
    q.tid(rows.nth(1), "quality-split").first.click(); expect(rows.nth(1)).to_contain_text("1 kopia")
    q.tid(rows.nth(1), "quality-split").first.click(); expect(rows).to_have_count(1)
    q.tid(rows.first, "quality-split").first.click(); expect(q.tid(page, "quality-info")).to_contain_text("Nie ma jeszcze scalonych")
    q.check(_count(page) == n, f"{name}: po rozdzieleniu lista powtórzonych jest jak na początku")


def _artists(page, q, name):
    card = q.tid(page, "settings-artist-merges"); card.scroll_into_view_if_needed()
    artists = lambda: {a["name"]: a["track_count"] for a in page.evaluate("async () => (await (await import('/js/api.js')).api.artists()).items")}  # noqa: E731
    before = artists(); a, b = list(before)[:2]
    source, target, save, error = (q.tid(page, f"artist-merge-{x}") for x in ("from", "into", "save", "error"))
    save.click(); q.check("obie nazwy" in error.inner_text(), f"{name}: puste pola opisane")
    source.fill("Nie ma takiego"); target.fill(b); save.click(); expect(error).to_contain_text("Nie ma wykonawcy")
    source.fill(a); save.click(); expect(q.tid(page, "artist-merge-row")).to_have_count(1)
    after = artists()
    if name == "komputer":
        expect(page.locator("#side-list")).not_to_contain_text(a); q.check(True, f"{name}: boczna lista wykonawców odświeża się sama")
    q.check(a not in after and after[b] == before[a] + before[b] and source.input_value() == "" and error.inner_text() == "", f"{name}: {a} i {b} to teraz jeden wykonawca")
    for w in ((390, 320) if name == "telefon" else (1440,)):
        page.set_viewport_size({"width": w, "height": 844}); page.wait_for_timeout(150)
        q.check(q.overflow(page) <= 1, f"{name}: wykonawcy, {w}px: bez poziomego przewijania")
        card.evaluate("e => e.scrollIntoView({ block: 'center' })"); page.screenshot(path=q.OUT / f"wykonawcy-{name}-{w}.png")
    q.tid(page, "artist-merge-split").click(); expect(q.tid(page, "artist-merge-row")).to_have_count(0)
    q.check(artists() == before, f"{name}: po rozdzieleniu wszystko wraca")
