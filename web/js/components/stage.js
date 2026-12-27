// Widok na scenę: bieżący utwór, tonacja, notatka, tekst i następny. Wszystko jest wczytane przy wejściu, więc zerwany internet nic nie zmienia.
import { h, clamp, isTyping, reducedMotion, store } from '../util.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { spinner } from './ui.js';
import { toast } from './toast.js';
import { chordButton } from './chord.js';
import { bpmText } from './bpm.js';
import { player } from '../player.js';
import { cachedStage, fetchStage, forgetStage, shiftOf, stageKey, watchKeys } from '../stage-data.js';

const SIZES = [18, 22, 26, 32, 40, 50, 62, 76]; // px tekstu piosenki
const SWIPE = 60, EDGE = 24;   // px; gest od samej krawędzi należy do przeglądarki („wstecz”)
const KEYS = { PageDown: 1, ArrowDown: 1, PageUp: -1, ArrowUp: -1 }; // przewija tekst, a na jego końcu zmienia utwór
const JUMPS = { ArrowRight: 1, ArrowLeft: -1 };                      // od razu zmienia utwór

/** Miejsce na liście przeżywa odświeżenie strony, ale nie zamknięcie karty. */
const place = {
  get: (id) => { try { return Number(sessionStorage.getItem(`melodex.stage.${id}`)); } catch { return 0; } },
  set: (id, item) => { try { sessionStorage.setItem(`melodex.stage.${id}`, String(item)); } catch { /* tryb prywatny */ } },
};

/** list: {id, name}. Zwraca {close}; onClose po zamknięciu z dowolnego powodu. */
export function openStage(list, { onClose }) {
  const ctrl = new AbortController(), { signal } = ctrl;
  let data = null, at = 0, closed = false, lock = null, shown = null, stopKeys = () => {};

  const button = (testid, ic, label, click) => h('button.icon-btn', { type: 'button', testid, title: label, 'aria-label': label, on: { click } }, icon(ic));
  const pick = h('select.field', { testid: 'stage-pick', 'aria-label': 'Przejdź do utworu' });
  const smaller = h('button.icon-btn.stage-size', { type: 'button', testid: 'stage-smaller', title: 'Mniejszy tekst', 'aria-label': 'Mniejszy tekst', text: 'A−', on: { click: () => resize(-1) } });
  const larger = h('button.icon-btn.stage-size', { type: 'button', testid: 'stage-larger', title: 'Większy tekst', 'aria-label': 'Większy tekst', text: 'A+', on: { click: () => resize(1) } });
  const full = button('stage-full', 'expand', 'Pełny ekran', () => { if (document.fullscreenElement) document.exitFullscreen(); else modal.el.requestFullscreen().catch(() => {}); });
  full.hidden = !document.fullscreenEnabled;

  const net = h('p.stage-net', { role: 'status', testid: 'stage-net' });
  const title = h('h3.stage-title', { testid: 'stage-title' }), artist = h('p.stage-artist');
  const key = h('strong.stage-key', { testid: 'stage-now-key' }), about = h('span.stage-about', { testid: 'stage-about' });
  const current = () => data.items[at];
  const chord = chordButton(() => { const { key: k } = current(), n = shiftOf(current()); return { ...k, tonic: (((k.tonic + n) % 12) + 12) % 12 }; }, () => stageKey(current()).name, { testid: 'stage-chord' });
  const note = h('p.stage-note', { testid: 'stage-now-note' });
  const info = h('section.stage-info', { 'aria-label': 'Bieżący utwór' }, title, artist, h('div.stage-key-row', key, chord), about, note);
  const text = h('div.stage-text', { testid: 'stage-text', tabindex: '0', role: 'region', 'aria-label': 'Tekst piosenki' });
  const screen = h('div.stage-screen', { hidden: true }, info, text), wait = h('div.center', spinner('Wczytywanie…'));
  const live = h('span.sr-only', { 'aria-live': 'polite', testid: 'stage-live' });
  const next = h('p.stage-next', { testid: 'stage-next' });
  const prevBtn = h('button.btn.stage-go', { type: 'button', testid: 'stage-prev', on: { click: () => go(-1) } }, icon('chevronLeft'), 'Wstecz');
  const nextBtn = h('button.btn.primary.stage-go', { type: 'button', testid: 'stage-forward', on: { click: () => go(1) } }, 'Dalej', icon('chevronRight'));

  // ---------- rysowanie ----------
  let size = clamp(store.get('stageSize', 3), 0, SIZES.length - 1);
  function resize(step) {
    size = clamp(size + step, 0, SIZES.length - 1);
    store.set('stageSize', size);
    text.style.setProperty('--stage-size', `${SIZES[size]}px`);
    smaller.setAttribute('aria-disabled', String(size === 0));
    larger.setAttribute('aria-disabled', String(size === SIZES.length - 1));
  }

  function draw() {
    const i = current(), k = stageKey(i), after = data.items[at + 1];
    title.textContent = i.title;
    artist.textContent = i.artist;
    key.textContent = k.name;
    key.hidden = !k.name;
    about.textContent = [k.about, i.bpm && bpmText(i.bpm)].filter(Boolean).join(' · ');
    chord.hidden = !i.key;
    note.textContent = i.note || '';
    note.hidden = !i.note;
    next.replaceChildren(...(after ? [h('span.muted', { text: 'Następny: ' }), h('b', { text: after.title }), stageKey(after).name ? ` · ${stageKey(after).name}` : ''] : [h('span.muted', { text: 'To ostatni utwór' })]));
    prevBtn.setAttribute('aria-disabled', String(!at)); // bez „disabled”: przycisk nie może stracić fokusu w trakcie grania
    nextBtn.setAttribute('aria-disabled', String(!after));
    pick.value = String(at);
    const words = `${i.item_id}|${i.text || ''}`;
    if (words === shown) return; // dopytanie o tonację nie może przewinąć tekstu
    shown = words;
    text.hidden = !data.text;
    text.classList.toggle('empty', !i.text);
    text.replaceChildren(...(i.text ? i.text.split('\n').map((line) => h('p', { text: line || '\u00a0' })) : [h('p.muted', { text: 'Ten utwór nie ma tekstu.' })]));
    text.scrollTop = 0;
    info.scrollTop = 0;
  }

  function show(fresh) {
    const was = data ? current().item_id : place.get(list.id);
    if (!fresh.items.length) { close(); toast('Ta lista jest już pusta.'); return; }
    const found = fresh.items.findIndex((i) => i.item_id === was);
    at = found >= 0 ? found : Math.min(at, fresh.items.length - 1);
    data = fresh;
    pick.replaceChildren(...data.items.map((i, n) => h('option', { value: String(n), text: `${n + 1}/${data.items.length} ${i.title}` })));
    smaller.hidden = larger.hidden = !data.text;
    screen.classList.toggle('no-text', !data.text);
    const first = screen.hidden;
    screen.hidden = false;
    wait.remove();
    draw();
    if (first) nextBtn.focus();
    stopKeys();
    stopKeys = watchKeys(list.id, data, draw);
  }

  // ---------- ruch ----------
  function go(step) {
    if (!data) return;
    jump(at + step);
  }
  function jump(to) {
    if (to < 0 || to >= data.items.length || to === at) return;
    at = to;
    place.set(list.id, current().item_id);
    draw();
    live.textContent = [`${at + 1} z ${data.items.length}: ${current().title}`, stageKey(current()).name, current().note].filter(Boolean).join(', ');
  }
  /** Pedał: najpierw reszta tekstu, dopiero potem następny utwór. Przytrzymany nie przeskakuje utworów. */
  function page(step, held) {
    const room = step > 0 ? text.scrollHeight - text.clientHeight - text.scrollTop : text.scrollTop;
    if (!text.hidden && room > 4) text.scrollBy({ top: step * text.clientHeight * 0.85, behavior: reducedMotion() ? 'auto' : 'smooth' });
    else if (!held) go(step);
  }
  document.addEventListener('keydown', (e) => {
    if (!data || e.ctrlKey || e.metaKey || e.altKey || isTyping(document.activeElement)) return;
    if (e.key in KEYS) page(KEYS[e.key], e.repeat);
    else if (e.key in JUMPS) { if (!e.repeat) go(JUMPS[e.key]); } else return;
    e.preventDefault();
  }, { signal });
  pick.addEventListener('change', () => { jump(Number(pick.value)); nextBtn.focus(); }); // strzałki i pedał znów należą do widoku

  let from = null, fingers = 0;
  screen.addEventListener('pointerdown', (e) => {
    if (e.pointerType === 'mouse') return;
    from = ++fingers === 1 && e.clientX > EDGE && e.clientX < innerWidth - EDGE ? { x: e.clientX, y: e.clientY } : null;
  });
  for (const type of ['pointerup', 'pointercancel']) {
    addEventListener(type, (e) => {
      if (e.pointerType === 'mouse') return;
      const s = from;
      fingers = Math.max(0, fingers - 1);
      from = null;
      if (!s || type === 'pointercancel') return;
      const x = e.clientX - s.x, y = e.clientY - s.y;
      if (Math.abs(x) > SWIPE && Math.abs(x) > 2 * Math.abs(y)) go(x < 0 ? 1 : -1);
    }, { signal });
  }

  // ---------- ekran i sieć ----------
  let warned = false;
  const warn = () => {
    if (warned || closed) return;
    warned = true;
    toast('Tej przeglądarce nie wolno zatrzymać wygaszania ekranu. Przed występem wydłuż czas wygaszania w ustawieniach urządzenia.', { timeout: 10_000 });
  };
  /** System zwalnia blokadę przy każdym przejściu do innej aplikacji, więc po powrocie prosimy od nowa. */
  async function keepAwake() {
    if (document.hidden) return;
    if (!navigator.wakeLock) { warn(); return; }
    try {
      const l = await navigator.wakeLock.request('screen');
      if (closed) l.release(); else lock = l;
    } catch { if (!document.hidden) warn(); }
  }
  document.addEventListener('visibilitychange', keepAwake, { signal });

  let failed = false;
  const drawNet = () => { net.textContent = data && (failed || !navigator.onLine) ? 'Brak połączenia. Cała lista jest już wczytana.' : ''; };
  for (const type of ['online', 'offline']) addEventListener(type, () => { if (navigator.onLine) failed = false; drawNet(); }, { signal });

  async function load() {
    try { show(await fetchStage(list.id, signal)); failed = false; } catch (e) {
      if (closed || e.name === 'AbortError') return;
      if (e.status === 403 || e.status === 404) { forgetStage(list.id); close(); toast(e.message, { type: 'error' }); return; }
      failed = true;
      if (!data) wait.replaceChildren(h('p', { role: 'alert', text: e.message }), h('button.btn', { type: 'button', testid: 'stage-reload', text: 'Spróbuj ponownie', on: { click: () => { wait.replaceChildren(spinner('Wczytywanie…')); load(); } } }));
    }
    if (!closed) drawNet();
  }

  const modal = openModal({
    title: list.name, testid: 'stage', body: [net, wait, screen, live], footer: [next, prevBtn, nextBtn],
    onClose() {
      closed = true;
      ctrl.abort();
      stopKeys();
      lock?.release().catch(() => {});
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
      onClose();
    },
  });
  const close = () => modal.close();
  modal.el.classList.add('stage');
  modal.el.parentElement.classList.add('stage-back');
  modal.el.querySelector('.modal-head h2').after(pick, smaller, larger, full);
  resize(0);
  if (player.active) player.pause(); // widok zasłania przyciski odtwarzania
  keepAwake();
  const ready = cachedStage(list.id);
  if (ready) show(ready);
  load(); // także przy gotowych danych: ktoś mógł je w tym czasie zmienić
  return { close };
}
