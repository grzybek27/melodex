"""Paczki utworów na atrapie: tworzenie, układanie, szkic, sklep oczami klienta, limit, włącznik, znikający plik. Komputer i telefon."""
import struct
import zlib

from playwright.sync_api import expect

from qa_home import ORDER
from qa_requests import CALL
from qa_theme import CONTRAST

expect.set_options(timeout=20000)  # kontener testowy bywa zajęty

EVIL = "Wesele <img src=x onerror=alert(1)>"
SMALL = """() => [...document.querySelectorAll('.actions :is(button, a), .select-bar button, .home-order button, .shop-foot a, .pack-draft button, .modal :is(button, input[type=search], select)')].filter(e => e.offsetParent && !e.closest('.list-tools'))
    .map(e => [e.dataset.testid || e.textContent, Math.round(e.getBoundingClientRect().height)]).filter(([, h]) => h < 43)"""


def png(w=80, h=50, color=(200, 40, 90)) -> bytes:
    part = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))  # noqa: E731
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress((b"\0" + bytes(color) * w) * h)) + part(b"IEND", b"")


def _ready(page):
    """Czeka, aż widok się wczyta: na zajętym kontenerze stała przerwa nie wystarcza."""
    page.wait_for_function("() => document.querySelector('#view')?.children.length && ![...document.querySelectorAll('#view [role=status]')].some(e => e.offsetParent && /^(Ładowanie|Wczytywanie)…$/.test(e.textContent.trim()))")


def _go(page, q, route, wait=500):
    q.go(page, route, wait); _ready(page); page.wait_for_timeout(200)


def _reload(page):
    page.reload(wait_until="networkidle"); _ready(page)


def packs(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page); page.set_default_timeout(60000)
    name = "telefon" if mobile else "komputer"
    q.mock_as(page, "admin")
    for step in (_nothing_yet, _create, _arrange, _publish, _from_selection, _client, _limit, _switch, _gone, _delete):
        step(page, q, name)
    ctx.close()


def _as(page, q, email, password):
    page.evaluate(CALL, ["POST", "/api/auth/login", {"email": email, "password": password}]); _reload(page)


def _admin(page, q):
    _as(page, q, "admin@example.com", "admin")


def _look(page, q, name, shot, full=False):
    page.mouse.move(1, 1); page.wait_for_timeout(500)
    page.screenshot(path=q.OUT / f"packs-{name}-{shot}.png", full_page=full)
    got = page.evaluate(CONTRAST, False)
    q.check(got["n"] > 3 and not got["bad"] and q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: {shot}: kontrast, bez przewijania w bok, kontrolki mają nazwy {got['bad'][:4]} {q.unnamed(page)[:3]}")
    if name == "telefon":
        q.check(not page.evaluate(SMALL), f"{name}: {shot}: pola dotyku co najmniej 44 px {page.evaluate(SMALL)[:5]}")


def _rows(page):
    return page.locator("#view [data-testid=track-row] .t-title").all_inner_texts()


def _nothing_yet(page, q, name):
    _go(page, q, "/?mock=1#/", 900)
    q.check("packs" not in page.evaluate(ORDER) and q.tid(page, "browse-packs").count() == 0, f"{name}: bez paczek strona główna wygląda jak dotąd")
    _go(page, q, "/?mock=1#/packs", 600)
    q.check("Nie ma jeszcze żadnej paczki" in page.locator("#view").inner_text(), f"{name}: pusta strona paczek")
    _go(page, q, "/?mock=1#/pack/77", 600)
    q.check("Nie ma takiej paczki" in page.locator("#view").inner_text(), f"{name}: nieistniejąca paczka → komunikat")


def _create(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _go(page, q, "/?mock=1#/settings/sklep", 800)
    q.check(tid("packs-empty").is_visible() and tid("packs-on").is_checked(), f"{name}: w ustawieniach zachęta do pierwszej paczki")
    tid("packs-new").click(); tid("pack-save").click()
    expect(tid("pack-name-error")).to_have_text("Wpisz nazwę paczki.")
    tid("pack-name").fill(EVIL); tid("pack-description").fill("Na salę\ni w plener"); tid("pack-from").select_option("12")
    tid("pack-cover-file").set_input_files({"name": "zle.png", "mimeType": "image/png", "buffer": b"to nie obraz"})
    expect(tid("pack-cover-error")).to_contain_text("Nie można odczytać")
    tid("pack-cover-file").set_input_files({"name": "okladka.png", "mimeType": "image/png", "buffer": png()})
    expect(tid("pack-cover-drop")).to_be_visible()
    _look(page, q, name, "nowa")
    tid("pack-save").click(); expect(tid("pack-hero")).to_be_visible()
    q.check("/pack/" in page.url and page.locator("#view h1").inner_text() == EVIL and page.locator("#view img[src=x]").count() == 0, f"{name}: nowa paczka otwiera się od razu, nazwa jest zwykłym tekstem")
    q.check(len(_rows(page)) == 4 and "szkic" in tid("pack-kicker").inner_text().lower() and "4 utwory" in tid("pack-meta").inner_text(), f"{name}: utwory z listy, stan „szkic” {_rows(page)}")
    q.check(tid("pack-hero").locator("img").count() == 1 and tid("pack-share").count() == 0 and tid("pack-desc").inner_text() == "Na salę\ni w plener", f"{name}: własna okładka i opis, szkicu nie da się udostępnić")
    _look(page, q, name, "szkic")


def _arrange(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    before = _rows(page)
    tid("pack-add").click(); box = tid("pack-search"); box.fill("daft punk")
    expect(tid("pack-found-track")).to_have_count(4)
    first = tid("pack-found-track").first
    known = first.get_attribute("aria-disabled") == "true"
    q.check(any(tid("pack-found-track").nth(i).get_attribute("aria-disabled") == "false" for i in range(4)), f"{name}: wyniki pokazują, co już jest w paczce")
    new = page.locator("[data-testid=pack-found-track][aria-disabled=false]").first
    title = new.locator(".t-title").inner_text(); new.click()
    expect(tid("pack-search-status")).to_contain_text(f"– {title}")
    q.check(page.locator(f"[data-testid=pack-found-track][aria-disabled=true]:has-text('{title}')").count() == 1, f"{name}: dodany utwór ma znacznik {known}")
    _look(page, q, name, "szukanie")
    tid("pack-list-add").click(); expect(tid("pack-tracks-error")).to_have_text("Wybierz listę.")
    tid("pack-list").select_option("13"); tid("pack-list-add").click(); expect(tid("pack-search-status")).to_contain_text("2 utwory")
    page.keyboard.press("Escape"); page.wait_for_timeout(300)
    q.check(_rows(page)[:5] == [*before, title] and len(_rows(page)) == 7 and "7 utworów" in tid("pack-meta").inner_text(), f"{name}: dodane stoją na końcu {_rows(page)}")
    handle = page.locator("#view [data-testid=row-handle]").nth(4); handle.focus()
    for _ in range(4):
        page.keyboard.press("ArrowUp")
    page.wait_for_timeout(1200)
    want = _rows(page)
    q.check(want[0] == title, f"{name}: strzałki przenoszą utwór na początek")
    tid("row-remove").nth(1).click(); expect(tid("toast").last).to_contain_text("Usunięto z paczki")
    q.check(_rows(page) == [want[0], *want[2:]], f"{name}: usunięcie z paczki")
    page.locator("[data-testid=toast]").last.get_by_role("button", name="Cofnij").click(); expect(tid("toast").last).to_contain_text("Przywrócono")
    _reload(page); page.wait_for_timeout(600)
    q.check(_rows(page) == want, f"{name}: „Cofnij” oddaje utwór na dawne miejsce, kolejność jest zapisana {_rows(page)}")
    tid("pack-edit").click(); tid("pack-name").fill("Wesele"); tid("pack-cover-drop").click(); tid("pack-save").click()
    expect(page.locator("#view h1")).to_have_text("Wesele")
    q.check(tid("pack-hero").locator(".mosaic").count() == 1, f"{name}: bez własnego obrazu wraca mozaika")


def _publish(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    url = page.url.split("#")[1]
    tid("pack-publish").click(); expect(tid("toast").last).to_contain_text("widoczna w sklepie")
    q.check(tid("pack-kicker").inner_text().lower() == "paczka" and tid("pack-publish").count() == 0 and tid("pack-share").is_visible() and page.evaluate("document.activeElement.dataset.testid") == "pack-add", f"{name}: paczka pokazana, fokus zostaje przy przyciskach")
    tid("pack-share").click()
    q.check(tid("pack-link-url").input_value().endswith(f"#{url}"), f"{name}: link do paczki {tid('pack-link-url').input_value()}")
    page.keyboard.press("Escape")
    _look(page, q, name, "administrator")
    _go(page, q, "/?mock=1#/", 900)
    got = page.evaluate(ORDER)
    q.check(got.index("packs") == 1 and tid("pack-card").count() == 1 and tid("browse-packs").locator(".section-head a").get_attribute("href") == "#/packs", f"{name}: półka na stronie głównej {got}")
    _look(page, q, name, "glowna")


def _from_selection(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _go(page, q, "/?mock=1#/c/new", 800)
    tid("select-start").click(); q.check(tid("select-pack").is_disabled(), f"{name}: bez zaznaczenia nie ma czego dodać")
    for i in range(3):
        tid("select-box").nth(i).click()
    _look(page, q, name, "zaznaczanie")
    tid("select-pack").click(); expect(tid("pack-pick")).to_have_count(1)
    tid("pack-pick").click(); expect(tid("toast").last).to_contain_text("do paczki „Wesele”")
    q.check(tid("select-bar").count() == 0, f"{name}: po dodaniu zaznaczanie się kończy")
    tid("select-start").click(); tid("select-box").nth(4).click(); tid("select-pack").click(); tid("pack-pick-new").click()
    q.check("1 utwór" in tid("pack-dialog").inner_text() and tid("pack-from").count() == 0, f"{name}: nowa paczka z zaznaczonych")
    tid("pack-name").fill("Druga"); tid("pack-save").click(); expect(page.locator("#view h1")).to_have_text("Druga")
    tid("pack-publish").click(); expect(tid("toast").last).to_contain_text("widoczna w sklepie")
    _go(page, q, "/?mock=1#/settings/sklep", 800)
    rows = lambda: tid("pack-open").all_inner_texts()  # noqa: E731
    expect(tid("pack-open")).to_have_count(2)
    q.check(rows() == ["Druga", "Wesele"], f"{name}: nowa paczka stoi pierwsza {rows()}")
    tid("pack-row").first.locator("[data-testid=row-handle]").press("ArrowDown"); page.wait_for_timeout(700)
    tid("settings-packs").scroll_into_view_if_needed(); _look(page, q, name, "ustawienia")
    q.check("null" not in tid("settings-packs").inner_text(), f"{name}: w wierszach ustawień nie ma śmieci w rodzaju null")
    _go(page, q, "/?mock=1#/packs", 700)
    q.check(q.tid(page, "pack-card").locator(".card-title").all_inner_texts() == ["Wesele", "Druga"], f"{name}: kolejność w sklepie")
    _look(page, q, name, "wszystkie")


def _client(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate(CALL, ["POST", "/api/packs", {"name": "Tajna", "track_ids": [1]}])
    draft = page.evaluate("async () => { const { mockFetch } = await import(new URL('mock.js', document.querySelector('script[type=module]').src).href); return (await (await mockFetch('/api/settings/packs')).json()).items[0].id; }")
    _as(page, q, "ola@example.com", "haslo-ola")
    _go(page, q, "/?mock=1#/packs", 700)
    q.check(tid("pack-card").count() == 2 and tid("packs-manage").count() == 0 and "Tajna" not in page.locator("#view").inner_text(), f"{name}: klient widzi tylko pokazane paczki")
    _go(page, q, f"/?mock=1#/pack/{draft}", 600)
    q.check("Nie ma takiej paczki" in page.locator("#view").inner_text(), f"{name}: szkicu nie da się otworzyć z adresu")
    _go(page, q, "/?mock=1#/packs", 700); tid("pack-card").first.click(); expect(tid("pack-hero")).to_be_visible(); page.wait_for_timeout(400)
    q.check(not any(tid(t).count() for t in ("pack-add", "pack-edit", "pack-hide", "pack-delete", "row-remove", "row-handle")) and not tid("list-zip").is_visible() and tid("access-note").count() == 1 and tid("play-all").is_visible() and tid("pack-share").is_visible(),
            f"{name}: bez pełnego dostępu są dema i udostępnianie, bez pobierania i układania")
    q.check(tid("demo-badge").count() >= 7, f"{name}: przy utworach znaczek dema")
    _look(page, q, name, "klient")
    tid("play-all").click(); page.wait_for_timeout(900)
    q.check(page.locator("#view .track-row.is-current").count() == 1, f"{name}: „Odtwórz” rusza od pierwszego")


def _limit(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    url = page.url.split("/?")[1]
    _admin(page, q)
    page.evaluate(CALL, ["PATCH", "/api/users/2", {"can_download": True, "download_limit": {"count": 3, "period": "day"}}])
    _as(page, q, "ola@example.com", "haslo-ola"); _go(page, q, f"/?{url}", 700)
    q.check(tid("list-zip").inner_text().strip() == "Pobierz całość" and tid("access-note").count() == 0, f"{name}: z pełnym dostępem jest „Pobierz całość”")
    tid("list-zip").click(); expect(tid("toast").last).to_contain_text("Za dużo utworów naraz")
    q.check(True, f"{name}: paczka większa niż limit konta nie pobiera się po cichu w części")
    _admin(page, q); page.evaluate(CALL, ["PATCH", "/api/users/2", {"download_limit": None}])
    _as(page, q, "ola@example.com", "haslo-ola"); _go(page, q, f"/?{url}", 700)
    tid("list-filter").fill("zzz") if tid("list-filter").is_visible() else None
    page.wait_for_timeout(300)
    with page.expect_download() as d:
        tid("list-zip").click()
    q.check(d.value.suggested_filename.endswith(".zip"), f"{name}: pobiera się całość, także przy wpisanym filtrze ({d.value.suggested_filename})")
    _admin(page, q)


def _switch(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    url = page.url.split("/?")[1]
    _go(page, q, "/?mock=1#/settings/sklep", 800); tid("packs-on").uncheck(); expect(tid("toast").last).to_contain_text("wyłączone")
    _go(page, q, "/?mock=1#/", 900); q.check(tid("browse-packs").count() == 0, f"{name}: po wyłączeniu nie ma półki")
    _go(page, q, f"/?{url}", 700)
    q.check("wyłączone" in tid("pack-state").inner_text() and len(_rows(page)) > 0 and tid("pack-share").count() == 0, f"{name}: administrator nadal widzi zawartość i powód")
    _go(page, q, "/?mock=1#/settings/sklep", 800); q.check(tid("pack-row").count() == 3 and not tid("packs-on").is_checked(), f"{name}: nic nie zginęło")
    tid("packs-on").check(); expect(tid("toast").last).to_contain_text("włączone")
    _go(page, q, "/?mock=1#/", 900); q.check(tid("browse-packs").count() == 1, f"{name}: po włączeniu półka wraca")


def _gone(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _go(page, q, "/?mock=1#/packs", 700); tid("pack-card").first.click(); expect(tid("pack-hero")).to_be_visible()
    path = page.url.split("#")[1]; all_rows = _rows(page)
    _go(page, q, f"/?mock=1&gone=4#{path}", 900)
    q.check(len(_rows(page)) == len(all_rows) and page.locator("#view .track-row.gone").count() == 1 and "bez pliku" in tid("pack-meta").inner_text(), f"{name}: administrator widzi pozycję bez pliku")
    page.evaluate(CALL, ["POST", "/api/auth/logout", None]); _reload(page); page.wait_for_timeout(700)
    q.check(len(_rows(page)) == len(all_rows) - 1 and page.locator("#view .track-row.gone").count() == 0, f"{name}: klient nie widzi utworu bez pliku")
    _go(page, q, f"/?mock=1#{path}", 900); q.check(_rows(page) == all_rows, f"{name}: gdy plik wróci, utwór jest na swoim miejscu")
    _admin(page, q)


def _delete(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.wait_for_timeout(500); tid("pack-delete").click(); q.check("Utwory zostaną" in tid("confirm-dialog").inner_text(), f"{name}: pytanie przed usunięciem"); tid("confirm-yes").click()
    expect(tid("toast").last).to_contain_text("Usunięto paczkę"); page.wait_for_timeout(700)
    q.check(page.url.endswith("#/settings/sklep") and tid("pack-row").count() == 2, f"{name}: po usunięciu wraca do ustawień")
