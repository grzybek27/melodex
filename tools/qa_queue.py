"""Ustawienia → Kolejka na atrapie: praca, filtry, zaznaczanie, wstrzymanie, nieudane, 3000 pozycji, stary kontener i jego brak."""
from urllib.parse import quote

from playwright.sync_api import expect

STATIC = "() => document.getAnimations().every((a) => a.playState !== 'running' || a.effect.getComputedTiming().iterations === Infinity)"


def queue(browser, q, mobile=False):
    name = "telefon" if mobile else "komputer"
    for mode, step in (("", _running), ("", _refresh), ("paused", _paused), ("failed", _failed), ("many", _many), ("empty", _empty), ("old", _old), ("", _unavailable)):
        ctx = q.new_ctx(browser, mobile)
        page = ctx.new_page(); q.attach(page)
        _open(page, q, mode)
        step(page, q, name)
        ctx.close()


def _open(page, q, mode):
    q.go(page, f"/?mock=1&queue={mode}#/login?next=" + quote("#/settings/kolejka", safe=""), 300)
    q.fill_login(page, "admin@example.com", "admin")
    expect(q.tid(page, "settings-queue")).to_be_visible()
    expect(q.tid(page, "settings-queue").locator("[data-testid=loading]")).to_have_count(0)


def _look(page, q, name, what, shot, root=".set-layout"):
    page.wait_for_function(STATIC)
    q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {what}: bez poziomego przewijania, kontrolki mają nazwy {q.unnamed(page)[:3]}")
    if name == "telefon":
        small = page.evaluate("""root => [...document.querySelectorAll(`${root} :is(button, a.btn, select, input)`)].filter(e => e.getClientRects().length)
            .map(e => (e.type === 'checkbox' && e.closest('label')) || e).filter(e => e.getBoundingClientRect().height < 44).map(e => e.dataset.testid || e.className)""", root)
        q.check(not small, f"telefon: {what}: cele dotyku ≥ 44 px {small[:4]}")
    page.screenshot(path=q.OUT / f"kolejka-{name}-{shot}.png", full_page=True)


def _titles(page, q):
    return q.tid(page, "queue-row").locator(".q-title").all_inner_texts()


def _running(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    rows, now, picked = tid("queue-row"), tid("queue-now"), tid("queue-picked")
    expect(rows).to_have_count(12)
    q.check(tid("queue-summary").inner_text() == "Pracuje, czeka 12, nieudane: 1.", f"{name}: podsumowanie {tid('queue-summary').inner_text()!r}")
    text = now.inner_text()
    q.check(all(x in text for x in ("42%", "Wokal i podkład", "liczy od", "zostało około 8 min", "koniec ok.")) and now.locator("a").get_attribute("href").startswith("#/t/"), f"{name}: bieżące zadanie {text!r}")
    q.check(now.locator("[role=progressbar]").get_attribute("aria-valuenow") == "42", f"{name}: pasek postępu")
    q.check("Fragment demo" in rows.nth(1).inner_text() and "start ok." in rows.nth(1).inner_text() and "zlecone" in rows.nth(1).inner_text() and "na zapas" in rows.nth(11).inner_text(), f"{name}: rodzaj, źródło i czas startu")
    q.check(rows.nth(0).locator(".q-num").inner_text() == "1.", f"{name}: numery w kolejce")
    kpi = lambda k: tid(f"queue-kpi-{k}").inner_text()  # noqa: E731
    q.check("3 min 30 s" in kpi("stems") and "40 s" in kpi("lyrics") and "38%" in kpi("memory") and "25%" in kpi("disk") and "4 z 4" in kpi("cpu") and "Działa" in kpi("state"), f"{name}: tempo i zasoby")
    q.check(tid("queue-recent").count() == 20 and "trwało" in tid("queue-recent").first.inner_text(), f"{name}: 20 ostatnio ukończonych z czasem pracy")
    _look(page, q, name, "praca", "1-praca")

    tid("queue-kind-lyrics").click(); expect(rows).to_have_count(6)
    q.check("Pasuje 6 z 12" in tid("queue-count").inner_text() and tid("queue-kind-lyrics").get_attribute("aria-pressed") == "true", f"{name}: filtr tekstów")
    tid("queue-search").fill("zzzz"); expect(rows).to_have_count(0); expect(tid("queue-none")).to_contain_text("Nic nie znaleziono")
    tid("queue-kind-all").click(); tid("queue-search").fill("POZNO pojde"); expect(rows).to_have_count(1); expect(rows).to_contain_text("Dziś późno pójdę spać")
    tid("queue-search").fill(""); expect(rows).to_have_count(12)

    fourth, sixth, ninth = (_titles(page, q)[i] for i in (3, 5, 8))
    rows.nth(3).get_by_role("button", name="Zrób jako następny").click()
    expect(rows.nth(0)).to_contain_text(fourth)
    q.check(page.evaluate("document.activeElement.dataset.testid") == "queue-first" and page.evaluate("document.activeElement.closest('li').querySelector('.q-title').textContent") == fourth, f"{name}: fokus idzie za przesuniętym wierszem")
    rows.nth(0).get_by_role("button", name="Usuń z kolejki").click(); expect(rows).to_have_count(11)
    q.check(fourth not in _titles(page, q) and page.evaluate("!!document.activeElement.closest('[data-testid=queue-list]')"), f"{name}: usunięcie jednego zadania, fokus zostaje na liście")

    for title in (ninth, sixth):    # kolejność klikania nie ma znaczenia
        rows.nth(_titles(page, q).index(title)).locator("input").check()
    expect(picked).to_have_text("Zaznaczono: 2")
    _look(page, q, name, "zaznaczone", "2-zaznaczone")
    tid("queue-bulk-first").click(); expect(tid("queue-bulk")).to_be_hidden(); expect(rows.nth(0)).to_contain_text(sixth)
    q.check(_titles(page, q)[:2] == [sixth, ninth], f"{name}: zaznaczone na początku, w swojej kolejności")
    tid("queue-pick-page").check(); expect(picked).to_have_text("Zaznaczono: 11")
    tid("queue-pick-clear").click(); expect(tid("queue-bulk")).to_be_hidden()
    rows.nth(0).locator("input").check(); rows.nth(1).locator("input").check(); tid("queue-bulk-remove").click()
    q.check("2 zadania" in tid("confirm-dialog").inner_text(), f"{name}: pytanie podaje liczbę zadań")
    tid("confirm-yes").click(); expect(rows).to_have_count(9)
    q.check(sixth not in _titles(page, q) and ninth not in _titles(page, q), f"{name}: usunięcie zaznaczonych")

    tid("queue-pause").click(); expect(tid("queue-pause")).to_have_text("Wznów"); expect(tid("queue-summary")).to_contain_text("Wstrzymana, kończy bieżący utwór")
    q.check("start po wznowieniu" in rows.nth(0).inner_text() and page.evaluate("document.activeElement.dataset.testid") == "queue-pause", f"{name}: wstrzymanie")
    tid("queue-pause").click(); expect(tid("queue-pause")).to_have_text("Wstrzymaj")
    tid("queue-clear").click(); tid("confirm-yes").click(); expect(rows).to_have_count(0); expect(tid("queue-clear")).to_be_hidden()
    q.check(now.count() == 1 and not tid("settings-queue-failed").is_visible(), f"{name}: po wyczyszczeniu zostaje bieżące zadanie")
    tid("queue-stop").click(); expect(tid("queue-summary")).to_contain_text("Pusta")


def _refresh(page, q, name):
    """Odświeżenie zostawia te same elementy, zaznaczenie, fokus i przewinięcie; ukryta karta nie pyta serwera."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    expect(tid("queue-row")).to_have_count(12)
    box = tid("queue-row").nth(6).locator("input"); box.check(); box.focus()
    page.evaluate("() => { window.__li = document.querySelectorAll('[data-testid=queue-row]')[6]; window.__img = window.__li.querySelector('.cover'); window.__top = document.getElementById('main').scrollTop; }")
    asks = page.evaluate("window.__queueAsks")
    page.wait_for_function("n => window.__queueAsks >= n + 2", arg=asks, timeout=15000); page.wait_for_timeout(300)
    q.check(page.evaluate("""() => { const li = document.querySelectorAll('[data-testid=queue-row]')[6];
        return li === window.__li && li.querySelector('.cover') === window.__img && li.querySelector('input').checked && document.activeElement === li.querySelector('input')
          && document.getElementById('main').scrollTop === window.__top; }"""), f"{name}: odświeżanie nie rusza wierszy, zaznaczenia, fokusu ani przewinięcia")
    tid("settings-cat-dzwiek").click(); page.wait_for_timeout(500)
    asks = page.evaluate("window.__queueAsks"); page.wait_for_timeout(4000)
    q.check(page.evaluate("window.__queueAsks") == asks and tid("settings-features").is_visible() and not tid("settings-queue").is_visible(), f"{name}: ukryta karta nie odpytuje, a w „Dźwięk” już jej nie ma")
    tid("settings-cat-kolejka").click(); page.wait_for_function("n => window.__queueAsks > n", arg=asks)
    q.check(tid("queue-picked").inner_text() == "Zaznaczono: 1", f"{name}: po powrocie zaznaczenie zostaje")


def _paused(page, q, name):
    expect(q.tid(page, "queue-pause")).to_have_text("Wznów")
    q.check("Wstrzymany" in q.tid(page, "queue-kpi-state").inner_text() and "po wznowieniu" in q.tid(page, "queue-kpi-left").inner_text(), f"{name}: wstrzymana: stan i czas pracy")
    _look(page, q, name, "wstrzymana", "3-wstrzymana")


def _failed(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    bad = tid("queue-failed")
    expect(bad).to_have_count(3)
    q.check("RAM" in bad.nth(0).inner_text() and not q.tid(bad.nth(1), "queue-retry").is_visible(), f"{name}: powód błędu, a „Spróbuj ponownie” tylko tam, gdzie ma sens")
    _look(page, q, name, "nieudane", "4-nieudane")
    q.tid(bad.nth(0), "queue-retry").click(); expect(bad).to_have_count(2); expect(tid("queue-row")).to_have_count(13)
    tid("queue-retry-all").click(); expect(bad).to_have_count(1); expect(tid("queue-retry-all")).to_be_hidden()
    q.tid(bad, "queue-dismiss").click(); expect(tid("settings-queue-failed")).to_be_hidden()
    q.check(tid("queue-row").count() == 14, f"{name}: ponowione wróciły do kolejki")


def _many(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    rows = tid("queue-row")
    expect(rows).to_have_count(25)
    q.check("3000 zadań, widoczne 1–25" in tid("queue-count").inner_text().replace("\u00a0", "") and tid("queue-page").inner_text() == "Strona 1 z 120", f"{name}: strony: {tid('queue-count').inner_text()}")
    q.check("biblioteki" in tid("queue-library").inner_text(), f"{name}: ile zadań to przygotowywanie na zapas")
    rows.nth(0).locator("input").check()
    tid("queue-next").click(); expect(tid("queue-page")).to_have_text("Strona 2 z 120")
    q.check(rows.nth(0).locator(".q-num").inner_text() == "26.", f"{name}: numery na drugiej stronie")
    rows.nth(2).locator("input").check(); expect(tid("queue-picked")).to_have_text("Zaznaczono: 2")
    _look(page, q, name, "3000 zadań", "5-dluga")
    moved = _titles(page, q)[2]
    tid("queue-bulk-first").click(); expect(tid("queue-page")).to_have_text("Strona 1 z 120"); expect(rows.nth(1)).to_contain_text(moved)
    q.check(rows.count() == 25, f"{name}: zaznaczanie działa na kilku stronach naraz")
    tid("queue-kind-stems").click(); expect(tid("queue-count")).to_contain_text("Pasuje"); expect(tid("queue-next")).to_be_hidden()
    if name == "telefon":
        for w in (360, 320):
            page.set_viewport_size({"width": w, "height": 844}); page.wait_for_timeout(200)
            q.check(q.overflow(page) <= 1, f"telefon: {w}px: bez poziomego przewijania")
            page.screenshot(path=q.OUT / f"kolejka-telefon-5-{w}.png", full_page=True)


def _empty(page, q, name):
    q.check(q.tid(page, "queue-summary").inner_text().startswith("Pusta") and q.tid(page, "queue-row").count() == 0 and "Nic nie czeka" in q.tid(page, "queue-none").inner_text()
            and not q.tid(page, "queue-search").is_visible(), f"{name}: pusta kolejka")
    _look(page, q, name, "pusta", "6-pusta")


def _old(page, q, name):
    """Kontener bez pomiarów: nic nie zgadujemy, a czas bieżącego zadania bierze się z postępu widzianego na stronie."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    expect(tid("queue-row")).to_have_count(12)
    q.check("start: jeszcze nie wiadomo" in tid("queue-row").first.inner_text() and "jeszcze nie wiadomo" in tid("queue-kpi-stems").inner_text() and not tid("settings-queue-recent").is_visible(), f"{name}: stary kontener: „jeszcze nie wiadomo”, bez listy ukończonych")
    expect(tid("queue-now-time")).to_contain_text("zostało", timeout=20000)
    _look(page, q, name, "stary kontener", "7-stary")


def _unavailable(page, q, name):
    for mode, text in (("offline", "nie odpowiada"), ("outdated", "wymaga aktualizacji"), ("not_installed", "nie jest zainstalowany")):
        q.go(page, f"/?mock=1&queue={mode}#/settings/kolejka", 700)
        expect(q.tid(page, "queue-offline")).to_contain_text(text)
        q.check(not q.tid(page, "queue-pause").is_visible() and not q.tid(page, "settings-queue-waiting").is_visible() and q.tid(page, "queue-kpis").is_visible() == (mode == "outdated"), f"{name}: {mode}: zrozumiały stan zamiast błędu")
        _look(page, q, name, mode, f"8-{mode}")
