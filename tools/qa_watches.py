"""Obserwowanie gatunków i wyszukiwań na atrapie: przyciski, powiadomienie i jego strona, „Dla Ciebie”, „Cofnij”, kategoria, która zniknęła, wyciszenie i włącznik."""
import re
from urllib.parse import urlencode

from playwright.sync_api import expect

from qa_live_lists import ADMIN, ASK, OLA, SMALL
from qa_requests import CALL
from qa_theme import CONTRAST

POP, SEARCH, NONE = "/?mock=1#/c/genre%3APop", "/?mock=1#/?q=basshunter", "/?mock=1#/?q=qwertyuiop"
MINE = "/?mock=1#/me/dla-ciebie"
OLD = "2020-01-01T00:00:00Z"


def watches(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    for step in (_guest, _category, _search, _bell, _page, _list, _undo, _gone, _many, _muted, _admin):
        step(page, q, name)
    ctx.close()


# --- pomocnicze --------------------------------------------------------------------

def _as(page, who):
    page.evaluate(CALL, ["POST", "/api/auth/login", who]); page.reload(wait_until="networkidle"); page.wait_for_timeout(700)


def _ask(page, method, path, body=None):
    r = page.evaluate(ASK, [method, path, body])
    assert r["status"] < 400, (path, r)
    return r["body"]


def _switch(page, on):
    for call in (["POST", "/api/auth/login", ADMIN], ["PUT", "/api/settings/watches", {"on": on}], ["POST", "/api/auth/login", OLA]):
        _ask(page, *call)


def _forget(page):
    for w in _ask(page, "GET", "/api/me/watches")["items"]:
        _ask(page, "DELETE", f"/api/me/watches/{w['id']}")


def _arrive(page, n, **what):
    """Do atrapy nic nie dochodzi, więc obserwowanie zapisuje się z dawną datą, tak jak przy „Cofnij”. Zwraca je i tytuły nowych, najnowsze pierwsze."""
    items = _ask(page, "GET", "/api/tracks?" + urlencode({**what, "sort": "added", "order": "desc", "limit": 200}))["items"]
    seen = items[n]["added_at"]
    w = _ask(page, "POST", "/api/me/watches", {**what, "seen": seen, "since": seen})
    return w, [t["title"] for t in items if t["added_at"] > seen]


def _fresh(page, q, path, wait=1000):
    """Od zera, więc strona zna też to, co test zapisał poza nią."""
    page.goto("about:blank"); q.go(page, path, wait)


def _count(page, q):
    b = q.tid(page, "bell-count")
    return int(b.inner_text()) if b.is_visible() else 0


HERO = re.compile(r'hero-|"\d+ utwor')  # napisy na gradiencie nagłówka kategorii: starsze od tej funkcji, zależą od nazwy gatunku


def _look(page, q, name, shot, widths=False, themes=False, touch="", full=True):
    page.mouse.move(1, 1); page.wait_for_timeout(500)
    q.check(not q.unnamed(page), f"{name}: {shot}: kontrolki mają nazwy {q.unnamed(page)[:3]}")
    for theme, high in ((("dark", False), ("light", False), ("dark", True), ("light", True)) if themes else (("dark", False),)):
        page.evaluate("([t, h]) => { const d = document.documentElement.dataset; d.theme = t; if (h) d.contrast = 'high'; else delete d.contrast; }", [theme, high]); page.wait_for_timeout(350)
        got = page.evaluate(CONTRAST, high)
        bad = [b for b in got["bad"] if not HERO.search(b)]
        q.check(got["n"] > 3 and not bad, f"{name}: {shot}: {theme}{', duży kontrast' if high else ''}: kontrast {got['n']} tekstów {bad[:4]}")
        page.screenshot(path=q.OUT / f"obs-{name}-{shot}{'' if theme == 'dark' and not high else f'-{theme}' + ('-kontrast' if high else '')}.png", full_page=full)
    page.evaluate("() => { const d = document.documentElement.dataset; d.theme = 'dark'; delete d.contrast; }")
    size = page.viewport_size
    for w in ((390, 320) if name == "telefon" else (1440, 1024, 800)) if widths else (size["width"],):
        page.set_viewport_size({"width": w, "height": size["height"]}); page.wait_for_timeout(250)
        q.check(q.overflow(page) <= 1, f"{name}: {shot}: {w}px bez przewijania w bok")
        if w not in (390, 1440):
            page.screenshot(path=q.OUT / f"obs-{name}-{shot}-{w}.png", full_page=full)
        if touch and name == "telefon":
            small = page.evaluate(SMALL, touch)
            q.check(not small, f"telefon: {shot}: {w}px: pola dotyku co najmniej 44 px {small[:4]}")
    page.set_viewport_size(size); page.wait_for_timeout(200)


def _top(el):
    return round(el.bounding_box()["y"])


def _is(q, button, on, label):
    q.check(button.get_attribute("aria-pressed") == str(on).lower() and ("Obserwujesz" if on else "Obserwuj") == button.inner_text().strip(), f"{label}: {button.inner_text()!r}, {button.get_attribute('aria-label')!r}")


# --- przyciski -----------------------------------------------------------------------

def _guest(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    for where in (POP, SEARCH, NONE):
        page.goto("about:blank"); q.go(page, where, 900)
        tid("watch").click()
        expect(page.locator("#toasts")).to_contain_text("Zaloguj się, żeby obserwować gatunki i wyszukiwania")
    page.goto("about:blank"); q.go(page, POP, 700)
    tid("watch").click(); page.locator("#toasts").get_by_text("Zaloguj się", exact=True).last.click(); page.wait_for_timeout(500)
    q.check("#/login?next=" in page.url and "genre" in page.url, f"{name}: gość dostaje zaproszenie do logowania z powrotem na tę samą stronę")
    q.fill_login(page, OLA["email"], OLA["password"]); page.wait_for_timeout(900)
    q.check("#/c/genre%3APop" in page.url and tid("watch").is_visible(), f"{name}: po zalogowaniu wraca do gatunku")


def _category(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    button = tid("watch")
    _is(q, button, False, f"{name}: gatunek nieobserwowany")
    button.focus(); page.keyboard.press("Enter")
    expect(button).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#toasts")).to_contain_text("Obserwujesz: Pop. Damy znać pod dzwonkiem, gdy pojawi się coś nowego.")
    _is(q, button, True, f"{name}: gatunek z klawiatury")
    q.check(page.evaluate("document.activeElement.dataset.testid") == "watch" and _count(page, q) == 2, f"{name}: fokus zostaje na przycisku, a to, co już jest w sklepie, nie jest nowe")
    _look(page, q, name, "gatunek", True, touch=".toolbar-actions .btn", full=False)
    q.check(_top(button) == _top(tid("select-start")), f"{name}: przycisk nie zajmuje osobnego rzędu")
    year = tid("filter-year").locator("option").nth(1).get_attribute("value")
    tid("filter-year").select_option(year); page.wait_for_timeout(700)
    _is(q, button, False, f"{name}: z filtrem to inne obserwowanie")
    button.click(); expect(button).to_have_attribute("aria-pressed", "true")
    q.check("Pop, Rok:" in button.get_attribute("aria-label"), f"{name}: nazwa mówi też o filtrze: {button.get_attribute('aria-label')}")
    tid("filter-year").select_option(""); page.wait_for_timeout(700)
    _is(q, button, True, f"{name}: bez filtra wraca poprzednie")
    page.reload(wait_until="networkidle"); page.wait_for_timeout(600)
    _is(q, button, True, f"{name}: po odświeżeniu strony dalej obserwowany")
    for where, n in (("folder%3A3f9a1c20b7d4", 1), ("decade%3A1990", 1), ("new", 0), ("popular", 0), ("hifi", 0)):
        q.go(page, f"/?mock=1#/c/{where}", 700)
        q.check(button.count() == n, f"{name}: {where}: przycisk {'jest' if n else 'nie ma sensu, więc go nie ma'}")


def _search(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, SEARCH, 900)
    button = tid("watch")
    button.click(); expect(button).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#toasts")).to_contain_text("Obserwujesz: „basshunter”.")
    _look(page, q, name, "szukanie", True, touch=".head-actions .btn", full=False)
    q.check(_top(tid("live-save-as")) == _top(tid("select-start")) and (name != "telefon" or _top(button) < _top(tid("select-start"))), f"{name}: na telefonie przycisk stoi obok nagłówka, a pozostałe w jednym rzędzie pod nim")
    page.locator("#search-input").fill("avicii"); page.wait_for_timeout(1200)
    _is(q, button, False, f"{name}: inne słowa to inne wyszukiwanie")
    page.locator("#search-input").fill("BassHunter"); page.wait_for_timeout(1200)
    _is(q, button, True, f"{name}: wielkość liter nie ma znaczenia")
    q.go(page, NONE, 900)
    q.check(button.inner_text().strip() == "Daj znać, gdy się pojawi", f"{name}: przy braku wyników przycisk mówi, co da: {button.inner_text()!r}")
    _look(page, q, name, "brak-wynikow", True, touch=".empty-tips .btn")
    button.click(); expect(button).to_have_text("Damy znać, gdy się pojawi")
    q.go(page, "/?mock=1#/?q=rok:1950", 900)
    q.check(button.is_visible(), f"{name}: to samo, gdy nic nie pasuje do filtrów")
    _look(page, q, name, "brak-filtry")


# --- powiadomienie i strona nowych --------------------------------------------------------

def _bell(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _forget(page)
    before = _count(page, q)
    pop, titles = _arrive(page, 3, category="genre:Pop")
    _arrive(page, 1, q="basshunter")
    _fresh(page, q, "/?mock=1#/artists", 700)
    q.check(_count(page, q) == before + 2 and not tid("nav-news").is_visible(), f"{name}: dzwonek liczy oba ({_count(page, q)}), a menu nie powtarza tego samego")
    tid("bell-open").click(); expect(tid("bell-row").first).to_be_visible()
    rows = tid("bell-list").inner_text()
    q.check("Gatunek: Pop" in rows and "3 nowe utwory" in rows and "Wyszukiwanie: „basshunter”" in rows, f"{name}: wpisy mówią, gdzie i ile")
    _look(page, q, name, "dzwonek", touch=".bell-menu :is(a, button)", full=False)
    tid("bell-row").filter(has_text="Gatunek: Pop").locator("a").click(); page.wait_for_timeout(1100)
    shown = tid("product-link").all_inner_texts()
    q.check(f"#/me/dla-ciebie/{pop['id']}?od=" in page.url and shown == titles, f"{name}: powiadomienie prowadzi prosto do nowych {shown}")
    q.check(_count(page, q) == before + 1, f"{name}: kliknięty wpis gaśnie, drugi zostaje")


def _page(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    top = tid("product-card").first.bounding_box()
    q.check(top["y"] + 60 < page.viewport_size["height"], f"{name}: nowe utwory widać bez przewijania ({round(top['y'])} px od góry)")
    q.check("Pop" in page.title() and tid("watch-count").inner_text().startswith("3 nowe utwory"), f"{name}: tytuł karty i liczba nowych")
    _look(page, q, name, "nowe", True, True, touch=".watch-head :is(a, button), .back-konto")
    shown = tid("product-link").all_inner_texts()
    tid("product-link").first.click(); page.wait_for_timeout(700); page.go_back(); page.wait_for_timeout(1100)
    q.check(tid("product-link").all_inner_texts() == shown, f"{name}: po powrocie ze strony utworu dalej widać te same")
    tid("watch").click(); page.locator("#toasts").get_by_text("Cofnij").click(); expect(tid("watch")).to_have_attribute("aria-pressed", "true")
    page.reload(wait_until="networkidle"); page.wait_for_timeout(800)
    q.check(tid("product-link").all_inner_texts() == shown, f"{name}: po rezygnacji i „Cofnij” adres dalej prowadzi do tych samych")
    tid("watch-all").click(); page.wait_for_timeout(900)
    q.check("#/c/genre%3APop?sort=added&order=desc" in page.url and tid("product-link").all_inner_texts()[:3] == shown, f"{name}: „Zobacz wszystkie” zaczyna od najnowszych")
    _fresh(page, q, "/?mock=1#/me/dla-ciebie/987654", 700)
    q.check("Nie obserwujesz już tego" in tid("empty-state").inner_text(), f"{name}: stary link ma wyjaśnienie")


# --- „Dla Ciebie” --------------------------------------------------------------------------

def _news(page):
    n = _ask(page, "GET", "/api/auth/me")["news"]
    return n["followed"], n["watched"]


def _show(page, q):
    q.tid(page, "following").evaluate("(e) => { e.scrollIntoView(); scrollBy(0, -80); }")


def _row(page, q, text):
    return q.tid(page, "watch-row").filter(has_text=text)


def _list(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/me/ulubione", 700)
    artists, watched = _news(page)
    q.check(watched == 1 and tid("news-dla-ciebie").inner_text() == str(artists + 1), f"{name}: licznik na zakładce to wykonawcy ({artists}) i jedno nowe z wyszukiwania")
    tid("me-tab-dla-ciebie").click(); expect(tid("following")).to_be_visible(); page.wait_for_timeout(700)
    rows = tid("watch-row")
    q.check(rows.count() == 2 and "„basshunter”" in rows.first.inner_text() and "1 nowy" in rows.first.inner_text() and tid("follow-row").count() == 1, f"{name}: gatunki, wyszukiwania i wykonawcy są w jednej sekcji, nowe na górze")
    order = page.evaluate("[...document.querySelectorAll('[data-testid=following], [data-testid=recommended]')].map(e => e.dataset.testid).join()")
    q.check(order == "following,recommended", f"{name}: obserwowane są przed polecanymi")
    _show(page, q); _look(page, q, name, "dla-ciebie", True, True, touch=".follow-group :is(a, button)", full=False)
    q.check(_news(page) == (0, 1) and tid("watch-new").first.is_visible(), f"{name}: samo wejście gasi wykonawców, których utwory tu widać, ale nie wyszukiwanie, bo widać tylko liczbę")
    _row(page, q, "Pop").locator("a").click(); page.wait_for_timeout(800)
    q.check("#/c/genre%3APop" in page.url, f"{name}: bez nowych wiersz prowadzi do całego gatunku")
    page.go_back(); page.wait_for_timeout(1100)
    count = _count(page, q)
    _row(page, q, "basshunter").locator("a").click(); page.wait_for_timeout(1100)
    q.check("/me/dla-ciebie/" in page.url and tid("product-card").count() == 1 and _count(page, q) == count - 1, f"{name}: z nowymi prowadzi do nich, a obejrzane gasną też pod dzwonkiem")
    page.go_back(); page.wait_for_timeout(1100)
    q.check(not tid("watch-new").first.is_visible() and tid("news-dla-ciebie").count() == 0, f"{name}: po powrocie nie ma już nic nowego")


def _undo(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _forget(page); _arrive(page, 2, category="genre:Rock"); _arrive(page, 4, category="genre:Dance")
    q.go(page, "/?mock=1#/artists", 300); q.go(page, MINE, 1100)
    q.check(tid("watch-row").locator('[aria-pressed="true"]').count() == 2, f"{name}: przyciski zgadzają się z listą także po zapisaniu na innym urządzeniu")
    _fresh(page, q, MINE)
    count, row = _count(page, q), _row(page, q, "Rock")
    button = row.locator('[data-testid="watch"]')
    button.focus(); page.keyboard.press("Enter")
    expect(page.locator("#toasts")).to_contain_text("Nie obserwujesz już: Rock.")
    q.check(button.get_attribute("aria-pressed") == "false" and not row.locator('[data-testid="watch-new"]').is_visible() and page.evaluate("document.activeElement.dataset.testid") == "watch",
            f"{name}: rezygnacja z klawiatury, wiersz zostaje na miejscu")
    page.wait_for_timeout(500)
    q.check(_count(page, q) == count - 1, f"{name}: rezygnacja zabiera powiadomienie")
    _look(page, q, name, "cofnij", touch=".follow-group :is(a, button)", full=False)
    page.locator("#toasts").get_by_text("Cofnij").click(); expect(button).to_have_attribute("aria-pressed", "true"); page.wait_for_timeout(600)
    q.check(row.locator('[data-testid="watch-new"]').inner_text() == "2 nowe" and _count(page, q) == count, f"{name}: „Cofnij” oddaje też to, co było nowe")
    row.locator("a").click(); page.wait_for_timeout(1000)
    q.check(tid("product-card").count() == 2, f"{name}: po „Cofnij” wiersz prowadzi do nowych")
    page.go_back(); page.wait_for_timeout(1000)
    tid("watch-seen").click(); page.wait_for_timeout(900)
    q.check(page.locator('[data-testid="watch-new"]:visible').count() == 0 and not tid("watch-seen").is_visible() and _count(page, q) == count - 2, f"{name}: „Oznacz jako obejrzane” gasi wszystkie, także pod dzwonkiem")
    q.check(page.evaluate("document.activeElement.dataset.testid") == "watch-open", f"{name}: fokus zostaje na liście")


def _gone(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _forget(page)
    _ask(page, "POST", "/api/me/watches", {"category": "genre:Polka", "category_name": "Polka", "since": OLD, "seen": OLD})
    _ask(page, "POST", "/api/me/watches", {"q": "zupełnie nic takiego"})
    _fresh(page, q, MINE)
    q.check("Tego gatunku nie ma teraz w sklepie. Damy znać, gdy wróci." in _row(page, q, "Polka").inner_text(), f"{name}: gatunek, który zniknął, zostaje i mówi o tym")
    q.check("Jeszcze nic nie pasuje" in _row(page, q, "zupełnie").inner_text(), f"{name}: wyszukiwanie bez wyników też")
    _show(page, q); _look(page, q, name, "zniknely", True, full=False)
    _row(page, q, "Polka").locator("a").click(); page.wait_for_timeout(800)
    q.check("Tego gatunku nie ma teraz w sklepie" in tid("empty-state").inner_text(), f"{name}: jego strona mówi to samo")
    _look(page, q, name, "zniknela-strona")


def _many(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _forget(page)
    for genre in ("Pop", "Dance", "Rock", "Hip-Hop", "Elektronika", "Alternatywa"):
        _ask(page, "POST", "/api/me/watches", {"category": f"genre:{genre}"})
    _ask(page, "POST", "/api/me/watches", {"q": "remix -live rok:1985-2030 ma:tekst wykonawca:\"Bardzo długa nazwa zespołu\""})
    _ask(page, "POST", "/api/me/watches", {"category": "folder:3f9a1c20b7d4"})
    _fresh(page, q, MINE)
    q.check(tid("watch-row").count() == 5 and tid("watches-more").inner_text() == "Pokaż wszystkie (8)", f"{name}: z długiej listy na początek widać pięć")
    tid("watches-more").focus(); page.keyboard.press("Enter")
    q.check(tid("watch-row").count() == 8 and page.evaluate("[...document.querySelectorAll('[data-testid=watch-open]')].indexOf(document.activeElement)") == 5, f"{name}: reszta po kliknięciu, fokus na pierwszym dołożonym")
    _look(page, q, name, "duzo", True, full=False)
    _forget(page); _ask(page, "DELETE", "/api/me/following?artist=Coldplay")
    _fresh(page, q, MINE)
    q.check(tid("watches-empty").is_visible() and tid("following-artists-empty").is_visible(), f"{name}: puste grupy mówią, gdzie jest przycisk")
    _show(page, q); _look(page, q, name, "pusto", full=False)


# --- wyciszenie i administrator ---------------------------------------------------------------

def _muted(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _, titles = _arrive(page, 3, category="genre:Pop")
    _fresh(page, q, "/?mock=1#/me/powiadomienia"); before = _count(page, q)
    tid("notify-watched").uncheck(); page.wait_for_timeout(800)
    q.check(_count(page, q) == before - 1 and str(len(titles)) in tid("nav-news").inner_text(), f"{name}: wyciszone pod dzwonkiem liczy „Moja muzyka”")
    _look(page, q, name, "wycisz")
    q.go(page, "/?mock=1#/c/genre%3ARock", 800); tid("watch").click()
    expect(page.locator("#toasts")).to_contain_text("Nowe utwory pokażemy w „Mojej muzyce”")
    q.go(page, "/?mock=1#/me/powiadomienia", 900); tid("notify-watched").check(); page.wait_for_timeout(600)


def _admin(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, ADMIN)
    q.go(page, "/?mock=1#/settings/klienci", 900); expect(tid("watches-on")).to_be_enabled()
    tid("watches-per-user").fill("51"); tid("watches-per-user").blur(); page.wait_for_timeout(300)
    q.check("od 1 do 50" in tid("watches-per-user-error").inner_text(), f"{name}: limit spoza zakresu ma wyjaśnienie")
    tid("watches-per-user").fill("2"); tid("watches-per-user").blur(); page.wait_for_timeout(700)
    tid("settings-watches").scroll_into_view_if_needed()
    _look(page, q, name, "ustawienia", touch='[data-testid="settings-watches"] input:not([type=checkbox])', full=False)
    _as(page, OLA)
    q.go(page, "/?mock=1#/c/genre%3ADance", 800); tid("watch").click()
    expect(page.locator("#toasts")).to_contain_text("to 2 na konto")
    _is(q, tid("watch"), False, f"{name}: ponad limit się nie doda, komunikat mówi, co zrobić")
    count = _count(page, q)
    _switch(page, False); q.go(page, MINE, 1100)
    q.check(tid("recommended").is_visible() and tid("following-artists").count() + tid("following-artists-empty").count() == 1 and tid("watches").count() == tid("watches-empty").count() == 0,
            f"{name}: wyłączone, gdy klient ma otwartą stronę: znikają same gatunki, reszta zakładki działa")
    _switch(page, True)
    _as(page, ADMIN)
    q.go(page, "/?mock=1#/settings/klienci", 900); tid("watches-on").uncheck(); page.wait_for_timeout(800)
    q.check(tid("watches-per-user").is_disabled(), f"{name}: po wyłączeniu limit jest nieczynny")
    _as(page, OLA)
    q.check(_count(page, q) == count - 1, f"{name}: wyłączenie zabiera powiadomienia")
    for where in (POP, SEARCH, NONE):
        q.go(page, where, 800)
        q.check(tid("watch").count() == 0 or not tid("watch").first.is_visible(), f"{name}: wyłączone: nie ma przycisku ({where.split('#')[1]})")
    q.go(page, MINE, 900)
    q.check(tid("watches").count() == tid("watches-empty").count() == 0 and tid("following-artists-empty").is_visible(), f"{name}: w „Dla Ciebie” zostają sami wykonawcy")
    q.go(page, "/?mock=1#/me/powiadomienia", 800)
    q.check(tid("notify-watched").count() == 0, f"{name}: nie ma też wyboru w powiadomieniach")
    _as(page, ADMIN)
    q.go(page, "/?mock=1#/settings/klienci", 900); tid("watches-on").check(); page.wait_for_timeout(800)
    _as(page, OLA)
    q.check(_count(page, q) == count, f"{name}: po włączeniu wraca to, co było")
    q.go(page, MINE, 900)
    q.check(re.search(r"Pop\s+Gatunek", _row(page, q, "Pop").inner_text()) is not None and tid("watch-row").count() == 2, f"{name}: zapisane obserwowania przetrwały wyłączenie")
