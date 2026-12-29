"""Porządki w opisach na atrapie: propozycje, zatwierdzanie po jednej i wiele naraz, cofanie, odrzucanie, filtry."""
from playwright.sync_api import expect

from qa_ending import looks
from qa_limits import ADMIN, _as, _look

CARD = "[data-testid=settings-tidy]"
ALL = 60   # tyle propozycji ma atrapa


def tidy(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1#/", 300)
    _as(page, q, ADMIN, "#/settings/biblioteka")
    q.tid(page, "settings-tidy").scroll_into_view_if_needed()
    expect(q.tid(page, "tidy-row")).to_have_count(50)
    for step in (_list, _one, _many, _skip, _filter):
        step(page, q, name)
    ctx.close()


def _toast(page, text):
    expect(page.locator(".toast").last).to_contain_text(text)
    page.locator("#toasts").evaluate("e => e.replaceChildren()")


def _left(page, q):
    return int(q.tid(page, "tidy-kind-all").locator(".quality-n").inner_text())


def _focused(page):
    return page.evaluate("document.activeElement.dataset.testid")


def _list(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    row = tid("tidy-row").first
    q.check(_left(page, q) == ALL and f"Do przejrzenia: {ALL} utw" in tid("tidy-count").inner_text(), f"{name}: liczba propozycji na zakładce i w opisie")
    q.check("Nieznany wykonawca" in q.tid(row, "tidy-old").inner_text() and "Nieznany" not in q.tid(row, "tidy-new").inner_text(), f"{name}: wiersz mówi, co jest i co będzie")
    boxes = tid("tidy-box")
    on = [boxes.nth(i).is_checked() for i in range(50)]
    q.check(on == [q.tid(tid("tidy-row").nth(i), "tidy-doubt").count() == 0 for i in range(50)] and any(on), f"{name}: z góry zaznaczone są tylko pewne")
    _look(page, q, name, "propozycje", "tidy-1", CARD)
    looks(page, q, name, "tidy-1-lista", CARD)
    tid("tidy-more").click()
    expect(tid("tidy-row")).to_have_count(ALL); expect(tid("tidy-more")).to_be_hidden()
    q.check(tid("tidy-doubt").count() > 0, f"{name}: niepewne mają oznaczenie „Do sprawdzenia”")


def _one(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("tidy-box").nth(3).uncheck()
    kept = q.tid(tid("tidy-row").nth(3), "tidy-new").inner_text()
    tid("tidy-fix").nth(1).click()
    expect(tid("tidy-row")).to_have_count(ALL - 1)
    _toast(page, "Poprawiono opis: 1 utwór")
    page.wait_for_function("document.activeElement?.dataset.testid === 'tidy-fix'")
    q.check(q.tid(tid("tidy-row").nth(2), "tidy-new").inner_text() == kept and not tid("tidy-box").nth(2).is_checked(), f"{name}: ręcznie odznaczona propozycja zostaje odznaczona")
    expect(tid("tidy-last")).to_contain_text("1 utwór")


def _many(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    n = page.locator("[data-testid=tidy-box]:checked").count()
    expect(tid("tidy-approve")).to_have_text(f"Popraw zaznaczone ({n})")
    tid("tidy-approve").click()
    expect(tid("tidy-row")).to_have_count(ALL - 1 - n)
    _toast(page, f"Poprawiono opis: {n}")
    page.wait_for_function("document.activeElement?.dataset.testid === 'tidy-count'")
    q.check(_left(page, q) == ALL - 1 - n and tid("tidy-approve").is_disabled(), f"{name}: poprawiono {n}, zostały niezaznaczone, a przycisk czeka na wybór")
    expect(tid("tidy-last")).to_contain_text(str(n))
    _look(page, q, name, "po zatwierdzeniu", "tidy-2", CARD)
    looks(page, q, name, "tidy-2-cofnij", CARD)
    tid("tidy-undo").click()
    _toast(page, "Przywrócono poprzednie opisy")
    expect(tid("tidy-last")).to_contain_text("1 utwór")
    q.check(_left(page, q) == ALL - 1, f"{name}: „Cofnij” przywraca wszystkie, a potem można cofnąć wcześniejszą zmianę")
    tid("tidy-undo").click()
    _toast(page, "Przywrócono poprzednie opisy")
    expect(tid("tidy-last")).to_be_hidden()


def _skip(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("tidy-skip").first.click()
    _toast(page, "Odrzucono propozycje: 1")
    expect(tid("tidy-skipped")).to_contain_text("Odrzucone propozycje: 1")
    q.check(_left(page, q) == ALL - 1, f"{name}: odrzucona znika z listy")
    tid("tidy-unskip").click()
    expect(tid("tidy-skipped")).to_be_hidden()
    q.check(_left(page, q) == ALL, f"{name}: odrzucone można znowu pokazać")


def _filter(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("tidy-kind-leftover").click()
    expect(tid("tidy-kind-leftover")).to_have_attribute("aria-pressed", "true")
    expect(tid("tidy-old").first).to_contain_text("Official MV")
    q.check(all("Official MV" in x for x in tid("tidy-old").all_inner_texts()) and tid("tidy-row").count() == int(tid("tidy-kind-leftover").locator(".quality-n").inner_text()), f"{name}: filtr pokazuje tylko wybrany rodzaj")
    if not tid("tidy-all").is_checked():
        tid("tidy-all").check()
    tid("tidy-approve").click()
    expect(tid("tidy-row")).to_have_count(0)
    expect(tid("tidy-count")).to_have_text("Nie ma podejrzanych opisów.")
    expect(tid("tidy-approve")).to_be_hidden()
    _look(page, q, name, "pusta lista", "tidy-3", CARD)
