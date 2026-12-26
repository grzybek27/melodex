// Ostatnio oglądane utwory. Zostają w tej przeglądarce, osobno dla każdego konta i dla gościa.
import { api } from '../api.js';
import { h, store } from '../util.js';
import { section } from './ui.js';
import { productShelf } from './product.js';
import { session } from '../session.js';

const KEEP = 12;
const key = () => `recent.${session.user?.id ?? 'guest'}`;
const ids = () => { const v = store.get(key(), []); return Array.isArray(v) ? v.filter(Number.isInteger) : []; };

export const remember = (id) => store.set(key(), [id, ...ids().filter((x) => x !== id)].slice(0, KEEP));

/** Półka na stronie głównej albo null. Utwory usunięte z biblioteki znikają z pamięci. */
export async function recentShelf(signal) {
  const want = ids();
  if (!want.length) return null;
  const got = await Promise.all(want.map((id) => api.track(id, signal).catch((e) => {
    if (e.name === 'AbortError') throw e;
    return { gone: e.status === 404, id };
  })));
  const gone = got.filter((t) => t.gone).map((t) => t.id);
  if (gone.length) store.set(key(), ids().filter((id) => !gone.includes(id)));
  const tracks = got.filter((t) => t.title);
  if (!tracks.length) return null;
  const el = section('Ostatnio oglądane', productShelf(tracks), { testid: 'browse-recent' });
  el.querySelector('.section-head').append(h('button.btn.ghost.sm', { type: 'button', testid: 'recent-clear', text: 'Wyczyść', on: { click: () => { store.set(key(), []); el.remove(); } } }));
  return el;
}
