"""Ukrywanie i premiery na atrapie: okno „Widoczność”, znaki dla administratora, album, zaznaczanie, Ustawienia i to, co widzi słuchacz."""
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from playwright.sync_api import expect

from qa_czysty import LOGOUT, THEME
from qa_edits import CALL, _focus, _look
from qa_uploads import _file

SONG = 8  # w ulubionych Oli razem z 3 i 12; utwór 9 jest na jej liście nr 10
ALBUM = "/?mock=1#/artist/ItaloBrothers?album=Kwadrat"
DIALOG = "[data-testid=visibility-dialog]"


def visibility(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, f"/?mock=1#/t/{SONG}", 500)
    q.check(q.tid(page, "product-title").count() == 1 and q.tid(page, "visibility-open").count() == 0, f"{name}: gość nie widzi „Widoczność”")
    q.mock_as(page, "full")
    q.go(page, f"/?mock=1#/t/{SONG}", 500)
    total = _call(page, "GET", "/api/tracks?limit=1")["total"]
    q.check(q.tid(page, "product-title").count() == 1 and q.tid(page, "visibility-open").count() == 0, f"{name}: zwykłe konto nie widzi „Widoczność”")
    q.mock_as(page, "admin")
    for step in (_hide, _premiere, _album, _bar, _settings, _card, _packs, _requests):
        step(page, q, name)
    _listener(page, q, name, total)
    _logout(page, q, name)
    _desk(page, q, name)
    _uploaded(page, q, name)
    ctx.close()


def _call(page, method, url, body=None):
    return page.evaluate(CALL, [method, url, body])


def _set(page, ids, state, **later):
    at = {"at": (datetime.now(timezone.utc) + timedelta(**later)).isoformat()} if later else {}
    return _call(page, "POST", "/api/visibility", {"ids": ids, "state": state, **at})


def _new_file(page, track_id):
    """Plik znaleziony przy skanowaniu, gdy nowe czekają ukryte. Atrapa nie skanuje, więc trafia prosto do jej stanu."""
    page.evaluate("""id => { const key = 'melodex-mock-visibility', s = JSON.parse(sessionStorage.getItem(key));
        s.hidden.push([id, { until: null, at: '2026-12-01T10:00:00Z', fresh: true }]); sessionStorage.setItem(key, JSON.stringify(s)); }""", track_id)
    page.reload(wait_until="networkidle")


def _both(page, q, name, what, shot, root):
    for theme in ("light", "dark"):
        page.evaluate(THEME, theme); page.wait_for_timeout(250)
        _look(page, q, name, f"{what}, {theme}", f"visibility-{shot}-{theme}", root)


def _toast(page, text):
    expect(page.locator(".toast", has_text=text)).to_be_visible()


def _open(page, route):
    """Przejście w aplikacji, bez wczytywania strony od nowa."""
    page.evaluate("to => { location.hash = to; }", f"#/{route}")


def _hide(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, f"/?mock=1#/t/{SONG}", 500)
    dialog = tid("visibility-dialog")
    tid("visibility-open").focus(); page.keyboard.press("Enter")
    expect(dialog).to_be_visible()
    q.check(tid("visibility-visible").is_checked() and _focus(page) == "visibility-visible" and not tid("visibility-day").is_visible(), f"{name}: okno zaczyna od obecnego stanu, bez pól daty")
    q.check("na swoich listach i w ulubionych" in dialog.inner_text() and "Pliki na dysku się nie zmieniają" in dialog.inner_text(), f"{name}: okno mówi, co zrobi ukrycie")
    _both(page, q, name, "okno widoczności", "1-okno", DIALOG)
    tid("visibility-save").focus(); page.keyboard.press("Tab")
    q.check(page.evaluate(f"document.querySelector('{DIALOG}').contains(document.activeElement)"), f"{name}: fokus nie wychodzi z okna")
    page.keyboard.press("Escape"); expect(dialog).to_have_count(0)
    q.check(_focus(page) == "visibility-open", f"{name}: Esc zamyka, fokus wraca na przycisk")

    tid("visibility-open").click(); tid("visibility-hidden").check(); tid("visibility-save").click()
    expect(dialog).to_have_count(0); _toast(page, "Ukryto: 1 utwór")
    expect(tid("hidden-note")).to_have_text("Ukryty. Widzi go tylko administrator.")
    expect(tid("visibility-open")).to_be_focused()
    _both(page, q, name, "strona ukrytego utworu", "2-strona", "[data-testid=hidden-note]")
    tid("visibility-open").click()
    q.check(tid("visibility-hidden").is_checked(), f"{name}: okno pamięta, że utwór jest ukryty")
    tid("visibility-save").click(); _toast(page, "Nic się nie zmieniło")

    title = tid("product-title").inner_text()
    q.go(page, f"/?mock=1#/?q={title}", 700)
    card = tid("product-card").filter(has_text=title).first
    expect(q.tid(card, "hidden-badge")).to_have_text("Ukryty")
    q.check("is-hidden" in card.get_attribute("class"), f"{name}: okładka ukrytego utworu na kaflu jest przygaszona")
    card.scroll_into_view_if_needed()
    _both(page, q, name, "kafel ukrytego utworu", "3-kafel", "[data-testid=hidden-badge]")


def _premiere(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, f"/?mock=1#/t/{SONG}", 500)
    tid("visibility-open").click(); tid("visibility-premiere").check()
    day, time, when = tid("visibility-day"), tid("visibility-time"), tid("visibility-when")
    q.check(day.input_value() == str(date.today() + timedelta(1)) and time.input_value() == "00:00" and when.inner_text().endswith("o 00:00, czyli jutro."), f"{name}: premiera domyślnie jutro o północy: {when.inner_text()}")
    day.fill(""); tid("visibility-save").click()
    q.check(tid("visibility-day-error").inner_text() == "Wybierz dzień." and _focus(page) == "visibility-day", f"{name}: brak dnia: błąd przy polu i fokus w nim")
    day.fill(str(date.today())); tid("visibility-save").click()
    q.check(tid("visibility-day-error").inner_text() == "Ta chwila już minęła. Wybierz późniejszą." and when.inner_text() == "Ta chwila już minęła.", f"{name}: godzina, która minęła, jest odrzucona")
    _look(page, q, name, "błąd w polu dnia", "visibility-4-blad", DIALOG)
    day.fill("20277-01-05"); tid("visibility-save").click()
    q.check(tid("visibility-day-error").inner_text() == "Sprawdź datę." and day.get_attribute("max") == str(date.today().replace(year=date.today().year + 5)), f"{name}: rok z pięcioma cyframi to pomyłka, a nie miniona chwila")
    day.fill(str(date.today() + timedelta(8))); time.fill(""); tid("visibility-save").click()
    q.check(tid("visibility-time-error").inner_text() == "Wpisz godzinę." and _focus(page) == "visibility-time" and not tid("visibility-day-error").inner_text(), f"{name}: brak godziny: błąd przy polu i fokus w nim")
    time.fill("18:00")
    q.check(when.inner_text().startswith("Pojawi się w") and when.inner_text().endswith("o 18:00, czyli za 8 dni."), f"{name}: zdanie z dniem tygodnia i liczbą dni: {when.inner_text()}")
    _both(page, q, name, "okno premiery", "5-premiera", DIALOG)
    page.keyboard.press("Enter")
    expect(tid("visibility-dialog")).to_have_count(0); _toast(page, "Zaplanowano premierę: 1 utwór")
    note = tid("hidden-note")
    expect(note).to_contain_text("czyli za 8 dni. Do tego czasu widzi go tylko administrator.")
    q.check(note.inner_text().startswith("Premiera w"), f"{name}: strona utworu podaje termin premiery")
    tid("visibility-open").click()
    q.check(tid("visibility-premiere").is_checked() and day.input_value() == str(date.today() + timedelta(8)) and time.input_value() == "18:00", f"{name}: okno pamięta termin premiery")
    page.keyboard.press("Escape")


def _album(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, ALBUM, 700)
    n = tid("product-card").count()
    q.check(n == 3 and "Widoczność albumu" in tid("visibility-open").inner_text(), f"{name}: album ma jeden przycisk dla wszystkich utworów ({n})")
    tid("visibility-open").click()
    q.check("3 utwory" in tid("visibility-dialog").inner_text() and "Są w katalogu dla wszystkich." in tid("visibility-dialog").inner_text(), f"{name}: okno mówi o wielu utworach")
    tid("visibility-hidden").check(); tid("visibility-save").click()
    _toast(page, "Ukryto: 3 utwory")
    expect(tid("hidden-badge")).to_have_count(3)
    _both(page, q, name, "ukryty album", "6-album", "[data-testid=hidden-badge]")


def _bar(page, q, name):
    """Na własnej liście pasek ma najwięcej przycisków, a jedno okno obejmuje utwory w różnym stanie."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _set(page, [2], "hidden")
    q.go(page, "/?mock=1#/list/12", 700)
    tid("select-start").click()
    q.check(tid("select-visibility").is_disabled(), f"{name}: bez wyboru „Widoczność” jest nieaktywna")
    tid("select-box").nth(0).click(); tid("select-box").nth(1).click()
    size = page.viewport_size
    for w in ((390, 360, 320) if name == "telefon" else (1440, 1100, 800)):
        page.set_viewport_size({"width": w, "height": size["height"]}); page.wait_for_timeout(150)
        bar = tid("select-bar").bounding_box()
        wrong = page.evaluate("""phone => [...document.querySelectorAll('.select-bar button')].filter(b => b.getClientRects().length)
            .filter(b => b.scrollWidth > b.clientWidth + 1 || (phone && b.getBoundingClientRect().height < 44)).map(b => b.dataset.testid)""", name == "telefon")
        q.check(q.overflow(page) <= 1 and bar["x"] >= 0 and bar["x"] + bar["width"] <= w and not wrong, f"{name}: pasek z „Widoczność” mieści się przy {w} px {wrong}")
        page.screenshot(path=q.OUT / f"edits-{name}-visibility-7-pasek-{w}.png")
    page.set_viewport_size(size)
    tid("select-visibility").click()
    states = [tid(f"visibility-{s}").is_checked() for s in ("visible", "hidden", "premiere")]
    tid("visibility-save").click()
    q.check(not any(states) and tid("visibility-none").inner_text() == "Wybierz jedną z możliwości." and _focus(page) == "visibility-visible", f"{name}: przy różnych stanach nic nie jest wybrane i okno prosi o wybór {states}")
    expect(tid("visibility-differ")).to_have_text("Te utwory mają teraz różną widoczność.")
    page.keyboard.press("Escape"); expect(tid("visibility-dialog")).to_have_count(0)
    q.check(_focus(page) == "select-visibility" and tid("select-bar").is_visible(), f"{name}: Esc zamyka okno, zaznaczenie zostaje")
    tid("select-visibility").click(); tid("visibility-visible").check(); tid("visibility-save").click()
    _toast(page, "Widoczne dla wszystkich: 1 utwór")
    expect(tid("select-bar")).to_have_count(0); expect(tid("hidden-badge")).to_have_count(0)
    expect(tid("select-start")).to_be_focused()


def _settings(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    card = tid("settings-visibility")
    rows = q.tid(card, "track-row")
    q.go(page, "/?mock=1#/settings/biblioteka", 700)
    expect(tid("visibility-count")).to_have_text("Ukryte: 4 utwory, w tym z datą premiery: 1.")
    first = q.tid(rows.first, "hidden-badge").inner_text()
    q.check(first.startswith("Premiera ") and first.endswith("18:00") and q.tid(rows.nth(1), "hidden-badge").inner_text() == "Ukryty", f"{name}: najpierw zaplanowane premiery: {first}")
    card.scroll_into_view_if_needed()
    _both(page, q, name, "karta w Ustawieniach", "8-karta", "[data-testid=settings-visibility]")

    q.tid(rows.first, "visibility-show").click()
    expect(tid("visibility-count")).to_have_text("Ukryte: 3 utwory.")
    q.check(_focus(page) == "visibility-show", f"{name}: po „Pokaż teraz” fokus przechodzi na następny wiersz")
    page.locator(".toast", has_text="Widoczny dla wszystkich").locator("button").click()
    expect(tid("visibility-count")).to_have_text("Ukryte: 4 utwory, w tym z datą premiery: 1.")
    q.check(q.tid(rows.first, "hidden-badge").inner_text() == first, f"{name}: „Cofnij” przywraca premierę z tą samą datą")
    mine = rows.first.get_attribute("data-track-id")
    q.tid(rows.first, "visibility-change").click()
    tid("visibility-hidden").check(); tid("visibility-save").click()
    expect(tid("visibility-count")).to_have_text("Ukryte: 4 utwory.")
    page.wait_for_timeout(200)
    q.check(_focus(page) == "visibility-change" and page.evaluate("document.activeElement.closest('li').dataset.trackId") == mine, f"{name}: po „Zmień” fokus zostaje przy tym samym utworze")

    _new_file(page, 20)
    expect(rows.first).to_contain_text("nowy plik, czeka na decyzję")
    q.tid(rows.first, "visibility-change").click()
    q.check(tid("visibility-hidden").is_checked(), f"{name}: nowy plik jest na początku listy i czeka ukryty")
    tid("visibility-save").click(); _toast(page, "Ukryto: 1 utwór")
    expect(tid("settings-visibility")).not_to_contain_text("nowy plik, czeka")

    new = tid("visibility-new")
    q.check(not new.is_checked(), f"{name}: nowe pliki są domyślnie widoczne od razu")
    new.check(); _toast(page, "Nowe pliki będą czekać ukryte"); expect(new).to_be_focused()
    page.reload(wait_until="networkidle")
    expect(new).to_be_checked()
    new.uncheck(); _toast(page, "Nowe pliki będą widoczne od razu")

    many = [t["id"] for t in _call(page, "GET", "/api/tracks?limit=30&sort=title")["items"]]
    _set(page, many, "hidden")
    page.reload(wait_until="networkidle")
    expect(rows).to_have_count(20)
    tid("visibility-more").click()
    expect(tid("visibility-more")).to_be_hidden()
    q.check(rows.count() == len({r.get_attribute("data-track-id") for r in rows.all()}) > 20, f"{name}: „Pokaż więcej” dokłada resztę bez powtórzeń ({rows.count()})")
    q.tid(card, "select-start").click(); tid("select-all").click()
    expect(tid("select-count")).to_have_text(f"Zaznaczono {rows.count()} {'utwory' if rows.count() % 10 in (2, 3, 4) else 'utworów'}")
    tid("select-visibility").click(); tid("visibility-visible").check(); tid("visibility-save").click()
    expect(tid("visibility-count")).to_have_text("Żaden utwór nie jest ukryty.")
    q.check(rows.count() == 0 and not q.tid(card, "select-start").is_visible() and tid("visibility-new").is_visible(), f"{name}: wszystkie naraz znów widoczne, karta odświeża się bez zmiany strony")


def _card(page, q, name):
    """Karta powstaje raz, a zmiany dzieją się także poza nią. W Ustawieniach mogą też czekać niezapisane pola."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    card, count = tid("settings-visibility"), tid("visibility-count")
    q.go(page, "/?mock=1#/settings/biblioteka", 700)
    expect(count).to_have_text("Żaden utwór nie jest ukryty.")
    _open(page, "settings/statystyki"); expect(card).to_be_hidden()
    _set(page, [30], "premiere", days=3); _set(page, [31], "premiere", days=5)
    _open(page, "settings/biblioteka")
    expect(count).to_have_text("Ukryte: 2 utwory, w tym z datą premiery: 2.")
    q.check(True, f"{name}: karta wczytuje się od nowa, gdy ktoś na nią wraca")

    q.tid(card, "select-start").click(); tid("select-all").click(); tid("select-visibility").click()
    q.check(not any(tid(f"visibility-{s}").is_checked() for s in ("visible", "hidden", "premiere")) and not tid("visibility-day").is_visible() and tid("visibility-differ").inner_text() == "Te utwory mają teraz różne daty premiery.",
            f"{name}: przy różnych datach premiery okno mówi o tym i nie podpowiada żadnej")
    _both(page, q, name, "okno przy różnych datach", "10-rozne", DIALOG)
    page.keyboard.press("Escape"); expect(tid("visibility-dialog")).to_have_count(0)

    interval = tid("scan-interval")
    was = interval.input_value(); interval.select_option("15"); expect(tid("settings-save")).to_be_visible()
    tid("select-edit").click(); tid("bulk-year-on").check(); tid("bulk-year-value").fill("1999"); tid("bulk-next").click(); tid("bulk-save").click()
    _toast(page, "Poprawiono opis: 2 utwory"); expect(tid("select-bar")).to_have_count(0)
    q.check(was != "15" and interval.input_value() == "15" and tid("settings-save").is_visible(), f"{name}: „Popraw opisy” z karty nie gubi niezapisanych pól w Ustawieniach")
    interval.select_option(was)

    tid("scan-now").click()
    _set(page, [32], "hidden")
    expect(count).to_have_text("Ukryte: 3 utwory, w tym z datą premiery: 2.", timeout=20000)
    q.check(True, f"{name}: po skanowaniu karta sama pokazuje nowe ukryte utwory")

    row = q.tid(card, "track-row").first
    href, title = row.locator("a.t-title").get_attribute("href"), row.locator("a.t-title").inner_text()
    q.tid(row, "visibility-show").click(); undo = page.locator(".toast", has_text="Widoczny dla wszystkich").locator("button")
    expect(undo).to_be_visible(); expect(count).to_have_text("Ukryte: 2 utwory, w tym z datą premiery: 1.")
    _open(page, href[2:]); expect(tid("product-title")).to_contain_text(title); expect(tid("hidden-note")).to_have_count(0)
    undo.click(); _toast(page, "Premiera znów zaplanowana")
    expect(tid("hidden-note")).to_contain_text("czyli za 3 dni")
    q.check(True, f"{name}: „Cofnij” działa i mówi o tym także po wyjściu z Ustawień")
    _set(page, [30, 31, 32], "visible")


def _packs(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    pack = _call(page, "POST", "/api/packs", {"name": "Premierowa", "track_ids": [30, 31]})
    _call(page, "PATCH", f"/api/packs/{pack['id']}", {"visible": True})
    _set(page, [30], "hidden")
    q.go(page, f"/?mock=1#/pack/{pack['id']}", 600)
    expect(tid("pack-meta")).to_contain_text("ukryte: 1 (klienci ich nie widzą)")
    q.check(tid("pack-state").inner_text() == "", f"{name}: paczka, z której klienci widzą choć jeden utwór, nie potrzebuje uwagi")
    title = tid("track-row").first.locator("a.t-title").inner_text()
    tid("pack-add").click(); tid("pack-search").fill(title)
    expect(q.tid(tid("pack-found-track").filter(has_text=title).first, "hidden-badge")).to_have_text("Ukryty")
    page.keyboard.press("Escape")
    _set(page, [31], "premiere", days=5)
    page.reload(wait_until="networkidle")
    expect(tid("pack-state")).to_have_text("Wszystkie utwory z tej paczki są ukryte. Klienci zobaczą ją, gdy pokażesz choć jeden.")
    _both(page, q, name, "paczka z samymi ukrytymi", "11-paczka", "[data-testid=pack-state]")
    q.go(page, "/?mock=1#/settings/sklep", 700)
    expect(tid("pack-row").first).to_contain_text("ukryte: 2 · klienci jej teraz nie widzą")
    _set(page, [30, 31], "visible")


def _requests(page, q, name):
    """Zgłoszenie oznaczone ukrytym utworem: administrator widzi znak, a klient dostaje odpowiedź dopiero razem z utworem."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _set(page, [5], "hidden")
    q.go(page, "/?mock=1#/settings/zgloszenia", 100); page.reload(wait_until="networkidle")
    row = tid("request").filter(has_text="Szklane góry"); badge = q.tid(row, "hidden-badge")
    expect(badge).to_have_text("Ukryty")
    _open(page, "settings/biblioteka"); q.tid(tid("settings-visibility"), "visibility-show").click()
    _open(page, "settings/zgloszenia"); expect(badge).to_have_count(0)
    page.locator(".toast", has_text="Widoczny dla wszystkich").locator("button").click(); expect(badge).to_have_text("Ukryty")
    q.check(True, f"{name}: lista zgłoszeń sama zauważa zmianę z karty „Ukryte i premiery”")
    expect(q.tid(row, "request-later")).to_have_text("Kto na niego czeka, dowie się, gdy utwór pojawi się w katalogu.")
    row.scroll_into_view_if_needed()
    _both(page, q, name, "zgłoszenie z ukrytym utworem", "12-zgloszenie", "[data-testid=request-later]")

    mine = tid("my-request").filter(has_text="Szklane góry")
    q.mock_as(page, "full")
    news = _call(page, "GET", "/api/auth/me")["news"]["requests"]
    q.go(page, "/?mock=1#/me/zgloszenia", 600)
    expect(q.tid(mine, "request-status")).to_have_text("W rozmowach")
    q.check(news == 0 and q.tid(mine, "request-news").count() == 0 and q.tid(mine, "request-listen").count() == 0, f"{name}: klient nie dowiaduje się o utworze, dopóki jest ukryty (nowych odpowiedzi: {news})")
    q.go(page, "/?mock=1#/list/10", 700)
    expect(tid("list-unavailable")).to_have_text("1 utwór jest teraz niedostępny. Wróci na swoje miejsce, gdy znów pojawi się w katalogu.")
    lost = sum(1 for i in _call(page, "GET", "/api/lists/10")["items"] if not i["track"]) + 1
    tid("list-duplicate").click()
    _toast(page, f"bez utworów, których nie ma teraz w katalogu: {lost}")

    q.mock_as(page, "admin"); _set(page, [5], "visible"); q.mock_as(page, "full")
    q.go(page, "/?mock=1#/me/zgloszenia", 600)
    expect(q.tid(mine, "request-status")).to_have_text("Dodane")
    q.check(q.tid(mine, "request-news").count() == 1 and q.tid(mine, "request-listen").count() == 1, f"{name}: po pokazaniu utworu klient dostaje nową odpowiedź z przyciskiem „Posłuchaj”")
    q.mock_as(page, "admin")


def _listener(page, q, name, total):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    album = [t["id"] for t in _call(page, "GET", "/api/tracks?artist=ItaloBrothers&limit=50")["items"] if (t["album"] or "").lower() == "kwadrat"]
    _set(page, [SONG, 9, *album], "hidden")
    _set(page, [3], "premiere", days=8)
    _set(page, [12], "premiere", seconds=3)
    q.mock_as(page, "full")
    page.wait_for_timeout(3000); page.reload(wait_until="networkidle")
    now = _call(page, "GET", "/api/tracks?limit=1")["total"]
    q.check(len(album) == 3 and now == total - 6, f"{name}: słuchacz ma w katalogu o 6 utworów mniej ({total} → {now}), premiera sama się otworzyła")
    for path, text in ((f"t/{SONG}", "Nie ma takiego utworu"), ("t/3", "Nie ma takiego utworu"), (ALBUM.split("#/")[1], "Nie ma takiego albumu")):
        q.go(page, f"/?mock=1#/{path}", 500)
        expect(page.locator("#view")).to_contain_text(text)
    q.go(page, "/?mock=1#/t/12", 500)
    q.check(tid("product-title").count() == 1 and tid("hidden-note").count() == 0, f"{name}: utwór po premierze otwiera się słuchaczowi bez żadnych znaków")
    q.go(page, "/?mock=1#/me/ulubione", 700)
    expect(tid("list-unavailable")).to_have_text("2 utwory są teraz niedostępne. Wrócą na swoje miejsce, gdy znów pojawią się w katalogu.")
    q.check(tid("track-row").count() == 1 and tid("hidden-badge").count() == 0, f"{name}: w ulubionych zostaje utwór po premierze, o ukrytych mówi jedno zdanie bez tytułów")
    _both(page, q, name, "ulubione słuchacza", "9-ulubione", "[data-testid=list-unavailable]")
    tid("select-start").click(); tid("select-all").click(); tid("select-remove").click()
    expect(tid("empty-state")).to_contain_text("2 utwory są teraz niedostępne. Wrócą na swoje miejsce")
    q.check("Teraz nic tu nie ma" in tid("empty-state").inner_text() and not tid("list-unavailable").is_visible(), f"{name}: gdy zostały same ukryte, strona nie mówi „nie masz ulubionych”")
    q.go(page, "/?mock=1#/list/10", 700)
    expect(tid("list-unavailable")).to_have_text("1 utwór jest teraz niedostępny. Wróci na swoje miejsce, gdy znów pojawi się w katalogu.")
    q.check(tid("visibility-open").count() == 0 and q.overflow(page) <= 1, f"{name}: lista słuchacza też mówi, czemu jest krótsza")


def _logout(page, q, name):
    """Po wylogowaniu administratora lista wykonawców i licznik nie pamiętają ukrytych, bez wczytywania strony od nowa."""
    q.mock_as(page, "admin")
    only = next(a["name"] for a in _call(page, "GET", "/api/artists")["items"] if a["track_count"] == 1)
    song = _call(page, "GET", f"/api/tracks?artist={quote(only)}")["items"][0]
    _set(page, [song["id"]], "hidden")
    page.reload(wait_until="networkidle")
    link, count = page.locator("#side-list a").filter(has=page.get_by_text(only, exact=True)), page.locator("#library-status .lib-count")
    expect(link).to_have_count(1); expect(count).to_contain_text("utw"); before = count.text_content()
    page.evaluate(LOGOUT)
    expect(link).to_have_count(0); expect(count).not_to_have_text(before)
    q.check(page.locator("#library-status a").count() == 0, f"{name}: wylogowanie od razu zabiera ukrytych z listy wykonawców ({only}) i z licznika ({before} → {count.text_content()})")


def _desk(page, q, name):
    """Pomocnik zna prawdziwy stan zgłoszenia i moderuje komentarze, ale ukrytego utworu dalej nie widzi."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    kasia = {"email": "kasia@example.com", "password": "haslo-kasia"}
    new = _call(page, "POST", "/api/auth/register", {**kasia, "name": "Kasia"})
    q.mock_as(page, "admin")
    _call(page, "PATCH", f"/api/users/{new['id']}", {"helper": True})
    title = _call(page, "GET", f"/api/tracks/{SONG}")["title"]
    _set(page, [5, SONG], "hidden")
    _call(page, "POST", "/api/auth/login", kasia)
    page.reload(wait_until="networkidle")
    q.go(page, "/?mock=1#/obsluga/zgloszenia", 500)
    row = tid("request").filter(has_text="Szklane góry")
    expect(q.tid(row, "request-status")).to_have_text("Dodane")
    expect(q.tid(row, "request-later")).to_have_text("Kto na niego czeka, dowie się, gdy utwór pojawi się w katalogu.")
    q.check(q.tid(row, "hidden-badge").count() == 0 and row.locator("a").count() == 0, f"{name}: pomocnik widzi prawdziwy stan zgłoszenia, bez odnośnika do ukrytego utworu")
    row.scroll_into_view_if_needed()
    _both(page, q, name, "zgłoszenie u pomocnika", "13-pomocnik", "[data-testid=request-later]")
    q.go(page, "/?mock=1#/obsluga/komentarze", 500)
    expect(tid("reported")).to_contain_text("utwór niedostępny teraz w katalogu")
    q.check(title not in page.locator("#view").inner_text() and tid("reported-delete").count() == 1, f"{name}: zgłoszony komentarz da się rozpatrzyć, a tytułu ukrytego utworu nie widać")
    q.mock_as(page, "admin"); _set(page, [5, SONG], "visible")


def _uploaded(page, q, name):
    """Plik wgrany przez stronę też czeka na decyzję, a karty „Wgrywanie utworów” i „Ukryte i premiery” pokazują to samo."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _set(page, [t["id"] for t in _call(page, "GET", "/api/tracks?limit=100")["items"]], "visible")
    q.go(page, "/?mock=1&uploads=on#/settings/biblioteka", 700)
    expect(tid("visibility-count")).to_have_text("Żaden utwór nie jest ukryty.")
    tid("visibility-new").check(); _toast(page, "Nowe pliki będą czekać ukryte")
    tid("upload-input").set_input_files([_file("Kapela - Pierwszy.mp3"), _file("Kapela - Drugi.mp3")])
    _toast(page, "Wgrywanie zakończone: dodano 2 utwory (ukryte: 2)")
    rows, waiting = tid("upload-added").locator("li"), q.tid(tid("settings-visibility"), "track-row")
    expect(q.tid(rows, "hidden-badge")).to_have_count(2)
    expect(tid("visibility-count")).to_have_text("Ukryte: 2 utwory.")
    expect(waiting.first).to_contain_text("nowy plik, czeka na decyzję")
    _both(page, q, name, "wgrane pliki czekają na decyzję", "14-wgrane", "[data-testid=upload-added]")
    q.check(page.evaluate("[...document.querySelectorAll('[data-testid=visibility-list] .t-sub')].every((e) => e.scrollWidth <= e.clientWidth)"), f"{name}: dopisek przy nowym pliku widać w całości")
    q.tid(waiting.first, "visibility-show").click()
    expect(q.tid(rows, "hidden-badge")).to_have_count(1)
    left = rows.filter(has=page.locator("[data-testid=hidden-badge]"))
    q.tid(left, "upload-delete").click(); tid("confirm-yes").click()
    expect(tid("visibility-count")).to_have_text("Żaden utwór nie jest ukryty.")
    q.check(rows.count() == 1, f"{name}: „Pokaż teraz” zdejmuje znak z wgranego utworu, a usunięty plik znika z ukrytych")
    tid("visibility-new").uncheck(); _toast(page, "Nowe pliki będą widoczne od razu")
