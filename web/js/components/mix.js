// Podobnie brzmiące utwory (analiza dźwięku z Navidrome) i „Włącz miks”: ten utwór i podobne, zagrane po kolei.
import { api } from '../api.js';
import { h, nTracks } from '../util.js';
import { icon } from './icons.js';
import { section } from './ui.js';
import { productShelf } from './product.js';
import { trackRows } from './track-rows.js';
import { addToListDialog } from './lists.js';
import { signedIn } from './track-actions.js';
import { toastError } from './toast.js';
import { player } from '../player.js';

const MIX = 50;

/** Sekcja na stronę utworu albo null, gdy serwer nie zna podobnych. Miks gra jak lista: dopóki jest się na tej stronie. */
export async function soundsLike(t, signal, cleanups) {
  const { items } = await api.similar(t.id, 12, signal);
  if (!items.length) return null;
  const start = h('button.btn.sm', { type: 'button', testid: 'mix-start' }, icon('play'), 'Włącz miks');
  const host = h('div');
  let rows = null;

  function close() {
    if (!rows) return;
    const playing = player.current;
    rows.destroy();
    rows = null;
    host.replaceChildren();
    start.hidden = false;
    if (playing && playing.id !== t.id) player.pause(); // przycisk pauzy zniknął razem z listą
  }
  cleanups.push(() => rows?.destroy());

  start.addEventListener('click', async () => {
    start.disabled = true;
    try {
      const more = (await api.similar(t.id, MIX, signal)).items;
      const tracks = [t, ...(more.length ? more : items)];
      rows = trackRows(tracks.map((track) => ({ track, title: track.title, artist: track.artist })));
      const scroller = h('div.mix-rows', { tabindex: '0', role: 'group', 'aria-label': 'Utwory miksu' }, rows.el);
      host.replaceChildren(h('div.mix.card-panel', { testid: 'mix' },
        h('div.section-head', h('div', h('h3', { text: 'Miks' }), h('p.muted', { text: `${nTracks(tracks.length)}. Grają po kolei, dopóki jesteś na tej stronie.` })),
          h('div.actions-inline', h('button.btn.sm', { type: 'button', testid: 'mix-save', on: { click: () => { if (signedIn('dodawać utwory do list')) addToListDialog(tracks); } } }, icon('listAdd'), 'Dodaj do listy'),
            h('button.icon-btn', { type: 'button', testid: 'mix-close', title: 'Zamknij miks', 'aria-label': 'Zamknij miks', on: { click: () => { close(); start.focus(); } } }, icon('close')))), scroller));
      start.hidden = true;
      rows.play();
      scroller.focus({ preventScroll: true });
    } catch (e) { if (e.name !== 'AbortError') toastError(e, 'Nie udało się przygotować miksu'); } finally { start.disabled = false; }
  });

  // Grający utwór ma być widoczny na przewijanej liście; sama strona się nie rusza.
  const follow = () => {
    const box = host.querySelector('.mix-rows'), li = box?.querySelector('.is-current');
    if (li) box.scrollTop = li.offsetTop - box.offsetTop - 60;
  };
  player.addEventListener('track', follow);
  cleanups.push(() => player.removeEventListener('track', follow));

  const el = section('Podobnie brzmiące', [host, productShelf(items)], { testid: 'sounds-like' });
  el.querySelector('.section-head').append(start);
  return el;
}
