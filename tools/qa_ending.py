"""Kończące się dostępy na atrapie: lista, okres, zaznaczanie, podgląd i wynik przedłużenia, grupy, Pulpit i dzwonek klienta."""
from playwright.sync_api import expect

from qa_limits import ADMIN, OLA, _as, _day, _look
from qa_requests import CALL

CARD = "[data-testid=settings-ending]"


def ending(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    q.go(page, "/?mock=1&users=30#/", 300)
    for step in (_seed, _list, _extend, _date, _group, _reminder, _bell):
        step(page, q, name)
    ctx.close()


def _settings(page, q):
    q.go(page, "/?mock=1#/settings/uzytkownicy", 100); page.reload(wait_until="networkidle")
    expect(q.tid(page, "ending-list").locator("h3").first).to_be_visible()


def _seed(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _as(page, q, ADMIN, "#/settings/uzytkownicy")
    expect(tid("ending-soon-empty")).to_contain_text("W ciągu 14 dni nikomu"); expect(tid("ending-ended-empty")).to_be_visible()
    page.evaluate(CALL, ["POST", "/api/settings/groups", {"name": "Radio lokalne", "can_download": True, "access_until": _day(6)[0]}])
    # Terminu, który minął, serwer nie przyjmie, więc wpisuje go wprost do atrapy.
    page.evaluate("""([ola, ended, soon, late]) => { const key = Object.keys(sessionStorage).find((k) => (sessionStorage[k] || '').includes('"users":')); const db = JSON.parse(sessionStorage[key]);
        const set = (id, until) => Object.assign(db.users.find((u) => u.id === id), { can_download: true, access_until: until });
        set(2, ola); set(1001, ended); set(1002, late); for (let i = 3; i <= 9; i++) set(1000 + i, soon); for (let i = 11; i <= 15; i++) set(1000 + i, soon);
        Object.assign(db.users.find((u) => u.id === 1016), { group_id: db.groups[0].id, can_download: true, access_until: db.groups[0].access_until }); set(1010, soon);
        db.users.find((u) => u.id === 1007).name = 'Bardzo długa nazwa konta jednego klienta'; sessionStorage[key] = JSON.stringify(db); }""",
                  [_day(3)[0], _day(-2)[0], _day(9)[0], _day(25)[0]])
    _settings(page, q)


def looks(page, q, name, shot, root):
    """Zrzuty w jasnym motywie i w dużym kontraście oraz pilnowanie, że wiersze mieszczą się w karcie."""
    for theme, high in (("light", False), ("dark", True)):
        page.evaluate("([t, h]) => { const d = document.documentElement.dataset; d.theme = t; if (h) d.contrast = 'high'; else delete d.contrast; }", [theme, high]); page.wait_for_timeout(250)
        page.locator(root).screenshot(path=q.OUT / f"{shot}-{name}-{'kontrast' if high else 'jasny'}.png")
    page.evaluate("() => { const d = document.documentElement.dataset; d.theme = 'dark'; delete d.contrast; }")
    wide = page.evaluate("root => { const b = document.querySelector(root).getBoundingClientRect(); return [...document.querySelectorAll(`${root} li`)].filter((e) => e.getBoundingClientRect().right > b.right - 8).length; }", root)
    q.check(not wide, f"{name}: wiersze mieszczą się w karcie")


def _rows(page):
    return page.locator(f"{CARD} [data-testid=ending-row]")


def _list(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    text = tid("ending-list").inner_text()
    q.check("Kończą się: 14" in text and "Skończyły się: 1" in text and "Osoba 10\n" not in text, f"{name}: lista bez zablokowanych {text[:90]!r}")
    expect(_rows(page)).to_have_count(11)
    first = _rows(page).first
    expect(first).to_contain_text("ola@example.com"); expect(first).to_contain_text(f"do {_day(3)[1]}"); expect(first).to_contain_text("jeszcze 3 dni")
    expect(_rows(page).last).to_contain_text("minął 2 dni temu"); expect(_rows(page).nth(1)).to_contain_text("Termin z grupy „Radio lokalne”")
    tid("ending-soon-more").click(); expect(_rows(page)).to_have_count(15)
    q.check(page.evaluate("document.activeElement.dataset.testid") == "ending-pick", f"{name}: po „Pokaż więcej” fokus na pierwszej nowej osobie")
    tid("ending-days-7").click(); expect(_rows(page)).to_have_count(3)
    tid("ending-days-30").click(); expect(tid("ending-list")).to_contain_text("Kończą się: 15")
    tid("ending-days-14").click(); expect(tid("ending-list")).to_contain_text("Kończą się: 14")
    first.locator("label").click(); expect(tid("ending-picked")).to_have_text("Zaznaczono: 1 osoba")
    q.check(tid("ending-soon-all").evaluate("e => e.indeterminate && !e.checked"), f"{name}: część zaznaczona widoczna na „Zaznacz wszystkie”")
    tid("ending-soon-all").check(); expect(tid("ending-picked")).to_have_text("Zaznaczono: 14 osób")
    _look(page, q, name, "kończące się dostępy", "ending-1-lista", CARD)
    if name == "telefon":
        page.set_viewport_size({"width": 320, "height": 844})
    looks(page, q, name, "ending", CARD)
    if name == "telefon":
        page.set_viewport_size({"width": 390, "height": 844})
    tid("ending-clear").click(); expect(tid("ending-bulk")).to_be_hidden()
    q.check(page.evaluate("document.activeElement.dataset.testid") == "ending-list", f"{name}: po odznaczeniu fokus na liście")


def _pick(page, *names):
    for n in names:
        page.locator(f"{CARD} [data-testid=ending-row]", has_text=n).locator("input").check()


def _extend(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _pick(page, "ola@", "osoba1@", "osoba16@")
    tid("ending-extend").focus(); page.keyboard.press("Enter")
    expect(tid("ending-dialog")).to_be_visible(); expect(tid("ending-by")).to_be_focused()
    rows = tid("ending-plan-row"); expect(rows).to_have_count(3)
    said = tid("ending-plan").inner_text()
    q.check(_day(33)[1] in said and _day(30)[1] in said and "Termin ustala grupa „Radio lokalne”" in said, f"{name}: od końca, od dzisiaj i grupa bez zmian {said!r}")
    expect(tid("ending-yes")).to_have_text("Przedłuż: 2 osoby"); expect(tid("ending-summary")).to_contain_text("Zmieni się: 2 osoby, bez zmian: 1")
    _look(page, q, name, "podgląd przedłużenia", "ending-2-podglad", "[data-testid=ending-dialog]")
    looks(page, q, name, "ending-okno", "[data-testid=ending-dialog]")
    tid("ending-no").click()
    expect(_rows(page).first).to_contain_text(_day(3)[1]); expect(tid("ending-picked")).to_have_text("Zaznaczono: 3 osoby")
    tid("ending-extend").click(); expect(rows).to_have_count(3); tid("ending-yes").click()
    expect(tid("ending-summary")).to_contain_text("Gotowe. Przedłużono dostęp: 2 osoby, bez zmian: 1"); expect(tid("ending-no")).to_be_focused()
    _look(page, q, name, "wynik przedłużenia", "ending-3-wynik", "[data-testid=ending-dialog]")
    page.keyboard.press("Escape")
    expect(tid("ending-list")).not_to_contain_text("ola@"); expect(tid("ending-list")).to_contain_text("nikomu nie skończył się dostęp")
    expect(tid("users-log")).to_contain_text(f"Dano pełny dostęp do {_day(33)[1]}: Ola")


def _date(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _pick(page, "osoba3@"); tid("ending-extend").click()
    tid("ending-by").select_option("date"); expect(tid("ending-until")).to_be_visible(); expect(tid("ending-yes")).to_be_disabled()
    tid("ending-until").fill(_day(-1)[0]); expect(tid("ending-until-error")).to_contain_text("już minął")
    tid("ending-until").fill(_day(2)[0]); expect(tid("ending-plan")).to_contain_text("Dostęp trwa już do"); expect(tid("ending-yes")).to_be_disabled()
    tid("ending-until").fill(_day(60)[0]); expect(tid("ending-plan")).to_contain_text(_day(60)[1]); expect(tid("ending-yes")).to_be_enabled()
    tid("ending-by").select_option("forever"); expect(tid("ending-until")).to_be_hidden(); expect(tid("ending-plan")).to_contain_text("bez końca")
    tid("ending-yes").click(); expect(tid("ending-summary")).to_contain_text("Gotowe"); tid("ending-no").click()
    expect(tid("ending-list")).not_to_contain_text("osoba3@")


def _group(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _pick(page, "osoba16@"); tid("ending-extend").click()
    expect(tid("ending-summary")).to_contain_text("nikomu nic się nie zmieni"); expect(tid("ending-yes")).to_be_disabled()
    tid("ending-leave").check(); expect(tid("ending-plan")).to_contain_text("poza grupą „Radio lokalne”")
    _look(page, q, name, "osoba z grupy", "ending-4-grupa", "[data-testid=ending-dialog]")
    tid("ending-yes").click(); expect(tid("ending-summary")).to_contain_text("1 osoba"); tid("ending-no").click()
    expect(tid("ending-list")).not_to_contain_text("osoba16@")
    expect(tid("users-log")).to_contain_text("Wypisano z grupy: Osoba 16")


def _reminder(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    until = "() => new Date(Date.now() + 864e5 * 5).toLocaleDateString('sv-SE')"
    page.evaluate(CALL, ["PATCH", "/api/users/1004", {"can_download": True, "access_until": page.evaluate(until)}])
    q.go(page, "/?mock=1#/settings", 200); page.reload(wait_until="networkidle")
    expect(tid("todo-ending")).to_contain_text("1 osobie pełny dostęp kończy się w ciągu 7 dni")
    q.tid(tid("todo-ending"), "todo-open").click(); expect(tid("ending-list")).to_be_focused()
    tid("ending-reminder").uncheck(); expect(page.locator(".toast").last).to_contain_text("wyłączone"); expect(tid("ending-reminder")).to_be_enabled()
    q.go(page, "/?mock=1#/settings", 200); page.reload(wait_until="networkidle"); expect(tid("dash-tiles")).to_be_visible()
    q.check(tid("todo-ending").count() == 0, f"{name}: wyłączone przypomnienie znika z Pulpitu")


def _bell(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate(CALL, ["PATCH", "/api/users/2", {"can_download": True, "access_until": _day(2)[0]}])
    ends = """async () => { const { mockFetch } = await import(new URL('mock.js', document.querySelector('script[type=module]').src).href);
        return (await (await mockFetch('/api/me/inbox')).json()).items.filter((i) => i.kind === 'access').map((i) => i.data.until); }"""
    _as(page, q, OLA, "#/")
    before = page.evaluate(ends)
    _as(page, q, ADMIN, "#/settings/uzytkownicy")
    _pick(page, "ola@"); tid("ending-extend").click(); tid("ending-by").select_option("1y"); expect(tid("ending-yes")).to_be_enabled(); tid("ending-yes").click()
    expect(tid("ending-summary")).to_contain_text("Gotowe")
    _as(page, q, OLA, "#/")
    q.check(before == [_day(2)[0]] and page.evaluate(ends) == [], f"{name}: wpis pod dzwonkiem klienta znika po przedłużeniu {before}")
