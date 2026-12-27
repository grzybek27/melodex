// Mikser: wokal i podkład grają razem z jednego pliku, a suwaki ustawiają ich głośność na żywo.
import { h } from '../util.js';
import { icon } from './icons.js';
import { playButton, keyOf } from './product.js';
import { player } from '../player.js';

const PARTS = [['vocals', 'Wokal'], ['instrumental', 'Podkład']];
const PRESETS = [['Całość', 1, 1], ['Bez wokalu', 0, 1], ['Sam wokal', 1, 0]];

/** Oba tory jako osobna wersja utworu dla odtwarzacza. */
export const mixOf = (t, url) => ({ ...t, _key: `${t.id}#mix`, title: `${t.title} (mikser)`, format: 'flac', mix: true, stream_url: url });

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

/** mixerRow(variant, cleanups) — wiersz nad osobnymi ścieżkami. */
export function mixerRow(variant, cleanups) {
  const parts = PARTS.map(([id, label]) => partSlider(id, label));
  const presets = PRESETS.map(([label, v, i]) => {
    const b = h('button', { type: 'button', text: label });
    b.addEventListener('click', () => { player.setLevel('vocals', v); player.setLevel('instrumental', i); });
    b.sync = () => b.setAttribute('aria-pressed', String(player.levels.vocals === v && player.levels.instrumental === i));
    return b;
  });
  const sync = () => presets.forEach((b) => b.sync());
  player.addEventListener('levels', sync);
  sync();
  cleanups.push(() => { player.removeEventListener('levels', sync); parts.forEach((p) => p.destroy()); });
  return h('div.mixer', { testid: 'mixer', dataset: { cardKey: keyOf(variant) } },
    playButton(variant, { cls: 'play-btn', testid: 'mix-play' }),
    h('div.pr-text', h('b', { text: 'Mikser' }), h('span.muted', { text: 'Wokal i podkład razem. Głośność zmienisz w trakcie.' })),
    h('div.segmented', { role: 'group', 'aria-label': 'Gotowe ustawienia miksera' }, presets),
    h('div.mix-parts', parts.map((p) => p.el)));
}

export const karaokeButton = (onClick) => {
  const b = h('button.btn', { type: 'button', testid: 'karaoke-open' }, icon('mic'), 'Karaoke');
  b.addEventListener('click', onClick);
  return b;
};
