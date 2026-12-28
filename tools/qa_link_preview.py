"""Podgląd linku na atrapie: adres z przycisku „Udostępnij”, karta w ustawieniach, wyłącznik i adres, którego nie widać z internetu.
Samą stronę /u/… oddaje serwer, więc sprawdza ją test_link_preview.py."""
import re

from playwright.sync_api import expect

from qa_ending import looks
from qa_limits import ADMIN, _as, _look

CARD, PAGE = "[data-testid=settings-link-preview]", "#/settings/sklep"
FOCUS = "document.activeElement.dataset.testid"


def link_preview(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    for step in (_guest, _card, _off, _address, _empty, _broken):
        step(page, q, name)
    ctx.close()


def _open(page, q, extra=""):
    q.go(page, f"/?mock=1{extra}{PAGE}", 100); page.reload(wait_until="networkidle")
    expect(q.tid(page, "settings-link-preview")).to_be_visible()


def _shared(page, q):
    """Adres z okna z linkiem i to, co dostaje systemowe okno udostępniania."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate("Object.defineProperty(navigator, 'share', { value: undefined, configurable: true })")
    tid("share-track").click()
    copied = tid("track-link-url").input_value()
    tid("track-link-copy").click(); expect(tid("track-link-copy")).to_have_text("Skopiowano")
    page.keyboard.press("Escape"); expect(tid("share-track-dialog")).to_have_count(0)
    page.evaluate("Object.defineProperty(navigator, 'share', { value: async (d) => { window.__shared = d; }, configurable: true })")
    tid("share-track").click()
    return copied, page.evaluate("window.__shared")


def _guest(page, q, name):
    q.go(page, "/?mock=1#/t/5", 700)
    copied, sent = _shared(page, q)
    title = q.tid(page, "product-page").locator("h1").inner_text()
    q.check(copied == sent["url"] == f"{q.URL}/u/5" and title in sent["title"], f"{name}: „Udostępnij” daje gościowi adres z podglądem {copied}")


def _card(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, PAGE)
    look = tid("link-preview-look"); expect(look).to_be_visible()
    order = page.evaluate("[...document.querySelectorAll('[data-testid=settings-panel-sklep] > *')].map((e) => e.dataset.testid)")
    q.check(order.index("settings-link-preview") == order.index("settings-notice") + 1, f"{name}: karta zaraz po „Ogłoszeniu”")
    expect(look).to_contain_text("Melodex: posłuchaj fragmentu tego utworu."); expect(look).to_contain_text(re.compile(rf"{re.escape(q.URL)}/u/\d+$"))
    q.check(tid("link-preview-on").is_checked() and look.locator("img").evaluate("(e) => e.complete && e.naturalWidth > 0"), f"{name}: domyślnie włączony, w przykładzie jest okładka")
    expect(tid("link-preview-when")).to_contain_text("gdy sklep jest dostępny z internetu")
    _look(page, q, name, "podgląd linku", "link-1-karta", CARD)
    looks(page, q, name, "link-2-karta", CARD)


def _off(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    look = tid("link-preview-look")
    tid("link-preview-on").focus(); page.keyboard.press("Space")
    expect(page.locator(".toast").last).to_contain_text("Zapisano"); expect(look.locator("img")).to_have_count(0)
    expect(look).to_have_text(re.compile(rf"^{re.escape(q.URL)}/#/t/\d+$"))
    q.check(page.evaluate(FOCUS) == "link-preview-on" and tid("link-preview-when").count() == 0, f"{name}: po wyłączeniu w przykładzie zostaje sam adres, a fokus na włączniku")
    page.locator(CARD).screenshot(path=q.OUT / f"link-{name}-3-wylaczony.png")
    page.evaluate("location.hash = '#/t/5'"); expect(tid("share-track")).to_be_visible()
    copied, sent = _shared(page, q)
    q.check(copied == sent["url"] == f"{q.URL}/?mock=1#/t/5", f"{name}: „Udostępnij” od razu daje zwykły adres {copied}")
    q.go(page, "/?mock=1#/settings/konto", 400)
    tid("settings-search").fill("messenger"); page.keyboard.press("Enter")
    page.wait_for_function(f"{FOCUS} === 'link-preview-on'"); page.keyboard.press("Space")
    expect(look.locator("img")).to_be_visible(); expect(tid("link-preview-on")).to_be_checked()
    q.check(page.evaluate(FOCUS) == "link-preview-on", f"{name}: wyszukiwarka prowadzi do włącznika, a podgląd wraca")


def _address(page, q, name):
    """Serwer zna inny adres niż ten w przeglądarce albo tylko taki z domowej sieci: ten sam lub inny, gdy pośrednik nie podaje nazwy strony."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    when = tid("link-preview-when")
    _open(page, q, "&site=https://muzyka.example.com"); expect(when).to_contain_text("ze sklepu otwartego pod adresem muzyka.example.com")
    expect(tid("link-preview-look")).to_contain_text(re.compile(r"https://muzyka\.example\.com/u/\d+$"))
    q.check(page.url.split("/")[2] in when.inner_text(), f"{name}: mówi, że teraz otwarty jest inny adres niż ten do wysyłania")
    page.locator(CARD).screenshot(path=q.OUT / f"link-{name}-6-inny.png")
    _open(page, q, f"&site={q.URL}"); expect(when).to_contain_text("działa tylko w Twojej sieci")
    q.check(tid("link-preview-mail").count() == 0, f"{name}: ostrzeżenie o adresie z domowej sieci")
    page.locator(CARD).screenshot(path=q.OUT / f"link-{name}-4-dom.png")
    _open(page, q, "&site=http://192.168.1.50:8080"); expect(when).to_contain_text("tylko pod adresem 192.168.1.50:8080")
    page.locator(CARD).screenshot(path=q.OUT / f"link-{name}-5-serwer.png")
    q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: ostrzeżenie bez przewijania w bok")
    tid("link-preview-mail").click(); expect(tid("mail-host")).to_be_focused()
    q.check(page.url.endswith("#/settings/konto"), f"{name}: przycisk prowadzi do ustawień poczty")


def _empty(page, q, name):
    _open(page, q, "&empty=1"); expect(q.tid(page, "link-preview-empty")).to_be_visible()
    q.check(q.tid(page, "link-preview-on").is_enabled() and q.tid(page, "link-preview-look").count() == 0, f"{name}: bez utworów nie ma przykładu, ale włącznik działa")


def _broken(page, q, name):
    noise = len(q.bad_responses), len(q.console_errors)
    _open(page, q, "&fail=link-preview"); expect(page.locator(f"{CARD} .field-error")).to_be_visible(); expect(q.tid(page, "notice-text")).to_be_visible()
    q.check(q.tid(page, "link-preview-on").is_disabled() and page.locator(".toast").count() == 0, f"{name}: awaria tej karty nie rusza pozostałych")
    del q.bad_responses[noise[0]:], q.console_errors[noise[1]:]
