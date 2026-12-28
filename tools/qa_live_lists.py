"""Listy, które same się uzupełniają, na atrapie: tworzenie z wyszukiwarki, kategorii i okna nowej listy, podgląd, edycja, zamiana, link, półka i włącznik."""
import re

from playwright.sync_api import expect

from qa_lists import MODULE
from qa_requests import CALL
from qa_theme import CONTRAST

OLA, ADMIN = {"email": "ola@example.com", "password": "haslo-ola"}, {"email": "admin@example.com", "password": "admin"}
ASK = "async ([method, path, body]) => { " + MODULE + """ const r = await (await load('mock.js')).mockFetch(path, { method, body: body && JSON.stringify(body) });
    return { status: r.status, body: await r.json().catch(() => null) }; }"""
SMALL = "s => [...document.querySelectorAll(s)].filter(e => { const r = e.getBoundingClientRect(); return r.height && (r.height < 43.5 || r.width < 43.5); }).map(e => e.dataset.testid || e.className)"


def live_lists(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/?q=rok:1985-2030", 900)
    q.check(q.tid(page, "live-save-as").count() == 0, f"{name}: gość nie widzi „Zapisz jako listę”")
    _as(page, OLA)
    for step in (_search, _page, _manual, _edit, _new, _category, _shared, _freeze, _admin):
        step(page, q, name)
    ctx.close()


def _as(page, who):
    page.evaluate(CALL, ["POST", "/api/auth/login", who]); page.reload(wait_until="networkidle"); page.wait_for_timeout(700)


def _look(page, q, name, shot, widths=False, touch=""):
    page.mouse.move(1, 1); page.wait_for_timeout(400)
    page.screenshot(path=q.OUT / f"live-{name}-{shot}.png", full_page=not page.locator(".modal").count())
    got = page.evaluate(CONTRAST, False)
    q.check(got["n"] > 3 and not got["bad"] and not q.unnamed(page), f"{name}: {shot}: kontrast {got['n']} tekstów, kontrolki mają nazwy {got['bad'][:4]} {q.unnamed(page)[:3]}")
    size = page.viewport_size
    for w in ((390, 320) if name == "telefon" else (1440, 800)) if widths else (size["width"],):
        page.set_viewport_size({"width": w, "height": size["height"]}); page.wait_for_timeout(200)
        inner = page.evaluate("(document.querySelector('.modal-body')?.scrollWidth || 0) - (document.querySelector('.modal-body')?.clientWidth || 0)")
        q.check(q.overflow(page) <= 1 and inner <= 1, f"{name}: {shot}: {w}px bez przewijania w bok")
        if w == 320:
            page.screenshot(path=q.OUT / f"live-{name}-{shot}-320.png")
    page.set_viewport_size(size)
    if touch and name == "telefon":
        small = page.evaluate(SMALL, touch)
        q.check(not small, f"telefon: {shot}: pola dotyku co najmniej 44 px {small[:4]}")


def _rows(page):
    return page.locator('[data-testid="track-row"]:visible')


def _ready(page):
    expect(page.locator('[data-testid="live-preview"]:not([aria-busy])')).to_be_visible(); page.wait_for_timeout(600)
    expect(page.locator('[data-testid="live-preview"]:not([aria-busy])')).to_be_visible()


def _search(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    found = int(re.search(r"\d+", tid("search-count").inner_text()).group())
    tid("live-save-as").click(); expect(tid("live-dialog")).to_be_visible(); _ready(page)
    q.check(tid("live-q").input_value() == "rok:1985-2030" and tid("live-from").input_value() == "1985" and str(found) in tid("live-total").inner_text(), f"{name}: okno zna warunki z wyszukiwarki i liczbę utworów ({found})")
    q.check(tid("live-preview").locator(".live-sample li").count() == 5 and "Rok: 1985–2030" in tid("live-rules").inner_text(), f"{name}: podgląd pokazuje kilka utworów i czytelne warunki")
    _look(page, q, name, "okno", True, ".live-form :is(button, input, select, textarea)")
    tid("live-from").fill("2000"); tid("live-artist").fill("Dua Lipa"); _ready(page)
    q.check(tid("live-q").input_value() == 'rok:2000-2030 wykonawca:"Dua Lipa"' and "Wykonawca: Dua Lipa" in tid("live-rules").inner_text(), f"{name}: pola obok zmieniają zapytanie {tid('live-q').input_value()}")
    tid("live-q").fill("!!!"); _ready(page)
    q.check("nie da się" in tid("live-q-error").inner_text(), f"{name}: niezrozumiałe warunki mają wyjaśnienie")
    tid("live-q").fill("qwertyuiop"); _ready(page)
    q.check("nic nie pasuje" in tid("live-total").inner_text() and tid("live-q-error").inner_text() == "", f"{name}: brak wyników nie jest błędem")
    tid("live-q").fill("rok:1985-2030"); tid("live-sort").select_option("title"); tid("live-limit").select_option("25"); _ready(page)
    tid("live-name").fill(""); tid("live-save").click()
    q.check(tid("live-name-error").inner_text() != "", f"{name}: bez nazwy lista się nie zapisze")
    tid("live-name").fill("Od osiemdziesiątych"); tid("live-save").click()
    expect(tid("live-note")).to_be_visible(); expect(tid("live-dialog")).to_have_count(0)


def _page(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.check(_rows(page).count() == min(25, _rows(page).count()) > 5 and "uzupełnia" in tid("list-kicker").inner_text().lower(), f"{name}: lista ma do 25 utworów i oznaczenie: {_rows(page).count()}")
    titles = _rows(page).locator(".t-title").all_inner_texts()
    q.check("Do 25 utworów, według tytułu" in tid("live-rules").inner_text() and len(titles) == len(set(titles)), f"{name}: opis mówi o kolejności i limicie")
    q.check(page.locator('[data-testid="row-handle"], [data-testid="row-remove"]').count() == 0 and "ręcznie" in tid("live-note").inner_text(), f"{name}: nie da się przestawiać ani usuwać, strona mówi dlaczego")
    _look(page, q, name, "lista", True, ".actions .btn, .list-tools :is(button, select, input)")
    if tid("select-start").count():
        tid("select-start").first.click(); page.wait_for_timeout(300)
        q.check(page.locator('[data-testid="select-remove"]:visible').count() == 0, f"{name}: zaznaczanie działa, bez usuwania z listy")
        tid("select-start").first.click() if tid("select-start").first.is_visible() else page.keyboard.press("Escape")
    page.evaluate("location.hash = '#/me/listy'"); page.wait_for_timeout(600)
    q.check(tid("list-card").filter(has_text="Od osiemdziesiątych").filter(has_text="Sama się uzupełnia").count() == 1, f"{name}: kafel mówi, że lista sama się uzupełnia")
    _look(page, q, name, "moje-listy")


def _live_id(page):
    return page.evaluate(ASK, ["GET", "/api/lists", None])["body"]["items"]


def _manual(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    mine = next(x for x in _live_id(page) if x.get("live"))
    codes = [page.evaluate(ASK, [m, f"/api/lists/{mine['id']}/{p}", b])["status"] for m, p, b in (("POST", "items", {"track_ids": [1]}), ("PUT", "order", {"item_ids": [1]}), ("POST", "share/invite", None))]
    q.check(codes == [409, 409, 409], f"{name}: zmian ręcznych nie przyjmuje też serwer {codes}")
    q.go(page, "/?mock=1#/t/1", 700)
    page.locator('[data-testid="add-to-list"]:visible').first.click(); expect(tid("add-dialog")).to_be_visible()
    q.check(tid("list-pick").filter(has_text="Od osiemdziesiątych").count() == 0 and tid("list-pick").count() == 2 and tid("add-live-hint").count() == 1, f"{name}: „Dodaj do listy” nie proponuje takiej listy i mówi o tym")
    _look(page, q, name, "dodaj")
    page.keyboard.press("Escape")


def _open(page, q, text):
    q.go(page, "/?mock=1#/me/listy", 600); q.tid(page, "list-card").filter(has_text=text).click(); expect(q.tid(page, "list-hero")).to_be_visible(); page.wait_for_timeout(400)


def _edit(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _open(page, q, "Od osiemdziesiątych")
    before = _rows(page).count()
    tid("list-edit").click(); _ready(page)
    q.check(tid("live-name").input_value() == "Od osiemdziesiątych" and tid("live-limit").input_value() == "25", f"{name}: edycja zaczyna od zapisanych warunków")
    tid("live-q").fill("wykonawca:Basshunter LUB wykonawca:Avicii"); tid("live-sort").select_option("artist"); _ready(page)
    q.check("Wykonawca: Basshunter lub Wykonawca: Avicii" in tid("live-preview").inner_text(), f"{name}: „LUB” jest opisane jednym warunkiem")
    tid("live-save").click(); expect(tid("live-dialog")).to_have_count(0); page.wait_for_timeout(700)
    want = page.evaluate(ASK, ["GET", "/api/tracks?q=wykonawca:Basshunter%20LUB%20wykonawca:Avicii", None])["body"]["total"]
    artists = set(_rows(page).locator(".t-sub").all_inner_texts())
    q.check(_rows(page).count() == want != before and all(re.search("Basshunter|Avicii", a) for a in artists), f"{name}: po zmianie warunków są inne utwory: {_rows(page).count()}")


def _new(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/me/listy", 600)
    tid("new-list").click(); tid("list-name").fill("Popowe przeboje"); _look(page, q, name, "nowa", touch=".dialog-form .btn")
    tid("list-live").click(); expect(tid("live-dialog")).to_be_visible(); _ready(page)
    q.check(tid("live-name").input_value() == "Popowe przeboje" and "Cały katalog" in tid("live-rules").inner_text(), f"{name}: okno nowej listy przechodzi do warunków z wpisaną nazwą")
    tid("live-category").select_option("genre:Pop"); _ready(page)
    tid("live-save").click(); expect(tid("live-note")).to_be_visible()
    q.check(tid("live-rules").locator("li").first.inner_text() == "Pop", f"{name}: sama kategoria wystarczy za warunek")


def _category(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/c/popular?quality=256", 900)
    tid("live-save-as").click(); _ready(page)
    q.check(tid("live-category").input_value() == "popular" and tid("live-sort").input_value() == "popular" and tid("live-name").input_value() == "Najczęściej pobierane"
            and "Bitrate: od 256 kb/s lub Format: flac,wav" in tid("live-rules").inner_text(), f"{name}: z kategorii przechodzą kategoria, filtry i kolejność {tid('live-rules').inner_text()!r}")
    page.keyboard.press("Escape"); page.wait_for_timeout(200)
    _look(page, q, name, "kategoria", True, ".toolbar-actions .btn")


def _shared(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _open(page, q, "Popowe przeboje")
    tid("list-share").click(); expect(tid("share-live")).to_be_visible()
    q.check(tid("invite-new").count() == 0, f"{name}: w udostępnianiu nie ma współtwórców")
    tid("visibility-public").check(); expect(tid("share-url")).to_be_visible(); page.wait_for_timeout(300)
    _look(page, q, name, "udostepnij")
    link = tid("share-url").input_value().split("#")[1]
    page.keyboard.press("Escape"); page.wait_for_timeout(400)
    n = _rows(page).count()
    page.evaluate(CALL, ["POST", "/api/auth/logout", None]); q.go(page, f"/?mock=1#{link}", 900); page.reload(wait_until="networkidle"); page.wait_for_timeout(700)
    q.check(_rows(page).count() == n and tid("live-note").is_visible() and tid("live-rules").count() == 0 and tid("live-freeze").count() == 0, f"{name}: gość z linku widzi {n} utworów, bez warunków")
    _look(page, q, name, "link")
    _as(page, OLA)


def _freeze(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _open(page, q, "Od osiemdziesiątych")
    n = _rows(page).count()
    tid("live-freeze").click(); expect(tid("confirm-dialog")).to_be_visible(); _look(page, q, name, "zamien")
    tid("confirm-yes").click(); expect(tid("live-note")).to_have_count(0); page.wait_for_timeout(500)
    q.check(_rows(page).count() == n and page.locator('[data-testid="row-handle"]').count() == n, f"{name}: po zamianie zostaje {n} utworów i można je przestawiać")


def _admin(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, ADMIN)
    made = page.evaluate(ASK, ["POST", "/api/live-lists", {"name": "Na witrynę", "rule": {"q": "", "category": None, "sort": "popular", "limit": 25}}])
    q.go(page, "/?mock=1#/settings/sklep", 900); tid("home-picked").check()
    page.locator("#home-list, [data-testid=home-list]").first.select_option(str(made["body"]["id"]))
    q.check("25" in page.locator("#home-list, [data-testid=home-list]").first.locator("option:checked").inner_text(), f"{name}: półkę sklepu można wypełnić taką listą")
    q.go(page, "/?mock=1#/settings/klienci", 900); expect(tid("live-on")).to_be_enabled()
    tid("live-per-user").fill("0"); tid("live-per-user").blur(); page.wait_for_timeout(300)
    q.check("od 1 do 200" in tid("live-per-user-error").inner_text(), f"{name}: limit spoza zakresu ma wyjaśnienie")
    tid("live-per-user").fill("1"); tid("live-per-user").blur(); page.wait_for_timeout(700)
    tid("settings-live-lists").scroll_into_view_if_needed()
    _look(page, q, name, "ustawienia", touch='[data-testid="settings-live-lists"] input:not([type=checkbox])')
    again = page.evaluate(ASK, ["POST", "/api/live-lists", {"name": "Druga", "rule": {"q": "", "category": None, "sort": "new", "limit": 25}}])
    q.check(again["status"] == 422 and "1 na konto" in again["body"]["detail"], f"{name}: limit pilnuje następnych list")
    tid("live-on").uncheck(); page.wait_for_timeout(800)
    q.check(tid("live-per-user").is_disabled(), f"{name}: po wyłączeniu limit jest nieczynny")
    _as(page, OLA)
    _open(page, q, "Popowe przeboje")
    q.check(_rows(page).count() > 0 and "wyłączona przez administratora" in tid("live-note").inner_text(), f"{name}: po wyłączeniu lista działa dalej")
    tid("list-edit").click()
    q.check(tid("list-dialog").is_visible() and tid("live-dialog").count() == 0, f"{name}: można wtedy zmienić tylko nazwę i opis")
    page.keyboard.press("Escape")
    q.go(page, "/?mock=1#/?q=rok:1985-2030", 900)
    q.check(tid("live-save-as").count() == 0, f"{name}: po wyłączeniu znika „Zapisz jako listę”")
