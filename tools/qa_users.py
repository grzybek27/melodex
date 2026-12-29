"""Panel użytkowników na atrapie: liczby, filtry, strony, okno konta, nowe konto, zmiany zbiorcze, dziennik i CSV."""
from pathlib import Path
from urllib.parse import quote, urlsplit

from playwright.sync_api import expect

PAGE = "/?mock=1&users=60#/settings/uzytkownicy"


def users(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1&users=60#/login?next=" + quote("#/settings/uzytkownicy", safe=""), 300)
    q.fill_login(page, "admin@example.com", "admin")
    expect(q.tid(page, "user-row")).to_have_count(25)
    for step in (_list, _account, _bulk, _csv, _import, _create):
        step(page, q, name)
    ctx.close()


def _look(page, q, name, what, shot, root=".set-layout"):
    page.wait_for_function("() => document.getAnimations().every((a) => a.playState !== 'running' || a.effect.getComputedTiming().iterations === Infinity)")  # okno otwiera się lekko pomniejszone
    q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {what}: bez poziomego przewijania, kontrolki mają nazwy {q.unnamed(page)[:3]}")
    if name == "telefon":
        small = page.evaluate("""root => [...document.querySelectorAll(`${root} :is(button, a.btn, select, input)`)].filter(e => e.getClientRects().length)
            .map(e => (e.type === 'checkbox' && e.closest('label')) || e).filter(e => e.getBoundingClientRect().height < 44).map(e => e.dataset.testid || e.className)""", root)
        q.check(not small, f"telefon: {what}: cele dotyku ≥ 44 px {small[:4]}")
    page.screenshot(path=q.OUT / f"users-{name}-{shot}.png")


def _list(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    rows, count = tid("user-row"), tid("users-count")
    kpi = lambda k: tid(f"users-kpi-{k}").locator(".kpi-value").inner_text()  # noqa: E731
    expect(tid("users-kpi-total")).to_contain_text("63")
    q.check([kpi(k) for k in ("total", "new", "full", "blocked")] == ["63", "2", "17", "7"], f"{name}: liczby kont {[kpi(k) for k in ('total', 'new', 'active', 'full', 'blocked')]}")
    q.check("63 konta" in count.inner_text() and "1–25" in count.inner_text() and tid("users-page").inner_text() == "Strona 1 z 3", f"{name}: liczba wyników i strona: {count.inner_text()}")
    q.check("Marek" in rows.first.inner_text(), f"{name}: najnowsze konto pierwsze")
    _look(page, q, name, "lista", "1-lista")
    rows.nth(3).scroll_into_view_if_needed(); page.screenshot(path=q.OUT / f"users-{name}-2-wiersze.png")
    display = rows.first.evaluate("e => getComputedStyle(e).display")
    q.check(display == ("grid" if name == "telefon" else "table-row"), f"{name}: układ wierszy: {display}")

    tid("users-next").click(); expect(tid("users-page")).to_have_text("Strona 2 z 3")
    tid("users-next").click(); expect(rows).to_have_count(13)
    q.check(tid("users-next").is_disabled(), f"{name}: na ostatniej stronie „Następna” nieaktywna")
    tid("users-sort").select_option("name"); expect(tid("users-page")).to_have_text("Strona 1 z 3"); expect(rows.first).to_contain_text("Anna")
    for box, value, expected in (("users-blocked", "true", 7), ("users-role", "admin", 1), ("users-activity", "never", 12), ("users-access", "full", 17)):
        tid(box).select_option(value); expect(rows).to_have_count(expected)
        tid("users-clear").click(); expect(rows).to_have_count(25)
    tid("users-search").fill("ZIELINSKI"); expect(rows).to_have_count(1); expect(rows.first).to_contain_text("Marek Zieliński")
    tid("users-role").select_option("admin"); expect(rows).to_have_count(0)
    q.check("Brak kont" in tid("settings-users").inner_text() and not tid("users-next").is_visible(), f"{name}: brak wyników → pusty stan")
    tid("users-clear").click(); expect(rows).to_have_count(25)
    if name == "telefon":
        for w in (360, 320):
            page.set_viewport_size({"width": w, "height": 844}); page.wait_for_timeout(200)
            q.check(q.overflow(page) <= 1, f"telefon: {w}px: bez poziomego przewijania")
            wide = page.evaluate("() => [...document.querySelectorAll('.set-nav a, .users-table td, .users-bulk .btn')].filter(e => e.getClientRects().length && e.scrollWidth > e.clientWidth + 1 && !e.classList.contains('u-who')).map(e => e.textContent)")
            q.check(not wide, f"telefon: {w}px: nic nie wychodzi poza swoje pole {wide[:3]}")
            page.screenshot(path=q.OUT / f"users-telefon-1-{w}.png")
        page.set_viewport_size({"width": 390, "height": 844})
    else:
        page.set_viewport_size({"width": 800, "height": 900}); page.wait_for_timeout(200)
        q.check(q.overflow(page) <= 1 and len(set(page.evaluate("() => [...document.querySelectorAll('.set-cat')].map(e => Math.round(e.getBoundingClientRect().top))"))) == 2, "tablet: kategorie w dwóch rzędach")
        page.screenshot(path=q.OUT / "users-tablet.png")
        page.set_viewport_size({"width": 1440, "height": 900})


def _open(page, q, text):
    q.tid(page, "users-search").fill(text)
    row = q.tid(page, "user-row")
    expect(row).to_have_count(1); expect(row).to_contain_text(text)  # poprzedni wynik też mógł mieć jeden wiersz
    q.tid(row, "user-manage").click()
    expect(q.tid(page, "user-counts")).to_be_visible()
    return row


def _account(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    row = _open(page, q, "ola@")
    q.check(tid("user-counts").locator("dd").all_inner_texts()[:2] == ["3", "2"], f"{name}: liczba ulubionych i list {tid('user-counts').locator('dd').all_inner_texts()}")
    dialog = tid("user-dialog")
    q.check("Na imprezę" not in dialog.inner_text() and "nie widzi" in dialog.inner_text(), f"{name}: bez treści list i historii")
    q.check(tid("user-session").count() == 2, f"{name}: urządzenia użytkownika")
    _look(page, q, name, "okno konta", "3-konto", "[data-testid=user-dialog]")
    box = dialog.bounding_box()
    q.check(box["x"] >= 0 and box["x"] + box["width"] <= page.viewport_size["width"], f"{name}: okno mieści się na ekranie")
    tid("user-sessions-end").click(); expect(tid("user-no-sessions")).to_be_visible()
    tid("user-role").click(); expect(tid("user-role")).to_have_text("Odbierz rolę administratora"); expect(tid("user-download")).to_have_count(0)
    q.check(page.evaluate("document.activeElement.dataset.testid") == "user-role", f"{name}: po zmianie fokus zostaje na przycisku")
    tid("user-role").click(); expect(tid("user-download")).to_be_visible()
    tid("user-block").click(); expect(tid("user-block")).to_have_text("Odblokuj konto")
    page.keyboard.press("Escape"); expect(dialog).to_have_count(0)
    expect(row).to_contain_text("Zablokowane")
    q.check(page.evaluate("document.activeElement.dataset.testid") == "user-manage", f"{name}: po zamknięciu fokus wraca do wiersza")
    log = tid("users-log-row")
    expect(log).to_have_count(4)
    q.check("Zablokowano konto: Ola" in log.first.inner_text() and "Anna" in log.first.inner_text() and "@" not in tid("users-log").inner_text(), f"{name}: dziennik: {log.first.inner_text()}")

    _open(page, q, "admin@")
    q.check(tid("user-self").is_visible() and tid("user-role").count() + tid("user-block").count() + tid("user-delete").count() == 0, f"{name}: własnego konta nie da się tu odciąć")
    page.keyboard.press("Escape")
    _open(page, q, "osoba60@")
    tid("user-delete").click(); tid("confirm-yes").click()
    expect(tid("user-row")).to_have_count(0); expect(tid("users-kpi-total")).to_contain_text("62")


def _bulk(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    rows = tid("user-row")
    tid("users-search").fill("example"); expect(rows).to_have_count(25)
    tid("users-sort").select_option("name"); expect(rows.first).to_contain_text("Anna")
    q.check(tid("user-pick").first.is_disabled() and not tid("users-bulk").is_visible(), f"{name}: własnego konta nie da się zaznaczyć")
    tid("users-pick-page").check()
    expect(tid("users-picked")).to_have_text("Zaznaczono: 24")
    _look(page, q, name, "zaznaczone konta", "4-zaznaczone")
    tid("users-next").click(); expect(tid("users-page")).to_have_text("Strona 2 z 3"); tid("user-pick").first.check()
    expect(tid("users-picked")).to_have_text("Zaznaczono: 25")
    tid("users-search").fill("osoba 1"); expect(tid("users-bulk")).to_be_hidden()  # zmiana filtra odznacza
    tid("users-search").fill("osoba11@"); expect(rows).to_have_count(1)
    tid("user-pick").check(); tid("bulk-access-on").click()
    q.check("1 konto" in tid("confirm-dialog").inner_text(), f"{name}: pytanie podaje liczbę kont")
    tid("confirm-yes").click(); expect(rows).to_contain_text("Pełne utwory"); expect(tid("users-bulk")).to_be_hidden()

    # Drugi administrator: zabranie mu dostępu się nie uda i widać to z nazwy.
    _open(page, q, "marek@"); tid("user-role").click(); expect(tid("user-role")).to_have_text("Odbierz rolę administratora"); page.keyboard.press("Escape")
    tid("users-clear").click(); expect(rows).to_have_count(25)
    tid("users-access").select_option("full"); expect(rows).to_have_count(17)
    tid("users-pick-page").check(); tid("bulk-access-off").click(); tid("confirm-yes").click()
    expect(tid("users-result")).to_contain_text("Marek Zieliński: Administrator zawsze ma pełny dostęp")
    q.check("Nie udało się zmienić: 1." in tid("users-result").inner_text(), f"{name}: częściowa odmowa: {tid('users-result').inner_text()[:90]}")
    expect(rows).to_have_count(2)
    tid("users-result").scroll_into_view_if_needed(); page.screenshot(path=q.OUT / f"users-{name}-5-odmowa.png")
    tid("users-result-close").click(); expect(tid("users-result")).to_be_hidden()
    tid("users-clear").click(); expect(rows).to_have_count(25)


def _csv(page, q, name):
    # Nazwa udająca formułę arkusza.
    page.evaluate("""async () => { const { mockFetch } = await import(new URL('mock.js', document.querySelector('script[type=module]').src).href);
        await mockFetch('/api/users', { method: 'POST', body: JSON.stringify({ email: 'wzor@example.com', name: '=1+1;"x"' }) }); }""")
    with page.expect_download() as d:
        q.tid(page, "users-export").click()
    data = Path(d.value.path()).read_bytes()
    lines = data.decode("utf-8-sig").split("\r\n")
    q.check(data.startswith(b"\xef\xbb\xbf") and lines[0].startswith('"Nazwa";"E-mail";"Rola"'), f"{name}: CSV w UTF-8 z BOM: {lines[0]}")
    q.check(len(lines) == 65 and lines[-1] == "" and d.value.suggested_filename.endswith(".csv"), f"{name}: CSV ma wszystkie konta, nie tylko stronę ({len(lines)} wierszy)")
    q.check(any(x.startswith("\"'=1+1;\"\"x\"\"\";\"wzor@example.com\"") for x in lines), f"{name}: formuła w nazwie jest zwykłym tekstem")


def _import(page, q, name):
    """Konta z pliku: złe kolumny, podgląd z błędami, windows-1250 i średniki, dodanie wszystkich, linki tylko raz."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    put = lambda text, enc="utf-8-sig": tid("users-file").set_input_files({"name": "klienci.csv", "mimeType": "text/csv", "buffer": text.encode(enc)})  # noqa: E731
    tid("users-import-open").click(); expect(tid("users-file")).to_be_focused()
    put("Imię;Telefon\nAla;1"); expect(tid("users-file-error")).to_contain_text("Nie rozpoznano kolumn")
    put("Nazwa,E-mail\n"); expect(tid("users-file-error")).to_contain_text("nie ma żadnych kont")
    put("Nazwa;E-mail\n" + "".join(f"K{i};k{i}@example.com\n" for i in range(501))); expect(tid("users-file-error")).to_contain_text("najwyżej 500")
    put("E-mail;Nazwa;Grupa\r\nzolw@example.com;\"Żółw; spółka\";\r\n\r\nola@example.com;Ola;\r\nźle;Ktoś;\r\nzolw@example.com;Drugi;\r\ninny@example.com;Inny;Nie ma takiej\r\nbob@example.com;Bob;\r\n", "cp1250")
    expect(tid("users-import-count")).to_contain_text("2 konta"); expect(tid("import-row")).to_have_count(6)
    text = tid("users-import-result").inner_text()
    q.check(all(t in text for t in ("Z błędem: 4", "Żółw; spółka", "ma już konto", "Nieprawidłowy adres", "wcześniej", "Nie ma grupy")) and tid("import-row").nth(3).inner_text().split()[-1] != "dodania", f"{name}: podgląd mówi, co jest nie tak, i zna polskie znaki z Windows")
    _look(page, q, name, "konta z pliku", "8-plik", "[data-testid=users-import]")
    q.check(page.evaluate("document.querySelector('[data-testid=import-row] td').textContent") == "4", f"{name}: numer wiersza jak w arkuszu, mimo pustych wierszy")
    tid("users-import-save").click(); expect(tid("users-import-done")).to_contain_text("2 konta")
    tid("users-import-close").click(); expect(tid("users-links-note")).to_contain_text("nie są jeszcze pobrane")
    with page.expect_download() as d:
        tid("users-links").click()
    lines = Path(d.value.path()).read_bytes().decode("utf-8-sig").strip().split("\r\n")
    q.check(len(lines) == 3 and "#/reset/" in lines[1] and lines[1].startswith('"Żółw; spółka"') and lines[1] != lines[2], f"{name}: każda osoba ma własny link w pliku")
    _look(page, q, name, "linki", "9-linki", "[data-testid=users-import-done]")
    tid("users-import-close").click(); expect(tid("users-import-done")).to_have_count(0)
    expect(tid("users-log-row").first).to_contain_text("z pliku"); tid("users-search").fill("bob@"); expect(tid("user-row")).to_have_count(1); tid("users-search").fill("")


def _create(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    reg = tid("accounts-registration"); reg.uncheck(); expect(reg).to_be_enabled()
    tid("user-create").click()
    _look(page, q, name, "nowe konto", "6-nowe", "[data-testid=new-dialog]")
    q.check(tid("new-dialog").locator("input[type=password]").count() == 0, f"{name}: administrator nie podaje hasła")
    tid("new-submit").click(); expect(tid("new-email-error")).not_to_be_empty(); expect(tid("new-name-error")).to_have_text("Wpisz nazwę.")
    tid("new-email").fill("ola@example.com"); tid("new-name").fill("Nowa <b>osoba</b>"); tid("new-access").check(); tid("new-submit").click()
    expect(tid("new-email-error")).to_have_text("Ten adres ma już konto")
    tid("new-email").fill("nowa@example.com"); tid("new-submit").click()
    expect(tid("new-done")).to_contain_text("Nowa <b>osoba</b>")
    url = tid("reset-url").input_value()
    page.screenshot(path=q.OUT / f"users-{name}-7-link.png")
    tid("new-close").click(); expect(tid("new-dialog")).to_have_count(0)
    tid("users-search").fill("nowa@"); expect(tid("user-row")).to_have_count(1)
    expect(tid("user-row")).to_contain_text("nigdy"); expect(tid("user-row")).to_contain_text("Pełne utwory")
    tid("settings-cat-konto").click(); tid("logout").click(); expect(tid("settings-login")).to_be_visible()
    page.evaluate("r => { location.hash = r }", "#" + urlsplit(url).fragment)
    tid("reset-password").fill("moje-haslo"); tid("reset-repeat").fill("moje-haslo"); tid("reset-submit").click()
    q.fill_login(page, "nowa@example.com", "moje-haslo")
    expect(tid("account-link")).to_be_visible()
    q.check(True, f"{name}: nowa osoba ustawia hasło z linku i się loguje, choć rejestracja jest wyłączona")
