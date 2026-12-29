// Pole wyszukiwania w górnym pasku: wpisywanie, etykiety aktywnych filtrów i panel „Filtry”.
// Jedyny stan to tekst w polu (i w adresie #/?q=…): panel i etykiety go odczytują i zmieniają.
import { api } from '../api.js';
import { h, debounce, fmtNum, nTracks } from '../util.js';
import { icon } from './icons.js';
import { onRoute, parseHash, navigate, replaceQuery, render } from '../router.js';
import { chips, readField, writeField, addExample } from '../query.js';
import { session } from '../session.js';
import { recentSearches } from './recent-searches.js';

/** Wielkość strony wyników; wspólna, żeby pamięć podręczna w api.js trafiała. */
export const SEARCH_PAGE = 60;
const DELAY = 150;
const OPENED = new Set(['product', 'artist']);
const $ = (id) => document.getElementById(id);
const totalLabel = h('span', { testid: 'filter-total', text: 'Pokaż wyniki' });
/** Liczba wyników na przycisku zamykającym panel. */
export function showTotal(n) { totalLabel.textContent = `Pokaż: ${nTracks(n)}`; }

export function initSearch() {
  const input = $('search-input'), bar = $('search-chips'), btn = $('search-filters');
  let sent = '';
  let panel = null;

  /** push: osobny wpis w historii („Wstecz” cofa filtr); samo dopisywanie liter podmienia bieżący. */
  function go(push = false) {
    lazy.cancel();
    const q = input.value.trim();
    const { path, query } = parseHash();
    const old = path === '/' ? (query.get('q') || '').trim() : null;
    if (old === q || (old === null && !q)) return;
    sent = q;
    const p = new URLSearchParams(q ? { q } : {});
    if (push || !old || !q) navigate(q ? `#/?${p}` : '#/');
    else { replaceQuery(p); render({ soft: true }); }
  }
  const lazy = debounce(() => go(), DELAY);

  function changed() { drawChips(); panel?.sync(); }
  function set(q, push = true) { input.value = q; changed(); go(push); }

  input.addEventListener('input', () => {
    changed();
    if (api.hasTracks({ q: input.value.trim(), limit: SEARCH_PAGE })) go(); // właśnie widziane: bez czekania
    else lazy();
  });
  const past = recentSearches({ input, host: $('search-form'), blocked: () => !!panel?.isOpen(), pick: (q) => { set(q); input.blur(); } });
  $('search-form').addEventListener('submit', (e) => { e.preventDefault(); go(); past.remember(input.value); panel?.close(); });
  input.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || e.defaultPrevented) return;
    e.preventDefault();
    if (panel?.isOpen()) panel.close({ focus: false });
    else { set(''); input.blur(); }
  });
  onRoute((name, _p, query) => {
    const q = name === 'browse' ? (query.get('q') || '').trim() : '';
    if (name !== 'browse') {
      if (sent && OPENED.has(name)) past.remember(sent); // fraza, po której ktoś coś wybrał; same wpisane litery nic nie znaczą
      panel?.close({ focus: false });
    }
    // Nie nadpisujemy tego, co ktoś właśnie dopisuje; „Wstecz” i linki zmieniają pole zawsze.
    if (name === 'browse' && q === sent && (document.activeElement === input || panel?.isOpen())) return;
    lazy.cancel();
    panel?.cancel();
    sent = q;
    input.value = q;
    changed();
  });

  // ---------- etykiety ----------
  let drawn = null;
  function drawChips() {
    if (drawn === input.value) return; // bez podmiany przycisków: fokus zostaje na etykiecie
    drawn = input.value;
    const list = chips(input.value);
    btn.querySelector('.filter-count').textContent = list.length || '';
    btn.setAttribute('aria-label', list.length ? `Filtry, aktywne: ${list.length}` : 'Filtry');
    bar.hidden = !list.length;
    if (!list.length) { bar.replaceChildren(); return; }
    bar.replaceChildren(...list.map((c, i) => h('button.chip', {
      type: 'button', testid: 'search-chip', 'aria-label': `Usuń filtr ${c.text}`, title: c.raw,
      on: { click: () => { set(c.rest); (bar.children[i] || input).focus(); } },
    }, h('span', { text: c.text }), icon('close'))),
    h('button.chip.clear', { type: 'button', testid: 'search-clear', text: 'Wyczyść wszystko', on: { click: () => { set(''); input.focus(); } } }));
  }

  btn.addEventListener('click', () => {
    panel ||= filterPanel({ host: $('topbar'), btn, get: () => input.value, set });
    past.hide();
    if (panel.isOpen()) panel.close(); else panel.open();
  });
  drawChips();
}

// ---------- panel „Filtry” ----------
const EXAMPLES = [
  ['"let it be"', 'dokładna fraza'], ['-remix', 'bez tego słowa'], ['abba LUB queen', 'jedno albo drugie'],
  ['tekst:miłość', 'słowo z tekstu piosenki'], ['wykonawca:abba', 'także tytuł: album: gatunek: plik:'],
  ['rok:1990-1999', 'albo rok:1999, rok:>2005'], ['czas:<4:00', 'minuty, albo czas:3-5'],
  ['bitrate:>=256', 'jakość w kb/s'], ['format:flac', 'rodzaj pliku'], ['ma:tekst', 'albo ma:okładka'],
];
const CONTENT_EXAMPLE = ['treść:bez-wulgaryzmów', 'albo treść:sprawdzona, treść:przemoc'];
const BPM_EXAMPLE = ['bpm:120-130', 'tempo, albo bpm:>=140'];
const CONTENT = [['', 'Dowolna'], ['bez-wulgaryzmów', 'Bez wulgaryzmów'], ['sprawdzona', 'Sprawdzone'], ['czysta', 'Bez znalezisk'], ['niesprawdzona', 'Niesprawdzone']];
const QUALITY = [['', 'Dowolna'], ['>=192', 'Od 192 kb/s'], ['>=256', 'Od 256 kb/s (Hi-Fi)'], ['>=320', 'Od 320 kb/s']];
const FORMATS = [['', 'Dowolny'], ['flac,wav', 'Bezstratny (FLAC, WAV)'], ...['mp3', 'flac', 'm4a', 'aac', 'ogg', 'opus', 'wav'].map((f) => [f, f.toUpperCase()])];

function filterPanel({ host, btn, get, set }) {
  const syncs = [];
  const later = debounce((key, value) => set(writeField(get(), key, value), false), DELAY);
  const now = (key, value) => { later.cancel(); set(writeField(get(), key, value)); };
  const show = (el, value) => { if (document.activeElement !== el) el.value = value; };
  const labelled = (label, el) => h('div.fp-field', h('label.label', { for: el.id, text: label }), el);

  function text(key, label, placeholder = '') {
    const el = h('input.field', { type: 'text', id: `f-${key}`, testid: `filter-${key}`, placeholder, autocomplete: 'off', spellcheck: 'false', maxlength: '120' });
    el.addEventListener('input', () => later(key, el.value));
    syncs.push((q) => show(el, readField(q, key)));
    return labelled(label, el);
  }
  function select(key, label, options) {
    const el = h('select.field', { id: `f-${key}`, testid: `filter-${key}` });
    const sync = (q) => {
      const value = readField(q, key);
      const hit = [...el.options].find((o) => o.value.toLowerCase() === value.toLowerCase());
      if (!hit) el.append(h('option', { value, text: value })); // wartość wpisana ręcznie
      el.value = hit ? hit.value : value;
    };
    const fill = (list) => { el.replaceChildren(...list.map(([v, t]) => h('option', { value: v, text: t }))); sync(get()); };
    fill(options);
    el.addEventListener('change', () => now(key, el.value));
    syncs.push(sync);
    return { el: labelled(label, el), fill };
  }
  function range(key, label, unit = '', attrs = {}) {
    const [from, to] = [['from', 'od'], ['to', 'do']].map(([end, word]) => h('input.field', { type: 'text', testid: `filter-${key}-${end}`,
      'aria-label': `${label} ${word}${unit}`, placeholder: word, autocomplete: 'off', maxlength: '7', ...attrs }));
    for (const el of [from, to]) el.addEventListener('input', () => later(key, { from: from.value, to: to.value }));
    syncs.push((q) => { const v = readField(q, key); show(from, v.from); show(to, v.to); });
    return h('div.fp-field', { role: 'group', 'aria-label': label }, h('span.label', { text: label + unit }), h('div.fp-range', from, h('span', { 'aria-hidden': 'true', text: '–' }), to));
  }

  const genre = select('genre', 'Gatunek', [['', 'Dowolny']]);
  const label = select('label', 'Etykieta', [['', 'Dowolna']]);
  label.el.hidden = true; // pokazuje się, gdy sklep ma jakieś etykiety
  const has = h('input', { type: 'checkbox', testid: 'filter-hasLyrics' });
  has.addEventListener('change', () => now('hasLyrics', has.checked));
  syncs.push((q) => { has.checked = readField(q, 'hasLyrics'); });
  const lyricsNote = h('p.hint', { testid: 'filter-lyrics-note' });
  const closeBtn = h('button.icon-btn', { type: 'button', 'aria-label': 'Zamknij filtry', title: 'Zamknij (Esc)', testid: 'filter-close', on: { click: () => close() } }, icon('close'));

  const marks = session.features.has('content'), tempo = session.features.has('bpm');
  const examples = [...EXAMPLES, ...(marks ? [CONTENT_EXAMPLE] : []), ...(tempo ? [BPM_EXAMPLE] : [])];
  const el = h('section.filter-panel', { id: 'filter-panel', testid: 'filter-panel', 'aria-labelledby': 'filter-title', hidden: true },
    h('header.fp-head', h('h2', { id: 'filter-title', text: 'Filtry' }), closeBtn),
    h('div.fp-body',
      h('div.fp-grid',
        text('artist', 'Wykonawca'), text('title', 'Tytuł'), text('album', 'Album'), genre.el, label.el,
        text('lyrics', 'Słowa z tekstu piosenki', 'np. miłość'), text('exclude', 'Bez słów', 'np. remix live'),
        range('year', 'Rok', '', { inputmode: 'numeric' }), range('duration', 'Długość', ' (minuty)'),
        select('bitrate', 'Jakość', QUALITY).el, select('format', 'Format', FORMATS).el, marks ? select('content', 'Treść', CONTENT).el : null,
        tempo ? range('bpm', 'Tempo', ' (BPM)', { inputmode: 'numeric' }) : null),
      marks ? h('p.hint', { testid: 'filter-content-note', text: 'Treść sprawdza automat, więc mógł coś przeoczyć. „Bez wulgaryzmów” pomija utwory niesprawdzone.' }) : null,
      h('label.check-line', has, h('span', { text: 'Tylko utwory z tekstem piosenki' })), lyricsNote,
      h('details.fp-help', { testid: 'filter-help' }, h('summary', { text: 'Ściąga: to samo wpiszesz w polu wyszukiwania' }),
        h('ul', examples.map(([ex, what]) => h('li', h('button.fp-example', { type: 'button', testid: 'filter-example', 'aria-label': `Wstaw ${ex}: ${what}`,
          on: { click: () => set(addExample(get(), ex)) } }, h('code', { text: ex })), h('span.muted', { text: what })))))),
    h('footer.fp-foot',
      h('button.btn.ghost', { type: 'button', testid: 'filter-clear', text: 'Wyczyść', on: { click: () => { later.cancel(); set(''); } } }),
      h('button.btn.primary', { type: 'button', testid: 'filter-done', on: { click: () => close() } }, totalLabel)));
  host.append(el);
  btn.setAttribute('aria-controls', el.id);

  const sync = () => { if (!el.hidden) syncs.forEach((fn) => fn(get())); };
  const outside = (e) => { if ((!host.contains(e.target) || e.target.closest('.look')) && !e.target.closest?.('#search-chips')) close({ focus: false }); };

  function open() {
    el.hidden = false;
    btn.setAttribute('aria-expanded', 'true');
    sync();
    // Na telefonie klawiatura od razu zasłoniłaby panel.
    (matchMedia('(pointer: coarse)').matches ? closeBtn : el.querySelector('.field')).focus({ preventScroll: true });
    document.addEventListener('pointerdown', outside);
    api.genres().then((r) => genre.fill([['', 'Dowolny'], ...r.items.map((g) => [g.name, `${g.name} (${fmtNum(g.track_count)})`])])).catch(() => {});
    api.categories().then((r) => {
      const own = r.items.filter((c) => c.kind === 'label');
      label.el.hidden = !own.length;
      label.fill([['', 'Dowolna'], ...own.map((c) => [c.name, `${c.name} (${fmtNum(c.track_count)})`])]);
    }).catch(() => {});
    api.health().then(({ tracks, with_lyrics: n }) => {
      lyricsNote.textContent = !tracks || n * 2 >= tracks ? ''
        : `Tekst ma ${fmtNum(n)} z ${fmtNum(tracks)} utworów. Więcej: połóż obok utworu plik .lrc lub .txt o tej samej nazwie.`;
    }).catch(() => {});
  }
  function close({ focus = true } = {}) {
    if (el.hidden) return;
    el.hidden = true;
    btn.setAttribute('aria-expanded', 'false');
    document.removeEventListener('pointerdown', outside);
    if (focus) btn.focus();
  }
  el.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' || (e.key === 'Enter' && e.target.matches('input.field'))) { e.preventDefault(); close(); }
  });
  return { open, close, sync, cancel: later.cancel, isOpen: () => !el.hidden };
}
