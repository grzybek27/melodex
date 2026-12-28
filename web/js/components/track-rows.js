// Utwory listy lub ulubionych w wierszach. Odtwarzanie idzie po kolei: po końcu utworu rusza następny z tej strony.
import { h, fmtTime, artistHref } from '../util.js';
import { icon } from './icons.js';
import { cover, trackCover } from './cover.js';
import { playButton, productHref, keyOf, isCurrent } from './product.js';
import { onDownloadClick } from './actions.js';
import { favoriteButton, addButton } from './track-actions.js';
import { contentBadge } from './content-mark.js';
import { hiddenBadge } from './visibility.js';
import { demoBadge } from './access.js';
import { reorderable } from './reorder.js';
import { selectable } from './select.js';
import { session } from '../session.js';
import { player } from '../player.js';

const inOrder = (items) => items.filter((i) => i.track).map((i) => i.track);

/**
 * trackRows(items, {onRemove, onReorder, showAuthor, removeLabel, note, autoNext, pick}) -> {el, items, visible, draw(items), arrange(fn), setOrder(items), play(), destroy()}
 * items: kolejność listy; visible: to, co widać po filtrze i sortowaniu, i tak też gra.
 * arrange(fn): sam widok, bez zapisu; fn(items) -> {order, match(item) | null}, null przywraca kolejność listy. setOrder zapisuje przez onReorder.
 * pick(item): czy wiersz da się zaznaczyć (select.js).
 * note(item): dopisek pod tytułem; autoNext: false, gdy ten sam utwór może wystąpić kilka razy (historia).
 * items: [{item_id, track, title, artist, added_by}]; track = null, gdy pliku nie ma już w bibliotece.
 * onReorder(items) zapisuje kolejność i zwraca, czy się udało; po niepowodzeniu wraca ostatnia zapisana.
 */
export function trackRows(items, { onRemove = null, onReorder = null, showAuthor = false, removeLabel = 'Usuń z listy', note = null, autoNext = true, pick = null } = {}) {
  const list = h('ol.track-rows', { testid: 'track-rows' });
  const order = onReorder && reorderable(list, { onChange: moved });
  const el = order ? h('div', list, order.live) : list;
  const itemOf = new WeakMap(), made = new WeakMap(); // wiersz -> pozycja i odwrotnie: gotowe wiersze są używane ponownie
  let visible = items, arranged = null;
  let saved = items, timer = 0, saving = null, gone = false;

  /** Kilka szybkich ruchów zapisuje się jednym zapytaniem, a zapisy nie wyprzedzają się nawzajem. */
  function moved() {
    items = visible = [...list.children].map((li) => itemOf.get(li)); // przeciągać można tylko w kolejności listy
    clearTimeout(timer);
    timer = setTimeout(saveOrder, 500);
  }
  async function saveOrder() {
    clearTimeout(timer);
    timer = 0;
    saving ||= send();
    try { return await saving; } finally { saving = null; }
  }
  async function send() {
    let want, ok;
    do {
      want = items;
      ok = await onReorder(want);
      if (ok) saved = want;
    } while (items !== want);
    if (!ok && !gone) draw(saved);
    return ok;
  }
  const extra = (i) => [showAuthor && i.added_by ? h('span', { text: ` · dodane przez: ${i.added_by.name}` }) : null, note ? h('span', { text: ` · ${note(i)}` }) : null];
  const handle = (li, i) => (order ? order.handle(li, `${i.artist} – ${i.title}`) : null);

  function removeButton(i) {
    const b = h('button.icon-btn', { type: 'button', testid: 'row-remove', title: removeLabel, 'aria-label': `${removeLabel}: ${i.artist} – ${i.title}` }, icon('close'));
    b.addEventListener('click', async () => {
      const li = b.closest('li'), near = (step) => { let x = li[step]; while (x?.hidden) x = x[step]; return x; };
      const next = near('nextElementSibling') || near('previousElementSibling');
      b.disabled = true;
      if (!(await onRemove(i))) { b.disabled = false; return; }
      // Przycisk zniknął razem z wierszem: z klawiatury usuwa się dalej od tego samego miejsca.
      if (document.activeElement === document.body) next?.querySelector('[data-testid="row-remove"]')?.focus({ preventScroll: true });
    });
    return b;
  }

  function row(i) {
    if (made.has(i)) return made.get(i);
    const li = rowOf(i);
    itemOf.set(li, i);
    made.set(i, li);
    if (pick?.(i)) selectable(li, i);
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
      h('div.t-text', h('a.t-title', { href: productHref(t), text: t.title }), h('div.t-sub', hiddenBadge(t), contentBadge(t), h('a', { href: artistHref(t), text: t.artist }), extra(i))),
      session.canDownload ? h('span.row-time', { text: fmtTime(t.duration) }) : demoBadge(),
      h('div.row-actions', favoriteButton(t), addButton(t), dl, onRemove ? removeButton(i) : null));
    li.classList.toggle('is-current', isCurrent(t));
    return li;
  }

  /** Rusza tylko to, co się zmieniło. Odfiltrowane wiersze zostają w drzewie, ukryte, więc serduszka i odsłuch odświeżają się same. */
  function layout() {
    const view = arranged?.(items);
    const order = view?.order || items;
    visible = view?.match ? order.filter(view.match) : order;
    const seen = new Set(visible), rows = order.map(row), keep = new Set(rows);
    for (const li of [...list.children]) if (!keep.has(li)) li.remove();
    let at = list.firstElementChild;
    rows.forEach((li, n) => {
      li.hidden = !seen.has(order[n]);
      if (li === at) at = at.nextElementSibling; else list.insertBefore(li, at);
    });
    list.classList.toggle('arranged', !!view);
  }

  function draw(next) {
    items = saved = next;
    layout();
    // Usunięto grający utwór: nie ma już przycisku pauzy, więc dźwięk nie może grać dalej.
    if (player.active && !inOrder(items).some(isCurrent)) player.pause();
  }

  const onEnded = () => {
    if (!autoNext) return;
    // Utwór schowany przez filtr gra dalej z listą: szukanie w trakcie słuchania nie przerywa muzyki.
    const tracks = inOrder(inOrder(visible).some(isCurrent) ? visible : items);
    const next = tracks[tracks.findIndex(isCurrent) + 1];
    if (next && tracks.some(isCurrent)) player.playTrack(next);
  };
  player.audio.addEventListener('ended', onEnded);
  layout();

  return {
    el, draw,
    get items() { return items; },
    get visible() { return visible; },
    canPick: (i) => !!pick?.(i),
    arrange(fn) { arranged = fn; layout(); },
    setOrder(next) { items = next; layout(); return saveOrder(); },
    play() { const [first] = inOrder(visible); if (first) player.playTrack(first); },
    destroy() {
      gone = true;
      order?.destroy();
      if (timer) saveOrder(); // wyjście ze strony tuż po przeciągnięciu nie gubi zmiany
      player.audio.removeEventListener('ended', onEnded);
    },
  };
}
