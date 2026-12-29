// „Moja muzyka”: zakładki użytkownika. Większe mają własne pliki (me-*.js), strona listy: list.js.
import { accounts } from '../accounts-api.js';
import { h, fold, fmtNum, debounce, store } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { avatar } from '../components/avatar.js';
import { listCard, listDialog, listHref } from '../components/lists.js';
import { pasteDialog } from '../components/paste-list.js';
import { importDialog } from '../components/list-files.js';
import { loginHref } from '../components/track-actions.js';
import { toolFields, matcher, compare } from '../components/list-tools.js';
import { navigate } from '../router.js';
import { session } from '../session.js';
import { setTitle } from '../brand.js';
import { favorites } from './me-favorites.js';
import { forYou } from './me-foryou.js';
import { watched } from './me-watch.js';
import { history } from './me-history.js';
import { requests } from './me-requests.js';
import { account } from './me-account.js';
import { personal } from './me-prefs.js';
import { notify } from './me-notify.js';
import { messages } from './me-messages.js';
import { trash } from './me-trash.js';
import { karaokeRemote } from './me-karaoke.js';

/** Zakładka -> rodzaje nowości z session.news. */
const NEWS = { 'dla-ciebie': ['followed', 'watched'], zgloszenia: ['requests'], wiadomosci: ['support'] };
function tabNews(id) {
  const n = (NEWS[id] || []).reduce((sum, kind) => sum + session.news[kind], 0);
  return n ? h('b.news-badge', { testid: `news-${id}`, title: `Nowe: ${n}`, 'aria-label': `, nowe: ${n}`, text: n > 99 ? '99+' : String(n) }) : null;
}

/** [adres, nazwa, ikona, widok, wymagane funkcje serwera (wystarczy jedna), zakładka nadrzędna] */
const TABS = [
  ['dla-ciebie', 'Dla Ciebie', 'star', (body, signal, ctx) => (ctx.id ? watched : forYou)(body, signal, ctx), ['recommend', 'follow', 'watches']],
  ['ulubione', 'Ulubione', 'heart', favorites],
  ['listy', 'Listy', 'queue', lists],
  ['historia', 'Historia', 'clock', history, ['history']],
  ['karaoke', 'Karaoke na TV', 'mic', karaokeRemote, ['tv']],
  ['zgloszenia', 'Zgłoszenia', 'listAdd', requests, ['requests']],
  ['wiadomosci', 'Wiadomości', 'message', messages, ['support']],
  ['konto', 'Konto', 'user', account],
  ['personalizacja', null, null, personal, ['prefs'], 'konto'], // podstrona zakładki, bez własnej w pasku
  ['powiadomienia', null, null, notify, ['inbox', 'digest'], 'konto'],
  ['kosz', null, null, trash, null, 'listy'], // także po wyłączeniu kosza: to, co już w nim jest, można przywrócić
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

export async function meView(root, { params, query, signal }) {
  setTitle('Moja muzyka');
  if (!session.user) { guest(root); return undefined; }
  const tabs = TABS.filter(([, , , , needs]) => !needs || needs.some((f) => session.features.has(f)));
  const [tab, , , view, , parent] = tabs.find(([id]) => id === params.tab) || tabs[0];
  const body = h('div', { testid: `me-${tab}` });
  const cleanup = await load(root, async () => view(body, signal, { id: params.id, query }));
  if (!session.user) return undefined;
  root.append(
    h('header.me-head', avatar(session.user, 'big'), h('div', h('h1', { text: session.user.name }), h('div.muted', { text: session.user.email }))),
    h('nav.tabs', { 'aria-label': 'Moja muzyka' }, tabs.filter((t) => t[1]).map(([id, label, ic]) => h('a.tab', { href: `#/me/${id}`, testid: `me-tab-${id}`, 'aria-current': id === (parent || tab) ? 'page' : null }, icon(ic), h('span', { text: label }), id === tab ? null : tabNews(id)))),
    body);
  return cleanup || undefined;
}

/** Według daty zmiany układa je już serwer. */
const LIST_SORTS = [['', 'Ostatnio zmienione'], ['name', 'Nazwa (A–Z)'], ['size', 'Najwięcej utworów']];
const LIST_ORDER = { name: (a, b) => compare(a.name, b.name), size: (a, b) => b.track_count - a.track_count };
const MANY = 8;

/** Kafle list; przy dłuższym zbiorze także filtr i sortowanie. */
function listGrid(all) {
  const grid = h('div.grid');
  const cards = new Map(all.map((l) => [l, listCard(l)]));
  if (all.length <= MANY) { grid.append(...cards.values()); return [grid]; }
  const names = new Map(all.map((l) => [l, fold(`${l.name} ${l.role === 'owner' ? '' : l.owner.name}`)]));
  const { filter, sort } = toolFields('lists', 'Szukaj listy', LIST_SORTS);
  const count = h('div.list-note.muted', { role: 'status', testid: 'lists-count' });
  sort.value = store.get('listsSort', '');
  if (sort.selectedIndex < 0) sort.value = '';
  const order = () => grid.append(...(sort.value ? [...all].sort(LIST_ORDER[sort.value]) : all).map((l) => cards.get(l)));
  const narrow = () => {
    const match = matcher(filter.value);
    let n = 0;
    for (const [l, card] of cards) { card.hidden = !!match && !match(names.get(l)); if (!card.hidden) n++; }
    count.textContent = match ? `${fmtNum(n)} z ${fmtNum(all.length)} list` : '';
  };
  filter.addEventListener('input', debounce(narrow, 100));
  sort.addEventListener('change', () => { store.set('listsSort', sort.value); order(); });
  order();
  return [h('div.list-tools', h('div.list-tools-row', filter, sort), count), grid];
}

async function lists(body, signal) {
  const [deleted] = await Promise.all([accounts.deletedLists(signal).then((t) => t.items.length, () => 0), session.refreshLibrary()]); // błąd kosza nie psuje zakładki
  const add = h('button.btn.primary', { type: 'button', testid: 'new-list' }, icon('plus'), 'Nowa lista');
  add.addEventListener('click', () => listDialog({ onSaved: (l) => navigate(listHref(l)) }));
  const can = (f) => session.features.has(f);
  const imp = can('list-import') && h('button.btn', { type: 'button', testid: 'import-list', on: { click: () => importDialog((l) => navigate(listHref(l))) } }, icon('folderOpen'), 'Importuj z pliku');
  const paste = can('paste') && h('button.btn', { type: 'button', testid: 'paste-list', on: { click: () => pasteDialog((l) => navigate(listHref(l))) } }, icon('listAdd'), 'Ułóż ze spisu');
  const way = can('similar') && h('a.btn.ghost', { href: '#/path', testid: 'path-link', text: 'Droga do…' });
  const others = can('list-share') && h('a.btn.ghost', { href: '#/lists', testid: 'public-lists', text: 'Publiczne listy' });
  const bin = deleted > 0 && h('a.btn.ghost', { href: '#/me/kosz', testid: 'trash-link' }, icon('trash'), `Usunięte listy (${deleted})`);
  body.append(h('div.actions', add, paste || null, imp || null, others || null, way || null, bin || null), ...(session.lists.length ? listGrid(session.lists)
    : [emptyState('queue', 'Nie masz jeszcze list', 'Utwórz pierwszą albo użyj przycisku „Dodaj do listy” przy dowolnym utworze.')]));
}

