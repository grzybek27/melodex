// „Bez niepożądanych treści” na stronie utworu i karta w ustawieniach konta: jeden włącznik, a wybór rodzajów i lista miejsc administratora zwinięte pod nim.
import { api } from '../api.js';
import { accounts } from '../accounts-api.js';
import { h, clamp } from '../util.js';
import { icon } from './icons.js';
import { toast } from './toast.js';
import { onDownloadClick } from './actions.js';
import { actionFailed } from './track-actions.js';
import { KINDS, KIND_WORD } from './content-mark.js';
import { cleanPlaces } from './clean-places.js';
import { cleanDefault, cleanKinds, cleanOn, cleanStep, cleanSummary, dropClean, isPart, pickClean, rememberClean } from '../clean.js';
import { player } from '../player.js';
import { isPreview, playsDemo } from '../demo.js';
import { session } from '../session.js';

const POLL_MS = 2000;
const SWITCH_MS = 700; // tyle czekamy, czy nie będzie następnego kliknięcia
const busy = (s) => s?.status === 'queued' || s?.status === 'processing';

/** Pola wyboru rodzajów treści. mark(ids) dopisuje, które z nich są w tym utworze. */
function kindPicker(legend, prefix, chosen, onChange) {
  const boxes = Object.entries(KINDS).map(([id, name]) => ({ id, name, note: h('span.muted', { hidden: true, text: ' · w tym utworze' }), el: h('input', { type: 'checkbox', testid: `${prefix}-${id}`, checked: chosen.includes(id), on: { change: () => onChange() } }) }));
  const el = h('fieldset.plain.content-kinds', h('legend', { text: legend }), boxes.map((b) => h('label.check-line', b.el, h('span', b.name, b.note))));
  return { el, get: () => boxes.filter((b) => b.el.checked).map((b) => b.id), set: (ids) => boxes.forEach((b) => { b.el.checked = ids.includes(b.id); }), mark: (ids) => boxes.forEach((b) => { b.note.hidden = !ids.includes(b.id); }) };
}

/** Zwinięte „Dokładniejsze ustawienia”. draw(ids) mówi już na wierzchu, co jest usuwane. */
function moreBox(testid, body) {
  const what = h('span.muted'), el = h('details.clean-more', { testid }, h('summary', h('span', 'Dokładniejsze ustawienia', what)), body);
  return { el, draw: (ids) => { what.textContent = ` · usuwane: ${ids.length === Object.keys(KINDS).length ? 'wszystkie rodzaje' : ids.map((k) => KIND_WORD[k]).join(', ') || 'nic nie zaznaczono'}`; } };
}

export function cleanPanel(t, signal, cleanups) {
  const has = (f) => session.features.has(f), full = session.canDownload;
  const listens = has('clean'), saves = has('cleanmix') && full;
  let alive = true, state = null, can = true, wanted = false, timer = 0, later = 0, seq = 0, press = null;

  // Utwór, który już gra bez niepożądanych treści (np. z kafelka), ma pierwszeństwo przed zapamiętanym wyborem.
  const held = player.current?.id === t.id && player.without.length ? player.without : null;
  const kinds = kindPicker('Co usuwać', 'clean-kind', held || cleanKinds(t.id), onKinds);
  kinds.mark(t.content?.checked ? t.content.kinds : []);
  const box = h('input', { type: 'checkbox', testid: 'clean-switch', checked: !!held || cleanOn(t.id) });
  const always = session.user ? null : h('input', { type: 'checkbox', testid: 'clean-always', checked: cleanDefault() });
  const playText = h('span'), saveText = h('span', { text: 'Pobierz' });
  const play = h('button.btn.primary', { type: 'button', testid: 'clean-play' }, playText);
  const save = h('button.btn', { type: 'button', testid: 'clean-download' }, icon('download'), saveText);
  const makeText = h('span'), make = h('button.btn.primary', { type: 'button', testid: 'clean-make', hidden: true }, icon('refresh'), makeText);
  const text = h('p.muted', { role: 'status', testid: 'clean-status' });
  const bar = h('div.progress', { role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-label': 'Postęp przygotowania', hidden: true }, h('i'));

  /** Odtwarzacz zawsze słucha tego, co widać na tej stronie. Gdy nic nie jest zaznaczone, obowiązuje poprzedni zestaw, a nie oryginał. */
  const choice = { id: t.id };
  function pick() {
    if (kinds.get().length) choice.kinds = kinds.get();
    choice.on = box.checked;
    pickClean(choice);
  }
  /** W odtwarzaczu jest ten utwór, a nie jego demo z kafelka, sam wokal albo podkład. */
  const here = () => player.current?.id === t.id && !isPreview(player.current) && !isPart(player.current);
  /** W odtwarzaczu jest wersja, którą opisuje ten panel, albo zaraz ją zastąpi. */
  const mine = () => here() && player.without.length > 0 && (!!later || !player.outdated);

  function drawPlay() {
    const on = mine() && player.active;
    play.disabled = !on && !(can && kinds.get().length);
    play.replaceChildren(icon(on ? 'pause' : 'play'), playText);
    playText.textContent = on ? 'Wstrzymaj' : 'Posłuchaj';
  }
  function drawSave(enabled, waiting = false) {
    save.disabled = !enabled;
    save.toggleAttribute('aria-busy', waiting);
    saveText.textContent = waiting ? 'Przygotowuję…' : 'Pobierz';
  }
  /** Jeden przycisk na to, co da się zrobić: „Przygotuj”, „Spróbuj ponownie”, „Sprawdź ponownie”. */
  function offer(label, run = null) {
    make.hidden = !label;
    makeText.textContent = label;
    press = run;
  }
  function say(message) { seq++; clearTimeout(timer); text.textContent = message; bar.hidden = true; offer(''); }

  /** Stan z serwera. Drogie kroki (rozpoznanie, rozdzielenie) mają jeden przycisk „Przygotuj”; sam plik robi się przy odsłuchu albo pobraniu. */
  function showFile(s) {
    state = s;
    const on = busy(s), pct = Math.round(clamp(s.progress || 0, 0, 1) * 100), waiting = s.status === 'queued' || !pct;
    if (s.present) kinds.mark(s.present); // bywa, że dopiero rozpoznany tekst pokazuje, co w nim jest
    const costly = ['none', 'unchecked', 'error'].includes(s.status) && (s.status === 'error' || s.missing?.length > 0 || !s.can_order);
    text.textContent = on ? `${cleanStep(s)}. ${s.message || 'Możesz zamknąć stronę, praca trwa dalej.'}`
      : s.status !== 'none' || costly ? cleanSummary(s)
        : listens ? 'Możesz słuchać od razu. Przed pierwszym odsłuchem serwer przez chwilę przygotuje tę wersję.' : 'Plik przygotuje się po kliknięciu „Pobierz”. Potrwa to chwilę.';
    bar.hidden = !on;
    bar.classList.toggle('indeterminate', waiting);
    bar.setAttribute('aria-valuenow', String(pct));
    bar.firstElementChild.style.width = waiting ? '' : `${pct}%`;
    offer(!costly || !s.can_order ? '' : s.status === 'error' ? 'Spróbuj ponownie' : 'Przygotuj', order);
    can = !costly && (!on || s.step === 'mix');
    drawPlay();
    drawSave(can && !on && s.status !== 'clean' && (s.status !== 'ready' || !!s.download_url), on && wanted);
    clearTimeout(timer);
    if (on) { timer = setTimeout(load, POLL_MS); return; }
    if (wanted && s.status === 'ready' && s.download_url) download(s);
    wanted = false;
    if (['none', 'error'].includes(s.status) && player.preparing && here()) timer = setTimeout(load, POLL_MS); // ▶ właśnie zleca ten plik
  }
  /** Kto słucha demo, tego dotyczy tylko fragment. */
  function showDemo(i) {
    if (i.present) kinds.mark(i.present);
    say(i.status === 'refused' ? i.message : i.start == null ? '' : i.muted || i.unplaced ? cleanSummary({ ...i, status: 'ready' }) : 'W tym fragmencie automat nie znalazł niepożądanych treści. Mógł coś przeoczyć.');
  }
  const show = full ? showFile : showDemo;

  /** `asks`: samo pytanie o stan. Można je powtarzać także po błędzie serwera, a postęp przetrwa jego restart. */
  async function run(send, asks = false, fails = 0) {
    const turn = ++seq;
    clearTimeout(timer);
    try { const s = await send(); if (alive && turn === seq) show(s); } catch (e) {
      if (!alive || turn !== seq || e.name === 'AbortError') return;
      if ((e.status === 0 || (asks && e.status >= 500)) && fails < (busy(state) ? 15 : 3)) { timer = setTimeout(() => run(send, asks, fails + 1), POLL_MS * 2); return; }
      failed(e.message);
    }
  }
  const load = () => run(() => (full ? api.clean(t.id, { kinds: kinds.get() }, signal) : api.demoInfo(t.id, 0, '', kinds.get())), true);
  const order = () => { make.hidden = true; run(() => api.orderClean(t.id, { kinds: kinds.get() })); };
  /** Błąd nie odbiera tego, co już wiadomo: przyciski działają dalej. */
  function failed(message) {
    wanted = false;
    if (state && !busy(state)) { show(state); text.textContent = message; return; }
    state = null;
    can = true;
    drawPlay();
    drawSave(false);
    say(message);
    offer('Sprawdź ponownie', refresh);
  }

  function download(s) {
    const a = h('a', { href: s.download_url, download: '', hidden: true });
    a.addEventListener('click', (e) => onDownloadClick(e, { ...t, title: `${t.title} (${s.label})`, download_url: s.download_url }));
    document.body.append(a);
    a.click();
    a.remove();
  }

  /** Pyta serwer o zaznaczone rodzaje. Do odpowiedzi nie wiadomo nic, więc „Pobierz” nie zapisze pliku z poprzedniego wyboru. */
  function refresh() {
    state = null;
    drawPlay();
    drawSave(false, wanted);
    if (kinds.get().length) load(); else say('Zaznacz w dokładniejszych ustawieniach, co usuwać.');
  }

  function settle() { clearTimeout(later); later = 0; }
  function onKinds() {
    const heard = mine(), elsewhere = always?.checked && !here() && player.without.length > 0; // utwór włączony z półki na tej stronie
    wanted = false;
    more.draw(kinds.get());
    pick();
    if (always?.checked) rememberClean(true, choice.kinds);
    settle();
    if ((heard || elsewhere) && kinds.get().length) later = setTimeout(() => { later = 0; player.switchClean(elsewhere ? undefined : t.id); drawPlay(); }, SWITCH_MS);
    refresh();
  }
  box.addEventListener('change', () => { pick(); settle(); player.switchClean(t.id); drawPlay(); });
  always?.addEventListener('change', () => {
    rememberClean(always.checked, choice.kinds);
    if (always.checked) box.checked = true;
    pick();
    settle();
    player.switchClean(); // także utwór włączony na innej stronie
    drawPlay();
  });
  play.addEventListener('click', () => {
    if (mine()) { player.toggle(); return; }
    settle();
    box.checked = true;
    pick();
    // Oryginał, inna tonacja i mikser przechodzą na wersję bez niepożądanych treści od tej samej chwili.
    const next = here() ? player.current : t, same = player.current?.id === t.id && !isPreview(player.current) && player.demo === playsDemo(next);
    player.playTrack(next, same ? player.position : 0, { anyway: false, same });
  });
  make.addEventListener('click', () => press?.());
  // Zawsze przez serwer: po rozdzieleniu od nowa gotowego pliku mogło już nie być, a ta strona o tym nie wie.
  save.addEventListener('click', () => {
    wanted = true;
    drawSave(false, true);
    order();
  });

  const onDemo = (e) => { if (!full && e.detail.id === t.id && 'muted' in e.detail.info) showDemo(e.detail.info); };
  const onTrack = () => {
    drawPlay();
    if (full && player.current?.id === t.id && ['none', 'error'].includes(state?.status)) load(); // odsłuch zlecił brakujący plik
  };
  /** Administrator zmienił miejsca, tekst albo oznaczenie, więc poprzedni plik już nie istnieje. */
  function moved() { player.expire(t.id); refresh(); }
  const places = session.isAdmin ? cleanPlaces(t, signal, moved) : null;
  const onContent = (e) => { if (e.detail === t.id) { moved(); places?.refresh(); } };
  const subs = [['demo', onDemo], ['state', drawPlay], ['track', onTrack]];
  subs.forEach(([ev, fn]) => player.addEventListener(ev, fn));
  document.addEventListener('melodex:content', onContent);
  cleanups.push(() => {
    alive = false;
    clearTimeout(timer);
    settle();
    subs.forEach(([ev, fn]) => player.removeEventListener(ev, fn));
    document.removeEventListener('melodex:content', onContent);
    dropClean(choice);
  });

  const how = 'Na czas takich słów cichnie sam wokal, a muzyka i reszta wersu grają dalej.';
  const more = moreBox('clean-more', [kinds.el,
    listens && always ? h('label.check-row', always, h('span', h('b', { text: 'Tak samo dla wszystkich utworów' }), h('span.muted', { text: 'Zapamiętamy wybór w tej przeglądarce.' }))) : null,
    places?.el]);
  more.draw(kinds.get());
  const panel = h('section.card-panel.clean-panel', { testid: 'clean-panel' }, h('h2', { text: 'Bez niepożądanych treści' }),
    listens ? h('label.check-row', box, h('span', h('b', { text: 'Usuwaj niepożądane treści' }),
      h('span.muted', how, session.user ? [' Dla wszystkich utworów włączysz to w ', h('a', { href: '#/me/konto', text: 'ustawieniach konta' }), '.'] : null)))
      : h('p.muted', { text: how }),
    h('div.set-actions', make, listens ? play : null, saves ? save : null), h('div.clean-state', text, bar), more.el);
  pick();
  if (here() && player.outdated) player.switchClean(t.id); // gra oryginał włączony gdzie indziej, a przełącznik mówi co innego
  refresh();
  return panel;
}

/** Ustawienie konta, od razu zapisywane. */
export function cleanCard() {
  const box = h('input', { type: 'checkbox', testid: 'clean-default', checked: cleanDefault() });
  const kinds = kindPicker('Co usuwać', 'clean-default-kind', cleanKinds(null), () => save(false));
  const more = moreBox('clean-default-more', kinds.el);
  let last = kinds.get();
  const draw = () => { more.draw(kinds.get()); more.el.hidden = !box.checked; };
  draw();
  async function save(toggled) {
    const list = kinds.get();
    if (!list.length) { kinds.set(last); toast('Zostaw przynajmniej jeden rodzaj albo wyłącz całość.'); return; }
    const inputs = [box, ...kinds.el.querySelectorAll('input')], back = document.activeElement;
    inputs.forEach((x) => { x.disabled = true; });
    try {
      session.setUser(await accounts.saveClean(box.checked, list));
      last = list;
      player.switchClean();
      if (toggled) toast(box.checked ? 'Utwory będą grały bez niepożądanych treści' : 'Utwory będą grały w oryginale', { type: 'ok' });
    } catch (e) { if (toggled) box.checked = !box.checked; kinds.set(last); actionFailed(e, 'Nie udało się zapisać'); } finally {
      inputs.forEach((x) => { x.disabled = false; });
      draw();
      back?.focus();
    }
  }
  box.addEventListener('change', () => save(true));
  return h('section.card-panel.clean-card', { testid: 'clean-card' }, h('h2', { text: 'Odtwarzanie' }),
    h('label.check-row', box, h('span', h('b', { text: 'Usuwaj niepożądane treści' }),
      h('span.muted', { text: 'Działa we wszystkich utworach: na czas takich słów wokal cichnie, a muzyka gra dalej. Gdy utwór nie ma takiej wersji albo nie jest sprawdzony, zapytamy, czy zagrać oryginał. Automat może coś przeoczyć.' }))), more.el);
}
