"""Porządek w albumach na atrapie: nazwy, numery, porównanie okładek w tle, cofanie, „to nie pomyłka”, włącznik."""
from playwright.sync_api import expect

from qa_ending import looks
from qa_limits import ADMIN, _as, _look

CARD = "[data-testid=settings-albums]"
SPELLED, NUMBERED, COVERED = 16, 3, 2    # tyle ma atrapa


def albums(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    _as(page, q, ADMIN, "#/settings/biblioteka")
    q.tid(page, "settings-albums").scroll_into_view_if_needed()
    expect(q.tid(page, "albums-row")).to_have_count(SPELLED + NUMBERED)
    for step in (_names, _numbers, _covers, _switch):
        step(page, q, name)
    ctx.close()


def _toast(page, text):
    expect(page.locator(".toast").last).to_contain_text(text)
    page.locator("#toasts").evaluate("e => e.replaceChildren()")


def _tab(page, q, kind, rows):
    q.tid(page, f"albums-kind-{kind}").click()
    expect(q.tid(page, "albums-row")).to_have_count(rows)


def _count(page, q, kind):
    return int(q.tid(page, f"albums-kind-{kind}").locator(".quality-n").inner_text())


def _names(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _tab(page, q, "spelling", SPELLED)
    row = tid("albums-row").first
    album = q.tid(row, "albums-name").input_value()
    q.check(row.locator(".albums-head b").inner_text() == album and q.tid(row, "albums-pick").count() == 2, f"{name}: wiersz pokazuje obie nazwy i proponuje częstszą")
    q.tid(row, "albums-pick").nth(1).click(); q.check(q.tid(row, "albums-name").input_value() != album, f"{name}: kliknięta nazwa trafia do pola")
    q.tid(row, "albums-name").fill(" "); q.check(q.tid(row, "albums-fix").is_disabled(), f"{name}: bez nazwy nie ma czego poprawiać")
    q.tid(row, "albums-name").fill("Moja nazwa"); row.locator("summary").click(); expect(q.tid(row, "albums-play").first).to_be_visible()
    _look(page, q, name, "nazwy albumów", "albumy-nazwy", f"{CARD} [data-testid=albums-row]:first-child")
    row.locator("summary").click()
    _look(page, q, name, "karta albumów", "albumy-karta", CARD)
    looks(page, q, name, "albumy-nazwy", CARD)
    q.tid(row, "albums-fix").click(); _toast(page, "Poprawiono"); expect(tid("albums-row")).to_have_count(SPELLED - 1)
    page.wait_for_timeout(100); q.check(page.evaluate("document.activeElement.dataset.testid") == "albums-skip", f"{name}: fokus przechodzi na następny album")
    tid("albums-undo").click(); _toast(page, "Przywrócono"); expect(tid("albums-row")).to_have_count(SPELLED)
    q.tid(tid("albums-row").first, "albums-skip").click(); expect(tid("albums-row")).to_have_count(SPELLED - 1)
    q.check("pomyłka”: 1" in tid("albums-skipped").inner_text(), f"{name}: licznik odrzuconych")
    tid("albums-unskip").click(); expect(tid("albums-row")).to_have_count(SPELLED)
    q.check(tid("albums-doubt").count() == 1 and f"({SPELLED - 1})" in tid("albums-every").inner_text(), f"{name}: niepewny ma oznaczenie i nie wchodzi do „popraw wszystkie”")
    tid("albums-every").click(); _toast(page, "Poprawiono"); expect(tid("albums-row")).to_have_count(1)
    expect(tid("albums-every")).to_be_hidden()


def _numbers(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _tab(page, q, "numbers", NUMBERED)
    _look(page, q, name, "numery utworów", "albumy-numery", CARD)
    rows = tid("albums-row")
    first = q.tid(rows.nth(0), "albums-number")
    q.check([first.nth(i).input_value() for i in range(3)] == ["1", "2", "3"] and not q.tid(rows.nth(0), "albums-fix").is_disabled(), f"{name}: propozycje z nazw plików są już wpisane")
    say = q.tid(rows.nth(1), "albums-say").inner_text()
    q.check("Powtórzony numer: 2." in say and "Brakuje numerów: 3." in say and q.tid(rows.nth(1), "albums-fix").is_disabled(), f"{name}: {say}")
    q.check("nie ma całego albumu" in q.tid(rows.nth(2), "albums-say").inner_text(), f"{name}: sama luka to nie błąd opisu")
    box = q.tid(rows.nth(1), "albums-number").nth(2)
    box.fill("abc"); q.check(box.get_attribute("aria-invalid") == "true" and q.tid(rows.nth(1), "albums-fix").is_disabled(), f"{name}: litery to nie numer")
    box.fill("3"); q.tid(rows.nth(1), "albums-fix").click(); _toast(page, "Poprawiono: 1 utwór"); expect(rows).to_have_count(NUMBERED - 1)


def _covers(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _tab(page, q, "covers", 0)
    q.check("Okładki do porównania: 148" in tid("albums-compare").inner_text(), f"{name}: {tid('albums-compare').inner_text()}")
    tid("albums-run").click(); expect(tid("albums-run")).to_have_text("Przerwij"); expect(tid("albums-compare")).to_contain_text("Porównywanie okładek")
    _look(page, q, name, "porównywanie okładek", "albumy-porownywanie", CARD)
    page.mouse.move(5, 5); expect(tid("albums-row")).to_have_count(COVERED, timeout=20000)
    expect(tid("albums-compare")).to_contain_text("są porównane"); expect(tid("albums-run")).to_be_hidden()
    _look(page, q, name, "różne okładki", "albumy-okladki", CARD)
    looks(page, q, name, "albumy-okladki", CARD)
    row = tid("albums-row").first
    q.check("1 utwór bez okładki też ją dostanie" in q.tid(row, "albums-say").inner_text() and q.tid(row, "albums-cover").first.is_checked(), f"{name}: najczęstsza okładka jest zaznaczona")
    q.tid(row, "albums-cover").nth(1).check(); q.tid(row, "albums-fix").click(); _toast(page, "Poprawiono"); expect(tid("albums-row")).to_have_count(COVERED - 1)


def _switch(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("albums-on").click(); _toast(page, "Zapisano"); expect(tid("albums-list")).to_be_hidden()
    tid("albums-on").click(); _toast(page, "Zapisano"); expect(tid("albums-list")).to_be_visible()
    q.check(_count(page, q, "all") > 0, f"{name}: po włączeniu lista wraca")
