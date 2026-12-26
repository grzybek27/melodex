// Utwory listy lub ulubionych w wierszach. Odtwarzanie idzie po kolei: po końcu utworu rusza następny z tej strony.
import { h, fmtTime, artistHref } from '../util.js';
import { icon } from './icons.js';
import { cover, trackCover } from './cover.js';
import { playButton, productHref, keyOf, isCurrent } from './product.js';
import { onDownloadClick } from './actions.js';
import { favoriteButton, addButton } from './track-actions.js';
import { demoBadge } from './access.js';
import { reorderable } from './reorder.js';
import { session } from '../session.js';
import { player } from '../player.js';

const inOrder = (items) => items.filter((i) => i.track).map((i) => i.track);

/**
 * trackRows(items, {onRemove, onReorder, showAuthor, removeLabel, note, autoNext}) -> {el, items, draw(items), play(), destroy()}
 * note(item): dopisek pod tytułem; autoNext: false, gdy ten sam utwór może wystąpić kilka razy (historia).
 * items: [{item_id, track, title, artist, added_by}]; track = null, gdy pliku nie ma już w bibliotece.
 * onReorder(items) zapisuje kolejność i zwraca, czy się udało; po niepowodzeniu wraca ostatnia zapisana.
 */
export function trackRows(items, { onRemove = null, onReorder = null, showAuthor = false, removeLabel = 'Usuń z listy', note = null, autoNext = true } = {}) {
  const list = h('ol.track-rows', { testid: 'track-rows' });
  const order = onReorder && reorderable(list, { onChange: moved });
  const el = order ? h('div', list, order.live) : list;
  const itemOf = new WeakMap();
  let saved = items, timer = 0, saving = false, gone = false;

  /** Kilka szybkich ruchów zapisuje się jednym zapytaniem, a zapisy nie wyprzedzają się nawzajem. */
  function moved() {
    items = [...list.children].map((li) => itemOf.get(li));
    clearTimeout(timer);
    timer = setTimeout(saveOrder, 500);
  }
  async function saveOrder() {
    clearTimeout(timer);
    timer = 0;
    if (saving) return;
    saving = true;
    const want = items;
    const ok = await onReorder(want);
    saving = false;
    if (ok) saved = want;
    if (items !== want) saveOrder();
    else if (!ok && !gone) draw(saved);
  }
  const extra = (i) => [showAuthor && i.added_by ? h('span', { text: ` · dodane przez: ${i.added_by.name}` }) : null, note ? h('span', { text: ` · ${note(i)}` }) : null];
  const handle = (li, i) => (order ? order.handle(li, `${i.artist} – ${i.title}`) : null);

  function removeButton(i) {
    const b = h('button.icon-btn', { type: 'button', testid: 'row-remove', title: removeLabel, 'aria-label': `${removeLabel}: ${i.artist} – ${i.title}` }, icon('close'));
    b.addEventListener('click', async () => {
      b.disabled = true;
      if (!(await onRemove(i))) b.disabled = false;
    });
    return b;
  }

  function row(i) {
    const li = rowOf(i);
    itemOf.set(li, i);
    if (order) { li.classList.add('movable'); li.prepend(handle(li, i)); }
    return li;
  }

  function rowOf(i) {
    const t = i.track;
    if (!t) {
      return h('li.track-row.gone', { testid: 'track-row' }, h('span.row-cover', cover({ size: 64, seed: i.artist })),
        h('div.t-text', h('span.t-title', { text: i.title }), h('div.t-sub', `${i.artist} · pliku nie ma już w bibliotece`, extra(i))),
        onRemove ? removeButton(i) : null);
    }
    const dl = session.canDownload && h('a.icon-btn', { href: t.download_url, download: '', rel: 'nofollow', title: 'Pobierz', 'aria-label': `Pobierz: ${t.artist} – ${t.title}` }, icon('download'));
    if (dl) dl.addEventListener('click', (e) => onDownloadClick(e, t));
    const li = h('li.track-row', { testid: 'track-row', dataset: { cardKey: keyOf(t) } },
      h('span.row-cover', trackCover(t, 64), playButton(t, { cls: 'play-btn.row-play', testid: 'row-play' })),
      h('div.t-text', h('a.t-title', { href: productHref(t), text: t.title }), h('div.t-sub', h('a', { href: artistHref(t), text: t.artist }), extra(i))),
      session.canDownload ? h('span.row-time', { text: fmtTime(t.duration) }) : demoBadge(),
      h('div.row-actions', favoriteButton(t), addButton(t), dl, onRemove ? removeButton(i) : null));
    li.classList.toggle('is-current', isCurrent(t));
    return li;
  }

  function draw(next) {
    items = saved = next;
    list.replaceChildren(...items.map(row));
    // Usunięto grający utwór: nie ma już przycisku pauzy, więc dźwięk nie może grać dalej.
    if (player.active && !inOrder(items).some(isCurrent)) player.pause();
  }

  const onEnded = () => {
    if (!autoNext) return;
    const tracks = inOrder(items);
    const next = tracks[tracks.findIndex(isCurrent) + 1];
    if (next && tracks.some(isCurrent)) player.playTrack(next);
  };
  player.audio.addEventListener('ended', onEnded);
  list.replaceChildren(...items.map(row));

  return {
    el, draw,
    get items() { return items; },
    play() { const [first] = inOrder(items); if (first) player.playTrack(first); },
    destroy() {
      gone = true;
      order?.destroy();
      if (timer) saveOrder(); // wyjście ze strony tuż po przeciągnięciu nie gubi zmiany
      player.audio.removeEventListener('ended', onEnded);
    },
  };
}
