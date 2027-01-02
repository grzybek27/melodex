"""Zapisywanie w plikach i kosz na atrapie: włączenie, stan folderów, podgląd zmian, zapis z postępem i błędem, cofanie, kosz, usuwanie na zawsze."""
from playwright.sync_api import expect

from qa_ending import looks
from qa_limits import ADMIN, _as, _look

CARD = "[data-testid=settings-files]"


def files(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    _as(page, q, ADMIN, "#/settings/biblioteka")
    q.tid(page, "settings-files").scroll_into_view_if_needed()
    for step in (_switch, _bin, _selected, _everything, _undo, _trash, _forever, _stop, _off):
        step(page, q, name)
    ctx.close()


def _count(page, q, tab):
    return int(q.tid(page, f"files-tab-{tab}").locator(".quality-n").inner_text())


def _tall(page, q, name, shot):
    """Zrzut w wysokim oknie: w zwykłym widać tylko początek długiej listy."""
    w = 390 if name == "telefon" else 1440
    page.locator("#toasts").evaluate("e => e.replaceChildren()")
    page.set_viewport_size({"width": w, "height": 2600}); page.wait_for_timeout(300)
    q.tid(page, "files-info").scroll_into_view_if_needed()
    page.screenshot(path=q.OUT / f"files-wysoki-{name}-{shot}.png")
    page.set_viewport_size({"width": w, "height": 844 if name == "telefon" else 900})


def _confirm(page, q, text):
    expect(q.tid(page, "confirm-dialog")).to_contain_text(text)
    q.tid(page, "confirm-yes").click()
    expect(q.tid(page, "confirm-dialog")).to_have_count(0)


def _done(page, q, text):
    expect(q.tid(page, "files-job-text")).to_contain_text(text, timeout=20_000)
    expect(q.tid(page, "files-stop")).to_be_hidden()
    expect(q.tid(page, "files-on")).to_be_enabled()


def _tab(page, q, tab):
    q.tid(page, f"files-tab-{tab}").click()
    expect(q.tid(page, f"files-tab-{tab}")).to_have_attribute("aria-pressed", "true")
    expect(q.tid(page, "files-info")).not_to_have_text("Wczytywanie…")


def _switch(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    expect(tid("files-on")).to_be_enabled()
    q.check(not tid("files-on").is_checked() and not tid("files-list").is_visible() and "Dopóki tego nie włączysz" in tid("settings-files").inner_text(), f"{name}: domyślnie wyłączone i bez listy")
    _look(page, q, name, "wyłączone", "files-0", CARD)
    tid("files-on").check()
    expect(tid("files-row")).to_have_count(20)
    q.check(tid("files-folder").count() == 2 and "ro=1" in tid("files-folder").nth(1).inner_text() and "może tu zapisywać" in tid("files-folder").first.inner_text(), f"{name}: każdy folder ma stan i radę")
    first = tid("files-row").first
    q.check(all(tid2.count() == 1 for tid2 in (q.tid(first, f"files-field-{f}") for f in ("title", "artist", "album", "year", "genre", "cover", "lyrics"))), f"{name}: wiersz pokazuje każdą zmianę")
    q.check("(Official Video)" in q.tid(first, "files-field-title").inner_text() and "brak" in q.tid(first, "files-field-album").inner_text(), f"{name}: widać, co jest i co będzie")
    q.check(page.locator("[data-testid=files-box]:checked").count() == 0 and tid("files-some").is_disabled(), f"{name}: nic nie jest zaznaczone z góry")
    _look(page, q, name, "lista zmian", "files-1", CARD)
    _tall(page, q, name, "files-1")
    looks(page, q, name, "files-1", CARD)
    n = _count(page, q, "pending")
    tid("files-asr").check()
    expect(tid("files-tab-pending").locator(".quality-n")).to_have_text(f" {n + 1}")
    tid("files-asr").uncheck()
    expect(tid("files-tab-pending").locator(".quality-n")).to_have_text(f" {n}")
    tid("files-check").click()
    expect(page.locator(".toast").last).to_contain_text("Bez zapisu: 1 folder")
    page.locator("#toasts").evaluate("e => e.replaceChildren()")


def _choose(page, q, *names):
    q.tid(page, "files-bin-pick").click()
    for n in names:
        q.tid(page, "folder-picker").get_by_role("button", name=f"Otwórz {n}", exact=True).click()
    expect(q.tid(page, "fs-pick")).to_be_enabled()
    q.tid(page, "fs-pick").click()
    expect(q.tid(page, "folder-picker")).to_have_count(0)


def _bin(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.check("/mnt/muzyka/.melodex-kosz" in tid("files-bin-path").inner_text() and "na tym samym dysku albo udziale" in tid("files-bin").inner_text() and not tid("files-bin-reset").is_visible(), f"{name}: karta mówi, gdzie jest domyślny kosz")
    _look(page, q, name, "kosz domyślny", "files-6", CARD)
    _choose(page, q, "/music")
    expect(tid("files-bin-error")).to_contain_text("na innym dysku")
    q.check("/mnt/muzyka/.melodex-kosz" in tid("files-bin-path").inner_text(), f"{name}: odmowa z powodem, a kosz zostaje, gdzie był")
    _choose(page, q, "/mnt")
    expect(tid("files-bin-path")).to_have_text("/mnt/melodex-kosz")
    expect(tid("files-bin-pick")).to_be_focused()
    q.check(tid("files-bin-error").inner_text() == "" and "/mnt/archiwum" in tid("files-bin-warn").inner_text(), f"{name}: widać nową ścieżkę i foldery na innym dysku")
    tid("files-bin").scroll_into_view_if_needed()
    _look(page, q, name, "kosz wybrany", "files-7", CARD)
    _tall(page, q, name, "files-7")
    looks(page, q, name, "files-7", CARD)
    _tab(page, q, "copies")
    tid("files-every").click()
    q.check("/mnt/melodex-kosz" in tid("confirm-dialog").inner_text(), f"{name}: pytanie mówi, dokąd trafią pliki")
    page.get_by_role("button", name="Anuluj").click()
    expect(tid("confirm-dialog")).to_have_count(0)
    _tab(page, q, "pending")
    tid("files-bin-reset").click()
    expect(tid("files-bin-reset")).to_be_hidden()
    expect(tid("files-bin-path")).to_contain_text("/mnt/muzyka/.melodex-kosz")
    page.locator("#toasts").evaluate("e => e.replaceChildren()")


def _selected(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    n = _count(page, q, "pending")
    for i in range(3):
        tid("files-box").nth(i).check()
    expect(tid("files-some")).to_have_text("Zapisz zaznaczone (3)")
    tid("files-some").click()
    _confirm(page, q, "Zapisać poprawki w 3 plikach?")
    expect(tid("files-stop")).to_be_visible()
    q.check(tid("files-on").is_disabled() and tid("files-box").first.is_disabled(), f"{name}: w trakcie zadania nic innego nie da się zmienić")
    _done(page, q, "Zapisano poprawki: 2 pliki. Nie udało się: 1.")
    expect(tid("files-tab-pending").locator(".quality-n")).to_have_text(f" {n - 2}")
    q.check("otwarty w innym programie" in tid("files-errors").inner_text(), f"{name}: przy błędzie jest nazwa pliku i powód")
    _look(page, q, name, "po zapisie", "files-2", CARD)
    _tall(page, q, name, "files-2")
    tid("files-close").click()
    expect(tid("files-job")).to_be_hidden()


def _everything(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    n = _count(page, q, "pending")
    expect(tid("files-every")).to_have_text(f"Zapisz wszystkie ({n})")
    tid("files-more").click()
    expect(tid("files-row")).to_have_count(n)
    tid("files-all").check()
    expect(tid("files-every")).to_be_hidden()
    tid("files-all").uncheck()
    tid("files-every").click()
    _confirm(page, q, "także te, których nie widać teraz na liście")
    _done(page, q, f"Zapisano poprawki: {n - 1}")
    q.check(_count(page, q, "pending") == 1 and _count(page, q, "history") == n + 1, f"{name}: zapisane znikają z czekających")


def _undo(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _tab(page, q, "history")
    n, before = _count(page, q, "pending"), _count(page, q, "history")
    _look(page, q, name, "zapisane", "files-3", CARD)
    _tall(page, q, name, "files-3")
    tid("files-box").first.check()
    expect(tid("files-some")).to_have_text("Cofnij zaznaczone (1)")
    tid("files-some").click()
    _confirm(page, q, "Cofnąć zapis w 1 pliku?")
    _done(page, q, "Cofnięto zapis: 1 plik")
    q.check(_count(page, q, "pending") == n + 1 and _count(page, q, "history") == before - 1, f"{name}: cofnięta poprawka znowu czeka")
    tid("files-forget").click()
    _confirm(page, q, "nie da się już cofnąć")
    expect(tid("files-info")).to_have_text("Nie ma jeszcze żadnych zapisów.")


def _trash(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _tab(page, q, "copies")
    n = _count(page, q, "copies")
    q.check("Zostaje" in tid("files-row").first.inner_text() and ".flac" in tid("files-row").first.inner_text(), f"{name}: przy kopii widać plik, który zostaje")
    _look(page, q, name, "powtórki", "files-4", CARD)
    _tall(page, q, name, "files-4")
    tid("files-every").click()
    _confirm(page, q, f"Przenieść {n} plików do kosza?")
    _done(page, q, f"Przeniesiono do kosza: {n} plików")
    _tab(page, q, "trash")
    _look(page, q, name, "kosz", "files-5", CARD)
    _tall(page, q, name, "files-5")
    tid("files-box").first.check()
    tid("files-some").click()
    _confirm(page, q, "Przywrócić 1 plik?")
    _done(page, q, "Przywrócono z kosza: 1 plik")
    q.check(_count(page, q, "copies") == 1 and _count(page, q, "trash") == n - 1, f"{name}: przywrócony plik wraca do powtórek")


def _forever(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    n = _count(page, q, "trash")
    q.check(tid("files-delete").is_disabled(), f"{name}: usuwanie na zawsze dopiero po zaznaczeniu")
    tid("files-box").first.check()
    tid("files-delete").click()
    q.check("nie da się cofnąć" in tid("confirm-dialog").inner_text(), f"{name}: okno ostrzega, że nie ma powrotu")
    page.get_by_role("button", name="Anuluj").click()
    expect(tid("confirm-dialog")).to_have_count(0)
    q.check(_count(page, q, "trash") == n, f"{name}: „Anuluj” niczego nie usuwa")
    tid("files-delete").click()
    _confirm(page, q, "Usunąć na zawsze 1 plik?")
    _done(page, q, "Usunięto na zawsze: 1 plik")
    q.check(_count(page, q, "trash") == n - 1, f"{name}: usunięty znika z kosza")


def _stop(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("files-all").check()
    tid("files-some").click()
    _confirm(page, q, "Przywrócić 3 pliki?")
    tid("files-stop").click()
    _done(page, q, "Nietknięt")


def _off(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("files-on").uncheck()
    expect(tid("files-list")).to_be_hidden()
    expect(tid("files-on")).to_be_focused()
    q.check(True, f"{name}: po wyłączeniu lista znika")
