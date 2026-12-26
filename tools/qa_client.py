"""Nowości dla klienta na atrapie: zaznaczanie wielu utworów, półki na stronie głównej, podobne utwory i udostępnianie."""
from playwright.sync_api import expect

BIG = "/?mock=1#/c/new"


def client(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    for step in (_guest, _select, _home, _product, _mix, _path):
        step(page, q, name)
    ctx.close()


def _guest(page, q, name):
    q.go(page, BIG, 700)
    q.check(q.tid(page, "product-card").count() > 1 and q.tid(page, "select-start").count() == 0, f"{name}: gość bez konta nie widzi „Zaznacz”")
    q.go(page, "/?mock=1#/t/5", 900)
    q.go(page, "/?mock=1#/", 900)
    q.check(q.tid(page, "browse-recent").count() == 1, f"{name}: gość widzi „Ostatnio oglądane”")


def _select(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.mock_as(page, "full")
    q.go(page, BIG, 900)
    tid("select-start").click()
    expect(tid("select-bar")).to_be_visible()
    boxes = tid("select-box")
    q.check(boxes.count() == tid("product-card").count(), f"{name}: każdy kafel ma pole wyboru")
    q.check(tid("select-add").is_disabled() and tid("select-zip").is_disabled(), f"{name}: bez wyboru akcje są nieaktywne")
    boxes.nth(0).click(); boxes.nth(1).click(); boxes.nth(2).click(); boxes.nth(2).click()
    q.check("2 utwory" in tid("select-count").inner_text() and "#/c/" in page.url, f"{name}: licznik po zaznaczeniu i odznaczeniu, bez przejścia na inną stronę")
    q.check(boxes.nth(0).get_attribute("aria-checked") == "true" and boxes.nth(2).get_attribute("aria-checked") == "false", f"{name}: stan pól dla czytnika ekranu")
    page.screenshot(path=q.OUT / f"cl-{name}-1-zaznacz.png")
    size = page.viewport_size
    for w in ((390, 360, 320) if name == "telefon" else (1440, 1000, 800)):
        page.set_viewport_size({"width": w, "height": size["height"]}); page.wait_for_timeout(150)
        hit = page.evaluate("""() => { const box = (e) => { const r = document.createRange(); r.selectNodeContents(e); return r.getBoundingClientRect(); };
            const els = [...document.querySelectorAll('.select-bar .sb-count, .select-bar button')].filter((e) => e.getClientRects().length);
            const cross = els.some((a, i) => els.slice(i + 1).some((b) => { const x = box(a), y = box(b); return x.left < y.right && y.left < x.right && x.top < y.bottom && y.top < x.bottom; }));
            const bar = document.querySelector('.select-bar').getBoundingClientRect(), all = [...els, ...document.querySelectorAll('.topbar [data-testid=account-link]')];
            const out = bar.right > innerWidth || els.some((e) => e.getBoundingClientRect().right > bar.right) || all.some((e) => e.getBoundingClientRect().right > innerWidth);
            const nav = [...document.querySelectorAll('#nav a > span:nth-child(2)')].map(box), over = nav.some((r, i) => i && r.left < nav[i - 1].right && r.top === nav[i - 1].top);
            return [cross && 'nakładanie', out && 'poza ekranem', over && 'menu'].filter(Boolean).join(); }""")
        q.check(not hit and q.overflow(page) <= 1, f"{name}: {w}px: pasek, menu i konto mieszczą się i nie nachodzą {hit}")
        page.screenshot(path=q.OUT / f"cl-{name}-1-{w}.png")
    page.set_viewport_size(size)
    q.check(q.overflow(page) <= 1, f"{name}: pasek bez poziomego przewijania")
    bar = tid("select-bar").bounding_box()
    if name == "telefon":
        q.check(bar["y"] + bar["height"] <= page.locator("#nav").bounding_box()["y"], "telefon: pasek nad dolną nawigacją")
        small = page.evaluate("""() => [...document.querySelectorAll('.select-bar button')].filter(e => e.offsetParent !== null || e.getClientRects().length)
            .filter(e => { const r = e.getBoundingClientRect(); return r.height < 44 || r.width < 44; }).map(e => e.dataset.testid)""")
        q.check(not small, f"telefon: przyciski paska ≥ 44 px: {small}")
    else:
        q.check(bar["x"] >= page.locator(".main").bounding_box()["x"] and bar["x"] + bar["width"] <= 1440, "komputer: pasek mieści się w treści")

    tid("select-add").click(); expect(tid("add-dialog")).to_be_visible()
    page.keyboard.press("Escape"); expect(tid("add-dialog")).to_have_count(0)
    q.check(tid("select-bar").count() == 1, f"{name}: Esc zamyka okno, ale nie gubi zaznaczenia")
    tid("select-add").click()
    form = tid("new-list-form"); form.locator("input").fill(f"Zbiorcza {name}"); tid("list-create-add").click()
    expect(page.locator("#toasts")).to_contain_text("Dodano 2 utwory do listy")
    q.check(tid("select-bar").count() == 0 and tid("select-box").count() == 0, f"{name}: po dodaniu tryb się kończy")

    tid("select-start").click(); tid("select-all").click(); page.wait_for_timeout(500)
    every = page.evaluate("async () => (await (await import(new URL('api.js', document.querySelector('script[type=module]').src).href)).api.tracks({ category: 'new', limit: 1 })).total")
    q.check(tid("select-count").inner_text().startswith(f"Zaznaczono {every} "), f"{name}: „Zaznacz wszystkie” obejmuje całą kategorię ({every})")
    tid("select-none").click(); q.check(tid("select-count").inner_text() == "Wybierz utwory", f"{name}: „Odznacz” czyści wybór")
    page.keyboard.press("Escape"); q.check(tid("select-bar").count() == 0, f"{name}: Esc kończy zaznaczanie")
    tid("select-start").click(); boxes.nth(0).click()
    tid("category-sort").select_option("title:asc"); page.wait_for_timeout(700)
    q.check(tid("select-bar").count() == 0 and tid("select-box").count() == 0, f"{name}: zmiana sortowania kończy zaznaczanie")
    tid("select-start").click(); boxes.nth(0).click()
    with page.expect_download():
        tid("select-zip").click()
    expect(tid("select-bar")).to_have_count(0)
    q.check(True, f"{name}: pobranie zaznaczonych jako ZIP")

    q.go(page, "/?mock=1#/?q=a", 900)
    tid("select-start").click(); tid("select-box").nth(0).click()
    q.check(tid("select-count").inner_text() == "Zaznaczono 1 utwór", f"{name}: zaznaczanie w wynikach wyszukiwania")
    page.evaluate("location.hash = '#/artists'"); page.wait_for_timeout(700)
    q.check(tid("select-bar").count() == 0, f"{name}: wyjście ze strony kończy zaznaczanie")


def _home(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/", 900)
    q.check(tid("browse-recent").count() == 0, f"{name}: konto nie widzi tego, co oglądał gość")
    q.go(page, "/?mock=1#/t/7", 700); q.go(page, "/?mock=1#/t/9", 700); q.go(page, "/?mock=1#/t/7", 700)
    q.go(page, "/?mock=1#/", 1000)
    ids = tid("browse-recent").locator("[data-track-id]").evaluate_all("(els) => els.map((e) => e.dataset.trackId)")
    q.check(ids == ["7", "9"], f"{name}: ostatnio oglądane od najnowszego, bez powtórek: {ids}")
    q.check(tid("browse-foryou").count() == 1, f"{name}: półka „Dla Ciebie”")
    q.check(q.overflow(page) <= 1, f"{name}: strona główna bez poziomego przewijania")
    tid("browse-recent").scroll_into_view_if_needed(); page.wait_for_timeout(300)
    page.screenshot(path=q.OUT / f"cl-{name}-2-glowna.png")
    tid("recent-clear").click(); q.go(page, "/?mock=1#/", 900)
    q.check(tid("browse-recent").count() == 0, f"{name}: „Wyczyść” usuwa półkę na stałe")


def _product(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    # Utwór z gatunku, w którym jest co najmniej trzech wykonawców.
    tid_ = page.evaluate("""async () => { const { items } = await (await import(new URL('api.js', document.querySelector('script[type=module]').src).href)).api.tracks({ limit: 500 });
        return items.find((t) => t.genre && new Set(items.filter((x) => x.genre === t.genre).map((x) => x.main_artist)).size > 2).id; }""")
    q.go(page, f"/?mock=1&similar=0#/t/{tid_}", 1200)
    q.check(tid("sounds-like").count() == 0, f"{name}: bez analizy w Navidrome nie ma „Podobnie brzmiących”")
    me = page.evaluate("""async () => { const { api } = await import(new URL('api.js', document.querySelector('script[type=module]').src).href); const t = await api.track(location.hash.split('/').pop());
        const near = await Promise.all([...document.querySelectorAll('[data-testid=similar] [data-track-id]')].map((e) => api.track(e.dataset.trackId)));
        return { n: near.length, ok: near.every((x) => x.genre === t.genre && x.main_artist !== t.main_artist) }; }""")
    q.check(me["n"] > 1 and me["ok"], f"{name}: podobne utwory: ten sam gatunek, inni wykonawcy ({me['n']})")
    page.screenshot(path=q.OUT / f"cl-{name}-3-utwor.png")
    page.evaluate("Object.defineProperty(navigator, 'share', { value: undefined, configurable: true })")
    tid("share-track").click(); expect(tid("share-track-dialog")).to_be_visible()
    q.check(tid("track-link-url").input_value().endswith(f"#/t/{tid_}"), f"{name}: okno z linkiem do utworu")
    tid("track-link-copy").click(); expect(tid("track-link-copy")).to_have_text("Skopiowano")
    page.screenshot(path=q.OUT / f"cl-{name}-4-udostepnij.png")
    page.keyboard.press("Escape")
    q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: strona utworu bez przewijania w bok i pustych przycisków")


def _mix(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.go(page, "/?mock=1#/t/14", 1000)
    q.check(tid("sounds-like").count() == 0 and tid("similar").count() == 1, f"{name}: utwór bez analizy dostaje sekcję z gatunku")
    noise = len(q.bad_responses), len(q.console_errors)
    q.go(page, "/?mock=1#/t/13", 1000)
    q.check(tid("sounds-like").count() == 0 and page.locator(".toast").count() == 0, f"{name}: gdy Navidrome nie odpowiada, bez komunikatu")
    del q.bad_responses[noise[0]:], q.console_errors[noise[1]:]
    q.go(page, "/?mock=1#/t/5", 1000)
    q.check(tid("sounds-like").locator("[data-testid=product-card]").count() == 12 and tid("similar").count() == 0, f"{name}: „Podobnie brzmiące” zamiast sekcji z gatunku")
    tid("mix-start").click(); expect(tid("mix")).to_be_visible()
    rows = tid("mix").locator("[data-testid=track-row]")
    q.check(rows.count() > 12, f"{name}: miks ma {rows.count()} utworów")
    expect(rows.nth(0)).to_have_class(__import__("re").compile("is-current"))
    page.wait_for_function("window.__qaAudio && !window.__qaAudio.paused")
    page.evaluate("window.__qaAudio.dispatchEvent(new Event('ended'))")
    expect(rows.nth(1)).to_have_class(__import__("re").compile("is-current"))
    q.check(True, f"{name}: po końcu utworu gra następny z miksu")
    tid("mix").scroll_into_view_if_needed(); page.wait_for_timeout(300)
    page.screenshot(path=q.OUT / f"cl-{name}-5-miks.png")
    q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: miks bez przewijania w bok i pustych przycisków")
    tid("mix-save").click(); expect(tid("add-dialog")).to_be_visible(); page.keyboard.press("Escape")
    tid("mix-close").click()
    q.check(tid("mix").count() == 0 and page.evaluate("window.__qaAudio.paused") and tid("mix-start").is_visible(), f"{name}: zamknięcie miksu zatrzymuje dźwięk")
    tid("mix-start").click(); page.wait_for_function("!window.__qaAudio.paused")
    page.evaluate("location.hash = '#/artists'"); page.wait_for_timeout(800)
    q.check(page.evaluate("window.__qaAudio.paused"), f"{name}: wyjście ze strony zatrzymuje miks")
    q.go(page, "/?mock=1#/me/dla-ciebie", 900)
    q.check("Brzmi podobnie do:" in page.locator("#view").inner_text(), f"{name}: powód „Brzmi podobnie do” w polecanych")


def _path(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    current = __import__("re").compile("is-current")
    q.go(page, "/?mock=1&similar=0#/me/listy", 900)
    q.check(tid("new-list").count() == 1 and tid("path-link").count() == 0, f"{name}: bez analizy brzmienia nie ma „Droga do…”")
    q.go(page, "/?mock=1#/me/listy", 900)
    tid("path-link").click(); expect(tid("path-form")).to_be_visible()
    q.check(tid("path-make").is_disabled(), f"{name}: bez wyboru nie da się ułożyć drogi")
    titles = page.evaluate("async () => { const { api } = await import('/js/api.js'); return [(await api.track(5)).title, (await api.track(9)).title]; }")
    for field, title in zip(("path-from", "path-to"), titles):
        tid(field).fill(title); tid(f"{field}-option").first.click()
        expect(tid(f"{field}-chosen")).to_contain_text(title)
    q.check(q.overflow(page) <= 1, f"{name}: wybór utworów bez przewijania w bok")
    tid("path-count-10").click(); tid("path-swap").click()
    expect(tid("path-from-chosen")).to_contain_text(titles[1]); tid("path-swap").click()
    page.screenshot(path=q.OUT / f"cl-{name}-6-droga-wybor.png")
    q.go(page, "/?mock=1#/path?from=5&to=9&count=10", 1000)
    rows = tid("path-result").locator("[data-testid=track-row]")
    q.check(rows.count() == 8 and titles[0] in rows.first.inner_text() and titles[1] in rows.last.inner_text(), f"{name}: droga od pierwszego do drugiego utworu ({rows.count()})")
    q.check("Pominięto 2 utwory" in tid("path-count").inner_text(), f"{name}: informacja o utworach spoza biblioteki")
    tid("play-all").click(); expect(rows.nth(0)).to_have_class(current)
    page.wait_for_function("window.__qaAudio && !window.__qaAudio.paused")
    page.evaluate("window.__qaAudio.dispatchEvent(new Event('ended'))"); expect(rows.nth(1)).to_have_class(current)
    page.screenshot(path=q.OUT / f"cl-{name}-7-droga.png", full_page=True)
    q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}: droga bez przewijania w bok i pustych przycisków")
    tid("path-save").click(); expect(tid("add-dialog")).to_be_visible()
    tid("new-list-form").locator("input").fill(f"Droga {name}"); tid("list-create-add").click()
    expect(page.locator("#toasts")).to_contain_text("Dodano 8 utworów do listy")
    tid("path-to-change").click()
    q.check(tid("path-to").is_visible() and tid("path-make").is_disabled(), f"{name}: „Zmień” wraca do wyszukiwania")
    noise = len(q.bad_responses), len(q.console_errors)
    q.go(page, "/?mock=1#/path?from=14&to=9", 900)
    q.check("zanalizowany" in tid("path-result").inner_text() and tid("path-retry").count() == 0, f"{name}: utwór bez analizy: jasny komunikat")
    q.go(page, "/?mock=1#/path?from=13&to=9", 900)
    q.check(tid("path-retry").count() == 1, f"{name}: przy awarii Navidrome można spróbować ponownie")
    del q.bad_responses[noise[0]:], q.console_errors[noise[1]:]
