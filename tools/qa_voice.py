"""„Tonacja do mojego głosu” na atrapie: śpiew do udawanego mikrofonu, wybór dźwięków z listy, podpowiedzi, gość, konto z samym demem, rozdzielanie i włącznik. Komputer i telefon."""
from playwright.sync_api import expect

from qa_czysty import FAKE, LOGOUT, MODULE, PLAYER, SESSION
from qa_edits import CALL
from qa_theme import CONTRAST

# Udawany mikrofon: qaMic.sing(dźwięk, głośność) zmienia to, co „śpiewa” człowiek, a qaMic.ask każe czekać na zgodę (qaMic.allow()).
# Obok zapisują się dźwięki zagrane przez stronę. qaMinute skraca minutę, po której mikrofon gaśnie.
MIC = """(() => {
  const later = window.setTimeout; window.setTimeout = (f, ms, ...a) => later(f, ms === 60000 && window.qaMinute || ms, ...a);
  const start = OscillatorNode.prototype.start; window.qaNotes = [];
  OscillatorNode.prototype.start = function (...a) { if (!this.qa) window.qaNotes.push(Math.round(69 + 12 * Math.log2(this.frequency.value / 440))); return start.apply(this, a); };
  const mic = window.qaMic = { opened: 0, closed: 0, fail: '', midi: 45, loud: 0.3, set() {}, sing(midi, loud = 0.3) { Object.assign(mic, { midi, loud }); mic.set(); } };
  if (navigator.mediaDevices) navigator.mediaDevices.getUserMedia = async (want) => {
    mic.want = want;
    if (mic.ask) await new Promise((ok) => { mic.allow = ok; });
    if (mic.fail) throw new DOMException('qa', mic.fail);
    const ctx = new AudioContext(), voice = ctx.createOscillator(), loud = ctx.createGain(), out = ctx.createMediaStreamDestination();
    mic.set = () => { voice.frequency.value = 440 * 2 ** ((mic.midi - 69) / 12); loud.gain.value = mic.loud; };
    voice.qa = true; voice.type = 'sawtooth'; mic.set();
    voice.connect(loud).connect(out); voice.start(); await ctx.resume();
    const track = out.stream.getAudioTracks()[0], stop = track.stop.bind(track);
    track.stop = () => { mic.closed++; stop(); ctx.close(); };
    mic.opened++;
    return out.stream;
  };
})()"""
NO_HTTPS = "Object.defineProperty(window, 'isSecureContext', { value: false })"
FULL_GUEST = f"async () => {{ const {{ session }} = {MODULE % 'session'}; session.canDownload = true; }}"   # sklep bez kont: pełne utwory bez logowania
# Najbliższe wywołanie accounts[metoda] kończy się błędem o podanym statusie.
REFUSE = f"async ([method, status]) => {{ const {{ accounts }} = {MODULE % 'accounts-api'}; const real = accounts[method]; accounts[method] = async () => {{ accounts[method] = real; throw Object.assign(new Error(status ? 'Zaloguj się' : 'Brak połączenia z serwerem'), {{ status }}); }}; }}"
# Czy element widać w całości w przewijanej części okna.
SEEN = "(id) => { const e = document.querySelector(`[data-testid=${id}]`).getBoundingClientRect(), b = document.querySelector('[data-testid=voice-dialog] .modal-body').getBoundingClientRect(); return e.height > 0 && e.top >= b.top - 1 && e.bottom <= b.bottom + 1; }"
# Głos, który przeskakuje o oktawę: w dół co czwarty odczyt (także ten pierwszy), w górę co czwarty, i równy dźwięk z jedną pomyłką.
CREAKY = f"async () => {{ const {{ holder }} = {MODULE % 'voice-pitch'}; return [(i) => i % 4 ? 45 : 33, (i) => i % 4 ? 45 : 57, (i) => i ? 60 : 48].map((voice) => {{ const push = holder(); let out; for (let i = 0; i < 24; i++) out = push(voice(i), i * 50); return out.held === 1 ? out.note : out; }}); }}"
FOCUS = "document.activeElement.dataset.testid"
ORDER = "[...document.querySelector('[data-testid=pitch-panel]').children].map((e) => e.dataset.testid || e.className)"
# Kontrast znaków na obrazku, liczony z kolorów po nałożeniu warstw: melodia na polu głosu, to, co wystaje, na tle paska, granice pola na tle paska.
MARKS = """() => {
  const rgba = (c) => { const m = c.match(/[\\d.]+/g).map(Number); return m.length > 3 ? m : [...m, 1]; };
  const over = (a, b) => [0, 1, 2].map((i) => a[i] * a[3] + b[i] * (1 - a[3])).concat(1);
  const lum = (c) => { const [r, g, b] = c.map((v) => { v /= 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
  const own = (el, what) => { const s = getComputedStyle(el), c = rgba(s[what]); return [c[0], c[1], c[2], c[3] * s.opacity]; };
  const under = (el) => { const layers = []; for (let p = el; ; p = p.parentElement) { const c = own(p, 'backgroundColor'); if (c[3] === 1) return layers.reduceRight((x, a) => over(a, x), c); if (c[3]) layers.push(c); } };
  const ratio = (a, b) => { const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x); return Math.round((hi + .05) / (lo + .05) * 100) / 100; };
  return [...document.querySelectorAll('[data-testid=voice-map] .voice-track')].flatMap((bar) => {
    const plain = under(bar), mine = bar.querySelector('.voice-mine'), color = (e) => own(e, 'backgroundColor');
    return [['melodia', ratio(color(bar.querySelector('.voice-tune')), under(mine))], ['granice głosu', ratio(over(own(mine, 'borderLeftColor'), plain), plain)],
      ...[...bar.querySelectorAll('.voice-out')].map((e) => ['poza głosem', ratio(color(e), plain)])]; });
}"""
BOX, DIALOG = "[data-testid=voice-box]", "[data-testid=voice-dialog]"
A2, E4 = 45, 64
# Utwory atrapy przy głosie A2–E4: zmiana i oktawa, sama oktawa, bez zmian, za szeroka melodia, rap, do rozdzielenia, nieudany.
SHIFTED, OCTAVE, FITS, WIDE, RAP, SPLIT, BROKEN = 1, 5, 9, 13, 11, 3, 7


def voice(browser, q, mobile=False):
    name = "telefon" if mobile else "komputer"

    def fresh(script=MIC):
        ctx = q.new_ctx(browser, mobile)
        ctx.add_init_script(script)
        page = ctx.new_page(); q.attach(page)
        return ctx, page

    ctx, page = fresh()
    q.mock_as(page, "full")
    for step in (_sing, _trouble, _advice, _lists, _guest, _demo_account, _separation, _settings):
        step(page, q, name)
    ctx.close()
    ctx, page = fresh(MIC + ";" + NO_HTTPS)
    _no_https(page, q, name)
    ctx.close()


def _call(page, method, url, body=None):
    return page.evaluate(CALL, [method, url, body])


def _track(page, q, track):
    """Bez przeładowania strony, bo atrapa trzyma włączniki i rozdzielone utwory tylko w pamięci."""
    q.go(page, "/?mock=1#/", 150)
    q.go(page, f"/?mock=1#/t/{track}", 700)
    expect(q.tid(page, "product-page")).to_have_attribute("data-track-id", str(track))


def _look(page, q, name, what, shot, root):
    """Każdy wygląd i szerokość: nic nie wystaje, tekst jest czytelny, w telefonie da się trafić palcem."""
    here = CONTRAST.replace("'body *'", f"':is({root}, {root} *)'")
    for width in ((390, 320) if name == "telefon" else (1440,)):
        page.set_viewport_size({"width": width, "height": 844 if name == "telefon" else 900})
        page.locator(root).evaluate("e => e.scrollIntoView({ block: 'center' })")
        for theme, high in (("dark", False), ("light", False), ("dark", True), ("light", True)):
            page.evaluate("([t, c]) => window.melodexTheme({ theme: t, contrast: c })", [theme, high]); page.wait_for_timeout(400)
            bad, marks = page.evaluate(here, high), page.evaluate(MARKS) if root == BOX else []
            weak = [m for m in marks if m[1] < 3]
            q.check(bad["n"] and not bad["bad"] and not weak, f"{name}, {width}px: {what}: czytelny tekst i znaki ({theme}{', duży kontrast' if high else ''}) {bad['bad'][:3]} {weak or marks[:3]}")
            page.screenshot(path=q.OUT / f"voice-{name}-{shot}-{width}-{theme}{'-kontrast' if high else ''}.png")
        page.evaluate("() => window.melodexTheme({ theme: 'dark', contrast: false })")
        q.check(q.overflow(page) <= 1 and not q.unnamed(page), f"{name}, {width}px: {what}: bez przewijania w bok, kontrolki mają nazwy {q.unnamed(page)[:3]}")
        out = page.evaluate("root => { const box = document.querySelector(root).getBoundingClientRect(); return [...document.querySelectorAll(`${root} :is(button, select, a)`)].filter(e => e.getClientRects().length).filter(e => { const r = e.getBoundingClientRect(); return r.left < box.left - 1 || r.right > box.right + 1; }).map(e => e.dataset.testid || e.textContent); }", root)
        q.check(not out, f"{name}, {width}px: {what}: żadna kontrolka nie wystaje na boki {out}")
        small = page.evaluate("root => [...document.querySelectorAll(`${root} :is(button, select, a)`)].filter(e => e.getClientRects().length && e.getBoundingClientRect().height < 44).map(e => e.dataset.testid || e.className)", root)
        q.check(name == "komputer" or not small, f"{name}, {width}px: {what}: cele dotyku mają co najmniej 44 px {small}")
    if name == "telefon":
        page.set_viewport_size({"width": 390, "height": 844})


def _sing(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    mic = lambda: page.evaluate("({ opened: qaMic.opened, closed: qaMic.closed })")  # noqa: E731
    _track(page, q, SHIFTED)
    expect(tid("voice-scale")).to_have_text("Melodia: od F♯3 do C♯5")
    q.check(tid("voice-open").inner_text() == "Dopasuj do mojego głosu" and tid("voice-advice").count() == 0 and tid("voice-box").count() == 1, f"{name}: bez zapisanego głosu widać skalę melodii i przycisk")
    order = page.evaluate(ORDER)
    q.check(order.index("voice-box") + 1 == order.index("pitch-form"), f"{name}: podpowiedź stoi tuż nad wyborem tonacji {order}")
    _look(page, q, name, "skala melodii", "1-skala", BOX)

    tid("product-play").click(); page.wait_for_timeout(1200)
    before = page.evaluate(PLAYER)["playing"]
    tid("voice-open").click(); expect(tid("voice-dialog")).to_be_visible()
    q.check(tid("voice-save").is_disabled() and tid("voice-low-play").is_disabled() and tid("voice-forget").count() == 0 and tid("voice-error").inner_text() == ""
            and tid("voice-privacy").inner_text() == "Śpiewu nie nagrywamy ani nigdzie nie wysyłamy. Zapisujemy tylko te dwa dźwięki, na Twoim koncie.", f"{name}: puste okno nie pozwala zapisać i mówi, co się dzieje ze śpiewem")
    names = tid("voice-low").locator("option").all_text_contents()
    q.check(names[1] == "A1" and names[26:29] == ["B♭3", "H3", "C4"] and names[-1] == "C7" and "B3" not in names, f"{name}: H i B♭ na liście dźwięków nie da się pomylić {names[26:29]}")
    _look(page, q, name, "puste okno", "2-okno", DIALOG)

    tid("voice-low-sing").click()
    expect(tid("voice-low-sing")).to_have_text("Przerwij"); expect(tid("voice-heard")).to_have_text("A2")
    after = page.evaluate(PLAYER)["playing"]
    raw = page.evaluate("Object.values(qaMic.want.audio)")
    q.check(before and not after and raw == [False, False, False], f"{name}: śpiewanie zatrzymuje utwór, a mikrofon działa bez poprawiania dźwięku")
    expect(tid("voice-low")).to_have_value(str(A2))
    q.check(tid("voice-live").inner_text() == "Najniższy dźwięk: A2. Naciśnij „Zaśpiewaj” przy najwyższym." and page.evaluate(FOCUS) == "voice-high-sing" and mic() == {"opened": 1, "closed": 0}, f"{name}: po najniższym dźwięku okno mówi, co nacisnąć, a mikrofon czeka włączony")
    page.evaluate("qaMic.sing(63.8)")                       # trochę nieczysto: liczy się najbliższy dźwięk
    page.keyboard.press("Enter")
    expect(tid("voice-high")).to_have_value(str(E4))
    q.check(tid("voice-live").inner_text() == "Najwyższy dźwięk: E4." and page.evaluate(FOCUS) == "voice-save" and mic() == {"opened": 1, "closed": 1}, f"{name}: po drugim dźwięku mikrofon się wyłącza, a fokus jest na „Zapisz”")
    page.evaluate("qaNotes.length = 0"); tid("voice-high-play").click(); page.wait_for_timeout(200)
    q.check(page.evaluate("qaNotes") == [E4], f"{name}: „Posłuchaj” gra wybrany dźwięk {page.evaluate('qaNotes')}")

    page.evaluate(REFUSE, ["saveVoice", 0]); tid("voice-save").click()
    expect(tid("toast").last).to_contain_text("Nie udało się zapisać głosu: Brak połączenia z serwerem")
    q.check(tid("voice-dialog").is_visible() and tid("voice-save").is_enabled() and page.evaluate(FOCUS) == "voice-save", f"{name}: gdy zapis się nie uda, okno zostaje z wybranymi dźwiękami, a fokus na „Zapisz”")
    tid("voice-save").click(); expect(tid("voice-dialog")).to_have_count(0)
    expect(tid("toast").last).to_contain_text("Zapisano Twój głos")
    q.check(page.evaluate(FOCUS) == "voice-open" and tid("voice-open").inner_text() == "Zmień mój głos", f"{name}: po zapisaniu podpowiedź pojawia się od razu, fokus wraca na przycisk")


def _trouble(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    live = tid("voice-live")
    tid("voice-open").click()
    q.check([tid("voice-low").input_value(), tid("voice-high").input_value()] == [str(A2), str(E4)] and tid("voice-forget").is_visible(), f"{name}: okno pamięta zapisany głos i pozwala go usunąć")
    for fail, says in (("NotAllowedError", "Przeglądarka nie pozwala używać mikrofonu."), ("NotFoundError", "Nie znaleźliśmy mikrofonu."), ("NotReadableError", "Mikrofonu używa teraz inny program."), ("AbortError", "Nie udało się włączyć mikrofonu.")):
        page.evaluate("f => { qaMic.fail = f; }", fail)
        tid("voice-low-sing").click(); expect(live).to_contain_text(says)
        q.check("z listy" in live.inner_text() and tid("voice-low-sing").is_enabled() and tid("voice-low-sing").inner_text() == "Zaśpiewaj" and not tid("voice-heard").is_visible() and page.evaluate(FOCUS) == "voice-low-sing", f"{name}: {fail}: {live.inner_text()}")
    page.evaluate("() => { qaMic.fail = ''; qaMic.sing(60, 0); }")
    tid("voice-low-sing").click()
    expect(live).to_contain_text("Nie słyszymy jednego wyraźnego dźwięku.", timeout=12000)
    _look(page, q, name, "słuchanie", "3-slucha", DIALOG)
    q.check(tid("voice-low").input_value() == str(A2) and tid("voice-heard").inner_text() == "–", f"{name}: cisza niczego nie zmienia i dostaje podpowiedź")
    tid("voice-low-sing").click()
    q.check(page.evaluate("qaMic.opened === qaMic.closed") and live.inner_text() == "" and tid("voice-low-sing").inner_text() == "Zaśpiewaj", f"{name}: „Przerwij” wyłącza mikrofon")
    page.evaluate("() => { let i = 0; window.qaTune = setInterval(() => qaMic.sing(i++ % 2 ? 50 : 55), 300); }"); tid("voice-low-sing").click()
    expect(live).to_contain_text("i nie zmieniaj wysokości.", timeout=12000); page.evaluate("clearInterval(qaTune)"); tid("voice-low-sing").click()
    q.check(tid("voice-low").input_value() == str(A2) and page.evaluate("qaMic.opened === qaMic.closed"), f"{name}: kto śpiewa melodię zamiast jednego dźwięku, dostaje tę samą podpowiedź")
    q.check(page.evaluate(CREAKY) == [45, 45, 60], f"{name}: chrypiący głos nie daje dźwięku o oktawę obok {page.evaluate(CREAKY)}")
    page.evaluate("qaMic.sing(30)"); tid("voice-high-sing").click()
    page.wait_for_timeout(1500); page.keyboard.press("Escape"); expect(tid("voice-dialog")).to_have_count(0)
    q.check(page.evaluate("qaMic.opened === qaMic.closed") and tid("voice-open").inner_text() == "Zmień mój głos", f"{name}: Esc zamyka okno razem z mikrofonem i nic nie zapisuje")

    tid("voice-open").click()                               # karta dźwiękowa, z którą przeglądarka sobie nie radzi, już po zgodzie na mikrofon
    page.evaluate("() => { const real = AudioContext.prototype.createMediaStreamSource; AudioContext.prototype.createMediaStreamSource = function () { AudioContext.prototype.createMediaStreamSource = real; throw new Error('qa'); }; }")
    tid("voice-low-sing").click(); expect(live).to_contain_text("Nie udało się włączyć mikrofonu.")
    q.check(page.evaluate("qaMic.opened === qaMic.closed"), f"{name}: gdy strona nie umie użyć mikrofonu, od razu go wyłącza")

    page.evaluate("() => { qaMic.sing(60); qaMic.ask = true; }")       # zgoda na mikrofon przychodzi, gdy człowiek wybrał już dźwięk z listy
    tid("voice-low-sing").click(); expect(tid("voice-low-sing")).to_be_disabled()
    tid("voice-low").select_option("40"); page.evaluate("() => { qaMic.ask = false; qaMic.allow(); }")
    expect(tid("voice-low-sing")).to_be_enabled(); page.wait_for_timeout(1500)
    q.check(tid("voice-low").input_value() == "40" and tid("voice-low-sing").inner_text() == "Zaśpiewaj" and page.evaluate("qaMic.opened === qaMic.closed"), f"{name}: spóźniona zgoda na mikrofon nie zmienia dźwięku wybranego z listy")

    tid("voice-high").select_option(""); page.evaluate("() => { window.qaMinute = 4000; qaMic.sing(45); }")
    tid("voice-low-sing").click(); expect(live).to_have_text("Najniższy dźwięk: A2. Naciśnij „Zaśpiewaj” przy najwyższym.")
    still = page.evaluate("qaMic.opened - qaMic.closed")
    expect(live).to_have_text("Mikrofon wyłączył się po minucie. Możesz spróbować jeszcze raz.", timeout=12000)
    q.check(still == 1 and page.evaluate("qaMic.opened === qaMic.closed"), f"{name}: mikrofon czekający na drugi dźwięk gaśnie po minucie")
    page.evaluate("qaMic.sing(60, 0)"); tid("voice-high-sing").click(); expect(tid("voice-heard")).to_be_visible()
    expect(tid("voice-heard")).not_to_be_visible(timeout=12000)
    q.check("po minucie" in live.inner_text() and page.evaluate("qaMic.opened === qaMic.closed"), f"{name}: tak samo ten, który niczego nie słyszy")
    page.evaluate("() => { window.qaMinute = 0; }")

    size = page.viewport_size; page.set_viewport_size({"width": min(size["width"], 360), "height": 568})
    tid("voice-low-sing").click(); expect(tid("voice-heard")).to_be_visible()
    q.check(page.evaluate(SEEN, "voice-live") and page.evaluate(SEEN, "voice-heard"), f"{name}: w niskim oknie widać polecenie i słyszany dźwięk")
    page.screenshot(path=q.OUT / f"voice-{name}-3-niskie-okno.png"); page.set_viewport_size(size)
    page.evaluate("location.hash = '#/'"); expect(tid("voice-dialog")).to_have_count(0)
    q.check(page.evaluate("qaMic.opened === qaMic.closed") and not page.evaluate("document.getElementById('app').inert"), f"{name}: wyjście ze strony utworu zamyka okno i mikrofon")

    _track(page, q, SHIFTED); tid("voice-open").click(); page.evaluate(REFUSE, ["forgetVoice", 0]); tid("voice-forget").click()
    expect(tid("toast").last).to_contain_text("Nie udało się usunąć głosu: Brak połączenia z serwerem")
    q.check(tid("voice-dialog").is_visible() and page.evaluate(FOCUS) == "voice-forget", f"{name}: nieudane usunięcie mówi o usuwaniu i można je powtórzyć")
    page.keyboard.press("Escape"); expect(tid("voice-dialog")).to_have_count(0)


def _advice(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    page.reload(wait_until="networkidle")
    said = tid("voice-advice")
    expect(said).to_have_text("Dla Twojego głosu najlepiej: +3 półtony. Śpiewaj oktawę niżej niż w nagraniu, a cała melodia zmieści się w Twoim głosie.")
    q.check(tid("voice-map").get_attribute("aria-label") == "Melodia w nagraniu: od F♯3 do C♯5. Po zmianie, oktawę niżej: od A2 do E4. Twój głos: od A2 do E4." and tid("voice-map").get_attribute("role") == "img", f"{name}: głos zostaje na koncie, a obrazek ma pełny opis")
    q.check(tid("voice-map").locator(".voice-row").count() == 2 and tid("voice-map").locator(".voice-out").count() == 1, f"{name}: na obrazku melodia przed zmianą wystaje poza głos, a po zmianie nie")
    _look(page, q, name, "podpowiedź", "4-podpowiedz", BOX)
    tid("voice-set").click()
    q.check(tid("pitch-select").input_value() == "3" and page.evaluate(FOCUS) == "pitch-apply" and tid("pitch-row").count() == 0, f"{name}: „Ustaw” tylko wybiera tonację, a zatwierdza człowiek")
    page.keyboard.press("Enter"); expect(tid("pitch-play")).to_be_visible(timeout=20000)
    q.check(tid("pitch-row").get_attribute("data-semitones") == "3", f"{name}: po zatwierdzeniu powstaje wersja o 3 półtony wyżej")
    tid("voice-set").click()
    q.check(page.evaluate(FOCUS) == "pitch-select", f"{name}: gdy ta tonacja jest już gotowa, fokus trafia do menu")

    for track, text, rows, sets, shot in (
            (OCTAVE, "Pasuje do Twojego głosu bez zmiany tonacji. Tylko śpiewaj oktawę niżej niż w nagraniu.", 2, False, None),
            (FITS, "Pasuje do Twojego głosu bez zmiany tonacji.", 1, False, "5-pasuje"),
            (WIDE, "Cała melodia nie zmieści się w Twoim głosie. Najbliżej będzie przy zmianie o −6 półtonów: najwyższe dźwięki będą o 4 półtony za wysokie, a najniższe o 3 półtony za niskie.", 2, True, "6-za-szeroka")):
        _track(page, q, track)
        expect(said).to_have_text(text)
        q.check(tid("voice-map").locator(".voice-row").count() == rows and (tid("voice-set").count() == 1) == sets, f"{name}: utwór {track}: {text}")
        if shot:
            _look(page, q, name, f"utwór {track}", shot, BOX)
    _track(page, q, RAP)
    expect(tid("voice-note")).to_have_text("W tym utworze nikt nie śpiewa wyraźnej melodii, więc nie ma czego dopasować do głosu.")
    q.check(tid("voice-open").count() == 0, f"{name}: bez melodii jest tylko jedno zdanie")
    _track(page, q, SPLIT)
    q.check(not tid("voice-box").is_visible(), f"{name}: klient, który nie może rozdzielić utworu, nie widzi pustej podpowiedzi")


def _lists(page, q, name):
    """Bez mikrofonu: dźwięki z listy, za wąski głos, usunięcie."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    _track(page, q, SHIFTED)
    tid("voice-open").click(); tid("voice-forget").click(); expect(tid("voice-dialog")).to_have_count(0)
    q.check(_call(page, "GET", "/api/me/voice")["voice"] is None and tid("voice-open").inner_text() == "Dopasuj do mojego głosu" and tid("voice-advice").count() == 0, f"{name}: „Usuń mój głos” zabiera go z konta i podpowiedź znika")
    tid("voice-open").click()
    q.check(tid("voice-low").input_value() == "" and tid("voice-low").locator("option").count() == 65 and tid("voice-low").locator("option").nth(1).inner_text() == "A1" and tid("voice-low").locator("option").last.inner_text() == "C7", f"{name}: na liście są dźwięki od A1 do C7")
    tid("voice-low").select_option(str(A2)); tid("voice-high").select_option("48")
    q.check(tid("voice-error").inner_text() == "Najwyższy dźwięk musi być co najmniej o 5 półtonów wyższy od najniższego." and tid("voice-save").is_disabled(), f"{name}: za wąskiego głosu nie da się zapisać, powód jest od razu")
    tid("voice-high").select_option("50")
    q.check(tid("voice-error").inner_text() == "" and tid("voice-save").is_enabled(), f"{name}: pięć półtonów wystarcza")
    page.keyboard.press("Escape"); expect(tid("voice-dialog")).to_have_count(0)
    q.check(_call(page, "GET", "/api/me/voice")["voice"] is None, f"{name}: zamknięcie okna niczego nie zapisuje")


def _guest(page, q, name):
    """Sklep bez kont: głos zostaje w przeglądarce, a po zalogowaniu okno go podpowiada i przenosi na konto."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    stored = lambda: page.evaluate("localStorage.getItem('melodex.voice')")  # noqa: E731
    page.evaluate(LOGOUT); q.go(page, "/?mock=1#/", 200); page.evaluate(FULL_GUEST)
    _track(page, q, SHIFTED)
    tid("voice-open").click()
    q.check(tid("voice-privacy").inner_text().endswith("Zapisujemy tylko te dwa dźwięki, w tej przeglądarce."), f"{name}: gość wie, że głos zostaje w jego przeglądarce")
    tid("voice-low").select_option(str(A2)); tid("voice-high").select_option(str(E4)); tid("voice-save").click()
    expect(tid("voice-advice")).to_contain_text("+3 półtony")
    q.check(stored() == '{"low":45,"high":64}', f"{name}: głos gościa zapisał się w przeglądarce {stored()}")
    page.evaluate("localStorage.setItem('melodex.voice', '{\"low\":1,\"high\":\"x\"}')"); _track(page, q, SHIFTED)
    expect(tid("voice-open")).to_have_text("Dopasuj do mojego głosu")
    q.check(tid("voice-advice").count() == 0, f"{name}: zepsuty zapis nie psuje strony")
    page.evaluate("() => { window.qaSet = Storage.prototype.setItem; Storage.prototype.setItem = () => { throw new DOMException('qa', 'QuotaExceededError'); }; localStorage.removeItem('melodex.voice'); }")
    tid("voice-open").click(); tid("voice-low").select_option(str(A2)); tid("voice-high").select_option(str(E4)); tid("voice-save").click()
    expect(tid("voice-advice")).to_contain_text("+3 półtony")
    q.check(stored() is None, f"{name}: gdy przeglądarka nie pozwala nic zapisać, głos działa do zamknięcia strony")
    page.evaluate("() => { Storage.prototype.setItem = window.qaSet; localStorage.setItem('melodex.voice', '{\"low\":45,\"high\":64}'); }")
    q.mock_as(page, "full"); _track(page, q, SHIFTED)
    q.check(tid("voice-advice").count() == 0, f"{name}: konto nie bierze głosu z przeglądarki bez pytania")
    tid("voice-open").click()
    q.check([tid("voice-low").input_value(), tid("voice-high").input_value()] == [str(A2), str(E4)] and tid("voice-forget").count() == 0, f"{name}: okno podpowiada głos z przeglądarki")
    tid("voice-save").click(); expect(tid("voice-advice")).to_be_visible()
    q.check(stored() == "null" and _call(page, "GET", "/api/me/voice")["voice"] == {"low": A2, "high": E4}, f"{name}: zapis przenosi go na konto")
    tid("voice-open").click(); page.evaluate(REFUSE, ["saveVoice", 401]); tid("voice-save").click(); expect(tid("voice-dialog")).to_have_count(0)
    q.check("Zaloguj się" in tid("toast").last.inner_text() and stored() == "null", f"{name}: gdy sesja wygasła, okno ustępuje miejsca logowaniu, a głos nie trafia po cichu do przeglądarki {tid('toast').last.inner_text()!r}")
    q.mock_as(page, "full")


def _demo_account(page, q, name):
    """Konto z samym demem ma podpowiedź przy innych wersjach dema."""
    tid = lambda t: q.tid(page, t)  # noqa: E731
    kasia = {"email": "kasia@example.com", "password": "haslo-kasia"}
    _call(page, "POST", "/api/auth/register", {**kasia, "name": "Kasia"})
    _call(page, "POST", "/api/auth/login", kasia); _call(page, "PUT", "/api/me/voice", {"low": A2, "high": E4})
    page.evaluate(SESSION); _track(page, q, SHIFTED); page.reload(wait_until="networkidle")
    box = q.tid(tid("demo-versions"), "voice-box")
    expect(q.tid(box, "voice-advice")).to_contain_text("+3 półtony")
    q.check(tid("pitch-panel").count() == 0 and tid("voice-box").count() == 1, f"{name}: konto z samym demem ma jedną podpowiedź, przy wersjach dema")
    _look(page, q, name, "konto z demem", "7-demo", BOX)
    q.tid(box, "voice-set").click()
    q.check(tid("version-key").input_value() == "3" and page.evaluate(FOCUS) == "version-apply", f"{name}: „Ustaw” wybiera tonację dema")
    page.evaluate(FAKE, ["trackVoice", "async (old, n, ...a) => { if (n < 2) throw Object.assign(new Error('Brak połączenia'), { status: 0 }); return old(...a); }"])
    _track(page, q, FITS)
    q.check(not box.is_visible(), f"{name}: bez połączenia nie ma pustej ramki")
    expect(q.tid(box, "voice-advice")).to_be_visible(timeout=12000)
    q.check(True, f"{name}: po chwilowym braku sieci podpowiedź pojawia się sama")


def _separation(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.mock_as(page, "admin"); _call(page, "PUT", "/api/me/voice", {"low": A2, "high": E4}); page.reload(wait_until="networkidle")
    _call(page, "POST", f"/api/tracks/{BROKEN}/stems")
    _track(page, q, SPLIT)
    note = tid("voice-note")
    expect(note).to_have_text("Żeby dopasować tonację do swojego głosu, najpierw rozdziel utwór na wokal i podkład.")
    tid("stems-order").click()
    expect(note).to_have_text("Po rozdzieleniu utworu podpowiemy tonację do Twojego głosu.")
    expect(note).to_have_text("Sprawdzamy, jak wysoko śpiewa się ten utwór…", timeout=20000)
    expect(tid("voice-advice")).to_be_visible(timeout=10000)
    q.check(True, f"{name}: po rozdzieleniu podpowiedź pojawia się sama, bez odświeżania strony")
    _track(page, q, BROKEN)
    expect(note).to_have_text("Nie udało się sprawdzić, jak wysoko śpiewa się ten utwór. Spróbujemy ponownie później.", timeout=20000)
    q.check(tid("voice-open").count() == 0, f"{name}: o nieudanym liczeniu dowiaduje się administrator")


def _settings(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    ready, on = tid("voice-ready"), tid("voice-enabled")
    q.go(page, "/?mock=1#/settings/dzwiek", 900)
    total = _call(page, "GET", "/api/settings/processing")["library"]["total"]
    q.check(on.is_checked() and ready.inner_text() == f"Skalę melodii znamy w 14 z {total} utworów. Liczy się sama z wokalu, gdy utwór zostanie rozdzielony.", f"{name}: pod włącznikiem widać, w ilu utworach to działa: {ready.inner_text()!r}")
    _look(page, q, name, "włącznik", "8-ustawienia", "[data-testid=voice-ready]")
    tid("settings-search").fill("mikrofon")
    q.check("Tonacja do mojego głosu" in tid("settings-result").locator("b").all_inner_texts(), f"{name}: wyszukiwarka ustawień zna włącznik")
    tid("settings-search").fill("")

    tid("pitch-enabled").click(); expect(ready).to_have_text("Zmiana tonacji jest wyłączona, więc nie ma czego dopasowywać.")
    _track(page, q, SHIFTED)
    q.check(tid("voice-box").count() == 0, f"{name}: bez zmiany tonacji podpowiedzi nie ma także administrator")
    q.go(page, "/?mock=1#/settings/dzwiek", 700); tid("pitch-enabled").click(); expect(ready).to_contain_text("Skalę melodii znamy")
    _track(page, q, SHIFTED); expect(tid("voice-advice")).to_be_visible()
    q.go(page, "/?mock=1#/settings/dzwiek", 700); on.click(); expect(tid("toast").last).to_contain_text("Tonacja do mojego głosu: wyłączone")
    expect(ready).to_contain_text("Funkcja jest wyłączona, więc kolejne nie liczą się w tle.")
    _track(page, q, SHIFTED); expect(tid("voice-advice")).to_be_visible()
    q.check(True, f"{name}: administrator ma podpowiedź także po wyłączeniu, wraca razem ze zmianą tonacji")

    _call(page, "PATCH", "/api/users/2", {"can_download": True}); _call(page, "POST", "/api/auth/login", {"email": "ola@example.com", "password": "haslo-ola"})
    page.evaluate(SESSION); _track(page, q, SHIFTED)
    q.check(tid("pitch-panel").count() == 1 and tid("voice-box").count() == 0 and "wyłączone" in _call(page, "GET", f"/api/tracks/{SHIFTED}/voice")["detail"], f"{name}: klient jej nie widzi, a serwer odmawia")


def _no_https(page, q, name):
    tid = lambda t: q.tid(page, t)  # noqa: E731
    q.mock_as(page, "full"); _track(page, q, SHIFTED)
    tid("product-play").click(); page.wait_for_timeout(1200); before = page.evaluate(PLAYER)["playing"]
    tid("voice-open").click()
    q.check(tid("voice-low-sing").count() + tid("voice-high-sing").count() == 0 and tid("voice-privacy").inner_text().startswith("Mikrofon działa tylko na stronie z HTTPS, więc wybierz dźwięki z listy i sprawdź je przyciskiem „Posłuchaj”."), f"{name}: bez HTTPS nie ma „Zaśpiewaj”, a okno mówi, co zrobić")
    _look(page, q, name, "okno bez HTTPS", "9-bez-https", DIALOG)
    tid("voice-low").select_option(str(A2)); tid("voice-high").select_option(str(E4)); page.evaluate("qaNotes.length = 0"); tid("voice-low-play").click(); page.wait_for_timeout(200)
    q.check(before and not page.evaluate(PLAYER)["playing"] and page.evaluate("qaNotes") == [A2], f"{name}: „Posłuchaj” zatrzymuje utwór, żeby było słychać sam dźwięk")
    tid("voice-save").click(); expect(tid("voice-advice")).to_contain_text("+3 półtony")
    q.check(page.evaluate("qaMic.opened") == 0, f"{name}: podpowiedź działa z samej listy")
