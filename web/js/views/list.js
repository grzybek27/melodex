// Strona listy (własnej, wspólnej albo otwartej z linku), zaproszenie do współtworzenia i publiczne listy.
import { accounts } from '../accounts-api.js';
import { h, nTracks, fmtLong, fmtAgo, debounce } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { toast, toastError } from '../components/toast.js';
import { applyGradient } from '../components/cover.js';
import { trackRows } from '../components/track-rows.js';
import { listCover, listDialog, listHref, listCard, confirmDialog } from '../components/lists.js';
import { shareDialog, VISIBILITY } from '../components/list-share.js';
import { exportDialog, createWithTracks } from '../components/list-files.js';
import { actionFailed, loginHref } from '../components/track-actions.js';
import { navigate, render } from '../router.js';
import { session } from '../session.js';
import { commentsSection } from '../components/comments.js';
import { guest, load, listActions } from './me.js';

const missing = (text) => emptyState('queue', 'Nie ma takiej listy', text, h('a.btn', { href: session.user ? '#/me/listy' : '#/', text: session.user ? 'Moje listy' : 'Przeglądaj utwory' }));

export async function listView(root, { params, signal }) {
  if (!session.user) { guest(root); return undefined; }
  try {
    const list = await load(root, () => accounts.list(params.id, signal));
    return list ? listPage(root, list, signal) : undefined;
  } catch (e) {
    if (e.status !== 404) throw e;
    root.append(missing('Mogła zostać usunięta albo należy do kogoś innego.'));
    return undefined;
  }
}

/** Lista z linku albo publiczna: także bez konta, tylko do słuchania. */
export async function sharedView(root, { params, signal }) {
  let list;
  try { list = await accounts.sharedList(params.token, signal); } catch (e) {
    if (e.status !== 404) throw e;
    root.append(missing('Link jest nieprawidłowy albo właściciel przestał udostępniać tę listę.'));
    return undefined;
  }
  if (list.role !== 'viewer') { setTimeout(() => navigate(listHref(list), { replace: true })); return undefined; } // własna lub wspólna
  return listPage(root, { ...list, share_token: params.token }, signal);
}

function kicker(list) {
  if (list.role !== 'owner') return `Lista · ${list.owner.name}`;
  return `Lista · ${list.visibility === 'link' ? 'dostępna z linku' : VISIBILITY[list.visibility][0].toLowerCase()}`;
}

function listPage(root, list, signal) {
  document.title = `${list.name} — Melodex`;
  const isOwner = list.role === 'owner', canEdit = isOwner || list.role === 'editor';
  const can = (feature) => session.features.has(feature);
  const meta = h('div.hero-meta', { testid: 'list-meta' });
  const box = h('div');

  const changed = () => {
    list.updated_at = new Date().toISOString();
    session.refreshLibrary().catch(() => {}); // liczniki w oknie „Dodaj do listy”; odświeżą się przy następnym wejściu
  };
  async function remove(item) {
    try { await accounts.removeFromList(list.id, [item.item_id]); } catch (e) { actionFailed(e, 'Nie udało się usunąć'); return false; }
    rows.draw(rows.items.filter((i) => i.item_id !== item.item_id));
    changed();
    draw();
    return true;
  }
  async function reorder(items) {
    try { await accounts.orderList(list.id, items.map((i) => i.item_id)); } catch (e) {
      if (e.status === 409) { toast('Ktoś w międzyczasie zmienił tę listę. Wczytano jej aktualną wersję.', { timeout: 6000 }); if (root.isConnected) render(); } else actionFailed(e, 'Nie udało się zapisać kolejności');
      return false;
    }
    changed();
    drawMeta();
    return true;
  }
  const rows = trackRows(list.items, {
    onRemove: canEdit ? remove : null, onReorder: canEdit && can('list-order') ? reorder : null,
    showAuthor: list.items.some((i) => i.added_by && i.added_by.id !== list.owner.id),
  });
  const { nodes, sync } = listActions(rows, () => rows.items);
  function drawMeta() {
    const seconds = rows.items.reduce((s, i) => s + (i.track?.duration || 0), 0);
    meta.replaceChildren(h('b', { text: nTracks(rows.items.length) }), ` · ${fmtLong(seconds)} · zmieniona ${fmtAgo(list.updated_at)}`);
  }
  function draw() {
    drawMeta();
    sync();
    box.replaceChildren(rows.items.length ? rows.el : emptyState('queue', 'Ta lista jest pusta', canEdit ? 'Znajdź utwór i wybierz przy nim „Dodaj do listy”.' : 'Właściciel nie dodał jeszcze żadnego utworu.', h('a.btn', { href: '#/', text: 'Przeglądaj utwory' })));
  }

  const button = (testid, ic, text, click, cls = 'btn') => h(`button.${cls}`, { type: 'button', testid, on: { click } }, ic && icon(ic), text);
  const share = () => shareDialog(list, { onClose: (dirty) => { if (dirty) render(); } });
  const del = () => confirmDialog({
    title: 'Usunąć listę?', text: `Lista „${list.name}” zniknie na stałe. Utwory zostaną w bibliotece.`, label: 'Usuń listę',
    run: async () => {
      await accounts.deleteList(list.id);
      toast(`Usunięto listę „${list.name}”`, { type: 'ok' });
      navigate('#/me/listy', { replace: true });
    },
  });
  const leave = () => confirmDialog({
    title: 'Opuścić listę?', text: `Lista „${list.name}” zniknie z Twoich list. Dodane przez Ciebie utwory na niej zostaną.`, label: 'Opuść listę',
    run: async () => { await accounts.leaveList(list.id); await session.refreshLibrary(); navigate('#/me/listy', { replace: true }); },
  });
  const made = {};
  const copy = async (e) => {
    const b = e.currentTarget;
    if (!session.user) { navigate(loginHref()); return; }
    b.disabled = true;
    try {
      const mine = await createWithTracks({ name: list.name, description: list.description }, rows.items.filter((i) => i.track).map((i) => i.track.id), made);
      toast('Zapisano na Twoich listach', { type: 'ok' });
      navigate(listHref(mine));
    } catch (x) { b.disabled = false; actionFailed(x, 'Nie udało się zapisać'); }
  };

  const hero = h('header.hero.hero-slim', { testid: 'list-hero' }, h('div.hero-cover', listCover(list)),
    h('div.hero-text', h('div.hero-kicker', { testid: 'list-kicker', text: kicker(list) }), h('h1', { text: list.name }),
      list.description ? h('div.hero-desc', { text: list.description }) : null, meta));
  applyGradient(hero, list.name);
  draw();
  root.append(hero, h('div.actions', nodes,
    isOwner && can('list-share') ? button('list-share', 'share', 'Udostępnij', share) : null,
    list.role === 'viewer' && list.items.length ? button('list-copy', 'listAdd', 'Zapisz jako moją listę', copy) : null,
    isOwner ? button('list-edit', null, 'Edytuj', () => listDialog({ list, onSaved: () => render() })) : null,
    list.items.length ? button('list-export', 'download', 'Eksportuj', () => exportDialog(list.name, rows.items), 'btn.ghost') : null,
    isOwner ? button('list-delete', 'trash', 'Usuń listę', del, 'btn.ghost') : null,
    list.role === 'editor' ? button('list-leave', 'logout', 'Opuść listę', leave, 'btn.ghost') : null), box);
  if (list.visibility === 'public' && list.share_token && can('comments')) root.append(commentsSection({ list: list.share_token }, signal));
  return () => rows.destroy();
}

// ---------- zaproszenie ----------
export async function inviteView(root, { params, signal }) {
  let inv;
  try { inv = await accounts.invite(params.token, signal); } catch (e) {
    if (e.status !== 404) throw e;
    root.append(missing('To zaproszenie jest nieprawidłowe albo zostało wyłączone.'));
    return;
  }
  const join = h('button.btn.primary', { type: 'button', testid: 'invite-join' }, icon('check'), 'Dołącz do listy');
  join.addEventListener('click', async () => {
    join.disabled = true;
    try {
      const l = await accounts.acceptInvite(params.token);
      await session.refreshLibrary();
      navigate(listHref(l), { replace: true });
    } catch (e) { join.disabled = false; if (e.status === 401) { session.expire(); navigate(loginHref()); } else toastError(e, 'Nie udało się dołączyć'); }
  });
  root.append(emptyState('listAdd', `Wspólna lista „${inv.list.name}”`, `${inv.list.owner.name} zaprasza do współtworzenia. Po dołączeniu możesz dodawać i usuwać utwory oraz zmieniać ich kolejność.`,
    h('div.empty-actions', session.user ? join : [h('a.btn.primary', { href: loginHref(), testid: 'invite-login', text: 'Zaloguj się, żeby dołączyć' }),
      session.registration ? h('a.btn', { href: loginHref().replace('#/login', '#/register'), text: 'Załóż konto' }) : null])));
}

// ---------- publiczne listy ----------
export async function publicListsView(root, { signal }) {
  document.title = 'Publiczne listy — Melodex';
  const search = h('input.field', { type: 'search', testid: 'public-search', placeholder: 'Nazwa listy lub autor', 'aria-label': 'Szukaj publicznej listy', autocomplete: 'off' });
  const grid = h('div.grid'), empty = h('div'), count = h('p.muted', { role: 'status', testid: 'public-count' });
  const more = h('button.btn', { type: 'button', testid: 'public-more', text: 'Pokaż więcej', hidden: true });
  let shown = 0, seq = 0;
  async function fetchPage(append) {
    const mine = ++seq;
    const r = await accounts.publicLists({ q: search.value.trim(), offset: append ? shown : 0 }, signal);
    if (mine !== seq) return;
    const cards = r.items.map((l) => listCard(l, `#/shared/${l.share_token}`));
    if (append) grid.append(...cards); else grid.replaceChildren(...cards);
    shown = grid.children.length;
    more.hidden = !cards.length || shown >= r.total;
    count.textContent = r.total ? `Liczba list: ${r.total}` : '';
    empty.replaceChildren(r.total ? '' : emptyState('queue', search.value.trim() ? 'Nic nie znaleziono' : 'Nie ma jeszcze publicznych list',
      search.value.trim() ? 'Spróbuj innej nazwy.' : 'Aby dodać swoją, otwórz ją i wybierz „Udostępnij”.'));
  }
  const again = (append) => fetchPage(append).catch((e) => { if (e.name !== 'AbortError') toastError(e, 'Nie udało się wczytać list'); });
  search.addEventListener('input', debounce(() => again(false), 250));
  more.addEventListener('click', () => again(true));
  await fetchPage(false);
  root.append(h('header.page-head', h('div', h('h1', { text: 'Publiczne listy' }), count), search), grid, empty, h('div.actions', more));
}
