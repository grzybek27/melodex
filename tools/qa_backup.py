"""Kopia zapasowa na atrapie: karta, tworzenie, okna z hasłem, pobranie, plik z komputera, przywracanie i harmonogram."""
import io
import zipfile

from playwright.sync_api import expect

PAGE = "#/settings/system"


def backup(browser, q, mobile=False):
    name = "telefon" if mobile else "komputer"
    for mode, step in (("", _card), ("empty", _empty), ("error", _error), ("fail", _fail), ("", _file), ("", _restore)):
        ctx = q.new_ctx(browser, mobile)
        page = ctx.new_page(); q.attach(page)
        q.go(page, f"/?mock=1{'&backup=' + mode if mode else ''}{PAGE}", 300)
        q.tid(page, "settings-login").click(); q.fill_login(page, "admin@example.com", "admin")
        expect(q.tid(page, "backup-state")).to_be_visible()
        step(page, q, name)
        ctx.close()


def _look(page, q, name, what, shot, root):
    page.wait_for_function("() => document.getAnimations().every((a) => a.playState !== 'running' || a.effect.getComputedTiming().iterations === Infinity)")
    q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {what}: bez poziomego przewijania, kontrolki mają nazwy {q.unnamed(page)[:3]}")
    if name == "telefon":
        small = page.evaluate("""root => [...document.querySelectorAll(`${root} :is(button, select, input)`)].filter(e => e.getClientRects().length)
            .map(e => (e.type === 'checkbox' && e.closest('label')) || e).filter(e => e.getBoundingClientRect().height < 44).map(e => e.dataset.testid || e.className)""", root)
        q.check(not small, f"telefon: {what}: cele dotyku ≥ 44 px {small[:4]}")
    page.screenshot(path=q.OUT / f"backup-{name}-{shot}.png", full_page=True)


def _open(page, q, button, dialog):
    q.tid(page, button).first.click()
    expect(q.tid(page, dialog)).to_be_visible()


def _card(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    text = tid("settings-backup").inner_text()
    q.check("Bez muzyki, dem" in text and "na innym urządzeniu" in text, f"{name}: karta mówi, czego nie ma w kopii i że trzeba ją trzymać gdzie indziej")
    rows = tid("backup-row")
    expect(rows).to_have_count(6)
    tid("settings-backup").scroll_into_view_if_needed()
    _look(page, q, name, "karta kopii", "1-karta", "[data-testid=settings-backup]")
    tid("backup-more").click(); expect(rows).to_have_count(8)
    tid("backup-create").click(); expect(rows).to_have_count(9); expect(rows.first).to_contain_text("Ręczna")

    _open(page, q, "backup-download", "backup-download-dialog")
    q.check("bezpiecznym miejscu" in tid("backup-download-dialog").inner_text(), f"{name}: ostrzeżenie przy pobieraniu")
    q.check(page.evaluate("document.activeElement.dataset.testid") == "backup-password", f"{name}: fokus w polu hasła")
    _look(page, q, name, "okno pobierania", "2-pobierz", "[data-testid=backup-download-dialog]")
    tid("backup-download-dialog-submit").click(); expect(tid("backup-password-error")).to_have_text("Wpisz swoje hasło.")
    tid("backup-password").fill("zle"); page.keyboard.press("Enter"); expect(tid("backup-password-error")).to_have_text("Nieprawidłowe hasło")
    tid("backup-password").fill("admin")
    with page.expect_download() as d:
        page.keyboard.press("Enter")
    q.check(d.value.suggested_filename.endswith("-reczna.zip"), f"{name}: pobrany plik: {d.value.suggested_filename}")
    expect(tid("backup-download-dialog")).to_have_count(0)

    _open(page, q, "backup-delete", "backup-delete-dialog")
    tid("backup-password").fill("admin"); tid("backup-delete-dialog-submit").click(); expect(rows).to_have_count(8)

    tid("backup-keep").fill("0"); tid("backup-save").click(); expect(tid("backup-form-error")).to_contain_text("od 1 do 60")
    tid("backup-keep").fill("14"); tid("backup-at").fill("02:30"); tid("backup-save").click(); expect(tid("toast").last).to_contain_text("Zapisano")
    q.check((tid("backup-keep").input_value(), tid("backup-at").input_value()) == ("14", "02:30"), f"{name}: zapisany harmonogram")
    tid("backup-enabled").uncheck()
    q.check(tid("backup-at").is_disabled() and tid("backup-keep").is_disabled(), f"{name}: wyłączona nocna kopia blokuje swoje pola")

    tid("settings-search").fill("backup"); expect(tid("settings-result").first).to_contain_text("Kopia zapasowa")
    tid("settings-result").first.click(); expect(tid("backup-create")).to_be_focused()


def _empty(page, q, name):
    expect(q.tid(page, "backup-state")).to_contain_text("Nie ma jeszcze żadnej kopii")
    q.check(q.tid(page, "backup-list").count() == 0, f"{name}: bez kopii nie ma pustej listy")


def _error(page, q, name):
    expect(q.tid(page, "backup-failed")).to_contain_text("Brakuje miejsca na dysku.")
    q.tid(page, "settings-backup").scroll_into_view_if_needed(); page.screenshot(path=q.OUT / f"backup-{name}-3-blad.png")
    q.tid(page, "backup-create").click(); expect(q.tid(page, "backup-failed")).to_have_count(0)


def _start(page, q, name):
    _open(page, q, "backup-restore", "backup-restore-dialog")
    text = q.tid(page, "backup-restore-dialog").inner_text()
    q.check("hasłem, które obowiązywało" in text and "Sprzed przywrócenia" in text, f"{name}: okno mówi o haśle z kopii i o zapisaniu obecnego stanu")
    _look(page, q, name, "okno przywracania", "4-przywroc", "[data-testid=backup-restore-dialog]")
    q.tid(page, "backup-password").fill("admin"); q.tid(page, "backup-restore-dialog-submit").click()
    expect(q.tid(page, "backup-wait-text")).to_contain_text("Przywracam kopię")


def _fail(page, q, name):
    _start(page, q, name)
    expect(q.tid(page, "backup-wait-text")).to_contain_text("takie jak przed przywracaniem", timeout=15000)
    q.tid(page, "backup-wait-ok").click()
    expect(q.tid(page, "backup-restored")).to_contain_text("Nie udało się przywrócić")
    q.check(q.tid(page, "backup-row").count() == 6, f"{name}: po nieudanym przywracaniu karta dalej działa")


def _file(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("backup-file").set_input_files({"name": "zdjecie.zip", "mimeType": "application/zip", "buffer": b"to nie zip"})
    expect(tid("backup-error")).to_contain_text("nie jest poprawna kopia")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("manifest.json", "{}")
    tid("backup-file").set_input_files({"name": "kopia.zip", "mimeType": "application/zip", "buffer": out.getvalue()})
    expect(tid("backup-restore-dialog")).to_contain_text("kopia.zip")
    page.keyboard.press("Escape"); expect(tid("backup-restore-dialog")).to_have_count(0)


def _restore(page, q, name):
    _start(page, q, name)
    expect(q.tid(page, "backup-wait-text")).to_contain_text("Kopia została przywrócona", timeout=15000)
    page.screenshot(path=q.OUT / f"backup-{name}-5-gotowe.png")
    q.tid(page, "backup-wait-ok").click()
    expect(q.tid(page, "settings-login")).to_be_visible()
    q.check(True, f"{name}: po przywróceniu trzeba się zalogować")
