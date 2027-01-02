"""„Podobne nagrania” i „Fałszywa jakość” na atrapie: przebieg w tle, decyzje z cofnięciem, scalanie i włączniki."""
from playwright.sync_api import expect

from qa_quality import AREA, _look, _open


def sound(browser, q, mobile=False):
    name = "telefon" if mobile else "komputer"
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page); q.mock_as(page, "admin")
    for step in (_run, _similar, _fake, _switches, _search):
        step(page, q, name)
    ctx.close()


def _tab(page, q, which):
    q.tid(page, f"quality-{which}").click()
    expect(q.tid(page, f"quality-{which}")).to_have_attribute("aria-pressed", "true"); expect(q.tid(page, "quality-info")).not_to_contain_text("Wczytywanie")


def _n(page, q, which):
    return q.tid(page, f"quality-{which}").locator(".quality-n").inner_text().strip()


def _run(page, q, name):
    _open(page, q); _tab(page, q, "similar")
    status = q.tid(page, "similar-status")
    q.check("Sprawdzone: 0 z" in status.inner_text() and _n(page, q, "similar") == "0" and not q.tid(page, "similar-stop").is_visible(), f"{name}: porównywanie nie rusza samo")
    _look(page, q, name, "podobne-start")
    q.tid(page, "similar-start").click(); expect(q.tid(page, "similar-stop")).to_be_focused()
    expect(q.tid(page, "sound-pair").first).to_be_visible(timeout=8000)
    now = int(page.locator(f"{AREA} [data-testid=similar-check] [role=progressbar]").get_attribute("aria-valuenow"))
    q.check(0 < now < 100, f"{name}: wyniki pojawiają się w trakcie ({now}%)")
    _tab(page, q, "fake"); other = q.tid(page, "fake-status")
    q.check("Sprawdzone: 0 z" in other.inner_text() and not status.is_visible(), f"{name}: fałszywa jakość ma osobne sprawdzanie")
    q.tid(page, "fake-start").click(); expect(other).to_contain_text("Czeka, aż skończy się inne sprawdzanie"); expect(q.tid(page, "fake-stop")).to_have_text("Zrezygnuj")
    _look(page, q, name, "falszywa-czeka")
    _tab(page, q, "similar"); q.tid(page, "similar-stop").click(); expect(status).to_contain_text("zatrzymane"); expect(q.tid(page, "similar-start")).to_contain_text("Sprawdź pozostałe")
    _tab(page, q, "damaged"); q.check(q.tid(page, "quality-check").is_visible() and not q.tid(page, "similar-check").is_visible(), f"{name}: uszkodzenia mają osobne sprawdzanie")
    _tab(page, q, "fake"); expect(other).to_contain_text("zakończone", timeout=15000)  # ruszyło samo, gdy pierwsze się zatrzymało
    _tab(page, q, "similar"); q.tid(page, "similar-start").click(); expect(status).to_contain_text("zakończone", timeout=15000)
    expect(q.tid(page, "quality-similar")).to_contain_text("4"); expect(q.tid(page, "quality-fake")).to_contain_text("3")
    q.check(_n(page, q, "similar") == "4" and _n(page, q, "fake") == "3" and not q.tid(page, "similar-start").is_visible(), f"{name}: każde sprawdzanie daje swoją listę")


def _similar(page, q, name):
    _tab(page, q, "similar")
    rows, toast = q.tid(page, "sound-pair"), q.tid(page, "toast").last
    expect(rows).to_have_count(4)
    text = rows.nth(0).inner_text()
    q.check("Prawdopodobnie to samo" in text and "98%" in text and "0:07" in text and q.tid(rows.nth(0), "quality-play").count() == 2, f"{name}: zgodność, różnica długości i odsłuch obu")
    q.check("inna wersja" in rows.nth(2).inner_text() and "fragment" in rows.nth(3).inner_text().lower() and not page.locator(AREA).get_by_text("na pewno").count(), f"{name}: inna wersja i fragment nie udają powtórki")
    _look(page, q, name, "podobne")
    rows.nth(1).evaluate("e => e.scrollIntoView({ block: 'center' })"); page.screenshot(path=q.OUT / f"jakosc-{name}-para.png")
    q.tid(rows.nth(2), "sound-dismiss").click(); expect(toast).to_contain_text("różne nagrania"); expect(rows).to_have_count(3)
    q.check(_n(page, q, "similar") == "3" and page.evaluate("document.activeElement.dataset.testid") == "quality-merge", f"{name}: odrzucona para znika, a fokus idzie dalej")
    toast.get_by_role("button", name="Cofnij").click(); expect(rows).to_have_count(4)
    q.tid(rows.nth(3), "sound-dismiss").click(); expect(rows).to_have_count(3)
    back = q.tid(page, "sound-restore"); expect(back).to_contain_text("(1)"); back.click(); expect(rows).to_have_count(4)
    q.check(not back.is_visible(), f"{name}: odrzucone da się przywrócić także później")
    q.tid(rows.nth(0), "quality-keep").nth(1).check(); q.tid(rows.nth(0), "quality-merge").click(); expect(q.tid(page, "toast").last).to_contain_text("Scalono"); expect(rows).to_have_count(3)
    expect(page.locator("button[data-testid=quality-merged]")).to_contain_text("1")
    q.tid(page, "toast").last.get_by_role("button", name="Cofnij").click(); expect(rows).to_have_count(4)
    q.check(True, f"{name}: scalenie tą samą drogą co powtórki, z cofnięciem")
    q.tid(rows.nth(0), "sound-compare").click()
    dialog = q.tid(page, "compare-dialog"); expect(q.tid(page, "compare-file")).to_have_count(2); page.wait_for_timeout(400)  # koniec animacji okna
    small = page.evaluate("() => [...document.querySelectorAll('[data-testid=compare-dialog] :is(button, label)')].filter(e => e.getClientRects().length && e.getBoundingClientRect().height < 43.5).map(e => e.textContent)") if name == "telefon" else []
    q.check("nie pokaże już tej pary" in dialog.inner_text() and q.tid(page, "compare-drop").first.is_disabled() and q.overflow(page) <= 1 and not small, f"{name}: okno porównania podobnych nagrań; kosz czeka na włączenie zapisu {small}")
    page.screenshot(path=q.OUT / f"jakosc-{name}-podobne-okno.png")
    q.tid(page, "compare-ok").click(); expect(dialog).to_have_count(0); expect(rows).to_have_count(3)
    back.click(); expect(rows).to_have_count(4)
    q.check(True, f"{name}: „Zostaw wszystkie” odrzuca parę i da się ją przywrócić")
    with page.expect_download() as d:
        q.tid(page, "quality-csv").click()
    q.check(d.value.suggested_filename == "melodex-podobne-nagrania.csv", f"{name}: lista CSV się pobiera")


def _fake(page, q, name):
    _tab(page, q, "fake")
    rows = q.tid(page, "sound-fake"); expect(rows).to_have_count(3)
    text = rows.nth(1).inner_text()
    q.check("FLAC" in text and "Jak MP3 128 kb/s" in text and "16,3 kHz" in text and "wskazówka, a nie pewność" in q.tid(page, "quality-info").inner_text(), f"{name}: skąd plik pochodzi i że to tylko wskazówka")
    _look(page, q, name, "falszywa")
    q.tid(rows.nth(0), "sound-dismiss").click(); expect(rows).to_have_count(2); expect(q.tid(page, "toast").last).to_contain_text("dobry plik")
    q.tid(page, "toast").last.get_by_role("button", name="Cofnij").click(); expect(rows).to_have_count(3)
    q.check(True, f"{name}: „Plik jest dobry” z cofnięciem")


def _switches(page, q, name):
    on = q.tid(page, "sound-on"); on.click(); expect(q.tid(page, "quality-info")).to_contain_text("Wyłączone"); expect(on).to_be_focused()
    q.check(_n(page, q, "fake") == "" and _n(page, q, "similar") == "4" and not q.tid(page, "fake-check").is_visible(), f"{name}: wyłączenie jednej nie rusza drugiej")
    _look(page, q, name, "wylaczona")
    _tab(page, q, "similar"); q.check(on.is_checked() and q.tid(page, "sound-pair").count() == 4, f"{name}: podobne nagrania dalej działają")
    _tab(page, q, "fake"); on.click(); expect(q.tid(page, "sound-fake")).to_have_count(3)


def _search(page, q, name):
    q.go(page, "/?mock=1#/settings/dzwiek", 600)
    for words, target in (("podobne nagrania", "quality-similar"), ("fałszywa jakość", "quality-fake")):
        q.tid(page, "settings-search").fill(words); q.tid(page, "settings-result").first.click()
        page.wait_for_function("(t) => document.activeElement.dataset.testid === t", arg=target, timeout=8000)
        q.check(q.tid(page, target).is_visible(), f"{name}: „{words}” w wyszukiwarce ustawień prowadzi do karty")
