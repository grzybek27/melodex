// Utwory listy lub ulubionych w wierszach. Odtwarzanie idzie po kolei: po końcu utworu rusza następny z tej strony.
import { h, fmtTime, artistHref } from '../util.js';
import { icon } from './icons.js';
import { cover, trackCover } from './cover.js';
import { playButton, productHref, keyOf, isCurrent } from './product.js';
import { onDownloadClick } from './actions.js';
import { favoriteButton, addButton } from './track-actions.js';
import { demoBadge } from './access.js';
import { session } from '../session.js';
import { player } from '../player.js';

const inOrder = (items) => items.filter((i) => i.track).map((i) => i.track);

/**
 * trackRows(items, {onRemove}) -> {el, draw(items), play(), destroy()}
 * items: [{item_id, track, title, artist}]; track = null, gdy pliku nie ma już w bibliotece.
 */
export function trackRows(items, { onRemove = null } = {}) {
  const el = h('ol.track-rows', { testid: 'track-rows' });

  function removeButton(i) {
    const b = h('button.icon-btn', { type: 'button', testid: 'row-remove', title: 'Usuń z listy', 'aria-label': `Usuń z listy: ${i.artist} – ${i.title}` }, icon('close'));
    b.addEventListener('click', async () => {
      b.disabled = true;
      if (!(await onRemove(i))) b.disabled = false;
    });
    return b;
  }

  function row(i) {
    const t = i.track;
    if (!t) {
      return h('li.track-row.gone', { testid: 'track-row' }, h('span.row-cover', cover({ size: 64, seed: i.artist })),
        h('div.t-text', h('span.t-title', { text: i.title }), h('div.t-sub', { text: `${i.artist} · pliku nie ma już w bibliotece` })),
        onRemove ? removeButton(i) : null);
    }
    const dl = session.canDownload && h('a.icon-btn', { href: t.download_url, download: '', rel: 'nofollow', title: 'Pobierz', 'aria-label': `Pobierz: ${t.artist} – ${t.title}` }, icon('download'));
    if (dl) dl.addEventListener('click', (e) => onDownloadClick(e, t));
    const li = h('li.track-row', { testid: 'track-row', dataset: { cardKey: keyOf(t) } },
      h('span.row-cover', trackCover(t, 64), playButton(t, { cls: 'play-btn.row-play', testid: 'row-play' })),
      h('div.t-text', h('a.t-title', { href: productHref(t), text: t.title }), h('div.t-sub', h('a', { href: artistHref(t), text: t.artist }))),
      session.canDownload ? h('span.row-time', { text: fmtTime(t.duration) }) : demoBadge(),
      h('div.row-actions', favoriteButton(t), addButton(t), dl, onRemove ? removeButton(i) : null));
    li.classList.toggle('is-current', isCurrent(t));
    return li;
  }

  function draw(next) {
    items = next;
    el.replaceChildren(...items.map(row));
    // Usunięto grający utwór: nie ma już przycisku pauzy, więc dźwięk nie może grać dalej.
    if (player.active && !inOrder(items).some(isCurrent)) player.pause();
  }

  const onEnded = () => {
    const tracks = inOrder(items);
    const next = tracks[tracks.findIndex(isCurrent) + 1];
    if (next && tracks.some(isCurrent)) player.playTrack(next);
  };
  player.audio.addEventListener('ended', onEnded);
  el.replaceChildren(...items.map(row));

  return {
    el, draw,
    play() { const [first] = inOrder(items); if (first) player.playTrack(first); },
    destroy() { player.audio.removeEventListener('ended', onEnded); },
  };
}
