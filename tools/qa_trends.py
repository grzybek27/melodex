"""Statystyki w czasie na atrapie: okresy, porównania, wykresy z myszy i klawiatury, przerwy w danych, eksport, ustawienia, błędy. Komputer i telefon."""
import re
from datetime import date, timedelta

from playwright.sync_api import expect

from qa_theme import CONTRAST

SMALL = """() => [...document.querySelectorAll('[data-testid=settings-trends] :is(button, select), [data-testid=settings-trends-options] :is(button, select)')]
    .filter(e => e.checkVisibility() && e.getBoundingClientRect().height < 43.5).map(e => e.dataset.testid)"""


def trends(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.mock_as(page, "admin")
    for step in (_first, _chart, _periods, _month, _top, _export, _cleared, _options, _themes, _error):
        step(page, q, name)
    ctx.close()


def _open(page, q, more=""):
    q.go(page, f"/?mock=1{more}#/settings/statystyki", 700)
    expect(q.tid(page, "settings-trends")).to_be_visible()


def _look(page, q, name, shot):
    page.mouse.move(1, 1); page.wait_for_timeout(400)
    page.screenshot(path=q.OUT / f"trends-{name}-{shot}.png", full_page=True)
    if "-" in shot and shot[0].isdigit():  # długa strona ma własne przewijanie, więc zrzut całości jej nie obejmuje
        q.tid(page, "trends-top-tracks").screenshot(path=q.OUT / f"trends-{name}-{shot}-utwory.png")
        q.tid(page, "settings-trends-options").screenshot(path=q.OUT / f"trends-{name}-{shot}-ustawienia.png")
    got = page.evaluate(CONTRAST, False)
    q.check(got["n"] > 3 and not got["bad"] and q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {shot}: kontrast {got['n']} tekstów, bez przewijania w bok, kontrolki mają nazwy {got['bad'][:4]} {q.unnamed(page)[:3]}")


def _first(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _open(page, q)
    expect(tid("trends-kpi-plays")).to_be_visible()
    q.check(tid("trends-period-30").get_attribute("aria-pressed") == "true" and page.locator("[data-testid^=trends-chart-]").count() == 4, f"{name}: wykresy od razu na stronie, na start 30 dni")
    text = tid("trends-kpi-plays").inner_text()
    q.check("% wobec poprzednich 30 dni" in text and "w tym dema" in text, f"{name}: kafel ma zmianę i liczbę dem ({text!r})")
    q.check(tid("trends-notes").inner_text() == "", f"{name}: przy pełnych danych nie ma uwag")
    order = page.evaluate("[...document.querySelectorAll('[data-testid=settings-trends], [data-testid=settings-overview]')].map(e => e.dataset.testid)")
    q.check(order == ["settings-trends", "settings-overview"], f"{name}: ruch w sklepie jest przed przeglądem biblioteki")
    q.check(name != "telefon" or not page.evaluate(SMALL), f"{name}: przyciski mają co najmniej 44 px {page.evaluate(SMALL)}")
    _look(page, q, name, "30-dni")


def _chart(page, q, name):
    plot = q.tid(page, "trends-chart-plays").locator(".tl-plot"); tip = page.locator("#tooltip")
    plot.scroll_into_view_if_needed(); box = plot.bounding_box()
    page.mouse.move(box["x"] + box["width"] * 0.5, box["y"] + 40); expect(tip).to_be_visible()
    middle = tip.inner_text()
    page.mouse.move(box["x"] + box["width"] * 0.9, box["y"] + 40)
    q.check("w tym dema" in middle and tip.inner_text() != middle, f"{name}: dymek pokazuje dzień pod kursorem ({middle!r})")
    page.mouse.move(1, 1); expect(tip).to_be_hidden()
    page.keyboard.press("Tab"); plot.focus(); page.keyboard.press("End")
    last = plot.get_attribute("aria-valuetext"); page.keyboard.press("ArrowLeft"); before = plot.get_attribute("aria-valuetext")
    q.check(last != before and tip.is_visible() and before.split(":")[0] in tip.inner_text() and plot.get_attribute("aria-valuenow") == "29", f"{name}: strzałki wybierają dzień ({last!r} → {before!r})")
    page.keyboard.press("Home"); left = tip.bounding_box()
    q.check(left["x"] >= 0 and left["x"] + left["width"] <= page.viewport_size["width"], f"{name}: dymek na skraju mieści się na ekranie")
    page.keyboard.press("Escape"); expect(tip).to_be_hidden()
    card = q.tid(page, "trends-chart-plays"); card.locator("summary").click()
    q.check(card.locator("tbody tr").count() == 30 and q.overflow(page) <= 1, f"{name}: te same dane w tabeli")
    card.locator("summary").click()


def _periods(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("trends-period-7").click(); expect(tid("trends-kpi-plays")).to_contain_text("poprzednich 7 dni")
    q.check("7 dni" in tid("trends-status").text_content(), f"{name}: czytnik ekranu dostaje informację o zmianie okresu")
    tid("trends-period-90").click(); expect(tid("trends-kpi-plays")).to_contain_text("bez porównania")
    q.check("Z 3 dni nie ma danych" in tid("trends-notes").inner_text() and tid("trends-chart-plays").locator(".tl-gap").count() == 1, f"{name}: przerwa w danych jest zaznaczona, a nie pokazana jako zero")
    card = tid("trends-chart-plays"); card.locator("summary").click()
    q.check(card.locator("td", has_text="brak danych").count() == 3, f"{name}: w tabeli też „brak danych”"); card.locator("summary").click()
    _look(page, q, name, "90-dni")
    tid("trends-period-12m").click(); expect(tid("trends-notes")).to_contain_text("Dane są zbierane od")
    q.check(tid("trends-chart-plays").locator("tbody tr").count() == 12 and "brak danych" in tid("trends-chart-plays").locator(".tl-gap").first.inner_text(), f"{name}: 12 miesięcy, miesiące sprzed zbierania opisane")
    q.check(tid("trends-chart-downloads").locator("td", has_text="dane z").count() >= 1, f"{name}: niepełny miesiąc ma dopisek")
    _look(page, q, name, "12-miesiecy")
    _open(page, q); expect(tid("trends-kpi-plays")).to_be_visible()
    q.check(tid("trends-period-12m").get_attribute("aria-pressed") == "true", f"{name}: wybrany okres zostaje na następny raz")
    tid("trends-period-30").click(); expect(tid("trends-kpi-plays")).to_contain_text("poprzednich 30 dni")


def _month(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    pick = tid("trends-month"); values = [v for v in pick.locator("option").evaluate_all("(all) => all.map(o => o.value)") if v]
    q.check(3 <= len(values) <= 5 and values == sorted(values, reverse=True) and pick.input_value() == "", f"{name}: lista miesięcy z danymi, od najnowszego {values}")
    label = pick.locator("option").nth(2).inner_text(); pick.select_option(values[1]); expect(tid("trends-status")).to_contain_text(label)
    first, days, text = f"{values[1]}-01", tid("trends-chart-plays").locator("tbody tr").count(), tid("trends-kpi-plays").inner_text()
    q.check(re.search("poprzedniego miesiąca|bez porównania", text) and "tych samych dni" not in text, f"{name}: zakończony miesiąc porównany z całym poprzednim ({text!r})")
    q.check(28 <= days <= 31 and page.locator("[data-testid^=trends-period-][aria-pressed=true]").count() == 0, f"{name}: {label}: {days} dni, żaden okres na przełączniku nie jest zaznaczony")
    q.check(name != "telefon" or not page.evaluate(SMALL), f"{name}: lista miesięcy ma co najmniej 44 px {page.evaluate(SMALL)}")
    _look(page, q, name, "miesiac")
    with page.expect_download() as d: tid("trends-csv-days").click()
    with open(d.value.path(), encoding="utf-8-sig") as f: rows = f.read().splitlines()
    q.check(d.value.suggested_filename.endswith(f"-{values[1]}.csv") and len(rows) == days + 1 and first in rows[1], f"{name}: plik {d.value.suggested_filename} ma {len(rows) - 1} dni od {first}")
    _open(page, q); expect(tid("trends-kpi-plays")).to_be_visible()
    q.check(tid("trends-month").input_value() == values[1], f"{name}: wybrany miesiąc zostaje na następny raz")
    tid("trends-month").select_option(values[0]); expect(tid("trends-status")).not_to_contain_text(label)
    text, running = tid("trends-kpi-plays").inner_text(), (date.today() + timedelta(days=1)).day > 1
    q.check("bez porównania" in text or ("tych samych dni poprzedniego miesiąca" in text) == running, f"{name}: trwający miesiąc porównany z tymi samymi dniami poprzedniego ({text!r})")
    tid("trends-period-30").click(); expect(tid("trends-kpi-plays")).to_contain_text("poprzednich 30 dni")
    q.check(tid("trends-month").input_value() == "" and tid("trends-period-30").get_attribute("aria-pressed") == "true", f"{name}: powrót do 30 dni czyści listę miesięcy")


def _top(page, q, name):
    songs, artists = q.tid(page, "trends-top-tracks"), q.tid(page, "trends-top-artists")
    before = songs.inner_text()
    q.tid(page, "trends-top-downloads").click()
    q.check(songs.inner_text() != before and artists.locator(".hb-row").count() > 3, f"{name}: ranking według pobrań")
    q.check(songs.locator("a").first.get_attribute("href").startswith("#/t/"), f"{name}: utwór prowadzi do swojej strony")
    q.tid(page, "trends-top-plays").click()


def _export(page, q, name):
    for kind, first in (("days", "Dzień"), ("tracks", "Wykonawca")):
        with page.expect_download() as d:
            q.tid(page, f"trends-csv-{kind}").click()
        with open(d.value.path(), encoding="utf-8-sig") as f:
            rows = f.read().splitlines()
        q.check(rows[0].startswith(f'"{first}"') and len(rows) > 5 and d.value.suggested_filename.endswith("-30.csv"), f"{name}: eksport {d.value.suggested_filename}, {len(rows)} wierszy")


def _cleared(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    expect(tid("stats-clear")).to_be_enabled(); tid("stats-clear").click()
    q.check("wykresy w czasie" in tid("stats-reset").inner_text(), f"{name}: okno mówi, że wykresy też stracą liczby")
    tid("stats-password").fill("admin"); tid("stats-reset-submit").click()
    expect(tid("trends-notes")).to_contain_text("wyczyszczono odsłuchy i pobrania")
    q.check(tid("trends-chart-plays").locator(".tl-gap").count() == 1, f"{name}: po czyszczeniu wykres pokazuje brak danych")
    tid("stats-undo").click(); expect(tid("trends-notes")).to_have_text("")
    q.check("% wobec" in tid("trends-kpi-plays").inner_text(), f"{name}: cofnięcie przywraca wykresy")


def _options(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.check(tid("trends-enabled").is_checked() and tid("trends-keep").input_value() == "24", f"{name}: domyślnie zbieranie włączone, 2 lata")
    tid("trends-keep").select_option("12"); tid("trends-save").click()
    expect(tid("confirm-dialog")).to_contain_text("usunięte")
    page.keyboard.press("Escape"); expect(tid("confirm-dialog")).to_have_count(0)
    tid("trends-save").click(); tid("confirm-yes").click(); expect(tid("toast").last).to_contain_text("Zapisano ustawienia statystyk")
    expect(tid("confirm-dialog")).to_have_count(0)
    tid("trends-enabled").uncheck(); tid("trends-save").click(); expect(tid("trends-notes")).to_contain_text("Zbieranie jest wyłączone")
    _open(page, q); expect(tid("trends-notes")).to_contain_text("Zbieranie jest wyłączone")
    q.check(not tid("trends-enabled").is_checked() and tid("trends-keep").input_value() == "12", f"{name}: ustawienia zostają")
    tid("trends-enabled").check(); tid("trends-keep").select_option(""); tid("trends-save").click()
    expect(tid("trends-notes")).to_have_text(""); q.check(tid("confirm-dialog").count() == 0, f"{name}: wydłużenie nie pyta o potwierdzenie")


def _themes(page, q, name):
    set_ = "([k, v]) => { document.documentElement.dataset[k] = v; }"
    was = page.evaluate("({ ...document.documentElement.dataset })")
    for theme in ("light", "dark"):
        for contrast in ("normal", "high"):
            page.evaluate(set_, ["theme", theme]); page.evaluate(set_, ["contrast", contrast])
            _look(page, q, name, f"{theme}-{contrast}")
    page.evaluate("(was) => { for (const k of ['theme', 'contrast']) { if (k in was) document.documentElement.dataset[k] = was[k]; else delete document.documentElement.dataset[k]; } }", was)


def _error(page, q, name):
    _open(page, q, "&fail=trends")
    expect(q.tid(page, "trends-retry")).to_be_visible(); expect(q.tid(page, "stats-clear")).to_be_enabled()
    q.check(True, f"{name}: błąd wykresów nie psuje reszty strony")
