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
import { deleteListDialog } from '../components/list-trash.js';
import { exportDialog, createWithTracks } from '../components/list-files.js';
import { actionFailed, loginHref } from '../components/track-actions.js';
import { navigate, render, parseHash } from '../router.js';
import { session } from '../session.js';
import { setTitle } from '../brand.js';
import { commentsSection } from '../components/comments.js';
import { canMakeLive, liveDialog, liveNote } from '../components/live-list.js';
import { listActions, trackTools, itemKey, putBack, reuse, UNDO_MS } from '../components/list-tools.js';
import { guest, load } from './me.js';
import { stageDialog } from '../components/stage-prep.js';
import { gaplessDialog } from '../components/gapless-dialog.js';
import { smartOrderDialog, MAX_ITEMS as ORDER_MAX } from '../components/smart-order.js';
import { openStage } from '../components/stage.js';
import { stageOf } from '../stage-data.js';
import { unavailableNote, unavailableState } from '../components/visibility.js';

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
  if (list.live) return `Sama się uzupełnia · ${list.role === 'owner' ? (list.visibility === 'link' ? 'dostępna z linku' : VISIBILITY[list.visibility][0].toLowerCase()) : list.owner.name}`;
  if (list.role !== 'owner') return `Lista · ${list.owner.name}`;
  return `Lista · ${list.visibility === 'link' ? 'dostępna z linku' : VISIBILITY[list.visibility][0].toLowerCase()}`;
}

function listPage(root, list, signal) {
  setTitle(list.name);
  const isOwner = list.role === 'owner', canEdit = !list.live && (isOwner || list.role === 'editor'); // w liście z warunkami nic nie zmienia się ręcznie
  const can = (feature) => session.features.has(feature);
  const meta = h('div.hero-meta', { testid: 'list-meta' });
  const box = h('div'), note = unavailableNote(list.unavailable);
  const base = parseHash().path.replace(/\/stage$/, ''), here = `#${base}`;

  const changed = () => {
    list.updated_at = new Date().toISOString();
    session.refreshLibrary().catch(() => {}); // liczniki w oknie „Dodaj do listy”; odświeżą się przy następnym wejściu
  };
  async function remove(gone) {
    try { await accounts.removeFromList(list.id, gone.map((i) => i.item_id)); } catch (e) { actionFailed(e, 'Nie udało się usunąć'); return false; }
    const ids = new Set(gone.map((i) => i.item_id)), before = rows.items;
    rows.draw(before.filter((i) => !ids.has(i.item_id)));
    changed();
    draw();
    const back = gone.filter((i) => i.track); // utworu, którego pliku już nie ma, serwer nie przyjmie z powrotem
    toast(`Usunięto z listy: ${nTracks(gone.length)}`, { type: 'ok', timeout: UNDO_MS, action: back.length ? { label: 'Cofnij', run: () => restore(back, before, gone.length) } : null });
    return true;
  }
  /** Serwer dopisuje na końcu, więc dawne miejsca przywraca dopiero zapis kolejności. */
  async function restore(back, before, count) {
    try {
      await accounts.addToList(list.id, back.map((i) => i.track.id), stageOf(back));
      let { items } = await accounts.list(list.id), placed = false;
      if (can('list-order')) {
        const want = putBack(items, back, before);
        try { await accounts.orderList(list.id, want.map((i) => i.item_id)); items = want; placed = true; } catch { /* utwory już są na liście, tylko na końcu */ }
      }
      changed();
      if (!root.isConnected) { if (location.hash === here) render(); } else { rows.draw(reuse(rows, items)); draw(); }
      toast(`Przywrócono: ${nTracks(back.length)}${placed ? '' : ', na końcu listy'}${back.length < count ? '. Pozostałych nie ma już w bibliotece.' : ''}`, { type: 'ok' });
    } catch (e) { actionFailed(e, 'Nie udało się przywrócić'); }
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
  /** Posortowany widok staje się kolejnością listy. */
  async function saveOrder(next) {
    const before = new Map(rows.items.map((i, n) => [itemKey(i), n]));
    if (!(await rows.setOrder(next))) return false;
    const at = (i) => before.get(itemKey(i)) ?? before.size; // dodane w międzyczasie zostają na końcu
    const undo = async () => {
      if (await rows.setOrder([...rows.items].sort((a, b) => at(a) - at(b))) && !root.isConnected && location.hash === here) render();
    };
    toast('Zapisano kolejność listy', { type: 'ok', timeout: UNDO_MS, action: { label: 'Cofnij', run: undo } });
    return true;
  }
  const canOrder = canEdit && can('list-order');
  const rows = trackRows(list.items, {
    onRemove: canEdit ? (item) => remove([item]) : null, onReorder: canOrder ? reorder : null, pick: (i) => canEdit || !!i.track,
    showAuthor: list.items.some((i) => i.added_by && i.added_by.id !== list.owner.id),
  });
  const { nodes, sync } = listActions(rows);
  const tools = trackTools(rows, { onSave: canOrder ? saveOrder : null, onSync: sync, remove: canEdit ? remove : null, skip: list.id });
  function drawMeta() {
    const seconds = rows.items.reduce((s, i) => s + (i.track?.duration || 0), 0);
    meta.replaceChildren(h('b', { text: nTracks(rows.items.length) }), ` · ${fmtLong(seconds)}${list.live ? '' : ` · zmieniona ${fmtAgo(list.updated_at)}`}`);
  }
  function draw() {
    drawMeta();
    tools.sync();
    note.hidden = !list.unavailable || !rows.items.length;
    if (rows.items.length) { if (box.firstChild !== rows.el) box.replaceChildren(rows.el); } else box.replaceChildren(list.unavailable ? unavailableState(list.unavailable) : emptyState('queue', 'Ta lista jest pusta', list.live ? 'Nic w katalogu nie spełnia teraz warunków. Utwory pojawią się tu same.' : canEdit ? 'Znajdź utwór i wybierz przy nim „Dodaj do listy”.' : 'Właściciel nie dodał jeszcze żadnego utworu.', h('a.btn', { href: '#/', text: 'Przeglądaj utwory' })));
  }

  const button = (testid, ic, text, click, cls = 'btn') => h(`button.${cls}`, { type: 'button', testid, on: { click } }, ic && icon(ic), text);
  const share = () => shareDialog(list, { onClose: (dirty) => { if (dirty) render(); } });
  const freeze = () => confirmDialog({
    title: 'Zamienić na zwykłą listę?', text: `Lista przestanie się uzupełniać, a warunki znikną. Zostaną na niej utwory, które są teraz (${rows.items.length}), i będzie można je dodawać, usuwać i przestawiać.`, label: 'Zamień', fields: [],
    run: async () => { await accounts.freezeList(list.id); await session.refreshLibrary(); toast('To jest teraz zwykła lista', { type: 'ok' }); render(); },
  });
  const edit = () => (list.live && canMakeLive() ? liveDialog : listDialog)({ list, onSaved: () => render() });
  const leave = () => confirmDialog({
    title: 'Opuścić listę?', text: `Lista „${list.name}” zniknie z Twoich list. Dodane przez Ciebie utwory na niej zostaną.`, label: 'Opuść listę',
    run: async () => { await accounts.leaveList(list.id); await session.refreshLibrary(); navigate('#/me/listy', { replace: true }); },
  });
  const made = {};
  /** Kopia zawiera całą listę, także to, co schował filtr. */
  const copy = async (e, name, done) => {
    const b = e.currentTarget;
    if (!session.user) { navigate(loginHref()); return; }
    b.disabled = true;
    try {
      const mine = await createWithTracks({ name, description: list.description }, rows.items.filter((i) => i.track).map((i) => i.track.id), made, stageOf(rows.items));
      toast(done, { type: 'ok' });
      navigate(listHref(mine));
    } catch (x) { b.disabled = false; actionFailed(x, 'Nie udało się zapisać'); }
  };

  const duplicate = (e) => {
    const taken = new Set(session.lists.map((l) => l.name));
    const named = (n) => { const end = n > 1 ? ` (kopia ${n})` : ' (kopia)'; return `${[...list.name].slice(0, 80 - end.length).join('')}${end}`; };
    let n = 1;
    while (!made.list && taken.has(named(n))) n++; // ponowienie po błędzie trafia w tę samą listę
    const lost = rows.items.filter((i) => !i.track).length + (list.unavailable || 0);
    copy(e, made.list?.name || named(n), `To jest kopia listy „${list.name}”${lost ? `, bez utworów, których nie ma teraz w katalogu: ${lost}` : ''}`);
  };

  // ---------- występ: osobny adres nad tą samą stroną, więc „Wstecz” go zamyka, a lista pod spodem zostaje także bez internetu ----------
  const canStage = canEdit && can('stage');
  let stage = null, started = false;
  function syncStage() {
    if (!parseHash().path.endsWith('/stage')) { closeStage(); return; }
    if (stage) return;
    if (!canStage || !rows.items.length) { history.replaceState(history.state, '', here); return; }
    stage = openStage(list, { onClose() {
      if (!stage) return; // zamknęła go zmiana adresu
      stage = null;
      if (started) history.back(); else history.replaceState(history.state, '', here);
      started = false;
    } });
  }
  function closeStage() { const s = stage; stage = null; s?.close(); }
  const prepare = () => stageDialog(list, {
    onSaved: ({ item_id, note, semitones }) => { Object.assign(rows.items.find((i) => i.item_id === item_id) || {}, { note, semitones }); },
    onStart: () => { started = true; navigate(`${here}/stage`); },
  });

  const hero = h('header.hero.hero-slim', { testid: 'list-hero' }, h('div.hero-cover', listCover(list)),
    h('div.hero-text', h('div.hero-kicker', { testid: 'list-kicker', text: kicker(list) }), h('h1', { text: list.name }),
      list.description ? h('div.hero-desc', { text: list.description }) : null, meta));
  applyGradient(hero, list.name);
  draw();
  root.append(hero, h('div.actions', nodes,
    can('gapless') && list.items.filter((i) => i.track).length > 1 ? button('list-gapless', 'playNext', 'Graj bez przerw', () => gaplessDialog(list.name, rows.visible.filter((i) => i.track).map((i) => i.track))) : null,
    canOrder && can('smart_order') && list.items.length > 2 && list.items.length <= ORDER_MAX ? button('list-smart-order', 'bars', 'Najlepsza kolejność', () => smartOrderDialog(list, () => rows.items, saveOrder)) : null,
    canStage && list.items.length ? button('list-stage', 'mic', 'Występ', prepare) : null,
    isOwner && can('list-share') ? button('list-share', 'share', 'Udostępnij', share) : null,
    list.role === 'viewer' && list.items.length ? button('list-copy', 'listAdd', 'Zapisz jako moją listę', (e) => copy(e, list.name, 'Zapisano na Twoich listach')) : null,
    isOwner ? button('list-edit', null, 'Edytuj', edit) : null,
    list.live && isOwner ? button('live-freeze', null, 'Zamień na zwykłą', freeze) : null,
    canEdit || isOwner ? h('button.btn.icon-on-phone', { type: 'button', testid: 'list-duplicate', title: 'Zrób kopię', 'aria-label': 'Zrób kopię listy', on: { click: duplicate } }, icon('copy'), h('span', { text: 'Zrób kopię' })) : null,
    list.items.length ? button('list-export', 'download', 'Eksportuj', () => exportDialog(list.name, rows.items), 'btn.ghost') : null,
    isOwner ? button('list-delete', 'trash', 'Usuń listę', (e) => deleteListDialog(list, e.currentTarget), 'btn.ghost') : null,
    list.role === 'editor' ? button('list-leave', 'logout', 'Opuść listę', leave, 'btn.ghost') : null), list.live ? liveNote(list) : '', tools.el, box, note);
  if (list.visibility === 'public' && list.share_token && can('comments')) root.append(commentsSection({ list: list.share_token }, signal));
  syncStage();
  return Object.assign(() => { closeStage(); tools.destroy(); rows.destroy(); }, {
    accepts: () => parseHash().path.replace(/\/stage$/, '') === base, // inna lista buduje stronę od nowa
    update() { setTitle(list.name); syncStage(); },
  });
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
  setTitle('Publiczne listy');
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
