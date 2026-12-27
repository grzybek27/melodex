// Mikser: wokal i podkład grają razem z jednego pliku, a jeden suwak przechodzi między nimi na żywo.
import { h } from '../util.js';
import { icon } from './icons.js';
import { playButton, keyOf } from './product.js';
import { player } from '../player.js';

const PRESETS = [['Sam wokal', -1], ['Całość', 0], ['Bez wokalu', 1]]; // w kolejności suwaka

/** Oba tory jako osobna wersja utworu dla odtwarzacza. */
export const mixOf = (t, url) => ({ ...t, _key: `${t.id}#mix`, title: `${t.title} (mikser)`, format: 'flac', mix: true, stream_url: url });

/** Głośność jednej ścieżki (karaoke). */
export function partSlider(id, label) {
  const input = h('input.range', { type: 'range', min: '0', max: '1', step: '0.01', testid: `mix-${id}`, 'aria-label': `Głośność: ${label.toLowerCase()}` });
  const value = h('output.practice-value');
  const draw = () => {
    const v = player.levels[id];
    input.value = String(v);
    input.style.setProperty('--p', `${v * 100}%`);
    value.textContent = `${Math.round(v * 100)}%`;
    input.setAttribute('aria-valuetext', value.textContent);
  };
  input.addEventListener('input', () => player.setLevel(id, Number(input.value)));
  player.addEventListener('levels', draw);
  draw();
  return { el: h('label.mix-part', h('span.label', { text: label }), input, value), destroy: () => player.removeEventListener('levels', draw) };
}

/** Jedna oś: -1 = sam wokal, 0 = całość, 1 = sam podkład. Od środka cichnie tylko jedna strona, więc całość gra z pełną głośnością. */
const levelsAt = (x) => ({ vocals: Math.min(1, 1 - x), instrumental: Math.min(1, 1 + x) });
const positionOf = ({ vocals, instrumental }) => instrumental - vocals;
const describe = (x) => {
  const n = Math.round((1 - Math.abs(x)) * 100);
  if (n === 100) return 'Wokal i podkład po równo';
  if (n === 0) return x < 0 ? 'Sam wokal' : 'Sam podkład';
  return x < 0 ? `Wokal 100%, podkład ${n}%` : `Wokal ${n}%, podkład 100%`;
};

function balance() {
  const input = h('input.range.mix-range', { type: 'range', min: '-1', max: '1', step: '0.01', testid: 'mix-balance', 'aria-label': 'Proporcja wokalu i podkładu' });
  const value = h('output.mix-now', { testid: 'mix-now' });
  const draw = () => {
    const x = positionOf(player.levels), p = (x + 1) * 50;
    input.value = String(x);
    input.style.setProperty('--from', `${Math.min(50, p)}%`);
    input.style.setProperty('--to', `${Math.max(50, p)}%`);
    value.textContent = describe(x);
    input.setAttribute('aria-valuetext', value.textContent);
  };
  const set = (x) => { for (const [id, v] of Object.entries(levelsAt(x))) player.setLevel(id, v); };
  // Myszą i palcem łatwo wrócić na sam środek; strzałki przechodzą przez niego co 1%.
  let pointer = false;
  input.addEventListener('pointerdown', () => { pointer = true; });
  for (const end of ['pointerup', 'pointercancel']) input.addEventListener(end, () => { pointer = false; });
  input.addEventListener('input', () => { const x = Number(input.value); set(pointer && Math.abs(x) < 0.05 ? 0 : x); });
  player.addEventListener('levels', draw);
  draw();
  return { set, destroy: () => player.removeEventListener('levels', draw),
    el: h('div.mix-balance', h('span.mix-end', { 'aria-hidden': 'true', text: 'Wokal' }), input, h('span.mix-end', { 'aria-hidden': 'true', text: 'Podkład' }), value) };
}

/** mixerRow(variant, cleanups) — wiersz nad osobnymi ścieżkami. */
export function mixerRow(variant, cleanups) {
  const slider = balance();
  const presets = PRESETS.map(([label, x]) => {
    const b = h('button', { type: 'button', text: label, on: { click: () => slider.set(x) } });
    b.sync = () => b.setAttribute('aria-pressed', String(positionOf(player.levels) === x));
    return b;
  });
  const sync = () => presets.forEach((b) => b.sync());
  player.addEventListener('levels', sync);
  sync();
  cleanups.push(() => { player.removeEventListener('levels', sync); slider.destroy(); });
  return h('div.mixer', { testid: 'mixer', dataset: { cardKey: keyOf(variant) } },
    playButton(variant, { cls: 'play-btn', testid: 'mix-play' }),
    h('div.pr-text', h('b', { text: 'Mikser' }), h('span.muted', { text: 'Przesuń w stronę wokalu albo podkładu, także w trakcie grania.' })),
    h('div.segmented', { role: 'group', 'aria-label': 'Gotowe ustawienia miksera' }, presets),
    slider.el);
}

export const karaokeButton = (onClick) => {
  const b = h('button.btn', { type: 'button', testid: 'karaoke-open' }, icon('mic'), 'Karaoke');
  b.addEventListener('click', onClick);
  return b;
};
