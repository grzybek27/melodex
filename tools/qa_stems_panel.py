"""Ustawienia → Kontener separacji na atrapie: sterowanie, modele, gotowe ścieżki, wybór modelu przy utworze, stary kontener i jego brak."""
from urllib.parse import quote

from playwright.sync_api import expect


def stems_panel(browser, q, mobile=False):
    name = "telefon" if mobile else "komputer"
    for mode, step in (("", _control), ("", _models), ("", _results), ("", _track), ("old", _old), ("offline", _missing), ("not_installed", _missing)):
        ctx = q.new_ctx(browser, mobile)
        page = ctx.new_page(); q.attach(page)
        q.go(page, f"/?mock=1&stems={mode}#/login?next=" + quote("#/settings/separacja", safe=""), 300)
        q.fill_login(page, "admin@example.com", "admin")
        expect(q.tid(page, "stems-status")).to_be_visible()
        expect(q.tid(page, "settings-panel-separacja").locator("[data-testid=loading]")).to_have_count(0)
        step(page, q, name if not mode else f"{name}, {mode}")
        ctx.close()


def _look(page, q, name, shot, root="[data-testid=settings-panel-separacja]"):
    page.wait_for_timeout(300)
    q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {shot}: bez poziomego przewijania, kontrolki mają nazwy {q.unnamed(page)[:3]}")
    if name.startswith("telefon"):
        small = page.evaluate("""root => [...document.querySelectorAll(`${root} :is(button, a.btn, select, input, summary)`)].filter(e => e.getClientRects().length)
            .map(e => (['checkbox', 'radio'].includes(e.type) && e.closest('label')) || e).filter(e => e.getBoundingClientRect().height < 44).map(e => e.dataset.testid || e.className)""", root)
        q.check(not small, f"{name}: {shot}: cele dotyku ≥ 44 px {small[:4]}")
    page.screenshot(path=q.OUT / f"separacja-{name.replace(', ', '-')}-{shot}.png", full_page=True)


def _control(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    status = tid("stems-status").inner_text()
    q.check(all(x in status for x in ("Działa", "1.2.2", "42% z 4 rdz.", "0,6 GB z 8 GB", "pusta")), f"{name}: stan kontenera {status!r}")
    _look(page, q, name, "1-calosc")
    tid("stems-pause").click(); expect(tid("stems-pause")).to_have_text("Wznów pracę"); expect(tid("stems-tile-state")).to_contain_text("Wstrzymany")
    tid("stems-pause").click(); expect(tid("stems-pause")).to_have_text("Wstrzymaj pracę")
    q.check(True, f"{name}: wstrzymanie i wznowienie")
    tid("stems-log-toggle").click(); expect(tid("stems-log")).to_contain_text("Separacja 5_123")
    q.check(tid("stems-log-toggle").get_attribute("aria-expanded") == "true", f"{name}: dziennik usługi")
    tid("stems-minutes").fill("33")
    tid("stems-restart").click(); expect(tid("confirm-dialog")).to_contain_text("Gotowe ścieżki, modele i ustawienia zostają"); tid("confirm-yes").click()
    expect(tid("stems-tile-state")).to_contain_text("Uruchamia się"); q.check(tid("stems-help").inner_text() == "", f"{name}: w trakcie restartu bez fałszywego alarmu")
    expect(tid("stems-tile-state")).to_contain_text("Działa", timeout=12000); expect(tid("stems-restart")).to_be_enabled()
    q.check(tid("stems-threads").is_visible(), f"{name}: restart: panel wrócił sam")
    tid("stems-open-queue").click(); expect(tid("settings-queue")).to_be_visible()
    q.check(page.url.endswith("#/settings/kolejka"), f"{name}: przejście do kolejki")


def _models(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.check(tid("stems-choice-kim").is_checked() and tid("stems-choice-duality").is_disabled() and "Najpierw pobierz" in tid("stems-choice-missing-duality").inner_text(), f"{name}: niepobranego modelu nie da się wybrać")
    q.check(tid("model-remove-kim").is_hidden() and tid("model-remove-whisper").is_visible() and "MIT" in tid("model-kim").inner_text(), f"{name}: podstawowego modelu nie da się usunąć, licencje widoczne")
    tid("model-download-duality").click(); expect(tid("model-state-duality")).to_contain_text("Pobieranie")
    q.check(page.evaluate("document.activeElement.dataset.testid") == "model-cancel-duality", f"{name}: fokus przechodzi na „Przerwij”")
    tid("model-cancel-duality").click(); expect(tid("model-state-duality")).to_have_text("Niepobrany")
    tid("stems-minutes").fill("44")
    tid("model-download-duality").click(); expect(tid("model-state-duality")).to_have_text("Pobrany", timeout=12000)
    q.check(tid("stems-minutes").input_value() == "44", f"{name}: odświeżanie nie kasuje niezapisanych ustawień")
    tid("stems-choice-duality").check(); page.wait_for_timeout(500)
    q.check(tid("stems-choice-duality").is_checked() and not tid("stems-choice-kim").is_checked(), f"{name}: wybór modelu zapisany od razu")
    _look(page, q, name, "2-modele")
    tid("model-remove-duality").click(); tid("confirm-yes").click(); expect(tid("confirm-error")).to_contain_text("Najpierw wybierz inny"); page.keyboard.press("Escape")
    tid("model-remove-whisper").click(); tid("confirm-yes").click(); expect(tid("model-state-whisper")).to_have_text("Niepobrany")
    q.check(tid("model-download-whisper").is_visible(), f"{name}: usunięty model można pobrać ponownie")
    q.bad_responses[:] = [x for x in q.bad_responses if "/models/" not in x]
    q.console_errors[:] = [x for x in q.console_errors if "409" not in x]


def _results(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    rows = tid("results-row"); expect(rows).to_have_count(25)
    q.check("30 utworów" in tid("results-summary").inner_text() and "fragment demo" in rows.nth(2).inner_text() and "nie ma już w bibliotece" in rows.nth(3).inner_text(), f"{name}: lista ścieżek {tid('results-summary').inner_text()!r}")
    q.check(rows.nth(2).get_by_test_id("results-again").count() == 0 and rows.nth(0).get_by_test_id("results-again").count() == 1, f"{name}: od nowa tylko całe utwory z biblioteki")
    tid("results-next").click(); expect(rows).to_have_count(5); tid("results-prev").click(); expect(rows).to_have_count(25)
    rows.nth(0).get_by_test_id("results-remove").click(); tid("confirm-yes").click(); expect(tid("results-summary")).to_contain_text("29 utworów")
    rows.nth(0).get_by_test_id("results-again").click(); tid("confirm-yes").click(); expect(tid("confirm-dialog")).to_have_count(0)
    tid("results-pick-page").check(); expect(tid("results-picked")).to_have_text("Zaznaczono: 25")
    _look(page, q, name, "3-sciezki")
    tid("results-bulk-again").click(); tid("confirm-yes").click(); expect(page.locator(".toast").filter(has_text="Kolejka kontenera jest pełna")).to_be_visible()
    expect(tid("results-bulk")).to_be_hidden(); q.check(True, f"{name}: wiele utworów od nowa, z informacją o pełnej kolejce")
    tid("results-search").fill("zzzz"); expect(rows).to_have_count(0); expect(tid("settings-stems-results")).to_contain_text("Nic nie znaleziono"); tid("results-search").fill("")
    expect(rows).to_have_count(25)
    tid("stems-clear").click(); tid("confirm-yes").click(); expect(tid("results-summary")).to_have_text("Nie ma jeszcze gotowych ścieżek.")
    q.check(rows.count() == 0, f"{name}: usunięcie wszystkich")


def _track(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate("location.hash = '#/t/5'"); expect(tid("stems-order")).to_be_visible()
    q.check(tid("stems-model").count() == 0, f"{name}: jeden model: bez wyboru przy utworze")
    page.evaluate("location.hash = '#/settings/separacja'"); tid("model-download-duality").click(); expect(tid("model-state-duality")).to_have_text("Pobrany", timeout=12000)
    page.evaluate("location.hash = '#/t/5'"); expect(tid("stems-model")).to_be_visible()
    tid("stems-model").select_option("duality")
    _look(page, q, name, "4-utwor", "[data-testid=stems-panel]")
    tid("stems-order").click(); expect(tid("stem-download-vocals")).to_be_visible(timeout=20000)
    tid("stems-again-box").locator("summary").click()
    q.check("model Mel-Band RoFormer Duality" in tid("stems-used-model").inner_text(), f"{name}: widać, czym rozdzielono utwór")
    _look(page, q, name, "5-od-nowa", "[data-testid=stems-panel]")
    tid("stems-model").select_option("kim"); tid("stems-again").click(); expect(tid("stems-progress")).to_be_visible(); expect(tid("stems-keeps")).to_be_visible()
    page.wait_for_timeout(3500)  # także po odświeżeniu stanu
    q.check(tid("stem-play-vocals").count() == 1 and tid("stem-download-instrumental").is_visible() and tid("stems-again").count() == 0 and tid("mixer").count() <= 1, f"{name}: rozdzielanie od nowa z postępem, stare ścieżki działają")
    _look(page, q, name, "5b-w-trakcie", "[data-testid=stems-panel]")
    page.evaluate("location.hash = '#/t/6'"); page.evaluate("location.hash = '#/t/5'")
    expect(tid("stems-progress")).to_be_visible(); q.check(tid("stem-play-vocals").count() == 1, f"{name}: to samo po powrocie na stronę")
    expect(tid("stems-again")).to_have_count(1, timeout=20000); q.check(tid("stems-progress").count() == 0 and tid("stem-play-vocals").count() == 1, f"{name}: po zakończeniu nowe ścieżki")


def _old(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    expect(tid("stems-help")).to_contain_text("Zaktualizuj kontener separacji")
    q.check(tid("stems-restart").is_hidden() and tid("stems-pause").is_visible() and "Mel-Band RoFormer" in tid("stems-model-info").inner_text() and tid("settings-stems-results").is_hidden() and tid("stems-threads").is_visible(), f"{name}: działa to, co umie starsza wersja")
    _look(page, q, name, "6-stary")


def _missing(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    text = tid("stems-help").inner_text()
    q.check(("curl -fsSL" in text) == ("not_installed" in name) and tid("stems-pause").is_hidden() and tid("settings-stems-models").is_hidden() and tid("settings-stems-results").is_hidden(), f"{name}: wskazówka bez przycisków {text!r}")
    q.check(tid("stems-access").is_visible() and tid("stems-threads").count() == 0, f"{name}: ustawienia Melodexa zostają")
    _look(page, q, name, "7-brak")
