// „Moja muzyka”: zakładki użytkownika. Większe mają własne pliki (me-*.js), strona listy: list.js.
import { accounts } from '../accounts-api.js';
import { h, nTracks } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { avatar } from '../components/avatar.js';
import { trackRows } from '../components/track-rows.js';
import { listCard, listDialog, listHref } from '../components/lists.js';
import { importDialog } from '../components/list-files.js';
import { loginHref } from '../components/track-actions.js';
import { downloadZip } from '../components/actions.js';
import { navigate } from '../router.js';
import { session } from '../session.js';
import { forYou } from './me-foryou.js';
import { history } from './me-history.js';
import { requests } from './me-requests.js';
import { account } from './me-account.js';

/** Zakładka -> rodzaj nowości z session.news. */
const NEWS = { 'dla-ciebie': 'followed', zgloszenia: 'requests' };
function tabNews(id) {
  const n = session.news[NEWS[id]];
  return n ? h('b.news-badge', { testid: `news-${id}`, title: `Nowe: ${n}`, 'aria-label': `, nowe: ${n}`, text: n > 99 ? '99+' : String(n) }) : null;
}

/** [adres, nazwa, ikona, widok, wymagane funkcje serwera (wystarczy jedna)] */
const TABS = [
  ['dla-ciebie', 'Dla Ciebie', 'star', forYou, ['recommend', 'follow']],
  ['ulubione', 'Ulubione', 'heart', favorites],
  ['listy', 'Listy', 'queue', lists],
  ['historia', 'Historia', 'clock', history, ['history']],
  ['zgloszenia', 'Zgłoszenia', 'listAdd', requests, ['requests']],
  ['konto', 'Konto', 'user', account],
];

export function guest(root) {
  root.append(emptyState('heart', 'Twoja muzyka w jednym miejscu', 'Zaloguj się, żeby zbierać ulubione utwory i układać własne listy.',
    h('div.empty-actions', h('a.btn.primary', { href: loginHref(), testid: 'me-login', text: 'Zaloguj się' }),
      session.registration ? h('a.btn', { href: loginHref().replace('#/login', '#/register'), testid: 'me-register', text: 'Załóż konto' }) : null,
      session.features.has('list-share') ? h('a.btn.ghost', { href: '#/lists', testid: 'public-lists', text: 'Publiczne listy' }) : null)));
}

/** Wczytuje dane widoku; po wygaśnięciu sesji pokazuje ekran gościa zamiast błędu. */
export async function load(root, fn) {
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
  const tabs = TABS.filter(([, , , , needs]) => !needs || needs.some((f) => session.features.has(f)));
  const [tab, , , view] = tabs.find(([id]) => id === params.tab) || tabs[0];
  const body = h('div', { testid: `me-${tab}` });
  const cleanup = await load(root, async () => view(body, signal));
  if (!session.user) return undefined;
  root.append(
    h('header.me-head', avatar(session.user, 'big'), h('div', h('h1', { text: session.user.name }), h('div.muted', { text: session.user.email }))),
    h('nav.tabs', { 'aria-label': 'Moja muzyka' }, tabs.map(([id, label, ic]) => h('a.tab', { href: `#/me/${id}`, testid: `me-tab-${id}`, 'aria-current': id === tab ? 'page' : null }, icon(ic), h('span', { text: label }), id === tab ? null : tabNews(id)))),
    body);
  return cleanup || undefined;
}

/** Pasek „Odtwórz” i „ZIP” wspólny dla ulubionych i list. `items` to funkcja, bo wiersze można usuwać. */
export function listActions(rows, items) {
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

async function lists(body) {
  await session.refreshLibrary();
  const add = h('button.btn.primary', { type: 'button', testid: 'new-list' }, icon('plus'), 'Nowa lista');
  add.addEventListener('click', () => listDialog({ onSaved: (l) => navigate(listHref(l)) }));
  const can = (f) => session.features.has(f);
  const imp = can('list-import') && h('button.btn', { type: 'button', testid: 'import-list', on: { click: () => importDialog((l) => navigate(listHref(l))) } }, icon('folderOpen'), 'Importuj z pliku');
  const way = can('similar') && h('a.btn.ghost', { href: '#/path', testid: 'path-link', text: 'Droga do…' });
  const others = can('list-share') && h('a.btn.ghost', { href: '#/lists', testid: 'public-lists', text: 'Publiczne listy' });
  body.append(h('div.actions', add, imp || null, others || null, way || null), session.lists.length ? h('div.grid', session.lists.map((l) => listCard(l)))
    : emptyState('queue', 'Nie masz jeszcze list', 'Utwórz pierwszą albo użyj przycisku „Dodaj do listy” przy dowolnym utworze.'));
}

