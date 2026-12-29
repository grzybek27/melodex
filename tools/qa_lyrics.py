"""Edytor tekstu piosenki na atrapie: wklejanie, plik, ustawianie czasów w trakcie słuchania, niedokończona praca."""
from playwright.sync_api import expect

from qa_ending import looks
from qa_limits import ADMIN, OLA, _as, _look

PANEL = "[data-testid=lyrics-panel]"
TEXT = "Pierwszy wers piosenki <img src=x onerror=alert(1)>\nDrugi wers piosenki\n\nTrzeci wers po przerwie\nCzwarty i ostatni wers"
AT = """import(new URL('player.js', document.querySelector('script[type=module]').src).href)"""
# Zegar i stan odtwarzania podstawione, żeby wynik nie zależał od szybkości maszyny.
FAKE = "async () => { const { player } = await " + AT + """; window.__t = 0; window.__on = false; window.__plays = [];
    for (const [k, get] of [['time', () => window.__t], ['playing', () => window.__on], ['preparing', () => false]]) Object.defineProperty(player, k, { get, set() {}, configurable: true });
    const tell = () => player.emit('state');
    player.playTrack = async (t, at, o) => { window.__plays.push([t.id, at, o]); player.current = t; player.demo = false; player._muted = []; window.__t = at; window.__on = true; tell(); };
    player.seek = (s) => { window.__t = s; }; player.resume = async () => { window.__on = true; tell(); }; player.pause = () => { window.__on = false; tell(); }; }"""


def lyrics(browser, q, mobile=False):
    ctx = q.new_ctx(browser, mobile)
    page = ctx.new_page(); q.attach(page)
    name = "telefon" if mobile else "komputer"
    asked = []
    page.on("dialog", lambda d: (asked.append(d.message), d.accept()))
    q.go(page, "/?mock=1#/", 300)
    _as(page, q, OLA, "#/t/5")
    q.check(q.tid(page, "lyrics-panel").count() == 0, f"{name}: zwykłe konto nie widzi edytora")
    _as(page, q, ADMIN, "#/t/5")
    for step in (_paste, _times, _draft, _file):
        step(page, q, name, asked)
    ctx.close()


def _paste(page, q, name, asked):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    expect(tid("lyrics-none")).to_be_visible(); tid("lyrics-add").click(); expect(tid("lyrics-paste")).to_be_focused()
    tid("lyrics-paste-save").click(); expect(tid("lyrics-paste-error")).to_contain_text("Wklej tekst")
    tid("lyrics-paste").fill("la la la"); tid("lyrics-paste-save").click(); expect(tid("lyrics-paste-error")).to_contain_text("co najmniej kilka")
    tid("lyrics-paste").fill(TEXT)
    _look(page, q, name, "wklejanie tekstu", "lyrics-1-wklejanie", PANEL)
    tid("lyrics-paste-save").click(); expect(tid("lyrics-untimed")).to_be_visible()
    q.check(page.locator(f"{PANEL} img").count() == 0 and not asked, f"{name}: znaczniki w tekście to zwykły tekst")


def _times(page, q, name, asked):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.evaluate(FAKE)
    tid("lyrics-times-open").click(); expect(tid("times-mark")).to_be_focused(); expect(tid("times-mark")).to_have_text("Odtwarzaj")
    q.check(tid("times-line").count() == 4, f"{name}: pusta linijka nie jest wersem")
    page.keyboard.press("Space"); expect(tid("times-mark")).to_contain_text("Teraz zaczyna się")
    play = page.evaluate("window.__plays")
    q.check(len(play) == 1 and play[0][2] == {"whole": True, "anyway": True, "preview": True}, f"{name}: gra cały utwór bez wyciszeń i poza statystykami {play}")
    for at in (10.2, 14.2, 30.2):
        page.evaluate("(t) => { window.__t = t; }", at); page.keyboard.press("Space")
    expect(tid("lyrics-times-count")).to_contain_text("3 z 4")
    tid("times-save").click(); expect(tid("lyrics-times-error")).to_contain_text("Nie wszystkie")
    tid("times-undo").click(); expect(tid("lyrics-times-count")).to_contain_text("2 z 4")
    page.evaluate("window.__t = 31.2"); tid("times-mark").click(); page.evaluate("window.__t = 34.2"); tid("times-mark").click()
    expect(tid("times-mark")).to_be_disabled()
    q.check(tid("times-play").all_inner_texts() == ["0:10,0", "0:14,0", "0:31,0", "0:34,0"], f"{name}: czasy wersów {tid('times-play').all_inner_texts()}")
    tid("times-line").nth(1).click(); page.evaluate("window.__t = 40.2"); tid("times-mark").click(); tid("times-save").click()
    expect(tid("lyrics-times-error")).to_contain_text("wcześniej niż poprzedni")
    tid("times-line").nth(1).click(); page.evaluate("window.__t = 14.2"); tid("times-mark").click()
    tid("times-line").first.click(); tid("times-later").first.click(); tid("times-all-earlier").click()
    _look(page, q, name, "ustawianie czasów", "lyrics-2-czasy", PANEL)
    looks(page, q, name, "lyrics-times", PANEL)
    q.check(page.evaluate("async () => (await " + AT + ").player.time") is not None, f"{name}: odtwarzacz działa")
    tid("times-save").click(); expect(tid("lyrics-text")).to_be_visible()
    lines = page.evaluate("async () => (await (await import(new URL('api.js', document.querySelector('script[type=module]').src).href)).req('/api/tracks/5/lyrics')).lyrics.lines.map((x) => [x.start, x.end])")
    q.check(lines == [[9.6, 13.5], [13.5, 18.5], [30.5, 33.5], [33.5, 38.5]], f"{name}: zapisane czasy, wers przed przerwą się kończy {lines}")
    q.check(not asked, f"{name}: bez zbędnych pytań {asked}")


def _draft(page, q, name, asked):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("lyrics-times-open").click(); tid("times-line").first.click(); tid("times-later").first.click()
    page.evaluate("location.hash = '#/'"); expect(tid("lyrics-panel")).to_have_count(0)
    page.evaluate("location.hash = '#/t/5'"); expect(tid("lyrics-times-open")).to_have_text("Dokończ ustawianie czasów"); tid("lyrics-times-open").click()
    q.check(tid("times-play").first.inner_text() == "0:09,7", f"{name}: niedokończone czasy czekają po wyjściu ze strony")
    tid("times-cancel").click(); expect(tid("lyrics-times-open")).to_have_text("Popraw czasy")
    q.check(len(asked) == 1 and "Odrzucić" in asked[0], f"{name}: porzucenie wymaga potwierdzenia {asked}")


def _file(page, q, name, asked):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    tid("lyrics-add").click()
    tid("lyrics-file").set_input_files({"name": "a.lrc", "mimeType": "text/plain", "buffer": "[00:01.50]Zażółć gęślą jaźń\n[00:05.00]Drugi wers z pliku".encode("cp1250")})
    expect(tid("lyrics-paste")).to_have_value("[00:01.50]Zażółć gęślą jaźń\n[00:05.00]Drugi wers z pliku")
    tid("lyrics-paste-save").click(); expect(tid("lyrics-text")).to_contain_text("2 linijki")
    tid("lyrics-edit-open").click(); expect(tid("lyrics-line").first).to_have_value("Zażółć gęślą jaźń"); tid("lyrics-edit-cancel").click()
    tid("lyrics-delete").click(); expect(tid("lyrics-none")).to_be_visible()
