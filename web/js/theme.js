// Wygląd: motyw (Systemowy / Ciemny / Jasny), duży kontrast i kolory dla płócien. Samo ustawianie: theme-boot.js.
import { h, store } from './util.js';
import { icon } from './components/icons.js';

const MODES = [['system', 'Systemowy'], ['dark', 'Ciemny'], ['light', 'Jasny']];
const state = document.documentElement.dataset;

function choose(key, value) {
  store.set(key, value);
  window.melodexTheme({ [key]: value });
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

/** Wybór motywu i duży kontrast; ten sam w górnym pasku i na stronie konta. Zmiany działają od razu. */
function themeControls(signal) {
  const modes = MODES.map(([mode, text]) => h('button', { type: 'button', testid: `theme-${mode}`, text, on: { click: () => choose('theme', mode) } }));
  const high = h('input', { type: 'checkbox', role: 'switch', testid: 'theme-contrast', on: { change: () => choose('contrast', high.checked) } });
  const draw = () => {
    modes.forEach((b, i) => b.setAttribute('aria-pressed', String(MODES[i][0] === state.themeMode)));
    high.checked = state.contrast === 'high';
  };
  document.addEventListener('melodex:theme', draw, { signal });
  draw();
  return h('div.theme-controls', { testid: 'theme-controls' },
    h('div.segmented.theme-pick', { role: 'group', 'aria-label': 'Motyw' }, modes),
    h('label.check-row', high, h('span', h('b', { text: 'Duży kontrast' }), h('span.muted', { text: 'Czerń i biel, wyraźne obrysy i podkreślone linki. Działa z każdym motywem.' }))),
    h('p.muted', { text: 'Dotyczy tylko tej przeglądarki. „Systemowy” zmienia się razem z ustawieniem urządzenia.' }));
}

/** Ikona „Wygląd” w górnym pasku z rozwijanym panelem; dla każdego, także bez konta. */
export function themeMenu() {
  const menu = h('div.look-menu', { id: 'look-menu', role: 'group', 'aria-label': 'Wygląd', testid: 'theme-menu', hidden: true }, themeControls());
  const btn = h('button.icon-btn.round', { type: 'button', testid: 'theme-open', title: 'Wygląd: motyw i kontrast', 'aria-label': 'Wygląd: motyw i kontrast', 'aria-expanded': 'false', 'aria-controls': menu.id }, icon('contrast'));
  const host = h('div.look', btn, menu);
  const outside = (e) => { if (!host.contains(e.target)) show(false); };
  const escape = (e) => {
    if (e.key !== 'Escape') return;
    e.preventDefault();
    show(false);
    btn.focus();
  };
  function show(on) {
    menu.hidden = !on;
    btn.setAttribute('aria-expanded', String(on));
    const listen = on ? 'addEventListener' : 'removeEventListener';
    document[listen]('pointerdown', outside);
    document[listen]('keydown', escape, true); // także gdy po kliknięciu w opis nic nie ma fokusu
  }
  btn.addEventListener('click', () => show(menu.hidden));
  host.addEventListener('focusout', (e) => { if (e.relatedTarget && !host.contains(e.relatedTarget)) show(false); }); // Tab poza panel
  return host;
}

/** Karta „Wygląd” na stronie konta. */
export const themeCard = (signal) => h('section.card-panel', { testid: 'theme-card' }, h('h2', { text: 'Wygląd' }), themeControls(signal));
