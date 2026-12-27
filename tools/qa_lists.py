"""Długie listy i ulubione na atrapie: filtr, sortowanie, zaznaczanie wielu, „Cofnij”, kopia listy i filtr na „Listy”."""
import re

from playwright.sync_api import expect

from qa_requests import CALL

MODULE = "const load = (p) => import(new URL(p, document.querySelector('script[type=module]').src).href);"
# Nowa lista z podanymi utworami; zwraca jej id.
MAKE = "async ([name, ids]) => { " + MODULE + """ const { mockFetch } = await load('mock.js');
    const post = async (path, body) => (await mockFetch(path, { method: 'POST', body: JSON.stringify(body) })).json();
    const l = await post('/api/lists', { name, description: '' }); if (ids.length) await post(`/api/lists/${l.id}/items`, { track_ids: ids }); return l.id; }"""
# Kolejność zapisana na serwerze, niezależnie od tego, co widać.
ORDER = "async (path) => { " + MODULE + " return (await (await (await load('mock.js')).mockFetch(path)).json()).items.map((i) => i.track?.id ?? 0); }"
LONG = list(range(30, 0, -1))  # 9–11: Kwiat Jabłoni, 24–27: Basshunter


def lists(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    _guest(page, q, name)
    q.mock_as(page, "full")
    long_id = page.evaluate(MAKE, ["Długa lista", LONG])
    for step in (_filter, _sort, _select, _copy):
        page.reload(wait_until="networkidle")
        step(page, q, name, long_id)
    _short(page, q, name)
    _favorites(page, q, name)
    _tab(page, q, name)
    _module(page, q, name)
    ctx.close()


def _rows(page):
    return page.locator('[data-testid="track-row"]:visible')


def _titles(page):
    return _rows(page).locator(".t-title").all_inner_texts()


def _undo(page):
    page.locator("#toasts .toast:not(.out)").get_by_role("button", name="Cofnij").last.click()


def _fits(page, q, name, what, shot):
    """Szerokości telefonu i komputera: nic nie wystaje, a na telefonie cele dotyku mają 44 px."""
    size = page.viewport_size
    for w in ((390, 360, 320) if name == "telefon" else (1440, 1201, 1000, 800)):
        page.set_viewport_size({"width": w, "height": size["height"]}); page.wait_for_timeout(150)
        bad = page.evaluate("""(phone) => [...document.querySelectorAll('.list-tools button, .list-tools input, .list-tools select, .actions .btn, .select-bar button')].filter((e) => e.getClientRects().length).filter((e) => {
            const r = e.getBoundingClientRect(), up = e.closest('.select-bar')?.getBoundingClientRect();
            return r.right > innerWidth + 1 || r.left < 0 || (up && r.right > up.right) || (e.tagName === 'BUTTON' && e.scrollWidth > e.clientWidth + 1) || (phone && (r.height < 44 || r.width < 44)); })
            .map((e) => e.dataset.testid || e.textContent)""", name == "telefon")
        q.check(not bad and q.overflow(page) <= 1, f"{name}: {w}px: {what}: wszystko się mieści {bad}")
        page.screenshot(path=q.OUT / f"lists-{name}-{shot}-{w}.png")
    page.set_viewport_size(size)
    q.check(not q.unnamed(page), f"{name}: {what}: kontrolki mają nazwy {q.unnamed(page)[:3]}")


def _guest(page, q, name):
    q.go(page, "/?mock=1#/shared/mock-public", 700)
    q.check(_rows(page).count() == 4 and not q.tid(page, "list-filter").is_visible() and q.tid(page, "select-start").count() == 0 and q.tid(page, "list-duplicate").count() == 0,
            f"{name}: gość na krótkiej liście nie widzi filtra, zaznaczania ani kopiowania")


def _filter(page, q, name, long_id):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, f"/?mock=1#/list/{long_id}", 800)
    rows, every = _rows(page), _titles(page)
    expect(tid("list-filter")).to_be_visible()
    q.check(len(every) == 30 and tid("list-count").inner_text() == "" and not tid("list-reset").is_visible(), f"{name}: bez filtra widać całą listę")
    page.evaluate("document.querySelectorAll('.track-row').forEach((r) => { r.dataset.kept = '1'; })")
    tid("list-filter").fill("JABLONI"); expect(rows).to_have_count(3)
    q.check(tid("list-count").inner_text() == "3 z 30 utworów" and tid("list-count").get_attribute("role") == "status", f"{name}: filtr bez polskich znaków i licznik: {tid('list-count').inner_text()}")
    q.check(page.locator('.track-row[data-kept="1"]').count() == 30, f"{name}: filtr nie buduje wierszy od nowa")
    handles = page.locator('[data-testid="row-handle"]:visible')
    q.check(handles.count() == 0 and tid("list-locked").is_visible() and not tid("list-save-order").is_visible(), f"{name}: przy filtrze nie ma przeciągania i jest powód")
    _fits(page, q, name, "filtr", "1-filtr")
    tid("play-all").click(); expect(rows.nth(0)).to_have_class(re.compile(r"\bis-current\b"))
    page.evaluate("window.__qaAudio.dispatchEvent(new Event('ended'))")
    page.wait_for_function("document.querySelector('.track-row.is-current .t-title')?.textContent === 'Mogło być nic'")
    q.check(_titles(page)[1] == "Mogło być nic", f"{name}: gra to, co widać, w widocznej kolejności")
    # Usunięcie w przefiltrowanym widoku trafia we właściwy utwór, a „Cofnij” wraca na dawne miejsce.
    tid("row-remove").locator("visible=true").nth(1).focus(); page.keyboard.press("Enter"); expect(rows).to_have_count(2)
    q.check(page.evaluate("window.__qaAudio.paused"), f"{name}: usunięcie grającego utworu zatrzymuje dźwięk")
    q.check(tid("list-count").inner_text() == "2 z 29 utworów" and 10 not in page.evaluate(ORDER, f"/api/lists/{long_id}"), f"{name}: usunięty został widoczny utwór")
    page.wait_for_function("document.activeElement?.dataset.testid === 'row-remove'")
    _undo(page); expect(rows).to_have_count(3)
    q.check(page.evaluate(ORDER, f"/api/lists/{long_id}") == LONG, f"{name}: „Cofnij” przywraca utwór na to samo miejsce")
    tid("list-filter").fill("mogło kwiat"); expect(rows).to_have_count(1)
    tid("list-filter").fill("qqqq"); expect(tid("list-none")).to_be_visible()
    q.check(tid("play-all").is_disabled() and tid("list-count").inner_text() == "0 z 30 utworów", f"{name}: brak wyników opisany, „Odtwórz” nieaktywne")
    tid("list-reset").click(); expect(rows).to_have_count(30)
    q.check(_titles(page) == every and handles.count() == 30, f"{name}: „Wyczyść” wraca do kolejności listy i przeciągania")


def _sort(page, q, name, long_id):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, f"/?mock=1#/list/{long_id}", 800)
    path, every = f"/api/lists/{long_id}", _titles(page)
    tid("list-sort").select_option("title"); page.wait_for_timeout(200)
    by_title = _titles(page)
    q.check(sorted(by_title) == sorted(every) and by_title != every and by_title[0] == "All I Ever Wanted", f"{name}: sortowanie po tytule: {by_title[:2]}")
    q.check(page.evaluate(ORDER, path) == LONG and tid("list-locked").is_visible(), f"{name}: samo sortowanie niczego nie zapisuje")
    _fits(page, q, name, "sortowanie", "2-sort")
    tid("list-filter").fill("sanah"); page.wait_for_timeout(300)
    q.check(not tid("list-save-order").is_visible() and _titles(page) == [t for t in by_title if t in _titles(page)], f"{name}: filtr i sortowanie razem, bez zapisu niepełnego widoku")
    tid("list-filter").fill(""); expect(_rows(page)).to_have_count(30)
    tid("list-save-order").click(); expect(page.locator("#toasts")).to_contain_text("Zapisano kolejność listy")
    q.check(tid("list-sort").input_value() == "" and _titles(page) == by_title and page.evaluate(ORDER, path) != LONG, f"{name}: „Zapisz tę kolejność” utrwala widok")
    _undo(page); page.wait_for_timeout(600)
    q.check(page.evaluate(ORDER, path) == LONG and _titles(page) == every, f"{name}: „Cofnij” przywraca poprzednią kolejność")
    tid("list-sort").select_option("longest"); page.wait_for_timeout(200); longest = _titles(page)
    tid("list-sort").select_option("shortest"); page.wait_for_timeout(200)
    q.check(_titles(page)[0] == longest[-1] and _titles(page)[-1] == longest[0], f"{name}: najdłuższe i najkrótsze")
    # Ktoś w tym czasie dopisał utwór: zapis się nie udaje, a strona wczytuje aktualną listę.
    page.evaluate(CALL, ["POST", f"{path}/items", {"track_ids": [40]}])
    tid("list-save-order").click(); expect(page.locator("#toasts")).to_contain_text("Ktoś w międzyczasie zmienił tę listę")
    expect(_rows(page)).to_have_count(31)
    q.check(page.evaluate(ORDER, path) == LONG + [40], f"{name}: konflikt nie zmienia kolejności")
    tid("row-remove").last.click(); expect(_rows(page)).to_have_count(30)


def _select(page, q, name, long_id):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, f"/?mock=1#/list/{long_id}", 800)
    path, boxes = f"/api/lists/{long_id}", page.locator('[data-testid="select-box"]:visible')
    tid("select-start").click(); expect(tid("select-bar")).to_be_visible(); expect(boxes).to_have_count(30)
    q.check(tid("select-add").is_disabled() and tid("select-remove").is_disabled(), f"{name}: bez wyboru akcje są nieaktywne")
    boxes.nth(0).click(); boxes.nth(1).focus(); page.keyboard.press("Space")
    q.check("2 utwory" in tid("select-count").inner_text() and "#/list/" in page.url, f"{name}: zaznaczanie dotykiem i spacją")
    tid("list-filter").fill("basshunter"); expect(boxes).to_have_count(4)
    boxes.nth(3).click()
    q.check("3 utwory" in tid("select-count").inner_text() and "poza filtrem: 2" in tid("select-count").inner_text(), f"{name}: wybór przetrwał filtr, a licznik mówi o ukrytych: {tid('select-count').inner_text()}")
    _fits(page, q, name, "zaznaczanie", "3-zaznacz")
    tid("select-remove").click(); expect(tid("select-bar")).to_have_count(0)
    q.check(page.evaluate(ORDER, path) == [i for i in LONG if i not in (30, 29, 24)], f"{name}: znikają dokładnie zaznaczone")
    _undo(page); expect(page.locator("#toasts")).to_contain_text("Przywrócono: 3 utwory")
    q.check(page.evaluate(ORDER, path) == LONG, f"{name}: „Cofnij” przywraca wszystkie na dawne miejsca")
    tid("select-start").click(); tid("select-all").click()
    expect(tid("select-count")).to_contain_text("Zaznaczono 4 utwory")
    tid("select-add").click(); expect(tid("add-dialog")).to_be_visible()
    q.check("Długa lista" not in tid("add-dialog").inner_text() and tid("list-pick").count() >= 2, f"{name}: „Dodaj do listy” nie proponuje tej samej listy")
    tid("list-pick").filter(has_text="Do śpiewania").click(); expect(page.locator("#toasts")).to_contain_text("Dodano 4 utwory do listy")
    q.check(page.evaluate(ORDER, "/api/lists/11") == [27, 26, 25, 24] and tid("select-bar").count() == 0, f"{name}: widoczne utwory trafiły na inną listę")


def _copy(page, q, name, long_id):
    q.go(page, f"/?mock=1#/list/{long_id}", 800)
    for title in ("Długa lista (kopia)", "Długa lista (kopia 2)"):
        q.tid(page, "list-duplicate").click(); expect(page.locator("h1")).to_have_text(title)
        q.check(_rows(page).count() == 30 and page.evaluate(ORDER, f"/api/lists/{long_id}") == LONG, f"{name}: „{title}” ma te same utwory")
        q.go(page, f"/?mock=1#/list/{long_id}", 800)


def _short(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/list/10", 800)
    q.check(_rows(page).count() == 5 and not tid("list-filter").is_visible() and tid("select-start").is_visible(), f"{name}: krótka lista bez filtra, ale z zaznaczaniem")
    tid("select-start").click(); tid("select-box").last.click()
    q.check(tid("select-add").is_disabled() and tid("select-remove").is_enabled(), f"{name}: utwór bez pliku można tylko usunąć")
    page.keyboard.press("Escape"); expect(tid("select-bar")).to_have_count(0)


def _favorites(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    for i in range(20, 32):
        page.evaluate(CALL, ["PUT", f"/api/me/favorites/{i}", None])
    q.go(page, "/?mock=1#/me/ulubione", 300); page.reload(wait_until="networkidle"); page.wait_for_timeout(500)
    rows, before = _rows(page), page.evaluate(ORDER, "/api/me/favorites")
    expect(rows).to_have_count(15)
    tid("list-filter").fill("basshunter"); expect(rows).to_have_count(4)
    q.check(tid("list-count").inner_text() == "4 z 15 utworów" and tid("list-locked").count() == 0, f"{name}: ulubione: filtr i licznik")
    tid("select-start").click(); tid("select-all").click(); expect(tid("select-count")).to_contain_text("4 utwory")
    _fits(page, q, name, "ulubione", "4-ulubione")
    tid("select-remove").click(); expect(tid("select-bar")).to_have_count(0); expect(rows).to_have_count(0)
    tid("list-reset").click(); expect(rows).to_have_count(11)
    q.check(tid("favorites-count").inner_text() == "11 utworów", f"{name}: ulubione: usunięto zaznaczone")
    _undo(page); expect(rows).to_have_count(15)
    q.check(page.evaluate(ORDER, "/api/me/favorites") == [27, 26, 25, 24] + [i for i in before if i not in (24, 25, 26, 27)], f"{name}: ulubione: „Cofnij” przywraca, w tej samej kolejności na początku")


def _tab(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    for n in range(8):
        page.evaluate(MAKE, ["Łódź nocą" if n == 3 else f"Zestaw {n}", [1]])
    q.go(page, "/?mock=1#/me/listy", 800)
    cards = page.locator('[data-testid="list-card"]:visible'); total = cards.count()
    q.check(total > 8 and tid("lists-filter").is_visible(), f"{name}: przy {total} listach jest filtr")
    tid("lists-filter").fill("lodz"); expect(cards).to_have_count(1)
    q.check(tid("lists-count").inner_text() == f"1 z {total} list", f"{name}: licznik list")
    _fits(page, q, name, "listy", "5-listy")
    tid("lists-filter").fill(""); expect(cards).to_have_count(total)
    tid("lists-sort").select_option("size"); q.check(cards.first.locator(".card-sub").inner_text() == "30 utworów", f"{name}: sortowanie list po wielkości")
    tid("lists-sort").select_option("name"); names = cards.locator(".card-title").all_inner_texts()
    q.check(names[-1] == "Zestaw 7" and names.index("Długa lista") < names.index("Łódź nocą") < names.index("Na imprezę"), f"{name}: sortowanie list po nazwie")


def _module(page, q, name):
    got = page.evaluate("async () => { " + MODULE + """ const { putBack } = await load('components/list-tools.js'), { trackRows } = await load('components/track-rows.js');
        const it = (id, item_id = id) => ({ item_id, track: { id } }), ids = (a) => a.map((i) => i.track.id).join();
        const before = [1, 2, 3, 4, 5].map((n) => it(n)), back = [before[0], before[2], before[3]];
        const merged = ids(putBack([it(5), it(9), it(2), it(1, 21), it(3, 23), it(4, 24)], back, before)); // ktoś w międzyczasie przestawił 5 i dodał 9
        const items = Array.from({ length: 5000 }, (_, n) => ({ item_id: n + 1, track: { id: 1e6 + n, title: `Utwór ${n}`, artist: 'Ktoś', duration: n } }));
        const rows = trackRows(items); const t0 = performance.now();
        rows.arrange((all) => ({ order: all, match: (i) => i.item_id % 7 === 0 })); const ms = Math.round(performance.now() - t0);
        const seen = rows.visible.length; rows.destroy(); return { merged, ms, seen }; }""")
    q.check(got["merged"] == "1,5,9,2,3,4", f"{name}: „Cofnij” zachowuje zmiany innych osób ({got['merged']})")
    q.check(got["seen"] == 714 and got["ms"] < 1000, f"{name}: filtr na 5000 wierszy: {got['ms']} ms")
