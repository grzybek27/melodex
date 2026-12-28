// Inne wersje dema na stronie utworu: tonacja, instrumental i wokal (docs/API.md, „Inne wersje dema”).
// Pełnych plików tu nie ma: wszystko, co stąd gra, to fragment dema, bez pobierania. Kto może co zlecić, pilnuje serwer.
import { api } from '../api.js';
import { h, plural } from '../util.js';
import { icon } from './icons.js';
import { playButton, semitoneLabel, keyOf, syncPlayState } from './product.js';
import { player } from '../player.js';
import { session } from '../session.js';
import { chooseKey, keyName, keyPanel, rememberKey } from '../views/pitch.js';
import { voiceBox } from './voice.js';

const VARIANTS = { instrumental: 'Instrumental', vocals: 'Wokal' };
const POLL_MS = 2000;
const PENDING = new Set(['queued', 'processing']);
const idOf = (n, variant) => `${n}~${variant}`;

/** Panel albo null, gdy to konto nie ma żadnej wersji do wyboru. show(true) = osoba z pełnym dostępem wybrała „Demo”. */
export function demoVersions(t, signal, cleanups) {
  if (!session.user || !['demo-keys', 'demo-instrumental'].some((f) => session.features.has(f))) return null;
  let info = null, shown = !session.canDownload, key = null, variant = '', timer = 0, gone = false;
  const failed = new Map(); // wersja -> komunikat
  let waiting = new Set(); // wersje, które przy ostatnim sprawdzeniu były w przygotowaniu
  const rows = new Map(); // wersja -> {el, sign}

  const name = (n) => (key ? `${keyName(key, n)} · ${n ? semitoneLabel(n) : 'oryginał'}` : semitoneLabel(n));
  const label = (n, v) => [VARIANTS[v], n || !v ? name(n) : null].filter(Boolean).join(' · ');
  const version = (n, v) => (!n && !v ? t : {
    ...t, _key: `${t.id}${n ? `@${n}` : ''}${v ? `~${v}` : ''}`, demoOnly: true, stream_url: null, download_url: null,
    title: `${t.title} (${[v && VARIANTS[v].toLowerCase(), n && semitoneLabel(n)].filter(Boolean).join(', ')})`,
  });

  const lead = h('p.muted');
  const kinds = h('div.segmented', { role: 'group', 'aria-label': 'Wersja dema', testid: 'version-kinds' });
  const options = new Map();
  for (let n = 6; n >= -6; n--) options.set(n, h('option', { value: String(n) }));
  const select = h('select.field', { id: 'version-key', testid: 'version-key' }, [...options.values()]);
  select.value = String(options.has(session.keys.get(t.id)) ? session.keys.get(t.id) : 0);
  const remember = rememberKey(t, select, name, 'version-remember');
  const keyField = h('div.version-key', h('label.label', { for: 'version-key', text: 'Tonacja' }), select);
  const apply = h('button.btn.primary', { type: 'button', testid: 'version-apply' }, icon('check'), 'Przygotuj');
  const hint = h('p.pitch-hint', { role: 'status', testid: 'version-hint' });
  const list = h('ul.pitch-list', { testid: 'version-list' });
  const listBox = h('div.pitch-done', { hidden: true }, h('h3', { text: 'Przygotowane wersje' }), list);
  // Pełny dostęp ma podpowiedź do głosu w „Zmień tonację”.
  const voice = h('div', session.features.has('demo-keys') && session.features.has('voice') && !session.canDownload ? voiceBox(t, signal, cleanups, chooseKey(select, apply)) : null);
  const semitones = () => (info?.keys ? Number(select.value) : 0);
  const statusOf = (n, v) => (failed.has(idOf(n, v)) ? 'error' : info?.items.find((x) => x.semitones === n && x.variant === v)?.status);

  const el = h('section.card-panel.pitch.demo-versions', { testid: 'demo-versions', hidden: true }, h('h2', { text: 'Inne wersje dema' }), lead,
    session.features.has('demo-keys') && !session.canDownload ? keyPanel(t, signal, cleanups, (k) => { key = k; draw(); }) : null, // pełny dostęp ma ją już w „Zmień tonację”
    voice, h('div.pitch-form', kinds, keyField, apply, remember.el), hint, listBox);

  function drawKinds() {
    // Bez kontenera separacji zostają tylko wersje, które są już gotowe.
    const usable = info.variants.filter((v) => info.available || info.items.some((x) => x.variant === v));
    if (variant && !usable.includes(variant)) variant = '';
    const wanted = usable.length ? ['', ...usable] : [];
    if (kinds.childElementCount !== wanted.length || wanted.some((v, i) => kinds.children[i].dataset.variant !== v)) {
      kinds.replaceChildren(...wanted.map((v) => h('button', { type: 'button', testid: `version-${v || 'original'}`, dataset: { variant: v }, text: VARIANTS[v] || 'Oryginał',
        on: { click: () => { variant = v; chosen(); } } })));
    }
    for (const b of kinds.children) b.setAttribute('aria-pressed', String(b.dataset.variant === variant));
    kinds.hidden = !usable.length;
    keyField.hidden = voice.hidden = !info.keys;
    lead.textContent = !usable.length ? 'Ten sam fragment w innej tonacji. Tempo się nie zmienia.'
      : info.keys ? 'Ten sam fragment bez wokalu albo w innej tonacji. Tempo się nie zmienia.' : 'Ten sam fragment bez wokalu.';
    el.hidden = !shown || !(info.keys || usable.length);
  }

  function draw() {
    if (!info || gone) return;
    drawKinds();
    const n = semitones(), s = statusOf(n, variant), left = info.left[variant ? 'instrumental' : 'keys'];
    for (const [k, o] of options) {
      const st = statusOf(k, variant);
      o.textContent = name(k) + (!k && !variant ? '' : st === 'ready' ? ' ✓ gotowa' : PENDING.has(st) ? ' … w przygotowaniu' : '');
    }
    apply.disabled = (!n && !variant) || s === 'ready' || PENDING.has(s);
    hint.textContent = !n && !variant ? '' : s === 'ready' ? 'Ta wersja jest gotowa, znajdziesz ją na liście poniżej.'
      : PENDING.has(s) ? 'Możesz zamknąć stronę. Gotowa wersja będzie tu czekać.'
        : left === 0 ? `Dzienny limit nowych ${variant ? 'instrumentali' : 'tonacji'} jest wykorzystany. Gotowe wersje nadal działają.`
          : left != null && (variant || left <= 5) ? `Dzisiaj możesz przygotować jeszcze ${variant ? plural(left, 'utwór', 'utwory', 'utworów') : plural(left, 'tonację', 'tonacje', 'tonacji')}.` : '';
    if (remember.sync() || !info.keys) remember.el.hidden = true;
    drawRows(n);
  }

  function drawRows(n) {
    const items = info.items.filter((x) => !failed.has(idOf(x.semitones, x.variant)));
    for (const [id, error] of failed) { const [k, v] = id.split('~'); items.push({ semitones: Number(k), variant: v, status: 'error', error }); }
    const order = [...Object.keys(VARIANTS), ''];
    items.sort((a, b) => order.indexOf(a.variant) - order.indexOf(b.variant) || b.semitones - a.semitones);
    const next = items.map((x) => {
      const id = idOf(x.semitones, x.variant), sign = `${x.status}|${x.error || ''}|${label(x.semitones, x.variant)}`;
      if (rows.get(id)?.sign !== sign) rows.set(id, { sign, el: row(x) });
      rows.get(id).el.classList.toggle('is-chosen', x.semitones === n && x.variant === variant);
      return rows.get(id).el;
    });
    // Bez zmian nie ruszamy listy: przestawienie elementu gubi fokus.
    if (next.length !== list.childElementCount || next.some((x, i) => x !== list.children[i])) { list.replaceChildren(...next); syncPlayState(); }
    listBox.hidden = !next.length;
  }

  function row({ semitones: n, variant: v, status, error }) {
    const text = label(n, v), li = h('li.pitch-row', { testid: 'version-row', dataset: { version: idOf(n, v), status } });
    if (status === 'ready') {
      const track = version(n, v);
      li.dataset.cardKey = keyOf(track);
      li.append(playButton(track, { testid: 'version-play' }), h('b.pitch-name', { text }));
    } else if (status === 'error') {
      const retry = h('button.btn.sm', { type: 'button', testid: 'version-retry', 'aria-label': `Spróbuj ponownie: ${text}` }, icon('refresh'), 'Spróbuj ponownie');
      retry.addEventListener('click', () => order(n, v));
      li.append(h('div.pitch-error', { role: 'alert', testid: 'version-error' }, icon('error'), h('span', { text: `${text}: ${error || 'Nie udało się przygotować tej wersji'}` }), retry));
    } else {
      li.append(h('div.pitch-progress', { testid: 'version-progress' }, h('div.pp-text', { text: `${text}: ${status === 'queued' ? 'W kolejce' : 'Przygotowuję…'}` }),
        h('div.progress.indeterminate', { role: 'progressbar', 'aria-label': `Przygotowanie: ${text}` }, h('i'))));
    }
    return li;
  }

  /** Nowy wybór: gdy demo tego utworu właśnie gra, a wersja jest gotowa, przełącza ją w tym samym miejscu. */
  function chosen() {
    draw();
    const n = semitones();
    if (player.current?.id !== t.id || !player.playing || !player.demo || ((n || variant) && statusOf(n, variant) !== 'ready')) return;
    const track = version(n, variant);
    if (keyOf(track) !== keyOf(player.current)) player.playTrack(track, player.time);
  }

  async function refresh(fails = 0) {
    clearTimeout(timer);
    try {
      const next = await api.demoVersions(t.id, signal);
      if (gone) return;
      const now = new Set(next.items.map((x) => idOf(x.semitones, x.variant)));
      for (const id of waiting) if (!now.has(id) && !failed.has(id)) failed.set(id, 'Przygotowanie zostało przerwane');
      for (const x of next.items) if (x.status !== 'error') failed.delete(idOf(x.semitones, x.variant)); // np. zlecił ją ktoś inny
      waiting = new Set(next.items.filter((x) => PENDING.has(x.status)).map((x) => idOf(x.semitones, x.variant)));
      info = next;
      draw();
      if (waiting.size) timer = setTimeout(refresh, POLL_MS);
    } catch (e) {
      if (gone || e.name === 'AbortError') return;
      if (waiting.size && (e.status === 0 || e.status >= 500) && fails < 10) timer = setTimeout(() => refresh(fails + 1), POLL_MS * 2);
      else console.warn('Wersje dema:', e);
    }
  }

  async function order(n, v) {
    const id = idOf(n, v), without = () => info.items.filter((x) => idOf(x.semitones, x.variant) !== id);
    clearTimeout(timer);
    failed.delete(id);
    info = { ...info, items: [...without(), { semitones: n, variant: v, status: 'queued' }] };
    draw();
    try {
      await api.orderDemoVersion(t.id, n, v);
      waiting.add(id);
    } catch (e) {
      if (gone) return;
      info = { ...info, items: without() };
      failed.set(id, e.message);
      draw();
    }
    if (!gone) refresh();
  }

  select.addEventListener('change', chosen);
  apply.addEventListener('click', () => order(semitones(), variant));
  // Gotowy plik mógł zniknąć (limit miejsca, inny fragment): lista ma to od razu pokazać.
  const onError = (e) => { if (e.detail.track?.id === t.id && e.detail.track.demoOnly) refresh(); };
  player.addEventListener('error', onError);
  cleanups.push(() => { gone = true; clearTimeout(timer); player.removeEventListener('error', onError); });
  refresh();
  return { el, show(demo) { shown = demo || !session.canDownload; if (info) drawKinds(); } };
}
