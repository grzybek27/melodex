// Wykresy statystyk: ręczny SVG/HTML bez bibliotek. Jedna seria = jeden kolor (--series);
// kategorie (donut) w stałej kolejności zwalidowanej palety, nadmiar składany w „Inne”.
// Każdy wykres: podpisane wartości, tooltip po najechaniu/fokusie, tabela danych w <details>.
import { h, fmtNum } from './util.js';
import { withTip } from './components/toast.js';

const SVG = 'http://www.w3.org/2000/svg';
const s = (tag, attrs = {}) => {
  const el = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
  return el;
};

// Paleta kategoryczna (wartości dla obu motywów w app.css), kolejność stała — nigdy nie cyklujemy.
const CATEGORICAL = [1, 2, 3, 4, 5].map((n) => `var(--cat-${n})`);
const MAX_SLICES = CATEGORICAL.length;

const pct = (v, total) => (total ? Math.round((v / total) * 1000) / 10 : 0);
const pctStr = (v, total) => `${pct(v, total).toLocaleString('pl-PL')}%`;

function tipContent(label, value, total, unit) {
  return [h('b', { text: label }), ` · ${fmtNum(value)}${unit ? ' ' + unit : ''}`, total ? ` (${pctStr(value, total)})` : ''];
}

export function dataTable(items, cols = ['Kategoria', 'Liczba']) {
  return h('details', h('summary', { text: 'Pokaż jako tabelę' }),
    h('table.data-table',
      h('thead', h('tr', cols.map((c) => h('th', { scope: 'col', text: c })))),
      h('tbody', items.map((it) => h('tr', h('td', { text: it.name }), h('td', { text: fmtNum(it.count) }))))));
}

export function chartCard(title, sub, body, { wide = false, testid, table } = {}) {
  const card = h('section.chart-card', { testid: testid || 'chart', 'aria-label': title },
    h('h3', { text: title }), sub ? h('p.chart-sub', { text: sub }) : null, body, table || null);
  if (wide) card.classList.add('wide');
  return card;
}

/** Słupki poziome (ranking). items: [{name, count, href?}] */
export function hbars(items, { unit = '' } = {}) {
  const max = Math.max(1, ...items.map((i) => i.count));
  const total = items.reduce((a, i) => a + i.count, 0);
  return h('div.hbars', { role: 'list' }, items.map((it) => {
    const bar = h('div.hb-bar', { style: { width: `${(it.count / max) * 100}%` } });
    const track = withTip(h('div.hb-track', { tabindex: '0', role: 'img', 'aria-label': `${it.name}: ${fmtNum(it.count)}` }, bar),
      () => tipContent(it.name, it.count, total, unit));
    const label = it.href ? h('a.hb-label', { href: it.href, text: it.name, title: it.name }) : h('span.hb-label', { text: it.name, title: it.name });
    return h('div.hb-row', { role: 'listitem' }, label, track, h('span.hb-val', { text: fmtNum(it.count) }));
  }));
}

/** Kolumny (rozkład). Wartości podpisane, gdy kolumn jest mało; przy wielu tylko tooltip + co n-ty podpis osi. */
export function columns(items, { unit = 'utw.', height = 180 } = {}) {
  const max = Math.max(1, ...items.map((i) => i.count));
  const total = items.reduce((a, i) => a + i.count, 0);
  const labelVals = items.length <= 12;
  const every = Math.ceil(items.length / (matchMedia('(max-width: 767px)').matches ? 6 : 12)); // na telefonie podpisy by się stykały
  const nice = niceMax(max);
  const wrap = h('div.cols-wrap');
  const plot = h('div.cols', { style: { height: `${height}px` }, role: 'list' });
  for (const f of [0.5, 1]) {
    plot.append(h('div.gridline', { style: { bottom: `${f * 100}%` }, 'aria-hidden': 'true' }, h('span', { text: fmtNum(Math.round(nice * f)) })));
  }
  for (const it of items) {
    const col = withTip(h('div.col', { tabindex: '0', role: 'listitem', 'aria-label': `${it.name}: ${fmtNum(it.count)}` },
      labelVals ? h('span.col-val', { text: fmtNum(it.count) }) : null,
      it.count ? h('div.col-bar', { style: { height: `${(it.count / nice) * 100}%` } }) : null),
    () => tipContent(it.name, it.count, total, unit));
    plot.append(col);
  }
  const labels = h('div.col-labels', { 'aria-hidden': 'true' }, items.map((it, i) => h('span', { text: i % every === 0 ? it.name : '' })));
  wrap.append(plot, labels);
  return wrap;
}

function niceMax(v) {
  const p = 10 ** Math.floor(Math.log10(v));
  for (const m of [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (m * p >= v) return m * p;
  return v;
}

/** Donut udziałów (formaty). Maks. 5 kategorii, reszta jako „Inne”. Legenda z wartościami i procentami. */
export function donut(items, { unit = 'utw.', center = 'utworów' } = {}) {
  let data = items.filter((i) => i.count > 0).sort((a, b) => b.count - a.count);
  if (data.length > MAX_SLICES) {
    const rest = data.slice(MAX_SLICES - 1).reduce((a, i) => a + i.count, 0);
    data = [...data.slice(0, MAX_SLICES - 1), { name: 'Inne', count: rest }];
  }
  const total = data.reduce((a, i) => a + i.count, 0);
  const size = 180, r = 70, sw = 26, C = 2 * Math.PI * r;
  const svg = s('svg', { viewBox: `0 0 ${size} ${size}`, width: size, height: size, class: 'donut', role: 'img',
    'aria-label': data.map((d) => `${d.name} ${pctStr(d.count, total)}`).join(', ') });
  svg.append(s('circle', { cx: size / 2, cy: size / 2, r, fill: 'none', style: 'stroke: var(--donut-bg)', 'stroke-width': sw }));
  let off = 0;
  const gap = data.length > 1 ? 2 : 0; // 2 px odstępu w kolorze tła między wycinkami
  data.forEach((d, i) => {
    const len = (d.count / total) * C;
    const seg = s('circle', {
      cx: size / 2, cy: size / 2, r, fill: 'none', style: `stroke: ${CATEGORICAL[i]}`, 'stroke-width': sw,
      'stroke-dasharray': `${Math.max(0, len - gap)} ${C - Math.max(0, len - gap)}`,
      'stroke-dashoffset': -off, transform: `rotate(-90 ${size / 2} ${size / 2})`, tabindex: '0', class: 'donut-seg',
    });
    seg.append(s('title'));
    seg.firstChild.textContent = `${d.name}: ${fmtNum(d.count)} (${pctStr(d.count, total)})`;
    withTip(seg, () => tipContent(d.name, d.count, total, unit));
    svg.append(seg);
    off += len;
  });
  const t1 = s('text', { x: size / 2, y: size / 2 - 2, 'text-anchor': 'middle', class: 'donut-num' });
  t1.textContent = fmtNum(total);
  const t2 = s('text', { x: size / 2, y: size / 2 + 18, 'text-anchor': 'middle', class: 'donut-lbl' });
  t2.textContent = center;
  svg.append(t1, t2);

  const legend = h('ul.legend', data.map((d, i) => h('li',
    h('i.swatch', { style: { background: CATEGORICAL[i] }, 'aria-hidden': 'true' }),
    h('span.lg-name', { text: d.name }),
    h('span.lg-val', { text: `${fmtNum(d.count)} · ${pctStr(d.count, total)}` }))));
  return h('div.donut-wrap', svg, legend);
}

export function kpi(label, value, sub) {
  return h('div.kpi', { testid: 'kpi' }, h('div.kpi-label', { text: label }), h('div.kpi-value', { text: value }), sub ? h('div.kpi-sub', { text: sub }) : null);
}
