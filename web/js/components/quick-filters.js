// Szybkie filtry kategorii: lata, jakość, „z tekstem”, treść. Stan jest w adresie, a serwer dostaje go w składni wyszukiwarki (`q`).
import { h } from '../util.js';
import { icon } from './icons.js';
import { parseHash } from '../router.js';
import { applyQuery } from './sort-control.js';

const LOSSLESS = ['flac', 'wav'];
const lossless = (t) => LOSSLESS.includes(t.format);
const good = (t) => t.bitrate >= 256 || lossless(t); // jak kategoria „Hi-Fi” na serwerze
const NONE = { year: '', quality: '', lyrics: '', content: '' };

/** Filtry z adresu; wartości spoza listy są pomijane. */
export function readFilters(query) {
  const ok = (key, re) => { const v = query.get(key) || ''; return re.test(v) ? v : ''; };
  return { year: ok('year', /^\d{4}(-\d{4})?$/), quality: ok('quality', /^(256|lossless)$/), lyrics: ok('lyrics', /^1$/), content: ok('content', /^(polite|checked)$/) };
}

/** Filtry -> `q`. Same pola, bez słów, więc serwer zostawia domyślną kolejność kategorii. */
export const filterQuery = ({ year, quality, lyrics, content }) => [
  year && `rok:${year}`,
  quality === '256' && `bitrate:>=256 LUB format:${LOSSLESS}`,
  quality === 'lossless' && `format:${LOSSLESS}`,
  lyrics && 'ma:tekst',
  content && `treść:${content === 'polite' ? 'bez-wulgaryzmów' : 'sprawdzona'}`,
].filter(Boolean).join(' ');

/** Odwrotnie: filtry, które dają to zapytanie; null, gdy nie da się go nimi zapisać. */
export function filtersOf(q) {
  const has = (text) => ` ${q} `.includes(` ${text} `), one = (key, values) => values.find((v) => has(filterQuery({ [key]: v }))) || '';
  const f = { year: /(?:^| )rok:(\d{4}(?:-\d{4})?)(?= |$)/.exec(q)?.[1] || '', quality: one('quality', ['256', 'lossless']), lyrics: one('lyrics', ['1']), content: one('content', ['polite', 'checked']) };
  return filterQuery(f) === q ? f : null;
}

/** Co da się zawęzić: opcja ma sens, gdy pasuje do części utworów, a nie do żadnego albo do wszystkich. */
export function filterFacts({ items, total }) {
  const count = (fn) => items.filter(fn).length;
  const some = (n) => n > 0 && n < items.length;
  const all = [...new Set(items.map((t) => t.year).filter((y) => y >= 1900 && y <= 2100))].sort((a, b) => b - a);
  const decades = [...new Set(all.map((y) => Math.floor(y / 10) * 10))];
  const years = decades.length > 1 ? decades.map((d) => `${d}-${d + 9}`) : all.length > 1 ? all.map(String) : [];
  const hq = count(good), exact = count(lossless);
  return { total, years, 256: some(hq) && hq !== exact, lossless: some(exact), lyrics: some(count((t) => t.has_lyrics)),
    polite: some(count((t) => t.content?.checked && !t.content.kinds.includes('vulgar'))), checked: some(count((t) => t.content?.checked)) };
}

function yearLabel(v) {
  const [a, b] = v.split('-').map(Number);
  return !b ? v : a % 10 === 0 && b === a + 9 ? `Lata ${a}.` : `${a}–${b}`;
}

/** Rząd filtrów; `paint(filters)` ustawia stan z adresu, `clear()` wyłącza wszystkie. */
export function quickFilters(facts) {
  let state = NONE;
  const year = h('select.field', { 'aria-label': 'Rok wydania', testid: 'filter-year', on: { change: () => set({ year: year.value }) } });
  const toggles = [['quality', '256', 'Od 256 kb/s', 'filter-256'], ['quality', 'lossless', 'Bezstratne', 'filter-lossless'], ['lyrics', '1', 'Z tekstem', 'filter-lyrics'],
    ['content', 'polite', 'Bez wulgaryzmów', 'filter-polite'], ['content', 'checked', 'Tylko sprawdzone', 'filter-checked']].map(([key, value, text, testid]) => ({
    key, value, offered: facts?.[key === 'lyrics' ? key : value],
    b: h('button.chip', { type: 'button', testid, on: { click: () => set({ [key]: state[key] === value ? '' : value }) } }, icon('check'), h('span', { text })),
  }));
  const off = h('button.chip.clear', { type: 'button', testid: 'filter-clear', text: 'Wyczyść filtry', on: { click: () => clear() } });
  const el = h('div.quick-filters', { role: 'group', 'aria-label': 'Filtry', testid: 'quick-filters' }, year, toggles.map((t) => t.b), off);

  function set(part) {
    paint({ ...state, ...part }); // od razu, zanim przyjdzie lista: szybkie drugie kliknięcie widzi pierwsze
    const p = parseHash().query;
    for (const [k, v] of Object.entries(state)) if (v) p.set(k, v); else p.delete(k);
    applyQuery(p);
  }
  function clear() {
    set(NONE);
    [year, ...toggles.map((t) => t.b)].find((x) => !x.hidden)?.focus(); // kliknięty przycisk właśnie zniknął
  }
  /** Włączony filtr widać zawsze, także gdy nie ma go wśród propozycji (np. zakres lat z linku). */
  function paint(next) {
    state = next;
    const years = facts?.years || [], list = !state.year || years.includes(state.year) ? years : [state.year, ...years];
    year.replaceChildren(...['', ...list].map((v) => h('option', { value: v, text: v ? yearLabel(v) : 'Wszystkie lata' })));
    year.value = state.year;
    year.hidden = !list.length;
    for (const { b, key, value, offered } of toggles) {
      const on = state[key] === value;
      b.setAttribute('aria-pressed', String(on));
      b.hidden = !offered && !on;
    }
    off.hidden = !Object.values(state).some(Boolean);
    el.hidden = [...el.children].every((x) => x.hidden);
  }
  paint(state);
  return { el, paint, clear };
}
