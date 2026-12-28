"""Wgrywanie utworów na atrapie: wybór folderu, postęp i wyniki, wyjście w trakcie, kłopoty po drodze, przerywanie, upuszczanie, wgrane wcześniej, włącznik."""
import re

from playwright.sync_api import expect

from qa_limits import ADMIN
from qa_requests import CALL

CARD = "[data-testid=settings-upload]"
OWN = "/opt/melodex/data/wgrane"
FOCUS = "document.activeElement.dataset.testid"
LEAVING = "(() => { const e = new Event('beforeunload', { cancelable: true }); dispatchEvent(e); return e.defaultPrevented; })()"


def uploads(browser, q, mobile=False):
    name = "telefon" if mobile else "komputer"
    for mode, step in (("off", _setup), ("on", _send), ("on", _leave), ("on", _trouble), ("on", _stops), ("on", _stop), ("on", _older), ("on", _off)):
        ctx = q.new_ctx(browser, mobile)
        page = ctx.new_page(); q.attach(page)
        q.go(page, "/?mock=1#/", 100)
        page.evaluate(CALL, ADMIN)
        q.go(page, f"/?mock=1&uploads={mode}#/settings/biblioteka", 300)
        expect(q.tid(page, "upload-choice" if mode == "off" else "upload-zone")).to_be_visible()
        step(page, q, name)
        ctx.close()


def _file(name, size=700_000):
    return {"name": name, "mimeType": "audio/mpeg", "buffer": bytes(size)}


def _add(page, q, *files):
    q.tid(page, "upload-input").set_input_files([_file(f) if isinstance(f, str) else f for f in files])


def _hold(page, on):
    page.evaluate("on => { window.__hold = on; }", on)


def _rows(page, q, group):
    return q.tid(page, f"upload-{group}").locator("li")


def _toast(page):
    return page.locator(".toast").last


def _look(page, q, name, what, shot, themes=False):
    page.wait_for_function("() => document.getAnimations().every((a) => a.playState !== 'running' || a.effect.getComputedTiming().iterations === Infinity)")
    for w in ((390, 320) if name == "telefon" else (1440,)):
        page.set_viewport_size({"width": w, "height": 844 if name == "telefon" else 900}); page.wait_for_timeout(200)
        page.locator(CARD).scroll_into_view_if_needed()
        q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}, {w}px: {what}: bez poziomego przewijania, kontrolki mają nazwy {q.unnamed(page)[:3]}")
        out = page.evaluate("""root => { const b = document.querySelector(root).getBoundingClientRect(); return [...document.querySelectorAll(`${root} :is(button, input, a, code, li, .t-sub, .t-title)`)]
            .filter(e => e.getClientRects().length && e.getBoundingClientRect().right > b.right - 8).map(e => e.dataset.testid || e.className); }""", CARD)
        q.check(not out, f"{name}, {w}px: {what}: nic nie wystaje {out[:4]}")
        if name == "telefon":
            small = page.evaluate("""root => [...document.querySelectorAll(`${root} :is(button, input, .upload-actions a)`)].filter(e => e.getClientRects().length)
                .map(e => (/checkbox|radio/.test(e.type) && e.closest('label')) || e).filter(e => e.getBoundingClientRect().height < 43.5).map(e => e.dataset.testid || e.className)""", CARD)
            q.check(not small, f"telefon, {w}px: {what}: cele dotyku ≥ 44 px {small[:4]}")
        # Cała karta naraz: w wysokim oknie nic jej nie ucina ani nie zasłania.
        page.evaluate("() => document.querySelectorAll('.toast').forEach((t) => t.remove())")
        page.set_viewport_size({"width": w, "height": int(page.locator(CARD).bounding_box()["height"]) + 400}); page.wait_for_timeout(200)
        page.locator(CARD).screenshot(path=q.OUT / f"uploads-{name}-{shot}-{w}.png")
    for theme, high in (("light", False), ("light", True), ("dark", True)) if themes else ():
        page.evaluate("([t, h]) => { const d = document.documentElement.dataset; d.theme = t; if (h) d.contrast = 'high'; else delete d.contrast; }", [theme, high]); page.wait_for_timeout(250)
        page.locator(CARD).screenshot(path=q.OUT / f"uploads-{name}-{shot}-{theme}{'-kontrast' if high else ''}.png")
    if themes:
        page.evaluate("() => { const d = document.documentElement.dataset; d.theme = 'dark'; delete d.contrast; }")
    page.set_viewport_size({"width": 390, "height": 844} if name == "telefon" else {"width": 1440, "height": 900})


def _pick(page, q, *path):
    q.tid(page, "upload-pick").click()
    for step in path:
        q.tid(page, "fs-item").filter(has_text=step).first.click()
        expect(q.tid(page, "folder-picker").locator(".crumb[aria-current]")).to_have_text(step)
    q.tid(page, "fs-pick").click()


def _setup(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    text = tid("settings-upload").inner_text()
    q.check(tid("upload-zone").is_hidden() and not tid("upload-on").count() and not tid("library-uploads").count(), f"{name}: przed wyborem folderu nie ma gdzie wgrywać")
    q.check("zostają nietknięte" in text and "Kopia zapasowa Melodexa nie obejmuje wgranych plików" in text and "Zmieści się jeszcze 12,4 GB" in text, f"{name}: karta mówi o osobnym folderze, kopii i wolnym miejscu")
    tid("scan-interval").select_option("15")  # niezapisana zmiana sąsiedniej karty ma przetrwać

    tid("upload-other").check(); tid("upload-save").click(); expect(tid("upload-folder-error")).to_have_text("Wybierz folder.")
    q.check(page.evaluate(FOCUS) == "upload-pick", f"{name}: brak folderu → fokus na jego wyborze")
    for path, why in ((("/music", "Rock"), "leży wewnątrz folderu z muzyką /music"), (("/music",), "W folderze /music jest Twoja muzyka"), (("/media", "usb"), "tylko do odczytu")):
        _pick(page, q, *path); expect(tid("upload-folder-error")).to_contain_text(why)
    q.check(tid("upload-picked").is_hidden(), f"{name}: odrzucony folder nie zostaje wybrany")
    _pick(page, q, "/mnt", "nas", "Backup"); expect(tid("upload-picked")).to_have_text("/mnt/nas/Backup")
    q.check(tid("upload-folder-error").inner_text() == "" and "640 GB" in tid("upload-choice").inner_text() and tid("upload-other").is_checked(), f"{name}: dobry folder z wolnym miejscem")
    _look(page, q, name, "wybór folderu", "1-wybor", themes=True)

    tid("upload-own").check(); tid("upload-save").click()
    expect(_toast(page)).to_contain_text("Wgrywanie jest włączone"); expect(tid("upload-choose")).to_be_focused()
    item = tid("library-dirs").locator("li").filter(has=tid("library-uploads"))
    expect(item).to_have_count(1)
    q.check(OWN in item.inner_text() and tid("upload-folder").inner_text() == OWN and tid("upload-on").is_checked(), f"{name}: folder dopisany do biblioteki z oznaczeniem")
    q.check(tid("scan-interval").input_value() == "15" and tid("settings-save").is_visible(), f"{name}: niezapisane zmiany biblioteki zostają")
    _look(page, q, name, "włączone, jeszcze pusto", "2-puste")
    tid("settings-library").screenshot(path=q.OUT / f"uploads-{name}-foldery.png")

    tid("upload-change").click()
    q.check(page.evaluate(FOCUS) == "upload-own", f"{name}: „Zmień folder” → fokus na wybranym teraz")
    tid("upload-keep").click(); q.check(page.evaluate(FOCUS) == "upload-change", f"{name}: „Anuluj” oddaje fokus")
    tid("upload-change").click(); _pick(page, q, "/mnt", "nas", "Muzyka"); expect(tid("upload-choice")).to_contain_text("Są tu już pliki z muzyką")
    _pick(page, q, "/mnt", "nas", "Backup"); expect(tid("upload-picked")).to_have_text("/mnt/nas/Backup"); tid("upload-save").click()
    expect(tid("upload-folder")).to_have_text("/mnt/nas/Backup"); expect(item).to_contain_text("/mnt/nas/Backup")
    q.check(OWN in tid("library-dirs").inner_text(), f"{name}: dawny folder zostaje w bibliotece")


def _send(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    count = lambda: int(re.sub(r"\D", "", tid("library-status").locator(".lib-count").text_content()))  # noqa: E731
    before, older = count(), tid("upload-older-title")
    expect(older).to_have_text("Wgrane wcześniej (13)")
    _hold(page, True)
    _add(page, q, "Nowa Grupa - Pierwszy Raz.mp3", "Basshunter - Boten Anna (Live).mp3", "powtórka.mp3", "uszkodzony.mp3", _file("pusty.mp3", 0), "okładka.jpg", "stare nagranie.wma", "._ukryty.mp3")
    expect(tid("upload-notice")).to_contain_text("Pominięto 2 pliki w nieobsługiwanym formacie: okładka.jpg, stare nagranie.wma.")
    expect(tid("upload-total")).to_contain_text("Plik 1 z 4 · 0%"); expect(_rows(page, q, "open")).to_have_count(4)
    expect(_rows(page, q, "failed")).to_have_count(1); expect(_rows(page, q, "failed")).to_contain_text("Ten plik jest pusty.")
    q.check(tid("upload-total").is_visible() and page.evaluate(LEAVING), f"{name}: zamknięcie karty w trakcie wymaga potwierdzenia")
    _hold(page, False); page.wait_for_timeout(500); _hold(page, True)
    bars = [int(x) for x in page.locator(f"{CARD} [role=progressbar]").evaluate_all("l => l.filter((e) => e.offsetParent).map((e) => e.getAttribute('aria-valuenow'))")]
    q.check(len(bars) == 2 and 0 < bars[0] < bars[1] <= 100, f"{name}: postęp całości i pliku {bars}")
    _look(page, q, name, "wysyłanie", "3-wysylanie", themes=True)
    _hold(page, False)
    expect(_toast(page)).to_contain_text("Wgrywanie zakończone: dodano 2 utwory, 1 plik był już w sklepie, nie udało się wgrać 2 plików", timeout=20000)

    added, twin = _rows(page, q, "added"), _rows(page, q, "duplicate")
    expect(added).to_have_count(2); expect(twin).to_have_count(1); expect(_rows(page, q, "failed")).to_have_count(2)
    live = added.filter(has_text="Boten Anna (Live)")
    q.check("inna wersja tego utworu" in live.inner_text() and q.tid(live, "upload-versions").locator("a").count() == 3 and q.tid(added.last, "upload-versions").count() == 0, f"{name}: wiadomość o innych wersjach tylko tam, gdzie są")
    q.check("jest już w sklepie: Dawid Podsiadło – Małomiasteczkowy" in twin.inner_text() and q.tid(twin, "upload-view").get_attribute("href") == "#/t/1", f"{name}: powtórzony plik prowadzi do utworu, który już jest")
    q.check("nie da się odtworzyć" in _rows(page, q, "failed").first.inner_text() and not tid("upload-retry").first.is_visible() and not tid("upload-retry-all").is_visible(), f"{name}: przy złym pliku nie ma „Ponów”")
    q.check(tid("upload-total").is_hidden() and not page.evaluate(LEAVING), f"{name}: po wszystkim nic nie zatrzymuje zamknięcia karty")
    expect(older).to_have_text("Wgrane wcześniej (13)")  # dodane teraz nie powtarzają się niżej
    expect(tid("library-status").locator(".lib-count")).to_have_text(re.compile(rf"^{before + 2}\b"))
    _look(page, q, name, "wyniki", "4-wyniki", themes=True)

    # Opis poprawiony na miejscu, bez budowania strony od nowa
    page.evaluate("window.__same = document.querySelector('[data-testid=settings-upload]')")
    first = added.filter(has_text="Pierwszy Raz")
    q.tid(first, "edit-open").click(); expect(tid("edit-dialog")).to_be_visible()
    tid("edit-title").fill("Drugi Raz"); tid("edit-save").click(); expect(tid("edit-dialog")).to_have_count(0)
    expect(added.filter(has_text="Drugi Raz")).to_have_count(1)
    q.check(page.evaluate("window.__same === document.querySelector('[data-testid=settings-upload]')"), f"{name}: karta zostaje ta sama")
    expect(q.tid(added.filter(has_text="Drugi Raz"), "edit-open")).to_be_focused()

    # „Zobacz” i powrót: wyniki są dalej na liście
    q.tid(added.filter(has_text="Drugi Raz"), "upload-view").click(); expect(tid("product-title")).to_have_text("Drugi Raz")
    page.go_back(); expect(added).to_have_count(2)
    # Ten sam plik wybrany drugi raz i nieudane zdjęte z listy
    tid("upload-dismiss").first.click(); expect(_rows(page, q, "failed")).to_have_count(1)
    q.check(page.evaluate(FOCUS) == "upload-dismiss", f"{name}: po zdjęciu z listy fokus na następnym")
    tid("upload-dismiss").first.click(); expect(tid("upload-failed")).to_be_hidden(); expect(tid("upload-choose")).to_be_focused()
    tid("upload-added-clear").click(); expect(added).to_have_count(0); expect(tid("upload-older")).to_contain_text("Drugi Raz")
    tid("upload-duplicate-clear").click(); expect(tid("upload-duplicate")).to_be_hidden(); expect(tid("upload-choose")).to_be_focused()


def _leave(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _hold(page, True)
    _add(page, q, "Wyjście - Jeden.mp3", "Wyjście - Dwa.mp3")
    expect(tid("upload-total")).to_be_visible()
    row = _rows(page, q, "open").first.element_handle()
    tid("settings-cat-konto").click(); expect(tid("settings-account")).to_be_visible()
    tid("settings-cat-biblioteka").click(); expect(tid("upload-total")).to_be_visible()
    q.check(row.evaluate("e => e.isConnected"), f"{name}: przełączenie kategorii niczego nie przerywa")
    page.evaluate("location.hash = '#/artists'"); expect(tid("settings-upload")).to_have_count(0)
    page.evaluate("location.hash = '#/settings/biblioteka'"); expect(tid("upload-total")).to_contain_text("Plik 1 z 2"); expect(_rows(page, q, "open")).to_have_count(2)
    page.evaluate("location.hash = '#/'"); expect(tid("browse-new")).to_be_visible()
    _hold(page, False)
    expect(_toast(page)).to_contain_text("Wgrywanie zakończone: dodano 2 utwory", timeout=15000)
    page.locator(".toast-action").last.click()
    expect(_rows(page, q, "added")).to_have_count(2)
    q.check("#/settings/biblioteka" in page.url, f"{name}: z innej strony „Pokaż” prowadzi do wyników")
    page.evaluate("location.hash = '#/?q=wyj%C5%9Bcie+jeden'"); expect(tid("product-card")).to_have_count(1)
    q.check(True, f"{name}: wgrany utwór od razu w wyszukiwarce")


def _trouble(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    # Zerwane połączenie, a potem dłuższy brak sieci
    page.evaluate("window.__offline = true")
    _add(page, q, "Kłopot - zrywa.mp3", "Kłopot - bez-sieci.mp3", _file("Kłopot - duże-części.mp3", 1_300_000))
    state = _rows(page, q, "open").first.locator("[data-testid=upload-state]")
    expect(state).to_contain_text("Brak połączenia z serwerem"); expect(_rows(page, q, "added")).to_have_count(1)
    expect(state).to_contain_text("Brak połączenia z serwerem. Wysyłanie ruszy dalej, gdy wróci.")
    _look(page, q, name, "brak sieci", "5-brak-sieci")
    page.evaluate("window.__offline = false; dispatchEvent(new Event('online'))")
    expect(_rows(page, q, "added")).to_have_count(3, timeout=25000)
    q.check(not tid("upload-failed").is_visible(), f"{name}: zerwane połączenie i odrzucone duże części kończą się dodaniem")

    # Brak miejsca dotyczy pojedynczych plików i można je ponowić
    _add(page, q, "Kłopot - pełny.mp3", "Kłopot - pełny drugi.mp3", "Kłopot - pełny trzeci.mp3", "Kłopot - mały.mp3")
    expect(_rows(page, q, "added")).to_have_count(4); expect(_rows(page, q, "failed")).to_have_count(3); expect(tid("upload-error").first).to_contain_text("Na dysku brakuje miejsca")
    _look(page, q, name, "można ponowić", "5-ponow")
    tid("upload-retry").first.click(); expect(_rows(page, q, "added")).to_have_count(5); expect(_rows(page, q, "failed")).to_have_count(2)
    tid("upload-retry-all").click(); expect(_rows(page, q, "added")).to_have_count(7); expect(tid("upload-failed")).to_be_hidden()
    _add(page, q, "uszkodzony pierwszy.mp3", "uszkodzony drugi.mp3"); expect(_rows(page, q, "failed")).to_have_count(2)
    q.check(tid("upload-retry-all").is_hidden(), f"{name}: „Ponów nieudane” tylko wtedy, gdy jest co ponawiać")
    tid("upload-failed-clear").click(); expect(tid("upload-failed")).to_be_hidden(); expect(_rows(page, q, "added")).to_have_count(7)


def _stops(page, q, name):
    """Kłopoty wszystkich plików: odłączony dysk i wygasła sesja zatrzymują całą kolejkę, a reszta czeka."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _add(page, q, "Stop - odłączony.mp3", "Stop - następny.mp3")
    expect(tid("upload-halted")).to_contain_text("Pozostałe pliki czekają"); expect(tid("upload-problem")).to_contain_text("Sprawdź, czy jego dysk jest podłączony")
    q.check(tid("upload-zone").is_hidden() and _rows(page, q, "open").count() == 2 and tid("upload-failed").is_hidden(), f"{name}: bez folderu kolejka stoi i czeka")
    _look(page, q, name, "folder zniknął", "6-folder-zniknal")
    tid("upload-change").click(); tid("upload-own").check(); tid("upload-save").click(); expect(tid("upload-zone")).to_be_visible(); expect(tid("upload-problem")).to_be_empty()
    tid("upload-resume").click(); expect(_rows(page, q, "added")).to_have_count(2, timeout=15000); expect(tid("upload-halted")).to_be_empty()

    _add(page, q, "Stop - wygasa.mp3", "Stop - ostatni.mp3")
    expect(_toast(page)).to_contain_text("sesja wygasła", timeout=15000); expect(tid("settings-login")).to_be_visible()
    q.check(not page.evaluate(LEAVING), f"{name}: po wygaśnięciu sesji nic nie zatrzymuje zamknięcia karty")
    page.locator(".toast-action").last.click(); q.fill_login(page, "admin@example.com", "admin")
    expect(tid("upload-halted")).to_contain_text("sesja wygasła", timeout=15000); tid("upload-resume").click()
    expect(_rows(page, q, "added")).to_have_count(4, timeout=15000)
    q.check(True, f"{name}: po zalogowaniu reszta plików idzie dalej")


def _stop(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _hold(page, True)
    _add(page, q, *[f"Kolejka - Plik {i}.mp3" for i in range(1, 10)])
    rows = _rows(page, q, "open")
    expect(rows).to_have_count(6); expect(tid("upload-open-more")).to_have_text("Pokaż wszystkie (9)")
    tid("upload-open-more").click(); expect(rows).to_have_count(9)
    q.tid(rows.nth(1), "upload-cancel").focus(); page.keyboard.press("Enter")
    expect(rows).to_have_count(8); q.check("Plik 2" not in tid("upload-open").inner_text() and page.evaluate("document.activeElement.getAttribute('aria-label')") == "Przerwij: Kolejka - Plik 3.mp3", f"{name}: przerwany plik znika, fokus na następnym")
    q.tid(rows.first, "upload-cancel").click(); expect(rows.first).to_contain_text("Plik 3")
    expect(tid("upload-total")).to_contain_text("Plik 1 z 7")
    _add(page, q, "Kolejka - Plik 5.mp3") ; page.wait_for_timeout(300)
    tid("upload-stop").click(); expect(tid("confirm-dialog")).to_contain_text("(8)"); tid("confirm-yes").click()
    expect(tid("upload-open")).to_be_hidden(); expect(tid("upload-total")).to_be_hidden(); expect(tid("upload-choose")).to_be_focused()
    _hold(page, False); page.wait_for_timeout(600)
    q.check(_rows(page, q, "added").count() == 0 and not page.evaluate(LEAVING), f"{name}: po przerwaniu nic nie zostaje w toku")
    _drop(page, q, name)


def _drop(page, q, name):
    got = page.evaluate("""() => { const dt = new DataTransfer(), at = document.querySelector('[data-testid=upload-zone]'), over = () => at.classList.contains('over');
        dt.items.add(new File([new Uint8Array(5000)], 'Upuszczony - Utwór.mp3', { type: 'audio/mpeg' }));
        const send = (type, extra = {}) => { const e = new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt, ...extra }); document.querySelector('h1').dispatchEvent(e); return e.defaultPrevented; };
        const a = [send('dragover'), over()]; send('dragleave'); return [...a, over(), send('dragover'), send('drop'), over()]; }""")
    q.check(got == [True, True, False, True, True, False], f"{name}: upuszczenie w dowolnym miejscu strony trafia do pola {got}")
    expect(_rows(page, q, "added")).to_have_count(1); expect(_rows(page, q, "added")).to_contain_text("Upuszczony")


def _older(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    rows = _rows(page, q, "older")
    expect(tid("upload-older-title")).to_have_text("Wgrane wcześniej (13)"); expect(rows).to_have_count(10)
    _look(page, q, name, "wgrane wcześniej", "7-wczesniej")
    tid("upload-more").click(); expect(rows).to_have_count(13); expect(tid("upload-more")).to_be_hidden()
    href, second = rows.first.locator("a").first.get_attribute("href"), rows.nth(1).get_attribute("data-track")
    q.tid(rows.first, "upload-delete").click()
    expect(tid("confirm-dialog")).to_contain_text("zostanie skasowany z dysku serwera")
    tid("confirm-dialog").screenshot(path=q.OUT / f"uploads-{name}-8-usuwanie.png")
    tid("confirm-yes").click(); expect(tid("confirm-dialog")).to_have_count(0)
    expect(rows).to_have_count(12); expect(tid("upload-older-title")).to_have_text("Wgrane wcześniej (12)"); page.wait_for_timeout(200)
    q.check(page.evaluate("document.activeElement.closest('li')?.dataset.track") == second and page.evaluate(FOCUS) == "upload-delete", f"{name}: po usunięciu fokus na następnym")
    page.evaluate("h => { location.hash = h; }", href); expect(page.locator("main")).to_contain_text("Nie ma takiego utworu")
    q.check(True, f"{name}: usunięty utwór zniknął ze sklepu")


def _off(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("upload-on").uncheck(); expect(_toast(page)).to_contain_text("utwory zostają w sklepie")
    q.check(tid("upload-zone").is_hidden() and OWN in tid("library-dirs").inner_text(), f"{name}: po wyłączeniu folder zostaje w bibliotece")
    expect(tid("library-uploads")).to_have_count(0); expect(tid("upload-on")).to_be_focused()
    _look(page, q, name, "wyłączone", "9-wylaczone")
    tid("upload-on").check(); expect(tid("upload-zone")).to_be_visible(); expect(tid("library-uploads")).to_have_count(1)
    q.tid(tid("library-dirs").locator("li").filter(has=tid("library-uploads")), "remove-folder").click()
    expect(tid("library-uploads-off")).to_contain_text("wgrywanie się wyłączy")
    tid("settings-library").screenshot(path=q.OUT / f"uploads-{name}-10-usuwany-folder.png")
    tid("settings-save").click(); expect(tid("upload-on")).not_to_be_checked(); expect(tid("upload-zone")).to_be_hidden()
    q.check(tid("library-uploads-off").is_hidden(), f"{name}: usunięcie folderu z biblioteki wyłącza wgrywanie")
    tid("settings-search").fill("upload"); expect(tid("settings-result").first).to_contain_text("Wgrywanie utworów")
