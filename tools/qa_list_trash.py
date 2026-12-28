"""Kosz na usunięte listy na atrapie: pytanie przed usunięciem, „Cofnij”, przywracanie, limity, opróżnianie i włącznik."""
from playwright.sync_api import expect

from qa_live_lists import ADMIN, ASK, OLA, SMALL, _as
from qa_requests import CALL
from qa_theme import CONTRAST

LOOK = "([theme, high]) => { const d = document.documentElement.dataset; d.theme = theme; if (high) d.contrast = 'high'; else delete d.contrast; }"
FOCUS = "document.activeElement.getAttribute('aria-label') || document.activeElement.textContent"
# Osoba `id` współtworzy `n` obcych list, czyli ma ich komplet; 0 je usuwa.
CROWD = """([id, n]) => { const k = 'melodex-mock-accounts', db = JSON.parse(sessionStorage.getItem(k));
    db.lists = db.lists.filter((l) => l.id < 5000).concat(Array.from({ length: n }, (_, i) => ({ id: 5000 + i, owner: 3, name: `Obca ${i}`, description: '', updated_at: '2026-01-01T00:00:00Z', items: [], members: [id] })));
    sessionStorage.setItem(k, JSON.stringify(db)); }"""
# Kosz Oli z `n` listami, każda następna usunięta dzień wcześniej, po miesiącu od nowa.
FILL = """(n) => { const k = 'melodex-mock-accounts', db = JSON.parse(sessionStorage.getItem(k));
    db.trash = Array.from({ length: n }, (_, i) => ({ id: 9000 + i, owner: 2, track_count: i, deleted_at: new Date(Date.now() - (i % 30) * 864e5 - 36e5).toISOString(), comments: [],
      list: { id: 7000 + i, owner: 2, name: `Lista ${i + 1}`, description: '', updated_at: '2026-01-01T00:00:00Z', items: [] } }));
    sessionStorage.setItem(k, JSON.stringify(db)); }"""


def list_trash(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 400)
    _as(page, OLA)
    for step in (_undo, _whole, _trash, _keyboard, _limits, _gone, _clear, _many, _switch):
        step(page, q, name)
    ctx.close()


def _api(page, method, path, body=None):
    return page.evaluate(ASK, [method, path, body])["body"]


def _tools(page, q):
    return lambda t: q.tid(page, t)


def _look(page, q, name, shot, widths=False, touch="", themes=False):
    page.mouse.move(1, 1); page.wait_for_timeout(400)
    for theme, high in (("light", False), ("light", True), ("dark", True), ("dark", False)) if themes else (("dark", False),):
        page.evaluate(LOOK, [theme, high]); page.wait_for_timeout(250)
        page.screenshot(path=q.OUT / f"kosz-{name}-{shot}{'' if theme == 'dark' else '-jasny'}{'-kontrast' if high else ''}.png")
        got = page.evaluate(CONTRAST, high)
        q.check(got["n"] > 3 and not got["bad"], f"{name}: {shot}: {theme}{' duży kontrast' if high else ''}: {got['n']} tekstów czytelnych {got['bad'][:4]}")
    q.check(not q.unnamed(page), f"{name}: {shot}: kontrolki mają nazwy {q.unnamed(page)[:3]}")
    size = page.viewport_size
    for w in ((390, 320) if name == "telefon" else (1440, 800)) if widths else (size["width"],):
        page.set_viewport_size({"width": w, "height": size["height"]}); page.wait_for_timeout(200)
        q.check(q.overflow(page) <= 1, f"{name}: {shot}: {w}px bez przewijania w bok")
        if w in (320, 800):
            page.screenshot(path=q.OUT / f"kosz-{name}-{shot}-{w}.png")
    page.set_viewport_size(size)
    if touch and name == "telefon":
        small = page.evaluate(SMALL, touch)
        q.check(not small, f"telefon: {shot}: pola dotyku co najmniej 44 px {small[:4]}")


def _question(page, q, text):
    """Otwiera listę, wybiera „Usuń listę” i zwraca treść pytania."""
    tid = _tools(page, q)
    q.go(page, "/?mock=1#/me/listy", 500); tid("list-card").filter(has_text=text).click(); expect(tid("list-hero")).to_be_visible(); page.wait_for_timeout(300)
    tid("list-delete").click(); expect(tid("confirm-dialog")).to_be_visible()
    return tid("confirm-dialog").locator("p").first.inner_text()


def _yes(page, q):
    q.tid(page, "confirm-yes").click(); expect(q.tid(page, "confirm-dialog")).to_have_count(0); page.wait_for_timeout(600)


def _names(page, q):
    return q.tid(page, "trash-list").locator("b").all_inner_texts()


def _undo(page, q, name):
    tid = _tools(page, q)
    q.go(page, "/?mock=1#/me/listy", 600)
    q.check(tid("list-card").count() == 2 and tid("trash-link").count() == 0, f"{name}: przy pustym koszu „Listy” o nim nie mówią")
    said = _question(page, q, "Na imprezę")
    q.check("trafi do kosza. Przez 30 dni można ją przywrócić" in said and "współtwórc" not in said, f"{name}: pytanie mówi o koszu i o 30 dniach")
    _look(page, q, name, "pytanie")
    page.keyboard.press("Escape")
    q.check(page.evaluate(FOCUS) == "Usuń listę", f"{name}: po rezygnacji fokus wraca na „Usuń listę”")
    tid("list-delete").click(); _yes(page, q); expect(tid("trash-link")).to_be_visible()
    q.check(tid("me-listy").is_visible() and tid("list-card").count() == 1 and tid("trash-link").inner_text().strip() == "Usunięte listy (1)", f"{name}: lista znika, a przy listach pojawia się wejście do kosza")
    q.check("Lista „Na imprezę” jest w koszu" in tid("toast").last.inner_text(), f"{name}: komunikat mówi, gdzie jest lista")
    page.screenshot(path=q.OUT / f"kosz-{name}-po-usunieciu.png")
    page.get_by_role("button", name="Cofnij").last.click()
    expect(tid("list-card")).to_have_count(2); page.wait_for_timeout(400)
    q.check("Na imprezę" in page.evaluate(FOCUS) and tid("trash-link").count() == 0 and "Przywrócono listę „Na imprezę”" in tid("toast").last.inner_text(), f"{name}: „Cofnij” przywraca listę, a fokus jest na niej")
    _question(page, q, "Na imprezę"); _yes(page, q)
    page.evaluate("location.hash = '#/artists'"); page.wait_for_timeout(500)
    page.get_by_role("button", name="Cofnij").last.click(); page.wait_for_timeout(400)
    q.check(page.url.endswith("#/artists"), f"{name}: „Cofnij” na innej stronie nigdzie nie przenosi")
    page.get_by_role("button", name="Otwórz").last.click(); expect(tid("list-hero")).to_contain_text("Na imprezę")
    q.check(page.url.endswith("#/list/10") and page.locator('[data-testid="track-row"]').count() == 5, f"{name}: „Otwórz” prowadzi do listy, pod tym samym adresem i z kompletem utworów")


def _whole(page, q, name):
    """Lista ze współtwórczynią, linkiem, notatką i komentarzem wraca cała."""
    tid = _tools(page, q)
    invite, link = _api(page, "POST", "/api/lists/10/share/invite")["invite_token"], _api(page, "PATCH", "/api/lists/10/share", {"visibility": "public"})["share_token"]
    _api(page, "PATCH", "/api/lists/10/items/12", {"note": "wejście po czterech", "semitones": -2})
    page.evaluate(CALL, ["POST", "/api/auth/login", ADMIN]); _api(page, "POST", f"/api/invites/{invite}"); _api(page, "POST", f"/api/shared/{link}/comments", {"text": "Gramy w sobotę"})
    _as(page, OLA)
    state = lambda: [_api(page, "GET", p) for p in ("/api/lists/10", "/api/lists/10/share", f"/api/shared/{link}", f"/api/shared/{link}/comments")]  # noqa: E731
    before = state()
    q.check(before[1]["members"] and before[3]["total"] == 1 and before[0]["items"][1]["semitones"] == -2, f"{name}: lista wspólna, z notatką, linkiem i komentarzem")
    said = _question(page, q, "Na imprezę")
    q.check("trafi do kosza i zniknie też u współtwórców: Anna." in said, f"{name}: pytanie wymienia współtwórców")
    _look(page, q, name, "pytanie-wspolna")
    _yes(page, q)
    q.check(page.evaluate(ASK, ["GET", f"/api/shared/{link}", None])["status"] == 404, f"{name}: link do usuniętej listy nie działa")
    tid("trash-link").click(); expect(tid("trash-list")).to_have_count(1)
    q.check("Wspólna" in tid("trash-list").inner_text(), f"{name}: w koszu widać, że lista była wspólna")
    tid("trash-restore").click(); expect(tid("empty-state")).to_be_visible(); page.wait_for_timeout(400)
    q.check(state() == before, f"{name}: wraca wszystko: kolejność, notatki, współtwórcy, link i komentarze")
    q.check(page.evaluate(FOCUS) == "Usunięte listy" and "Kosz jest pusty" in tid("empty-state").inner_text(), f"{name}: po ostatniej liście fokus jest na nagłówku, a kosz mówi, że jest pusty")
    _look(page, q, name, "pusty")
    q.go(page, "/?mock=1#/t/1", 600); page.locator('[data-testid="add-to-list"]:visible').first.click()
    q.check(tid("list-pick").filter(has_text="Na imprezę").count() == 1, f"{name}: przywrócona lista jest od razu w menu „Dodaj do listy”")
    page.keyboard.press("Escape")


def _trash(page, q, name):
    tid = _tools(page, q)
    _api(page, "POST", "/api/live-lists", {"name": "Najnowsze taneczne na długie letnie wieczory w ogrodzie u znajomych", "rule": {"q": "", "category": None, "sort": "new", "limit": 25}})
    for text in ("Do śpiewania", "Na imprezę", "Najnowsze taneczne"):
        _question(page, q, text); _yes(page, q)
    q.check(tid("list-card").count() == 0 and tid("trash-link").inner_text().strip() == "Usunięte listy (3)", f"{name}: wejście do kosza jest także wtedy, gdy nie ma już żadnej listy")
    _look(page, q, name, "listy", True, ".actions .btn")
    q.check(tid("toast").count() == 1, f"{name}: po kilku usunięciach zostaje jeden komunikat")
    tid("trash-link").click(); expect(tid("trash-list")).to_have_count(3); page.wait_for_timeout(400)
    q.check(tid("toast").count() == 0, f"{name}: w koszu komunikat z „Cofnij” nie zasłania list")
    rows = tid("trash-list").all_inner_texts()
    q.check([n[:12] for n in _names(page, q)] == ["Najnowsze ta", "Na imprezę", "Do śpiewania"] and "Sama się uzupełnia" in rows[0] and "Wspólna" in rows[1], f"{name}: ostatnio usunięte są pierwsze, z oznaczeniami")
    q.check("25 utworów" in rows[0] and "usunięta przed chwilą" in rows[0] and "zniknie za 30 dni" in rows[0], f"{name}: widać liczbę utworów, kiedy lista została usunięta i ile dni zostało {rows[0]!r}")
    q.check(tid("me-tab-listy").get_attribute("aria-current") == "page" and "przez 30 dni" in tid("me-kosz").inner_text(), f"{name}: kosz należy do zakładki „Listy” i mówi o terminie")
    _look(page, q, name, "kosz", True, '[data-testid="me-kosz"] .btn', themes=True)
    tid("trash-back").click(); expect(tid("me-listy")).to_be_visible(); page.go_back(); expect(tid("trash-list")).to_have_count(3)


def _keyboard(page, q, name):
    tid = _tools(page, q)
    tid("trash-restore").first.focus(); page.keyboard.press("Enter"); expect(tid("trash-list")).to_have_count(2); page.wait_for_timeout(300)
    q.check(page.evaluate(FOCUS) == "Przywróć: Na imprezę", f"{name}: po przywróceniu fokus przechodzi na następną listę {page.evaluate(FOCUS)!r}")
    tid("trash-purge").last.focus(); page.keyboard.press("Enter"); expect(tid("confirm-dialog")).to_be_visible()
    q.check("Listy „Do śpiewania” nie da się potem przywrócić" in tid("confirm-dialog").inner_text(), f"{name}: usunięcie na stałe wymaga potwierdzenia")
    _look(page, q, name, "na-stale")
    page.keyboard.press("Tab"); page.keyboard.press("Enter"); expect(tid("trash-list")).to_have_count(1); page.wait_for_timeout(400)
    q.check(page.evaluate(FOCUS) == "Przywróć: Na imprezę" and "Usunięto na stałe" in tid("toast").last.inner_text(), f"{name}: usunięta na stałe, fokus zostaje w koszu {page.evaluate(FOCUS)!r}")


def _limits(page, q, name):
    tid = _tools(page, q)
    _question(page, q, "Najnowsze taneczne"); _yes(page, q)
    page.evaluate(CALL, ["POST", "/api/auth/login", ADMIN]); _api(page, "PUT", "/api/settings/live-lists", {"limit": 1}); page.evaluate(CALL, ["POST", "/api/auth/login", OLA])
    second = _api(page, "POST", "/api/live-lists", {"name": "Druga taka", "rule": {"q": "", "category": None, "sort": "popular", "limit": 25}})
    q.go(page, "/?mock=1#/me/kosz", 500); tid("trash-restore").first.click(); expect(tid("trash-error").first).to_be_visible()
    q.check("to 1 na konto. Usuń jedną z nich albo zamień ją" in tid("trash-error").first.inner_text() and tid("trash-list").count() == 2, f"{name}: przy limicie lista zostaje w koszu, a obok jest napisane, co zrobić")
    q.check(page.evaluate(FOCUS).startswith("Przywróć: Najnowsze"), f"{name}: po odmowie fokus zostaje na przycisku")
    _look(page, q, name, "limit", True, '[data-testid="me-kosz"] .btn')
    _api(page, "DELETE", f"/api/lists/{second['id']}?promised=true"); tid("trash-restore").first.click(); expect(tid("trash-list")).to_have_count(1)

    page.evaluate(CROWD, [1, 200]); page.reload(wait_until="networkidle"); page.wait_for_timeout(500)
    tid("trash-restore").last.click(); expect(tid("confirm-dialog")).to_be_visible()
    q.check("Anna współtworzy już 200 list" in tid("confirm-dialog").inner_text() and "bez tej osoby" in tid("confirm-dialog").inner_text(), f"{name}: gdy współtwórczyni ma komplet list, strona pyta, czy przywrócić bez niej")
    _look(page, q, name, "bez-osoby")
    _yes(page, q)
    q.check(_api(page, "GET", "/api/lists/10/share")["members"] == [] and len(_api(page, "GET", "/api/lists/10")["items"]) == 5, f"{name}: lista wraca bez niej, z kompletem utworów")
    page.evaluate(CROWD, [1, 0]); page.reload(wait_until="networkidle"); page.wait_for_timeout(500)


def _gone(page, q, name):
    tid = _tools(page, q)
    _question(page, q, "Na imprezę"); _yes(page, q)
    q.go(page, "/?mock=1#/me/kosz", 500); expect(tid("trash-list")).to_have_count(2)
    n = _api(page, "GET", "/api/me/deleted-lists")["items"][0]["id"]
    _api(page, "POST", f"/api/me/deleted-lists/{n}/restore", {})  # w innej karcie
    tid("trash-restore").first.click(); expect(tid("trash-list")).to_have_count(1)
    q.check("nie ma już w koszu" in tid("toast").last.inner_text(), f"{name}: lista przywrócona w innej karcie: komunikat i aktualny kosz")


def _clear(page, q, name):
    tid = _tools(page, q)
    _question(page, q, "Na imprezę"); _yes(page, q)
    q.go(page, "/?mock=1#/me/kosz", 500)
    tid("trash-clear").click()
    q.check("Wszystkie listy z kosza (2) znikną na stałe" in tid("confirm-dialog").inner_text(), f"{name}: opróżnienie kosza wymaga potwierdzenia")
    page.keyboard.press("Escape"); q.check(tid("trash-list").count() == 2, f"{name}: rezygnacja niczego nie usuwa")
    tid("trash-clear").click(); _yes(page, q)
    q.check(tid("trash-list").count() == 0 and not tid("trash-clear").is_visible() and page.evaluate(FOCUS) == "Usunięte listy", f"{name}: kosz jest pusty, fokus na nagłówku")
    page.locator('[data-testid="empty-state"] .btn').click(); expect(tid("me-listy")).to_be_visible()
    q.check(tid("trash-link").count() == 0, f"{name}: „Listy” nie mówią już o koszu")


def _many(page, q, name):
    tid = _tools(page, q)
    page.evaluate(FILL, 170); page.reload(wait_until="networkidle"); q.go(page, "/?mock=1#/me/kosz", 600)
    q.check("prawie pełny" in tid("trash-full").inner_text() and tid("trash-list").count() == 170, f"{name}: prawie pełny kosz uprzedza, że najstarsze listy mogą zniknąć wcześniej")
    q.check("1 utwór · usunięta wczoraj · zniknie za 29 dni" in tid("trash-list").nth(1).inner_text() and "zniknie za 1 dzień" in tid("trash-list").nth(29).inner_text(), f"{name}: opisy są odmienione {tid('trash-list').nth(29).inner_text()!r}")
    _look(page, q, name, "pelny")
    tid("trash-clear").click(); _yes(page, q); expect(tid("empty-state")).to_be_visible()


def _switch(page, q, name):
    tid = _tools(page, q)
    for text in ("Od osiemdziesiątych", "Popowe przeboje"):
        _api(page, "POST", "/api/lists", {"name": text})
    _question(page, q, "Od osiemdziesiątych"); _yes(page, q)
    _as(page, ADMIN)
    q.go(page, "/?mock=1#/settings/klienci", 900); expect(tid("list-trash-on")).to_be_enabled()
    tid("settings-list-trash").scroll_into_view_if_needed()
    q.check(tid("list-trash-on").is_checked() and "dalej przywrócić" in tid("settings-list-trash").inner_text(), f"{name}: kosz jest domyślnie włączony, a karta mówi, co zrobi wyłączenie")
    _look(page, q, name, "ustawienia", True)
    tid("list-trash-on").uncheck(); expect(tid("list-trash-on")).to_be_enabled()
    q.check(page.evaluate("document.activeElement.dataset.testid") == "list-trash-on", f"{name}: po zapisie fokus zostaje na przełączniku")
    _as(page, OLA)
    said = _question(page, q, "Popowe przeboje")
    q.check("zniknie na stałe. Nie da się jej przywrócić" in said and "kosz" not in said, f"{name}: bez kosza pytanie mówi, że lista zniknie na stałe")
    _look(page, q, name, "pytanie-bez-kosza")
    _yes(page, q)
    q.check("Usunięto listę „Popowe przeboje”" in tid("toast").last.inner_text() and page.get_by_role("button", name="Cofnij").count() == 0, f"{name}: bez kosza nie ma „Cofnij”")
    tid("trash-link").click(); expect(tid("trash-off")).to_be_visible()
    q.check(_names(page, q) == ["Od osiemdziesiątych"], f"{name}: wyłączenie niczego nie usunęło z kosza")
    _look(page, q, name, "kosz-wylaczony", True)
    tid("trash-restore").click(); expect(tid("empty-state")).to_contain_text("od razu na stałe")

    # Administrator wyłącza kosz, gdy strona klienta jest już otwarta: obietnica z pytania nie może być złamana.
    put = lambda on: (page.evaluate(CALL, ["POST", "/api/auth/login", ADMIN]), _api(page, "PUT", "/api/settings/list-trash", {"on": on}), page.evaluate(CALL, ["POST", "/api/auth/login", OLA]))  # noqa: E731
    put(True); page.reload(wait_until="networkidle"); page.wait_for_timeout(500)
    said = _question(page, q, "Od osiemdziesiątych"); put(False); tid("confirm-yes").click(); expect(tid("confirm-error")).to_be_visible()
    q.check("trafi do kosza" in said and "Nic nie usunięto" in tid("confirm-error").inner_text(), f"{name}: kosz wyłączony w międzyczasie: lista zostaje, okno mówi dlaczego")
    _look(page, q, name, "zmiana-w-trakcie")
    page.keyboard.press("Escape"); tid("list-delete").click(); expect(tid("confirm-dialog")).to_be_visible()
    q.check("zniknie na stałe. Nie da się" in tid("confirm-dialog").inner_text(), f"{name}: następne pytanie jest już prawdziwe")
