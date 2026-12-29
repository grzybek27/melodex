"""Rozmowy z obsługą i wiadomości do klientów na atrapie: klient, administrator, dzwonek, wyłączniki."""
from playwright.sync_api import expect

from qa_limits import ADMIN, OLA, _as
from qa_requests import CALL
from qa_theme import CONTRAST

EVIL = "Plik się nie pobiera <img src=x onerror=alert(1)>\nPróbowałam dwa razy."
SET, MY = "#/settings/wiadomosci", "#/me/wiadomosci"


def messages(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    page.on("dialog", lambda d: (q.check(False, "HTML z wiadomości wykonał skrypt"), d.dismiss()))
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    for step in (_guest, _write, _track, _answer, _read, _again, _compose, _bell, _withdraw, _group, _bell_off, _off, _contrast):
        step(page, q, name)
    ctx.close()


def _look(page, q, name, what, shot, root):
    page.wait_for_function("() => document.getAnimations().every((a) => a.playState !== 'running' || a.effect.getComputedTiming().iterations === Infinity)")
    page.locator("#toasts").evaluate("e => e.replaceChildren()")
    page.locator(root).scroll_into_view_if_needed()
    for w in ((390, 320) if name == "telefon" else (1440,)):
        page.set_viewport_size({"width": w, "height": 844 if name == "telefon" else 900}); page.wait_for_timeout(250)
        q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}, {w}px: {what}: bez przewijania w bok, kontrolki mają nazwy {q.unnamed(page)[:3]}")
        out = page.evaluate("""root => { const b = document.querySelector(root).getBoundingClientRect(); return [...document.querySelectorAll(`${root} :is(button, input, select, textarea, a, p, li)`)]
            .filter(e => e.getClientRects().length && e.getBoundingClientRect().right > b.right + 1).map(e => e.dataset.testid || e.textContent.slice(0, 20)); }""", root)
        q.check(not out, f"{name}, {w}px: {what}: nic nie wystaje {out[:4]}")
        if name == "telefon":
            small = page.evaluate("""root => [...document.querySelectorAll(`${root} :is(button, select, input, textarea, a.btn, a.tab, a.chat-open, a.track-report)`)].filter(e => e.getClientRects().length && !e.closest('.track-actions'))
                .map(e => (e.type === 'checkbox' && e.closest('label')) || e).filter(e => e.getBoundingClientRect().height < 43.5).map(e => e.dataset.testid || e.className)""", root)
            q.check(not small, f"telefon, {w}px: {what}: cele dotyku ≥ 44 px {small[:4]}")
        page.screenshot(path=q.OUT / f"wiadomosci-{name}-{shot}-{w}.png")
    if name == "telefon":
        page.set_viewport_size({"width": 390, "height": 844})


def _toast(page, text):
    expect(page.locator(".toast").last).to_contain_text(text)


def _guest(page, q, name):
    q.go(page, "/?mock=1#/t/5", 600)
    q.check(q.tid(page, "track-report").count() == 0 and q.tid(page, "foot-support").count() == 0, f"{name}: gość nie ma wiadomości")


def _write(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, OLA, "#/me/konto")
    expect(tid("foot-support")).to_have_attribute("href", "#/me/wiadomosci/nowa")
    tid("support-card-open").click(); expect(tid("me-tab-wiadomosci")).to_have_attribute("aria-current", "page")
    _look(page, q, name, "pusto", "1-pusto", "#view")
    tid("support-new").click(); tid("support-send").click()
    q.check(tid("support-subject-error").inner_text() == "Wpisz temat." and tid("support-text-error").inner_text() == "Wpisz wiadomość.", f"{name}: bez tematu i treści nie wyśle")
    tid("support-subject").fill("Pobieranie"); tid("support-text").fill(EVIL)
    _look(page, q, name, "nowa", "2-nowa", "#view")
    tid("support-send").click(); expect(tid("chat-status")).to_have_text("Czeka na odpowiedź"); _toast(page, "pod dzwonkiem")
    q.check(EVIL in tid("chat-message").inner_text() and page.locator("#view img[src=x]").count() == 0, f"{name}: treść jako tekst")
    page.go_back(); page.wait_for_timeout(500)
    q.check(tid("support-form").count() == 0, f"{name}: „Wstecz” nie wraca do wysłanego formularza")


def _track(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/t/5", 700); title = tid("product-title").inner_text()
    _look(page, q, name, "link przy utworze", "3-utwor", ".product-hero")
    tid("mistake-open").click(); tid("track-report").click(); expect(tid("mistake-dialog")).to_have_count(0); expect(tid("chat-track")).to_contain_text(title)
    q.check(tid("support-subject").input_value() == "Problem z utworem", f"{name}: temat już wpisany")
    tid("support-text").fill("Trzeszczy na początku."); tid("support-send").click(); expect(tid("chat-message")).to_have_count(1)
    q.check(tid("chat-track").locator("a").get_attribute("href") == "#/t/5", f"{name}: rozmowa pamięta utwór")


def _answer(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, "#/settings")
    expect(tid("todo-support")).to_contain_text("2 rozmowy z klientami czekają"); q.tid(tid("todo-support"), "todo-open").click()
    expect(tid("support-thread")).to_have_count(2); expect(tid("support-count")).to_contain_text("czeka na odpowiedź: 2")
    _look(page, q, name, "lista rozmów", "4-lista", "[data-testid=settings-support]")
    row = tid("support-thread").filter(has_text="Pobieranie"); q.tid(row, "support-read").click(); expect(tid("support-dialog")).to_be_visible()
    q.check(page.evaluate("document.activeElement.dataset.testid") == "support-answer" and EVIL in tid("support-dialog").inner_text(), f"{name}: okno rozmowy, pisanie od razu")
    tid("support-answer-send").click(); expect(tid("support-answer-error")).to_have_text("Wpisz odpowiedź.")
    tid("support-answer").fill("Poprawione. Spróbuj teraz.\nDaj znać, czy działa.")
    _look(page, q, name, "odpowiadanie", "5-odpowiedz", "[data-testid=support-dialog]")
    tid("support-answer-send").click(); expect(tid("support-dialog")).to_have_count(0); expect(tid("support-waiting")).to_have_count(1)
    q.tid(tid("support-thread").filter(has_text="Problem z utworem"), "support-read").click()
    tid("support-answer").fill("Dziękujemy, wymienimy plik."); tid("support-end").check(); tid("support-answer-send").click(); _toast(page, "zamknięto")
    expect(tid("support-thread")).to_have_count(1); tid("support-closed").click(); expect(tid("support-thread")).to_contain_text("Problem z utworem")
    q.tid(tid("support-thread"), "support-read").click(); tid("support-flip").click(); expect(tid("support-flip")).to_have_text("Zamknij rozmowę"); tid("support-flip").click(); expect(tid("support-flip")).to_have_text("Otwórz ponownie")
    page.keyboard.press("Escape"); expect(tid("support-thread")).to_have_count(1)


def _read(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, OLA, "#/me/listy")
    expect(tid("news-wiadomosci")).to_have_text("2"); q.check(not tid("nav-news").is_visible(), f"{name}: nowość liczy dzwonek, nie menu")
    _look(page, q, name, "zakładki", "6-zakladki", ".tabs")
    tid("bell-open").click(); item = tid("bell-item").filter(has_text="Pobieranie"); expect(item).to_contain_text("Odpowiedź od obsługi")
    _look(page, q, name, "dzwonek", "7-dzwonek", "[data-testid=bell-menu]")
    item.click(); expect(tid("chat-message")).to_have_count(2); expect(tid("news-wiadomosci")).to_have_count(0)
    expect(tid("chat-status")).to_have_text("Obsługa odpisała")
    _look(page, q, name, "rozmowa", "8-rozmowa", "#view")
    page.locator("[data-testid=chat-back]").click(); expect(tid("support-news")).to_have_count(1)
    _look(page, q, name, "lista klienta", "9-lista", "#view")


def _again(page, q, name):
    """Zamkniętą rozmowę otwiera dopisana wiadomość, a odpowiedź dociera do otwartej strony i nie kasuje zaczętego tekstu."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("support-open").filter(has_text="Problem").click(); expect(tid("chat-closed")).to_be_visible()
    tid("support-text").fill("Jeszcze jedno pytanie."); tid("support-send").click(); expect(tid("chat-message")).to_have_count(3)
    expect(tid("chat-status")).to_have_text("Czeka na odpowiedź"); q.check(not tid("chat-closed").is_visible(), f"{name}: rozmowa znów otwarta")
    thread = page.url.split("/")[-1]
    tid("support-text").fill("Zaczęty tekst")
    page.evaluate(CALL, ADMIN); page.evaluate(CALL, ["POST", f"/api/settings/support/threads/{thread}", {"text": "Już sprawdzamy.", "close": False}]); page.evaluate(CALL, OLA)
    page.evaluate("async () => { const { session } = await import(new URL('session.js', document.querySelector('script[type=module]').src).href); await session.syncNews(); }")
    expect(tid("chat-message")).to_have_count(4)
    q.check(tid("support-text").input_value() == "Zaczęty tekst", f"{name}: nowa odpowiedź nie kasuje pisanego tekstu")
    q.go(page, f"/?mock=1{MY}/999", 500); q.check("Nie ma tej rozmowy" in page.locator("#view").inner_text(), f"{name}: nieznana rozmowa ma wyjaśnienie")


def _compose(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, SET)
    expect(tid("broadcast-count")).to_have_text("Trafi do 1 osoby.")  # Marek ma konto zablokowane
    tid("broadcast-link").fill("javascript:alert(1)"); tid("broadcast-send").click()
    q.check("Wpisz tytuł" in tid("broadcast-title-error").inner_text() and "#/" in tid("broadcast-link-error").inner_text(), f"{name}: tytuł jest potrzebny, a zły link odrzucony")
    tid("broadcast-title").fill("Sto nowych utworów"); tid("broadcast-text").fill("Dodaliśmy piosenki na sylwestra.\nMiłej zabawy!"); tid("broadcast-link").fill("#/packs")
    _look(page, q, name, "pisanie do klientów", "10-pisanie", "[data-testid=broadcast-form]")
    tid("broadcast-send").click(); expect(tid("confirm-dialog")).to_contain_text("Wysłać do 1 osoby?")
    q.check(tid("broadcast-row").count() == 0, f"{name}: przed potwierdzeniem nic nie wychodzi")
    _look(page, q, name, "potwierdzenie", "11-potwierdzenie", "[data-testid=confirm-dialog]")
    tid("confirm-yes").click(); expect(tid("broadcast-row")).to_contain_text("Wszyscy klienci, wysłano do 1 osoby")
    q.check(tid("broadcast-title").input_value() == "", f"{name}: formularz pusty po wysłaniu")
    _look(page, q, name, "wysłane", "12-wyslane", "[data-testid=broadcasts-sent]")


def _bell(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, OLA, "#/artists")
    tid("bell-open").click(); item = tid("bell-item").filter(has_text="Sto nowych"); expect(item).to_be_visible()
    item.focus(); page.keyboard.press("Enter"); expect(tid("shop-message")).to_contain_text("Miłej zabawy!")
    _look(page, q, name, "wiadomość od sklepu", "13-wiadomosc", "[data-testid=shop-message]")
    page.keyboard.press("Escape"); q.check(page.evaluate("document.activeElement.dataset.testid") == "bell-open", f"{name}: po zamknięciu fokus na dzwonku")
    tid("bell-open").click(); page.wait_for_timeout(400); tid("bell-item").filter(has_text="Sto nowych").click(); tid("shop-message-link").click(); page.wait_for_timeout(400)
    q.check(page.url.endswith("#/packs") and tid("shop-message").count() == 0, f"{name}: link prowadzi w miejsce w sklepie")


def _withdraw(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, SET)
    tid("broadcast-withdraw").click(); tid("confirm-yes").click(); expect(tid("broadcast-state")).to_have_text("Cofnięta"); expect(tid("broadcast-withdraw")).to_have_count(0)
    _as(page, q, OLA, "#/artists"); tid("bell-open").click(); expect(tid("bell-row").first).to_be_visible(); page.wait_for_timeout(400)
    q.check("Sto nowych" not in tid("bell-list").inner_text(), f"{name}: cofnięta wiadomość znika spod dzwonka"); page.keyboard.press("Escape")


def _group(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, "#/settings/uzytkownicy")
    tid("group-add").click(); tid("group-name").fill("DJ-e"); tid("group-save").click(); expect(tid("group-row")).to_have_count(1)
    q.cat(page, "wiadomosci"); tid("broadcast-group").select_option(label="Grupa: DJ-e"); expect(tid("broadcast-count")).to_contain_text("Nie ma tu nikogo")
    tid("broadcast-title").fill("Próba"); tid("broadcast-text").fill("Tekst"); tid("broadcast-send").click()
    expect(tid("broadcast-form-error")).to_contain_text("Nie ma do kogo"); q.check(tid("confirm-dialog").count() == 0, f"{name}: do pustej grupy nie da się wysłać")


def _bell_off(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.check(not tid("broadcast-bell-off").is_visible(), f"{name}: przy włączonym dzwonku bez ostrzeżenia")
    q.cat(page, "konto"); tid("inbox-on").uncheck(); expect(tid("inbox-on")).to_be_enabled()
    q.cat(page, "wiadomosci"); expect(tid("broadcast-bell-off")).to_be_visible(); expect(tid("support-bell-off")).to_contain_text("zakładce „Wiadomości”")
    q.check(tid("broadcast-send").is_disabled(), f"{name}: bez dzwonka nie da się wysłać")
    _look(page, q, name, "dzwonek wyłączony", "14-bez-dzwonka", "[data-testid=settings-broadcast]")
    q.tid(tid("support-thread").filter(has_text="Pobieranie"), "support-read").click(); tid("support-answer").fill("Bez dzwonka."); tid("support-answer-send").click(); _toast(page, "Wysłano")
    _as(page, q, OLA, "#/artists"); expect(tid("nav-news")).to_contain_text("5 nowości")
    q.go(page, f"/?mock=1{MY}", 500); expect(tid("support-news")).to_have_count(1); tid("support-open").filter(has_text="Pobieranie").click(); expect(tid("chat")).to_contain_text("Bez dzwonka.")
    expect(tid("nav-news")).to_contain_text("4 nowości"); q.check(True, f"{name}: odpowiedź bez dzwonka widać w menu i w rozmowie")
    _as(page, q, ADMIN, SET); tid("broadcast-bell-off-open").click(); page.wait_for_function("() => document.activeElement.dataset.testid === 'inbox-on'")
    tid("inbox-on").check(); expect(tid("inbox-on")).to_be_enabled(); q.cat(page, "wiadomosci"); expect(tid("broadcast-bell-off")).to_be_hidden()


# Odpowiedzi na pytania zadane tuż przed kliknięciem przychodzą, gdy zmiana dopiero się zapisuje.
LATE = """async (id) => { const box = document.querySelector(`[data-testid="${id}"]`);
  for (let i = 0; i < 12; i++) window.dispatchEvent(new Event('melodex:inbox'));
  box.click(); const want = box.checked;
  while (box.disabled) await new Promise((ok) => setTimeout(ok, 5));
  return box.checked === want; }"""


def _off(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    for box in ("support-on", "broadcast-on"):
        q.check(page.evaluate(LATE, box), f"{name}: {box}: spóźniona odpowiedź serwera nie cofa włącznika"); expect(tid(box)).to_be_enabled(); _toast(page, "Wyłączono")
    q.check(not tid("broadcast-form").is_visible(), f"{name}: po wyłączeniu nie ma formularza")
    q.tid(tid("support-thread").first, "support-read").click(); expect(tid("support-off-note")).to_be_visible(); q.check(not tid("support-answer").is_visible(), f"{name}: wyłączone: rozmowę widać, ale nie da się odpisać"); page.keyboard.press("Escape")
    _as(page, q, OLA, "#/me/konto")
    q.check(tid("me-tab-wiadomosci").count() == 0 and tid("support-card").count() == 0 and tid("foot-support").count() == 0, f"{name}: klient nie widzi wiadomości")
    _as(page, q, ADMIN, SET); tid("support-on").check(); _toast(page, "Włączono")
    n = tid("support-thread").count(); q.tid(tid("support-thread").first, "support-delete").click(); tid("confirm-yes").click(); expect(tid("support-thread")).to_have_count(n - 1)


def _contrast(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, OLA, MY); tid("support-open").first.click(); expect(tid("chat")).to_be_visible()
    for theme, contrast in (("light", None), ("dark", None), ("light", "high"), ("dark", "high")):
        page.evaluate("([t, c]) => { const d = document.documentElement.dataset; d.theme = t; if (c) d.contrast = c; else delete d.contrast; }", [theme, contrast]); page.wait_for_timeout(300)
        got = page.evaluate(CONTRAST, contrast == "high")
        q.check(got["n"] > 3 and not got["bad"], f"{name}: rozmowa, {theme} {contrast or ''}: kontrast {got['bad'][:3]}")
        page.screenshot(path=q.OUT / f"wiadomosci-{name}-motyw-{theme}-{contrast or 'zwykly'}.png")
