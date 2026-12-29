"""Utwory tylko dla grup na atrapie: wybór grup w oknie „Widoczność”, znaki, karta w Ustawieniach, usunięcie grupy i to, co widzi członek grupy oraz reszta."""
from playwright.sync_api import expect

from qa_visibility import DIALOG, _both, _call, _focus, _set, _toast

SONG, OTHER = 8, 9


def track_groups(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1", 400)
    q.mock_as(page, "admin")

    q.go(page, f"/?mock=1#/t/{SONG}", 500)
    tid("visibility-open").click(); tid("visibility-picker").wait_for(state="attached")
    q.check(not tid("visibility-picker").is_visible(), f"{name}: przy widocznym utworze okno nie pokazuje grup")
    tid("visibility-groups").check()
    expect(tid("visibility-no-groups")).to_contain_text("Nie masz jeszcze żadnej grupy")
    tid("visibility-save").click(); expect(tid("visibility-groups-error")).to_have_text("Najpierw dodaj grupę.")
    q.check(True, f"{name}: bez grup okno mówi, gdzie je dodać, i niczego nie zapisuje")
    page.keyboard.press("Escape")

    ids = {}
    for label in ("DJ-e", "Stali klienci z bardzo długą nazwą grupy"):
        ids[label] = _call(page, "POST", "/api/settings/groups", {"name": label, "can_download": True})["items"][-1]["id"]
    dj, regular = ids.values()
    tid("visibility-open").click(); tid("visibility-groups").check()
    boxes = tid("visibility-group"); expect(boxes).to_have_count(2)
    tid("visibility-save").click(); expect(tid("visibility-groups-error")).to_have_text("Zaznacz przynajmniej jedną grupę.")
    q.check(_focus(page) == "visibility-group", f"{name}: zapis bez zaznaczonej grupy zatrzymuje się i wskazuje pierwszą")
    boxes.first.check(); expect(tid("visibility-groups-error")).to_have_text("")
    _both(page, q, name, "okno z grupami", "tg-1-okno", DIALOG)
    tid("visibility-save").click(); _toast(page, "Tylko dla grup: 1 utwór")
    expect(tid("groups-note")).to_have_text("Tylko dla: „DJ-e”. Pozostali słuchacze go nie widzą.")
    _both(page, q, name, "strona utworu dla grupy", "tg-2-strona", "[data-testid=groups-note]")
    title = tid("product-title").inner_text()
    tid("visibility-open").click(); expect(boxes.first).to_be_checked()
    q.check(tid("visibility-groups").is_checked() and not boxes.nth(1).is_checked(), f"{name}: okno pamięta wybrane grupy")

    tid("visibility-premiere").check()
    q.check(not tid("visibility-picker").is_visible() and tid("visibility-day").is_visible(), f"{name}: premiera jest domyślnie dla wszystkich")
    tid("visibility-limited").check(); expect(tid("visibility-picker")).to_be_visible()
    boxes.nth(1).check()
    _both(page, q, name, "premiera dla grup", "tg-3-premiera", DIALOG)
    tid("visibility-save").click(); _toast(page, "Zaplanowano premierę: 1 utwór")
    expect(tid("hidden-note")).to_contain_text("a potem tylko: „DJ-e”, „Stali klienci")
    _set_groups(page, [SONG], [dj]); _set_groups(page, [OTHER], [dj, regular]); _set(page, [3], "hidden")

    q.go(page, f"/?mock=1#/?q={title}", 700)
    card = tid("product-card").filter(has_text=title).first
    expect(q.tid(card, "groups-badge")).to_have_text("Tylko: DJ-e")
    q.check(q.overflow(page) <= 1, f"{name}: znak grupy na kaflu nie rozpycha strony")

    q.go(page, "/?mock=1#/settings/biblioteka", 700)
    count, rows, only = tid("visibility-count"), q.tid(tid("settings-visibility"), "track-row"), tid("visibility-group-filter")
    expect(count).to_have_text("Ukryte: 1 utwór. Tylko dla grup: 2 utwory.")
    expect(rows).to_have_count(3)
    count.scroll_into_view_if_needed(); page.evaluate("document.querySelector('[data-testid=settings-visibility]').scrollIntoView()")
    _both(page, q, name, "karta w Ustawieniach", "tg-4-karta", "[data-testid=settings-visibility]")
    q.tid(tid("settings-visibility"), "select-start").click(); tid("select-all").click()
    only.select_option(str(regular)); expect(rows).to_have_count(1)
    expect(count).to_have_text("Tylko dla grup: 1 utwór."); expect(tid("select-bar")).to_have_count(0)
    q.check(True, f"{name}: filtr pokazuje utwory jednej grupy i kończy zaznaczanie")
    q.tid(rows.first, "visibility-show").click()
    expect(only).to_have_value(""); expect(count).to_have_text("Ukryte: 1 utwór. Tylko dla grup: 1 utwór.")
    page.locator(".toast", has_text="Widoczny dla wszystkich").locator("button").click()
    _toast(page, "Znów tylko dla grup"); expect(count).to_have_text("Ukryte: 1 utwór. Tylko dla grup: 2 utwory.")
    q.check({g["id"] for t in _call(page, "GET", "/api/settings/visibility?limit=20")["items"] if t["id"] == OTHER for g in t["groups"]} == {dj, regular}, f"{name}: „Cofnij” oddaje utwór tym samym grupom")

    q.go(page, "/?mock=1#/settings/uzytkownicy", 700)
    row = page.locator(f"[data-testid=group-row][data-id='{dj}']")
    expect(q.tid(row, "group-tracks")).to_have_text("Utwory tylko dla niej: 2 utwory")
    user = next(u for u in _call(page, "GET", "/api/users?limit=50")["items"] if u["role"] != "admin" and u["email"] == "ola@example.com")
    _call(page, "PATCH", f"/api/users/{user['id']}", {"group_id": dj})
    _call(page, "POST", "/api/auth/login", {"email": "ola@example.com", "password": "haslo-ola"})
    q.go(page, f"/?mock=1#/t/{SONG}", 500)
    q.check(tid("product-title").inner_text() == title and tid("groups-note").count() == 0 and "DJ-e" not in page.locator("#view").inner_text(), f"{name}: członek grupy otwiera utwór i nie widzi żadnego znaku")
    q.mock_as(page, "admin"); _call(page, "PATCH", f"/api/users/{user['id']}", {"group_id": None})
    _call(page, "POST", "/api/auth/login", {"email": "ola@example.com", "password": "haslo-ola"})
    q.go(page, f"/?mock=1#/t/{SONG}", 500)
    expect(page.locator("#view")).to_contain_text("Nie ma takiego utworu")
    q.check(True, f"{name}: konto spoza grupy nie ma takiego utworu")

    q.mock_as(page, "admin")
    q.go(page, "/?mock=1#/settings/uzytkownicy", 700)
    q.tid(row, "group-edit").click(); tid("group-delete").click()
    expect(page.locator(".modal, [role=dialog]").last).to_contain_text("zostaną ukryte, a nie pokazane wszystkim")
    page.locator("[role=dialog]").last.get_by_role("button", name="Usuń grupę").click(); _toast(page, "Usunięto grupę")
    items = {t["id"]: t for t in _call(page, "GET", "/api/settings/visibility?limit=20")["items"]}
    q.check("hidden" in items[SONG] and "groups" not in items[SONG] and "hidden" not in items[OTHER] and [g["id"] for g in items[OTHER]["groups"]] == [regular], f"{name}: usunięcie grupy ukrywa jej utwory, zamiast pokazać je wszystkim")
    ctx.close()


def _set_groups(page, ids, groups):
    return _call(page, "POST", "/api/visibility", {"ids": ids, "state": "groups", "groups": groups})
