// „Moja muzyka”: ulubione, listy i konto użytkownika oraz strona pojedynczej listy.
import { accounts } from '../accounts-api.js';
import { h, nTracks, fmtLong, fmtDate, fmtAgo } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { toast, toastError } from '../components/toast.js';
import { avatar } from '../components/avatar.js';
import { applyGradient } from '../components/cover.js';
import { trackRows } from '../components/track-rows.js';
import { listCover, listDialog, listHref, confirmDialog } from '../components/lists.js';
import { actionFailed, loginHref } from '../components/track-actions.js';
import { currentPassword, newPassword, bindForm, required, validNew, same } from '../components/form.js';
import { downloadZip } from '../components/actions.js';
import { navigate, render } from '../router.js';
import { session } from '../session.js';

const TABS = [['ulubione', 'Ulubione', 'heart'], ['listy', 'Listy', 'queue'], ['konto', 'Konto', 'user']];

function guest(root) {
  root.append(emptyState('heart', 'Twoja muzyka w jednym miejscu', 'Zaloguj się, żeby zbierać ulubione utwory i układać własne listy.',
    h('div.empty-actions', h('a.btn.primary', { href: loginHref(), testid: 'me-login', text: 'Zaloguj się' }),
      session.registration ? h('a.btn', { href: loginHref().replace('#/login', '#/register'), testid: 'me-register', text: 'Załóż konto' }) : null)));
}

/** Wczytuje dane widoku; po wygaśnięciu sesji pokazuje ekran gościa zamiast błędu. */
async function load(root, fn) {
  try { return await fn(); } catch (e) {
    if (e.status !== 401) throw e;
    session.expire();
    guest(root);
    return null;
  }
}

export async function meView(root, { params, signal }) {
  document.title = 'Moja muzyka — Melodex';
  if (!session.user) { guest(root); return undefined; }
  const tab = TABS.some(([id]) => id === params.tab) ? params.tab : TABS[0][0];
  const body = h('div', { testid: `me-${tab}` });
  const cleanup = await load(root, () => ({ ulubione: favorites, listy: lists, konto: account })[tab](body, signal));
  if (!session.user) return undefined;
  root.append(
    h('header.me-head', avatar(session.user, 'big'), h('div', h('h1', { text: session.user.name }), h('div.muted', { text: session.user.email }))),
    h('nav.tabs', { 'aria-label': 'Moja muzyka' }, TABS.map(([id, label, ic]) => h('a.tab', { href: `#/me/${id}`, testid: `me-tab-${id}`, 'aria-current': id === tab ? 'page' : null }, icon(ic), h('span', { text: label })))),
    body);
  return cleanup || undefined;
}

/** Pasek „Odtwórz” i „ZIP” wspólny dla ulubionych i list. `items` to funkcja, bo wiersze można usuwać. */
function listActions(rows, items) {
  const play = h('button.btn.primary', { type: 'button', testid: 'play-all', on: { click: () => rows.play() } }, icon('play'), 'Odtwórz');
  const zip = h('button.btn', { type: 'button', testid: 'list-zip' }, icon('zip'), 'Pobierz (ZIP)');
  zip.addEventListener('click', async () => {
    zip.disabled = true;
    try { await downloadZip(items().filter((i) => i.track).map((i) => i.track)); } finally { zip.disabled = false; }
  });
  const sync = () => {
    play.hidden = !items().some((i) => i.track);
    zip.hidden = play.hidden || !session.canDownload;
  };
  sync();
  return { nodes: [play, zip], sync };
}

async function favorites(body, signal) {
  let { items } = await accounts.favorites(signal);
  const meta = h('p.muted', { testid: 'favorites-count' });
  const box = h('div');
  const rows = trackRows(items);
  const { nodes, sync } = listActions(rows, () => items);
  const draw = () => {
    meta.textContent = items.length ? nTracks(items.length) : '';
    box.replaceChildren(items.length ? rows.el : emptyState('heart', 'Nie masz jeszcze ulubionych', 'Kliknij serduszko przy utworze, a pojawi się tutaj.', h('a.btn', { href: '#/', text: 'Przeglądaj utwory' })));
    sync();
  };
  // Zdjęte serduszko zostawia wiersz do odświeżenia widoku, żeby pomyłkę dało się cofnąć jednym kliknięciem.
  draw();
  body.append(h('div.actions', nodes, meta), box);
  return () => rows.destroy();
}

function listCard(l) {
  return h('a.card', { href: listHref(l), testid: 'list-card' }, listCover(l), h('div.card-title', { text: l.name }), h('div.card-sub', { text: nTracks(l.track_count) }));
}

async function lists(body) {
  await session.refreshLibrary();
  const add = h('button.btn.primary', { type: 'button', testid: 'new-list' }, icon('plus'), 'Nowa lista');
  add.addEventListener('click', () => listDialog({ onSaved: (l) => navigate(listHref(l)) }));
  body.append(h('div.actions', add), session.lists.length ? h('div.grid', session.lists.map(listCard))
    : emptyState('queue', 'Nie masz jeszcze list', 'Utwórz pierwszą albo użyj przycisku „Dodaj do listy” przy dowolnym utworze.'));
}

async function account(body) {
  const u = session.user;
  const current = currentPassword('password-current', 'Obecne hasło');
  const pass = newPassword('password-new', 'Nowe hasło'), repeat = newPassword('password-repeat', 'Powtórz nowe hasło');
  const btn = h('button.btn', { type: 'submit', testid: 'password-save' }, icon('lock'), 'Zmień hasło');
  const form = h('form.stack-form', { testid: 'password-form', novalidate: true },
    h('input', { type: 'text', name: 'username', autocomplete: 'username', value: u.email, hidden: true }), current.el, pass.el, repeat.el, btn);
  bindForm(form, btn, {
    check: () => [required(current, 'Wpisz obecne hasło.'), validNew(pass), same(repeat, pass)],
    send: async () => {
      await accounts.changePassword(current.value, pass.value);
      form.reset();
      toast('Hasło zmienione. Inne urządzenia zostały wylogowane.', { type: 'ok', timeout: 6000 });
    },
    onError: (e) => {
      if (e.status === 401) { session.expire(); render(); }
      return e.status === 403 ? [current, 'Nieprawidłowe obecne hasło.'] : null;
    },
  });
  const out = h('button.btn', { type: 'button', testid: 'logout' }, icon('logout'), 'Wyloguj');
  out.addEventListener('click', async () => {
    try { await session.logout(); toast('Wylogowano'); navigate('#/'); } catch (e) { toastError(e); }
  });
  body.append(
    h('section.card-panel.row', h('div', h('h2', { text: u.name }), h('p.muted', { text: `${u.email} · ${u.role === 'admin' ? 'administrator' : 'użytkownik'} · konto od ${fmtDate(u.created_at)}` }),
      h('p.muted', { testid: 'access-info', text: session.canDownload ? 'Masz dostęp do pełnych utworów i pobierania.' : 'Słuchasz fragmentów demo. O pełne utwory i pobieranie poproś administratora.' })), out),
    h('section.card-panel', h('h2', { text: 'Zmiana hasła' }), h('p.muted', { text: 'Po zmianie trzeba zalogować się ponownie na pozostałych urządzeniach.' }), form));
}

// ---------- pojedyncza lista ----------
export async function listView(root, { params, signal }) {
  if (!session.user) { guest(root); return undefined; }
  let list;
  try { list = await load(root, () => accounts.list(params.id, signal)); } catch (e) {
    if (e.status !== 404) throw e;
    root.append(emptyState('queue', 'Nie ma takiej listy', 'Mogła zostać usunięta albo należy do kogoś innego.', h('a.btn', { href: '#/me/listy', text: 'Moje listy' })));
    return undefined;
  }
  if (!list) return undefined;
  document.title = `${list.name} — Melodex`;
  const canEdit = list.role !== 'viewer', isOwner = list.role === 'owner';
  const meta = h('div.hero-meta', { testid: 'list-meta' });
  const box = h('div');
  const drawMeta = () => {
    const seconds = list.items.reduce((s, i) => s + (i.track?.duration || 0), 0);
    meta.replaceChildren(h('b', { text: nTracks(list.items.length) }), ` · ${fmtLong(seconds)} · zmieniona ${fmtAgo(list.updated_at)}`);
  };

  async function remove(item) {
    try { await accounts.removeFromList(list.id, [item.item_id]); } catch (e) { actionFailed(e, 'Nie udało się usunąć'); return false; }
    list.items = list.items.filter((i) => i !== item);
    list.updated_at = new Date().toISOString();
    rows.draw(list.items);
    draw();
    session.refreshLibrary().catch(() => {}); // liczniki w oknie „Dodaj do listy”; odświeżą się przy następnym wejściu
    return true;
  }
  const rows = trackRows(list.items, { onRemove: canEdit ? remove : null });
  const { nodes, sync } = listActions(rows, () => list.items);
  function draw() {
    drawMeta();
    sync();
    box.replaceChildren(list.items.length ? rows.el : emptyState('queue', 'Ta lista jest pusta', 'Znajdź utwór i wybierz przy nim „Dodaj do listy”.', h('a.btn', { href: '#/', text: 'Przeglądaj utwory' })));
  }

  const edit = h('button.btn', { type: 'button', testid: 'list-edit', text: 'Edytuj', on: { click: () => listDialog({ list, onSaved: () => render() }) } });
  const del = h('button.btn.ghost', { type: 'button', testid: 'list-delete' }, icon('trash'), 'Usuń listę');
  del.addEventListener('click', () => confirmDialog({
    title: 'Usunąć listę?', text: `Lista „${list.name}” zniknie na stałe. Utwory zostaną w bibliotece.`, label: 'Usuń listę',
    run: async () => {
      await accounts.deleteList(list.id);
      toast(`Usunięto listę „${list.name}”`, { type: 'ok' });
      navigate('#/me/listy', { replace: true });
    },
  }));

  const hero = h('header.hero.hero-slim', { testid: 'list-hero' }, h('div.hero-cover', listCover(list)),
    h('div.hero-text', h('div.hero-kicker', { text: `Lista · ${isOwner ? 'prywatna' : list.owner.name}` }), h('h1', { text: list.name }),
      list.description ? h('div.hero-desc', { text: list.description }) : null, meta));
  applyGradient(hero, list.name);
  draw();
  root.append(hero, h('div.actions', nodes, isOwner ? [edit, del] : null), box);
  return () => rows.destroy();
}
