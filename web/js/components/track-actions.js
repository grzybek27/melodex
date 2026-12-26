// Serduszko i „Dodaj do listy” przy utworze. Wpięcie jedną linią: host.append(trackActions(t)).
import { h, trackLabel } from '../util.js';
import { icon, setIcon } from './icons.js';
import { toast, toastError } from './toast.js';
import { session } from '../session.js';
import { navigate } from '../router.js';
import { addToListDialog } from './lists.js';

/** Dla gościa zamiast akcji: zachęta do logowania z powrotem w to samo miejsce. Zwraca true, gdy ktoś jest zalogowany. */
export function signedIn(what) {
  if (session.user) return true;
  toast(`Zaloguj się, żeby ${what}.`, { timeout: 6000, action: { label: 'Zaloguj się', run: () => navigate(loginHref()) } });
  return false;
}
export const loginHref = () => `#/login?next=${encodeURIComponent(location.hash || '#/')}`;

/** Sesja wygasła w trakcie akcji: stan gościa i jasny komunikat zamiast błędu serwera. */
export function actionFailed(e, prefix) {
  if (e.status !== 401) { toastError(e, prefix); return; }
  session.expire();
  signedIn('dokończyć tę zmianę');
}

function paint(b) {
  const on = session.favorites.has(Number(b.dataset.favId));
  setIcon(b, on ? 'heart' : 'heartOutline');
  b.setAttribute('aria-pressed', String(on));
  b.setAttribute('aria-label', `${on ? 'Usuń z ulubionych' : 'Dodaj do ulubionych'}: ${b.dataset.favName}`);
  b.title = on ? 'Usuń z ulubionych' : 'Dodaj do ulubionych';
}
session.addEventListener('change', () => document.querySelectorAll('button[data-fav-id]').forEach(paint));

export function favoriteButton(t) {
  const b = h('button.icon-btn.fav-btn', { type: 'button', testid: 'favorite', dataset: { favId: String(t.id), favName: trackLabel(t) } });
  b.addEventListener('click', async (e) => {
    e.preventDefault();
    e.stopPropagation();
    if (!signedIn('dodawać utwory do ulubionych')) return;
    try { await session.setFavorite(t.id, !session.favorites.has(t.id)); } catch (ex) { actionFailed(ex, 'Nie udało się zapisać ulubionych'); }
  });
  paint(b);
  return b;
}

export function addButton(t) {
  const b = h('button.icon-btn', { type: 'button', testid: 'add-to-list', title: 'Dodaj do listy', 'aria-label': `Dodaj do listy: ${trackLabel(t)}`, 'aria-haspopup': 'dialog' }, icon('listAdd'));
  b.addEventListener('click', (e) => {
    e.preventDefault();
    e.stopPropagation();
    if (signedIn('dodawać utwory do list')) addToListDialog([t]);
  });
  return b;
}

export const trackActions = (t) => h('div.track-actions', favoriteButton(t), addButton(t));
