"""Pierwsze kroki na atrapie: pierwsze uruchomienie, przejście każdego kroku, pomijanie, ukrywanie, koniec listy i sklep sprzed tej funkcji."""
import re

from playwright.sync_api import expect

from qa_ending import looks
from qa_limits import ADMIN, SMTP, _as, _look
from qa_requests import CALL

CARD, PAGE = "[data-testid=settings-first-steps]", "#/settings/pulpit"
TARGETS = {"music": "add-folder", "brand": "brand-name", "mail": "mail-host", "access": "defaults-full"}
FOCUS = "document.activeElement.dataset.testid"


def first_steps(browser, q, mobile=False):
    name = "telefon" if mobile else "komputer"
    for start, steps in (("&setup=1&empty=1", (_first_run, _links, _skip, _hide)), ("&setup=1", (_first_run, _finish)), ("", (_before, _broken))):
        ctx = q.new_ctx(browser, mobile)
        page = ctx.new_page(); q.attach(page)
        for step in steps:
            step(page, q, name, start)
        ctx.close()


def _open(page, q, start):
    q.go(page, f"/?mock=1{start}{PAGE}", 100); page.reload(wait_until="networkidle")
    expect(q.tid(page, "dash-tiles")).to_be_visible()


def _states(page):
    return page.locator(f"{CARD} li").evaluate_all("(els) => els.map((e) => `${e.dataset.testid.slice(5)} ${e.classList[0]}`)")


def _first_run(page, q, name, start):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, f"/?mock=1{start}#/artists", 100)
    for field, value in (("name", "Anna"), ("email", "anna@example.com"), ("password", "haslo-1"), ("repeat", "haslo-1")):
        tid(f"setup-{field}").fill(value)
    tid("setup-submit").click(); expect(tid("settings-first-steps")).to_be_visible()
    done = 0 if "empty" in start else 1
    q.check(page.url.endswith(PAGE) and tid("settings-cat-pulpit").get_attribute("aria-current") == "page", f"{name}: po założeniu pierwszego konta otwiera się Pulpit")
    expect(tid("steps-count")).to_have_text(f"{done} z 4 kroków za Tobą")
    q.check(_states(page) == [f"music {'done' if done else 'todo'}", "brand todo", "mail todo", "access todo"], f"{name}: kroki po kolei {_states(page)}")
    q.check(tid("todo-mail").count() == 0 and tid("first-steps-on").is_checked(), f"{name}: poczta nie jest drugi raz wśród spraw, włącznik włączony")
    top = page.evaluate("[...document.querySelectorAll('[data-testid=settings-panel-pulpit] > *')].map((e) => e.dataset.testid)")
    q.check(top == ["settings-first-steps", "settings-dashboard"], f"{name}: lista na górze Pulpitu {top}")
    if done:
        expect(tid("step-music")).to_contain_text("W sklepie:")
        return
    page.locator(".toast").first.wait_for(state="detached", timeout=15000)
    page.screenshot(path=q.OUT / f"first-{name}-1-pulpit.png")
    _look(page, q, name, "pierwsze kroki", "first-2-lista", CARD)


def _links(page, q, name, start):
    wrong = []
    for step, target in TARGETS.items():
        _open(page, q, start)
        q.tid(q.tid(page, f"step-{step}"), "step-open").press("Enter")
        try:
            page.wait_for_function(f"t => {FOCUS} === t", arg=target, timeout=6000)
        except Exception:  # noqa: BLE001
            wrong.append(f"{step} → {page.evaluate('document.activeElement.outerHTML.slice(0, 80)')}")
    q.check(not wrong, f"{name}: „Ustaw” prowadzi klawiaturą do właściwego pola {wrong}")


def _skip(page, q, name, start):
    _open(page, q, start)
    tid = lambda t: q.tid(page, t)  # noqa: E731
    step = lambda s, t: q.tid(tid(f"step-{s}"), t)  # noqa: E731
    q.check(step("music", "step-open").evaluate("e => e.classList.contains('primary')") and page.locator(f"{CARD} .btn.primary").count() == 1, f"{name}: wyróżniony tylko najbliższy krok")
    step("music", "step-skip").press("Enter"); expect(tid("step-music")).to_contain_text("Pominięte")
    q.check(page.evaluate(FOCUS) == "step-restore" and step("brand", "step-open").evaluate("e => e.classList.contains('primary')"), f"{name}: po „Pomiń” fokus na „Przywróć”, wyróżniony następny krok")
    expect(tid("steps-count")).to_have_text("1 z 4 kroków za Tobą")
    step("music", "step-restore").press("Enter"); expect(step("music", "step-skip")).to_be_visible()
    q.check(page.evaluate(FOCUS) == "step-open", f"{name}: po „Przywróć” fokus zostaje w kroku")
    for s in TARGETS:
        step(s, "step-keep" if s == "access" else "step-skip").click()
        if s != "access":
            expect(step(s, "step-restore")).to_be_visible()
        if s == "mail":
            looks(page, q, name, "first-3-pominiete", CARD)
    expect(tid("settings-first-steps")).to_be_hidden()
    q.check(page.evaluate("document.activeElement.textContent") == "Do zrobienia" and not tid("first-steps-on").is_checked(), f"{name}: po ostatnim kroku lista znika, a fokus trafia na sprawy")
    expect(tid("todo-mail")).to_be_visible()
    page.locator(".toast-action").filter(has_text="Cofnij").click(); expect(tid("settings-first-steps")).to_be_visible()
    q.check(_states(page) == ["music skipped", "brand skipped", "mail skipped", "access todo"], f"{name}: „Cofnij” przywraca listę sprzed ostatniego kliknięcia {_states(page)}")


def _hide(page, q, name, start):
    _open(page, q, start)
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("steps-hide").click(); expect(tid("settings-first-steps")).to_be_hidden(); expect(tid("todo-mail")).to_be_visible()
    q.check(not tid("first-steps-on").is_checked(), f"{name}: ukryta lista = wyłączony włącznik")
    _open(page, q, start); expect(tid("settings-first-steps")).to_be_hidden()
    q.go(page, f"/?mock=1{start}#/settings/konto", 400)
    tid("settings-search").fill("pierwsze kroki"); page.keyboard.press("Enter")
    page.wait_for_function(f"{FOCUS} === 'first-steps-on'"); page.keyboard.press("Space")
    expect(tid("settings-first-steps")).to_be_visible(); expect(tid("todo-mail")).to_have_count(0)
    q.check(_states(page) == [f"{s} todo" for s in TARGETS] and page.evaluate(FOCUS) == "first-steps-on", f"{name}: wyszukiwarka → włącznik → cała lista, także pominięte {_states(page)}")


def _finish(page, q, name, start):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.tid(tid("step-brand"), "step-open").click(); expect(tid("brand-name")).to_be_focused()
    tid("brand-name").fill("Muzyka u Ani"); tid("brand-save").click(); expect(page.locator(".toast").last).to_be_visible()
    q.cat(page, "pulpit"); expect(tid("step-brand")).to_have_class(re.compile("done"))
    page.evaluate(CALL, ["PUT", "/api/settings/mail", SMTP])
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))"); expect(tid("step-mail")).to_have_class(re.compile("done"))
    expect(tid("steps-count")).to_have_text("3 z 4 kroków za Tobą")
    page.wait_for_timeout(400)
    page.locator(CARD).screenshot(path=q.OUT / f"first-{name}-4-prawie.png")
    q.tid(tid("step-access"), "step-keep").click(); expect(tid("settings-first-steps")).to_be_hidden()
    expect(page.locator(".toast").last).to_contain_text("Pierwsze kroki za Tobą")
    page.screenshot(path=q.OUT / f"first-{name}-5-koniec.png")
    page.locator(".toast-action").filter(has_text="Cofnij").click(); expect(tid("step-access")).to_have_class(re.compile("todo"))
    q.tid(tid("step-access"), "step-open").click(); expect(tid("defaults-full")).to_be_focused()
    tid("defaults-save").click(); expect(page.locator(".toast").last).to_contain_text("Zapisano")
    q.cat(page, "pulpit"); expect(tid("settings-first-steps")).to_be_hidden()
    expect(tid("dash-tiles")).to_be_visible(); expect(tid("first-steps-on")).not_to_be_checked()
    page.evaluate(CALL, ["DELETE", "/api/settings/mail"]); _open(page, q, start)
    q.check(not tid("settings-first-steps").is_visible() and tid("todo-mail").count() == 1, f"{name}: wyłączenie poczty nie przywraca skończonej listy")
    page.evaluate(CALL, ["PUT", "/api/settings/mail", SMTP]); _open(page, q, start)
    tid("first-steps-on").click(); expect(page.locator(".toast").last).to_contain_text("Wszystko jest już ustawione")
    q.check(not tid("first-steps-on").is_checked() and not tid("settings-first-steps").is_visible(), f"{name}: gdy nie ma czego pokazać, włącznik wraca")


def _before(page, q, name, start):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/", 100)
    _as(page, q, ADMIN, PAGE); expect(tid("dash-tiles")).to_be_visible()
    q.check(not tid("settings-first-steps").is_visible() and not tid("first-steps-on").is_checked() and tid("todo-mail").count() == 1, f"{name}: w sklepie, który już działał, listy nie ma")
    tid("first-steps-on").scroll_into_view_if_needed(); page.screenshot(path=q.OUT / f"first-{name}-6-wlacznik.png")
    tid("first-steps-on").click(); expect(tid("settings-first-steps")).to_be_visible()
    q.check(_states(page)[0] == "music done", f"{name}: po włączeniu lista zna stan sklepu {_states(page)}")
    if name == "telefon":
        box = page.locator(".steps-toggle").bounding_box()
        q.check(box["height"] >= 44, f"telefon: włącznik ma {box['height']:.0f} px")


def _broken(page, q, name, start):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    noise = len(q.bad_responses), len(q.console_errors)
    q.go(page, f"/?mock=1&fail=first-steps{PAGE}", 100); page.reload(wait_until="networkidle")
    expect(tid("dash-count")).to_contain_text("pierwsze kroki")
    q.check(tid("dash-tiles").is_visible() and tid("first-steps-on").is_disabled() and not tid("settings-first-steps").is_visible(), f"{name}: awaria tej części nie psuje Pulpitu")
    del q.bad_responses[noise[0]:], q.console_errors[noise[1]:]
