// Motyw: wybór (Systemowy / Ciemny / Jasny), szybki przełącznik i kolory dla płócien. Samo ustawianie: theme-boot.js.
import { h, store } from './util.js';
import { icon } from './components/icons.js';

const MODES = [['system', 'Systemowy'], ['dark', 'Ciemny'], ['light', 'Jasny']];
const state = document.documentElement.dataset;

function setTheme(mode) {
  store.set('theme', mode);
  window.melodexTheme(mode);
}

/** Kolory z CSS dla <canvas>; po zmianie motywu każde płótno dostaje zdarzenie „melodex:theme” i rysuje się od nowa. */
const COLORS = { from: '--wave-1', to: '--wave-2', rest: '--wave-rest', hover: '--wave-hover', range: '--wave-range', light: '--viz-l' };
let cache = null;
export function canvasColors() {
  if (!cache) {
    const css = getComputedStyle(document.documentElement);
    cache = Object.fromEntries(Object.entries(COLORS).map(([k, v]) => [k, css.getPropertyValue(v).trim()]));
  }
  return cache;
}
document.addEventListener('melodex:theme', () => {
  cache = null;
  document.querySelectorAll('canvas').forEach((c) => c.dispatchEvent(new Event('melodex:theme')));
});

/** Przełącznik „Jasny motyw” dla każdego, także bez konta. Na telefonie z podpisem. */
export function themeButton({ cls, text = false, testid }) {
  const b = h(`button.${cls || 'theme-btn'}`, { type: 'button', testid, title: 'Jasny motyw', 'aria-label': 'Jasny motyw' }, icon('sun'), text ? h('span', { text: 'Jasny motyw' }) : null);
  const draw = () => b.setAttribute('aria-pressed', String(state.theme === 'light'));
  b.addEventListener('click', () => setTheme(state.theme === 'light' ? 'dark' : 'light'));
  document.addEventListener('melodex:theme', draw); // przycisk żyje tak długo jak strona
  draw();
  return b;
}

/** Karta „Wygląd” na stronie konta. */
export function themeCard(signal) {
  const buttons = MODES.map(([mode, text]) => h('button', { type: 'button', testid: `theme-${mode}`, text, on: { click: () => setTheme(mode) } }));
  const draw = () => buttons.forEach((b, i) => b.setAttribute('aria-pressed', String(MODES[i][0] === state.themeMode)));
  document.addEventListener('melodex:theme', draw, { signal });
  draw();
  return h('section.card-panel', { testid: 'theme-card' }, h('h2', { text: 'Wygląd' }),
    h('p.muted', { text: 'Dotyczy tylko tej przeglądarki. „Systemowy” zmienia się razem z ustawieniem urządzenia.' }),
    h('div.segmented.theme-pick', { role: 'group', 'aria-label': 'Motyw' }, buttons));
}
