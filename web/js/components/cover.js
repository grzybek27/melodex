// Okładka z leniwym ładowaniem i deterministycznym placeholderem (gradient z hasha wykonawcy + inicjały).
import { h, hash, initials } from '../util.js';
import { icon } from './icons.js';
import { api } from '../api.js';

/** Dwa odcienie z hasha nazwy: ten sam wykonawca = zawsze ten sam gradient. */
export function seedHues(seed = '') {
  const x = hash(seed);
  const h1 = x % 360;
  const h2 = (h1 + 40 + ((x >>> 9) % 100)) % 360;
  return [h1, h2];
}

export function applyGradient(el, seed) {
  const [h1, h2] = seedHues(seed);
  el.style.setProperty('--h1', h1);
  el.style.setProperty('--h2', h2);
}

/**
 * cover({url, size, seed, label, round, eager})
 * url: cover_url z API (bez ?size); seed: zwykle wykonawca; label: tekst do inicjałów.
 */
export function cover({ url, size = 300, seed = '', label = '', round = false, eager = false } = {}) {
  const box = h('div.cover');
  if (round) box.classList.add('round');
  const placeholder = () => {
    box.classList.add('ph');
    applyGradient(box, seed || label);
    box.replaceChildren(label ? h('span.ph-text', { text: initials(label) }) : icon('note'));
  };
  const src = api.coverSrc(url, size);
  if (!src) { placeholder(); return box; }
  const img = h('img', { alt: '', decoding: 'async', loading: eager ? 'eager' : 'lazy', draggable: 'false', width: size, height: size });
  img.addEventListener('load', () => img.classList.add('loaded'), { once: true });
  img.addEventListener('error', placeholder, { once: true });
  img.src = src;
  box.append(img);
  return box;
}

export const trackCover = (t, size = 300, opts = {}) =>
  cover({ url: t.cover_url, size, seed: t.artist, label: t.artist && t.artist !== 'Nieznany wykonawca' ? t.artist : t.title, ...opts });

export const artistCover = (a, size = 300, opts = {}) =>
  cover({ url: a.cover_track_id ? api.trackCoverUrl(a.cover_track_id) : null, size, seed: a.name, label: a.name, round: true, ...opts });
