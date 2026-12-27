// Oznaczenie treści: słowami na kaflu, „E” na liście, opis na stronie utworu. Wynik zwykle ustala automat, więc nigdy nie obiecujemy, że utwór jest „czysty”.
import { h } from '../util.js';
import { icon } from './icons.js';

export const KINDS = { vulgar: 'Wulgaryzmy', sex: 'Seks', violence: 'Przemoc', drugs: 'Narkotyki', alcohol: 'Alkohol', hate: 'Nienawiść i poniżanie', selfharm: 'Samobójstwo i samookaleczenie' };
/** Rodzaj w wyszukiwarce, np. treść:przemoc. */
export const KIND_WORD = { vulgar: 'wulgaryzmy', sex: 'seks', violence: 'przemoc', drugs: 'narkotyki', alcohol: 'alkohol', hate: 'nienawiść', selfharm: 'samobójstwo' };
/** Na kaflu mieszczą się tylko krótkie nazwy. */
const SHORT = { hate: 'Nienawiść', selfharm: 'Samobójstwo' };
export const kindNames = (kinds) => kinds.map((k) => KINDS[k] || k).join(', ');
const REASON = { no_text: 'nie mamy tekstu tego utworu', waiting: 'tekst czeka na sprawdzenie', language: 'umiemy sprawdzać tylko teksty po polsku i angielsku' };

/** Sam alkohol nie wystarcza na „E”: jest w co drugiej piosence biesiadnej, więc znak przestałby cokolwiek znaczyć. */
const marked = (t) => !!t.content?.checked && t.content.kinds.some((k) => k !== 'alcohol');

/** Wiersz na kaflu, krótki; null, gdy oznaczanie jest wyłączone. Reszta wyjaśnień jest na stronie utworu. */
export function contentTile(t) {
  const c = t.content;
  if (!c) return null;
  const text = !c.checked ? 'Treść niesprawdzona' : c.kinds.length ? c.kinds.map((k) => SHORT[k] || KINDS[k] || k).join(', ') : 'Bez uwag do treści';
  return h('p.pc-content', { testid: 'content-tile', class: marked(t) ? 'is-marked' : '' }, marked(t) ? h('span.e-mark', { 'aria-hidden': 'true', text: 'E' }) : null, h('span.sr-only', { text: 'Treść: ' }), text);
}

/** „E” albo null. */
export function contentBadge(t) {
  if (!marked(t)) return null;
  const label = `Kontrowersyjne treści: ${kindNames(t.content.kinds)}`;
  return h('span.e-mark', { role: 'img', testid: 'content-badge', 'aria-label': label, title: label, text: 'E' });
}

/** Wiersz na stronie utworu; null, gdy oznaczanie jest wyłączone albo serwer go nie zna. */
export function contentLine(t) {
  const c = t.content;
  if (!c) return null;
  const by = c.source === 'manual' ? 'Sprawdził administrator.' : 'Sprawdzone automatycznie, może zawierać błędy.';
  const [mark, title, note] = !c.checked ? [icon('info'), 'Treść niesprawdzona', `${REASON[c.reason] || REASON.waiting}.`]
    : c.kinds.length ? [contentBadge(t) || icon('info'), kindNames(c.kinds), by]
      : [icon('info'), 'Nie znaleziono kontrowersyjnych treści', c.source === 'manual' ? by : 'Sprawdzone automatycznie, coś mogło umknąć.'];
  return h('div.content-line', { testid: 'content-line' }, mark, h('span', h('b', { text: title }), ` · ${note}`));
}
