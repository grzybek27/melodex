// Oceny: średnia na kaflu i stronie utworu oraz własna ocena w gwiazdkach.
import { h, plural } from '../util.js';
import { icon } from './icons.js';
import { accounts } from '../accounts-api.js';
import { session } from '../session.js';
import { signedIn, actionFailed } from './track-actions.js';

const avg = (r) => r.average.toLocaleString('pl-PL', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const votes = (n) => plural(n, 'ocena', 'oceny', 'ocen');

/** Mała średnia na kaflu; null, gdy nikt jeszcze nie ocenił. */
export const ratingBadge = (t) => (t.rating?.count && session.features.has('ratings')
  ? h('span.rating-badge', { testid: 'rating-badge', title: `Średnia ocena ${avg(t.rating)}, ${votes(t.rating.count)}` }, icon('star'), h('span', { text: avg(t.rating) })) : null);

/** Pięć gwiazdek do kliknięcia. Kliknięcie obecnej oceny ją usuwa. */
export function ratingPanel(t) {
  let rating = t.rating, busy = false;
  const info = h('span.rating-info', { testid: 'rating-info', role: 'status' });
  const stars = [1, 2, 3, 4, 5].map((v) => {
    const b = h('button.star', { type: 'button', testid: `star-${v}` }, icon('star'));
    b.addEventListener('click', () => rate(v));
    b.addEventListener('pointerenter', (e) => { if (e.pointerType === 'mouse') paint(v); });
    return b;
  });
  const box = h('div.stars', { role: 'group', 'aria-label': 'Twoja ocena' }, stars);
  box.addEventListener('pointerleave', () => paint());

  function paint(preview = 0) {
    const mine = session.ratings.get(t.id) || 0, shown = preview || mine;
    stars.forEach((b, i) => {
      b.classList.toggle('on', i < shown);
      b.setAttribute('aria-pressed', String(i + 1 === mine));
      b.setAttribute('aria-label', i + 1 === mine ? `Twoja ocena: ${mine}. Kliknij, żeby ją usunąć.` : `Oceń na ${i + 1} z 5`);
    });
    info.replaceChildren(rating?.count ? h('b', { text: avg(rating) }) : '', rating?.count ? ` · ${votes(rating.count)}` : 'Nikt jeszcze nie ocenił',
      mine ? ` · Twoja: ${mine}` : '');
  }
  async function rate(v) {
    if (busy || !signedIn('oceniać utwory')) return;
    busy = true;
    const next = session.ratings.get(t.id) === v ? null : v;
    try {
      rating = t.rating = await accounts.rate(t.id, next);
      if (next) session.ratings.set(t.id, next); else session.ratings.delete(t.id);
    } catch (e) { actionFailed(e, 'Nie udało się zapisać oceny'); } finally { busy = false; paint(); }
  }
  paint();
  return h('div.rating', { testid: 'rating' }, box, info);
}
