"""Zgłaszanie pomyłek na atrapie: formularz na stronie utworu, włącznik i lista administratora z odsłuchem i cofaniem."""
from playwright.sync_api import expect

from qa_ending import looks
from qa_limits import ADMIN, OLA, _as, _look

CARD, FORM = "[data-testid=settings-reports]", "[data-testid=mistake-dialog]"
SPY = """async () => { const { api } = await import(new URL('api.js', document.querySelector('script[type=module]').src).href);
    const was = api.reportMistake; window.__sent = []; api.reportMistake = (id, d) => { window.__sent.push([id, d]); return was(id, d); }; }"""
PLAY = """async (at) => { const at_ = (f) => import(new URL(f, document.querySelector('script[type=module]').src).href);
    const { player } = await at_('player.js'), { api } = await at_('api.js'); await player.playTrack(await api.track(5), at, { anyway: true, whole: true, preview: true }); player.pause(); }"""
PLAYER = """async () => { const { player } = await import(new URL('player.js', document.querySelector('script[type=module]').src).href); return [player.current?.id, player.active, player.time]; }"""


def reports(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/t/5", 600)
    q.check(q.tid(page, "mistake-open").count() == 0, f"{name}: gość nie zgłasza pomyłek")
    for step in (_form, _moment, _list, _switch):
        step(page, q, name)
    ctx.close()


def _open(page, q):
    q.tid(page, "mistake-open").click()
    expect(q.tid(page, "mistake-dialog")).to_be_visible()


def _form(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, OLA, "#/t/5")
    page.evaluate(SPY)
    q.check(tid("track-report").count() == 0, f"{name}: na stronie jest jeden przycisk, nie dwa")
    _open(page, q)
    tid("mistake-send").click()
    expect(tid("mistake-kind-error")).to_contain_text("Wybierz")
    q.check(page.evaluate("document.activeElement.type") == "radio" and tid("mistake-place").is_hidden(), f"{name}: bez wyboru nic nie wychodzi, fokus na pierwszej odpowiedzi")
    tid("mistake-mute").check()
    q.check("w której minucie" in tid("mistake-place").inner_text() and tid("mistake-here").count() == 0, f"{name}: nic nie gra, więc jest prośba o minutę w opisie")
    _look(page, q, name, "formularz pomyłki", "reports-1-formularz", FORM)
    looks(page, q, name, "reports-form", FORM)
    tid("mistake-other").check(); tid("mistake-send").click()
    expect(tid("mistake-note-error")).to_contain_text("Napisz, co jest nie tak")
    q.check(tid("mistake-place").is_hidden(), f"{name}: chwila tylko przy wyciszaniu i tekście")
    tid("mistake-note").fill("  Trzeszczy  "); tid("mistake-send").click()
    expect(tid("mistake-dialog")).to_have_count(0); expect(page.locator(".toast").last).to_contain_text("Zgłoszone")
    q.check(page.evaluate("window.__sent") == [[5, {"kind": "other", "note": "Trzeszczy"}]], f"{name}: wysłane raz, bez miejsca")
    q.check(page.evaluate("document.activeElement.dataset.testid") == "mistake-open", f"{name}: po wysłaniu fokus wraca na przycisk")


def _moment(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate(PLAY, 12.3)
    _open(page, q); tid("mistake-lyrics").check()
    expect(tid("mistake-place")).to_contain_text("Dotyczy chwili 0:12")
    tid("mistake-send").click(); expect(tid("mistake-dialog")).to_have_count(0)
    sent = page.evaluate("window.__sent.at(-1)[1]")
    q.check(sent["kind"] == "lyrics" and abs(sent.get("at", 0) - 12.3) < .2, f"{name}: dołączona chwila z odtwarzacza {sent}")
    _open(page, q); tid("mistake-mute").check(); tid("mistake-here").uncheck(); tid("mistake-send").click(); expect(tid("mistake-dialog")).to_have_count(0)
    q.check("at" not in page.evaluate("window.__sent.at(-1)[1]"), f"{name}: chwilę można odznaczyć")


def _list(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, "#/settings")
    expect(tid("todo-reports")).to_contain_text("3 utwory mają zgłoszone pomyłki"); q.tid(tid("todo-reports"), "todo-open").click()
    groups = tid("report-track"); expect(groups).to_have_count(3)
    expect(groups.first).to_contain_text("Trzeszczy"); expect(tid("reports-count")).to_contain_text("3 utwory czekają")
    q.check(tid("report-row").filter(has_text="onerror").count() == 1 and page.locator(f"{CARD} img").count() == 0, f"{name}: opis klienta jako zwykły tekst")
    gone = groups.filter(has_text="Skasowany utwór")
    q.check("nie ma już w bibliotece" in gone.inner_text() and gone.locator("a").count() == 0, f"{name}: usunięty utwór bez martwego linku")
    listen = tid("report-listen").first; listen.click(); expect(listen).to_have_attribute("aria-label", "Zatrzymaj")
    now = page.evaluate(PLAYER); q.check(now[0] == 5 and now[1], f"{name}: odsłuch zgłoszonego miejsca {now}")
    listen.click(); q.check(not page.evaluate(PLAYER)[1], f"{name}: drugie kliknięcie zatrzymuje")
    _look(page, q, name, "lista pomyłek", "reports-2-lista", CARD)
    looks(page, q, name, "reports", CARD)
    first = groups.first
    q.tid(first, "report-done").click(); expect(q.tid(first, "report-undo")).to_be_focused(); expect(tid("reports-count")).to_contain_text("2 utwory czekają")
    q.tid(first, "report-undo").click(); expect(q.tid(first, "report-done")).to_be_focused(); expect(tid("reports-count")).to_contain_text("3 utwory czekają")
    q.tid(first, "report-done").click(); expect(q.tid(first, "report-state")).to_have_text("Załatwione")


def _switch(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("reports-on").uncheck(); expect(page.locator(".toast").last).to_contain_text("wyłączone")
    _as(page, q, OLA, "#/t/5")
    q.check(tid("mistake-open").count() == 0 and tid("track-report").count() == 1, f"{name}: po wyłączeniu wraca link do wiadomości")
    _as(page, q, ADMIN, "#/settings/zgloszenia")
    expect(tid("report-track")).to_have_count(2); q.check(not tid("reports-on").is_checked(), f"{name}: załatwione nie wracają, włącznik pamięta")
