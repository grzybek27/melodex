"""Wersje bez perkusji i bez basu na atrapie: włącznik, model do pobrania, praca, odsłuch, błąd, brak dostępu."""
from playwright.sync_api import expect

from qa_limits import ADMIN, OLA, _as, _look

PANEL = "[data-testid=instruments-panel]"


def instruments(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name, tid = "telefon" if mobile else "komputer", lambda t: q.tid(page, t)
    hop = lambda h: (page.evaluate("h => { location.hash = h; }", h), page.wait_for_timeout(700))  # noqa: E731
    clean = lambda: page.locator("#toasts").evaluate("e => e.replaceChildren()")  # noqa: E731

    q.go(page, "/?mock=1#/", 300)
    _as(page, q, ADMIN, "#/t/5")
    expect(tid("stems-order")).to_be_visible()
    q.check(tid("instruments-panel").count() == 0, f"{name}: domyślnie strona utworu wygląda jak dotąd")
    hop("#/settings/dzwiek")
    box = tid("instruments-enabled"); box.scroll_into_view_if_needed()
    q.check(not box.is_checked(), f"{name}: dodatek jest domyślnie wyłączony")
    box.check(); expect(page.locator(".toast").last).to_contain_text("włączone"); clean()
    hop("#/t/5")
    expect(tid("instruments-order")).to_be_visible()
    order = page.locator("[data-testid=stems-panel], [data-testid=instruments-panel]").evaluate_all("e => e.map(x => x.dataset.testid)")
    q.check(order == ["stems-panel", "instruments-panel"], f"{name}: panel stoi pod wokalem i podkładem {order}")
    _look(page, q, name, "przed zleceniem", "instr-1", PANEL)
    tid("instruments-order").click()
    expect(tid("instruments-progress")).to_contain_text("Usuwam instrumenty")
    _look(page, q, name, "w toku", "instr-2", PANEL)
    expect(tid("instruments-no_bass")).to_be_visible(timeout=12000)
    q.check(tid("stems-order").is_visible(), f"{name}: rozdzielanie na wokal i podkład czeka jak wcześniej")
    q.check("Bez perkusji" in tid("instruments-no_drums").inner_text() and "MB" in tid("instruments-no_drums").inner_text(), f"{name}: obie wersje z nazwą i rozmiarem")
    _look(page, q, name, "gotowe", "instr-3", PANEL)
    tid("instruments-play-no_drums").click(); page.wait_for_timeout(300)
    q.check(tid("instruments-play-no_drums").get_attribute("aria-pressed") == "true" or "pauz" in (tid("instruments-play-no_drums").get_attribute("aria-label") or "").lower(), f"{name}: odsłuch gra")

    q.go(page, "/?mock=1&instr=model#/t/2", 700)
    expect(tid("instruments-model")).to_contain_text("40 MB")
    _look(page, q, name, "brak modelu", "instr-4", PANEL)
    tid("instruments-model-get").click()
    expect(tid("instruments-progress")).to_contain_text("Pobieram model")
    expect(tid("instruments-order")).to_be_visible(timeout=15000)
    tid("instruments-order").click()
    expect(tid("instruments-error")).to_be_visible(timeout=12000)
    q.check(tid("instruments-retry").is_visible(), f"{name}: po błędzie można spróbować ponownie")
    _look(page, q, name, "błąd", "instr-5", PANEL)

    _as(page, q, OLA, "#/"); q.go(page, "/?mock=1&instr=on#/t/5", 900)
    q.check(tid("instruments-panel").count() == 0, f"{name}: konto z samym demem nie widzi panelu")
    ctx.close()
