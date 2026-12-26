// Przycisk „Obserwuj” przy wykonawcy.
import { h } from '../util.js';
import { icon, setIcon } from './icons.js';
import { session } from '../session.js';
import { signedIn, actionFailed } from './track-actions.js';

export function followButton(artist, cls = '') {
  const label = h('span');
  const b = h(`button.btn${cls}`, { type: 'button', testid: 'follow' }, icon('plus'), label);
  const paint = () => {
    const on = session.following.has(artist);
    setIcon(b, on ? 'check' : 'plus');
    label.textContent = on ? 'Obserwujesz' : 'Obserwuj';
    b.setAttribute('aria-pressed', String(on));
    b.setAttribute('aria-label', `${on ? 'Przestań obserwować' : 'Obserwuj'}: ${artist}`);
    b.title = on ? 'Przestań obserwować' : 'Nowe utwory tego wykonawcy pokażą się w „Dla Ciebie”';
  };
  b.addEventListener('click', async () => {
    if (!signedIn('obserwować wykonawców')) return;
    try { await session.setFollowing(artist, !session.following.has(artist)); } catch (e) { actionFailed(e, 'Nie udało się zapisać'); } finally { paint(); }
    paint();
  });
  b.paint = paint;
  paint();
  return b;
}
session.addEventListener('change', () => document.querySelectorAll('button[data-testid="follow"]').forEach((b) => b.paint?.()));
