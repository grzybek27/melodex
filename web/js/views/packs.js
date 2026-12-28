// Paczki utworów: wszystkie widoczne (#/packs) i jedna (#/pack/…). Administrator układa paczkę na jej stronie.
import { api } from '../api.js';
import { h, nTracks, fmtLong } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { toast } from '../components/toast.js';
import { applyGradient } from '../components/cover.js';
import { trackRows } from '../components/track-rows.js';
import { listActions, trackTools, putBack, reuse, UNDO_MS } from '../components/list-tools.js';
import { confirmDialog } from '../components/lists.js';
import { packCard, packCover, packDialog, packHref, packTracksDialog } from '../components/packs.js';
import { downloadLock } from '../components/access.js';
import { shareButton } from '../components/share.js';
import { actionFailed } from '../components/track-actions.js';
import { navigate, render } from '../router.js';
import { loadHome } from '../home.js';
import { session } from '../session.js';
import { setTitle } from '../brand.js';

const SETTINGS = '#/settings/sklep';

export async function packsView(root, { signal }) {
  setTitle('Paczki');
  const { items } = await api.packs(signal);
  root.append(h('div.page-head', h('div', h('h1', { text: 'Paczki' }), h('div.sub', { text: 'Gotowe zestawy utworów.' })), session.isAdmin ? h('a.btn', { href: SETTINGS, testid: 'packs-manage' }, icon('settings'), 'Ustaw paczki') : null),
    items.length ? h('div.grid', { testid: 'packs-grid' }, items.map(packCard)) : emptyState('library', 'Nie ma jeszcze żadnej paczki', 'Zajrzyj tu później.', h('a.btn', { href: '#/', text: 'Przeglądaj utwory' })));
}

export async function packView(root, { params, signal }) {
  let pack;
  try { pack = await api.pack(params.id, signal); } catch (e) {
    if (e.status !== 404 && e.status !== 422) throw e;
    root.append(emptyState('library', 'Nie ma takiej paczki', 'Mogła zostać usunięta albo nie jest już dostępna.', h('a.btn', { href: '#/', text: 'Przeglądaj utwory' })));
    return undefined;
  }
  const admin = session.isAdmin, box = h('div'), here = location.hash;
  setTitle(pack.name);

  // ---------- treść ----------
  const rows = trackRows(pack.items, { onRemove: admin ? (i) => remove([i]) : null, onReorder: admin ? reorder : null, removeLabel: 'Usuń z paczki', pick: (i) => admin || !!i.track });
  const { nodes, sync } = listActions(rows, { zipLabel: 'Pobierz całość', whole: true });
  const tools = trackTools(rows, { label: 'Szukaj w tej paczce', first: 'Kolejność paczki', sorts: ['title', 'artist', 'longest', 'shortest'], onSave: admin ? (next) => rows.setOrder(next) : null, onSync: sync, remove: admin ? remove : null, removeLabel: 'Usuń z paczki' });
  const pic = h('div.hero-cover'), meta = h('div.hero-meta', { testid: 'pack-meta' });
  const kicker = h('div.hero-kicker', { testid: 'pack-kicker' }), state = h('div', { testid: 'pack-state' });

  function changed(next) {
    pack = next;
    if (pack.visible) loadHome(true).catch(() => {});
    if (root.isConnected) draw();
  }
  function draw() {
    const all = pack.items.filter((i) => i.track), lost = pack.items.length - all.length;
    const unseen = [lost && `bez pliku: ${lost}`, pack.hidden && `ukryte: ${pack.hidden}`].filter(Boolean).join(', ');
    pic.replaceChildren(packCover(pack));
    meta.replaceChildren(h('b', { text: nTracks(all.length) }), ` · ${fmtLong(all.reduce((s, i) => s + (i.track.duration || 0), 0))}`, unseen ? ` · ${unseen} (klienci ich nie widzą)` : '');
    kicker.textContent = pack.visible && pack.on ? 'Paczka' : pack.visible ? 'Paczka · wyłączone w sklepie' : 'Paczka · szkic';
    if (admin) drawState();
    tools.sync();
    if (!rows.items.length) box.replaceChildren(emptyState('library', 'Ta paczka jest pusta', admin ? 'Dodaj utwory po tytule albo całą swoją listę.' : 'Zajrzyj tu później.'));
    else if (box.firstChild !== rows.el) box.replaceChildren(rows.el);
  }
  const allHidden = () => !!pack.hidden && pack.hidden === pack.track_count;
  function drawState() {
    if (pack.visible && pack.on && !allHidden()) { state.replaceChildren(); return; }
    state.replaceChildren(h('div.note.pack-draft', icon(pack.visible && pack.on ? 'eyeOff' : 'lock'),
      !pack.visible ? h('span', { text: pack.items.some((i) => i.track) ? 'To jest szkic. Klienci zobaczą paczkę, gdy ją pokażesz.' : 'To jest szkic. Dodaj utwory, a potem pokaż paczkę w sklepie.' })
        : pack.on ? h('span', { text: 'Wszystkie utwory z tej paczki są ukryte. Klienci zobaczą ją, gdy pokażesz choć jeden.' })
          : h('span', 'Paczki są wyłączone, więc klienci tego nie widzą. ', h('a', { href: SETTINGS, text: 'Ustawienia' })),
      pack.visible ? null : h('button.btn.primary.sm', { type: 'button', testid: 'pack-publish', disabled: !pack.items.some((i) => i.track), on: { click: () => show(true) } }, 'Pokaż w sklepie')));
  }

  // ---------- zmiany administratora ----------
  async function show(visible) {
    try { changed(await api.updatePack(pack.id, { visible })); } catch (e) { actionFailed(e, 'Nie udało się zapisać'); return; }
    loadHome(true).catch(() => {});
    toast(!visible ? 'Paczka jest teraz szkicem' : allHidden() ? 'Paczka pojawi się w sklepie razem z utworami' : 'Paczka jest widoczna w sklepie', { type: 'ok' });
    if (root.isConnected) { drawActions(); actions.querySelector('[data-testid="pack-add"]').focus({ preventScroll: true }); } // kliknięty przycisk zniknął
  }
  async function reorder(items) {
    try { changed(await api.orderPack(pack.id, items.map((i) => i.item_id))); } catch (e) {
      if (e.status === 409) { toast('Ktoś w międzyczasie zmienił tę paczkę. Wczytano jej aktualną wersję.', { timeout: 6000 }); if (root.isConnected) render(); } else actionFailed(e, 'Nie udało się zapisać kolejności');
      return false;
    }
    return true;
  }
  async function remove(gone) {
    const before = rows.items;
    let next;
    try { next = await api.removeFromPack(pack.id, gone.map((i) => i.item_id)); } catch (e) { actionFailed(e, 'Nie udało się usunąć'); return false; }
    rows.draw(reuse(rows, next.items));
    changed(next);
    const back = gone.filter((i) => i.track);
    toast(`Usunięto z paczki: ${nTracks(gone.length)}`, { type: 'ok', timeout: UNDO_MS, action: back.length ? { label: 'Cofnij', run: () => restore(back, before) } : null });
    return true;
  }
  /** Serwer dopisuje na końcu, więc dawne miejsca przywraca dopiero zapis kolejności. */
  async function restore(back, before) {
    try {
      let next = (await api.addToPack(pack.id, back.map((i) => i.track.id))).pack;
      next = await api.orderPack(pack.id, putBack(next.items, back, before).map((i) => i.item_id));
      if (root.isConnected) { rows.draw(reuse(rows, next.items)); changed(next); } else if (location.hash === here) render();
      toast(`Przywrócono: ${nTracks(back.length)}`, { type: 'ok' });
    } catch (e) { actionFailed(e, 'Nie udało się przywrócić'); }
  }
  const drop = () => confirmDialog({
    title: 'Usunąć paczkę?', text: `Paczka „${pack.name}” zniknie na stałe razem z opisem i okładką. Utwory zostaną w bibliotece.`, label: 'Usuń paczkę',
    run: async () => { await api.deletePack(pack.id); loadHome(true).catch(() => {}); toast(`Usunięto paczkę „${pack.name}”`, { type: 'ok' }); navigate(SETTINGS, { replace: true }); },
  });

  // ---------- przyciski ----------
  const button = (testid, ic, text, click, cls = 'btn') => h(`button.${cls}`, { type: 'button', testid, on: { click } }, ic && icon(ic), text);
  const actions = h('div.actions');
  function drawActions() {
    actions.replaceChildren(...[...nodes, session.canDownload || !pack.items.length ? null : downloadLock(),
      ...(admin ? [button('pack-add', 'plus', 'Dodaj utwory', () => packTracksDialog(pack, { onChange: (next) => { if (root.isConnected) rows.draw(reuse(rows, next.items)); changed(next); } })),
        button('pack-edit', 'edit', 'Edytuj', () => packDialog({ pack, onSaved: () => { loadHome(true).catch(() => {}); toast('Zapisano paczkę', { type: 'ok' }); render(); } })),
        pack.visible ? button('pack-hide', 'lock', 'Ukryj', () => show(false), 'btn.ghost') : null, button('pack-delete', 'trash', 'Usuń', drop, 'btn.ghost')] : []),
      pack.visible && pack.on ? shareButton(packHref(pack), { name: pack.name, title: 'Udostępnij paczkę', linkLabel: 'Link do paczki', testid: 'pack-share', linkTestid: 'pack-link' }) : null].filter(Boolean));
  }

  const hero = h('header.hero.hero-slim.pack-hero', { testid: 'pack-hero' }, pic, h('div.hero-text', kicker, h('h1', { text: pack.name }), pack.description ? h('div.hero-desc.pack-desc', { testid: 'pack-desc', text: pack.description }) : null, meta));
  applyGradient(hero, pack.name);
  drawActions();
  draw();
  root.append(hero, state, actions, tools.el, box);
  return () => { tools.destroy(); rows.destroy(); };
}
