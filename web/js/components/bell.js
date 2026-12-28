// Dzwonek w górnym pasku: powiadomienia zalogowanego. Licznik przychodzi z GET /api/auth/me (session.inbox), lista dopiero po otwarciu.
import { accounts } from '../accounts-api.js';
import { h, fmtAgo, fmtDate, plural, artistHref } from '../util.js';
import { icon } from './icons.js';
import { spinner } from './ui.js';
import { canAsk } from './access.js';
import { popover } from './popover.js';
import { openModal } from './modal.js';
import { safeLink } from '../markup.js';
import { toastError } from './toast.js';
import { dayName } from './access-fields.js';
import { STATUS } from './request-track.js';
import { watchHref, watchIcon, watchTitle } from './watch.js';
import { onRoute } from '../router.js';
import { session } from '../session.js';

export const NOTIFY_HREF = '#/me/powiadomienia';
const nNew = (n) => plural(n, 'nowe', 'nowe', 'nowych');
const nSongs = (n) => plural(n, 'nowy utwór', 'nowe utwory', 'nowych utworów');

const accessHref = () => (canAsk() ? '#/dostep' : '#/me/konto');

/** Cała wiadomość od sklepu; pod dzwonkiem widać tylko jej początek. */
function shopMessage(d) {
  const away = /^http/i.test(d.link || '');
  const m = openModal({ title: d.title, testid: 'shop-message', body: [h('p.shop-message', { text: d.text }),
    d.link && safeLink(d.link) ? h('a.btn.primary', { href: d.link, testid: 'shop-message-link', on: { click: () => m.close() }, ...(away ? { target: '_blank', rel: 'noopener noreferrer' } : {}) }, away ? `Otwórz ${new URL(d.link).host}` : 'Zobacz') : null] });
}

/** Rodzaj -> dane z serwera -> [ikona, tytuł, opis, adres albo funkcja, która pokazuje całość]. */
const KINDS = {
  followed: (d) => ['note', d.artist, nSongs(d.count), artistHref(d.artist)],
  watched: (d) => [watchIcon(d), watchTitle(d), nSongs(d.count), watchHref(d.id, d.after)],
  request: (d) => ['listAdd', `Zgłoszenie: ${d.title}`, [STATUS[d.status] || d.status, d.reply].filter(Boolean).join('. '), '#/me/zgloszenia'],
  access: (d) => (d.ended ? ['lock', 'Pełny dostęp się skończył', `Trwał do ${dayName(d.until)}. ${canAsk() ? 'Sprawdź, jak go odzyskać.' : 'O przedłużenie poproś administratora.'}`, accessHref()]
    : ['clock', 'Pełny dostęp się kończy', `Masz go do ${dayName(d.until)} włącznie.`, accessHref()]),
  access_reply: (d) => [d.ok ? 'check' : 'info', d.ok ? 'Masz pełny dostęp' : 'Odpowiedź na prośbę o dostęp', [d.ok ? (d.until ? `Do ${dayName(d.until)} włącznie.` : 'Możesz słuchać całych utworów i je pobierać.') : 'Tym razem odmowa.', d.text].filter(Boolean).join(' '), accessHref()],
  support_reply: (d) => ['message', 'Odpowiedź od obsługi', `${d.subject}: ${d.text}`, `#/me/wiadomosci/${d.id}`],
  broadcast: (d) => ['message', d.title, d.text, () => shopMessage(d)],
};

export function bell() {
  const badge = h('span.bell-count', { 'aria-hidden': 'true', testid: 'bell-count', hidden: true });
  const btn = h('button.icon-btn.round', { type: 'button', testid: 'bell-open', title: 'Powiadomienia' }, icon('bell'), badge);
  const all = h('button.btn.sm.ghost', { type: 'button', testid: 'bell-read-all', text: 'Oznacz wszystkie', 'aria-label': 'Oznacz wszystkie jako przeczytane' });
  const list = h('ul.bell-list', { testid: 'bell-list' }), state = h('div.bell-state', { testid: 'bell-state' });
  const live = h('p.sr-only', { role: 'status', testid: 'bell-live' });
  const clear = h('button.btn.sm.ghost', { type: 'button', testid: 'bell-clear' }, icon('trash'), 'Usuń wszystkie');
  const choose = h('a.btn.sm.ghost', { href: NOTIFY_HREF, testid: 'bell-settings' }, icon('settings'), 'Co dostaję');
  const head = h('h2', { id: 'bell-title', tabindex: '-1', text: 'Powiadomienia' });
  const menu = h('div.look-menu.bell-menu', { id: 'bell-menu', role: 'region', 'aria-labelledby': 'bell-title', testid: 'bell-menu' },
    h('div.bell-head', head, all), live, state, list, h('div.bell-foot', choose, clear));
  const pop = popover(btn, menu, { cls: '.bell', onShow: (on) => { if (on) load(); else ctrl?.abort(); } });
  let items = null, owner = null, ctrl = null;

  const failed = (e) => { if (e.name === 'AbortError') return; if (e.status === 401 || e.status === 409) { pop.show(false); session.syncNews().catch(() => {}); } if (e.status !== 401) toastError(e); };

  function draw() {
    const unread = items?.filter((i) => !i.read).length || 0;
    list.replaceChildren(...(items || []).filter((i) => KINDS[i.kind]).map(row));
    list.hidden = !items?.length;
    all.hidden = clear.hidden = !items?.length;
    all.disabled = !unread;
    state.replaceChildren(items && !items.length ? h('p.muted', { testid: 'bell-empty', text: 'Nie masz powiadomień. Napiszemy tu, gdy coś się wydarzy.' }) : '');
  }

  function row(i) {
    const [ic, title, text, href] = KINDS[i.kind](i.data);
    const show = typeof href === 'function' && href;
    const open = () => { if (show) btn.focus(); pop.show(false); if (!i.read) act(() => accounts.readInbox(i.id)); if (show) show(); }; // fokus: po zamknięciu okna wraca na dzwonek
    const link = h(show ? 'button.bell-item' : 'a.bell-item', { ...(show ? { type: 'button', 'aria-haspopup': 'dialog' } : { href }), testid: 'bell-item', on: { click: open } }, icon(ic),
      h('span.bell-text', { class: ['support_reply', 'broadcast'].includes(i.kind) ? 'short' : '' }, h('b', i.read ? null : h('span.sr-only', { text: 'Nowe: ' }), title), text ? h('span', { text }) : null, h('span.muted', { title: fmtDate(i.at, true), text: fmtAgo(i.at) })));
    const drop = h('button.icon-btn', { type: 'button', testid: 'bell-delete', title: 'Usuń', 'aria-label': `Usuń powiadomienie: ${title}` }, icon('close'));
    drop.addEventListener('click', async () => {
      const at = items.indexOf(i), li = drop.closest('li');
      drop.disabled = true;
      if (!await act(() => accounts.deleteInbox(i.id))) { drop.disabled = false; return; }
      items = items.filter((x) => x !== i);
      const held = li.contains(document.activeElement) || document.activeElement === document.body;
      draw();
      live.textContent = 'Usunięto powiadomienie.';
      if (held) (list.querySelectorAll('[data-testid="bell-delete"]')[Math.min(at, items.length - 1)] || head).focus();
    });
    return h('li', { class: i.read ? '' : 'new', testid: 'bell-row' }, link, drop);
  }

  /** Wysyła zmianę, a potem odświeża liczniki, także te w „Mojej muzyce”. */
  async function act(send) {
    try { await send(); session.syncNews().catch(() => {}); return true; } catch (e) { failed(e); return false; }
  }

  async function load() {
    ctrl?.abort();
    ctrl = new AbortController();
    const { signal } = ctrl;
    draw();
    if (!items) state.replaceChildren(spinner('Wczytywanie…'));
    try {
      const got = await accounts.inbox(signal);
      if (signal.aborted) return;
      ({ items } = got);
      session.setInbox(got);
      draw();
    } catch (e) {
      if (signal.aborted) return;
      if (e.status === 401 || e.status === 409) failed(e);
      else state.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }), h('button.btn.sm', { type: 'button', testid: 'bell-retry', text: 'Spróbuj ponownie', on: { click: load } }));
    }
  }

  all.addEventListener('click', async () => {
    all.disabled = true;
    if (!await act(() => accounts.readInbox())) { all.disabled = false; return; }
    items = items.map((i) => ({ ...i, read: true }));
    draw();
    live.textContent = 'Wszystkie oznaczone jako przeczytane.';
    head.focus();
  });
  clear.addEventListener('click', async () => {
    clear.disabled = true;
    const done = await act(() => accounts.deleteInbox());
    clear.disabled = false;
    if (!done) return;
    items = [];
    draw();
    live.textContent = 'Usunięto wszystkie powiadomienia.';
    head.focus();
  });
  choose.addEventListener('click', () => pop.show(false));

  function update() {
    if (owner !== (session.user?.id ?? null)) { owner = session.user?.id ?? null; items = null; pop.show(false); }
    const n = session.inbox?.unread || 0;
    pop.el.hidden = !session.inbox;
    if (!session.inbox) pop.show(false);
    badge.hidden = !n;
    badge.textContent = n > 99 ? '99+' : String(n);
    btn.setAttribute('aria-label', n ? `Powiadomienia, ${nNew(n)}` : 'Powiadomienia');
  }
  session.addEventListener('news', update);
  session.addEventListener('change', update);
  onRoute(() => pop.show(false));
  draw();
  update();
  return pop.el;
}
