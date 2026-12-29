// Strona główna sklepu: kafle kategorii („Przeglądaj wszystko”), a przy wpisanej frazie — wyniki wyszukiwania.
import { api } from '../api.js';
import { h, nTracks, artistHref, fold } from '../util.js';
import { icon } from '../components/icons.js';
import { section, emptyState, infinite } from '../components/ui.js';
import { categoryTile, productShelf, productCard, appendProducts, categoryHref } from '../components/product.js';
import { artistCover } from '../components/cover.js';
import { selectButton } from '../components/select.js';
import { saveLiveButton } from '../components/live-list.js';
import { canWatch, watchButton } from '../components/watch.js';
import { listHref } from '../components/lists.js';
import { navigate } from '../router.js';
import { recentShelf } from '../components/recent.js';
import { emptyLibrary } from './common.js';
import { firstLimit, saveCount } from '../scroll.js';
import { SEARCH_PAGE, showTotal } from '../components/search.js';
import { chips, plainWords, plainText } from '../query.js';
import { session } from '../session.js';
import { welcome } from '../brand.js';
import { packCard } from '../components/packs.js';
import { loadHome, HOME_DEFAULT } from '../home.js';
import { accounts } from '../accounts-api.js';
import { reportMissing } from '../components/missing-report.js';
import { requestButton, requestHint } from '../components/request-track.js';
import { WHY } from './me-foryou.js';
import { prefsHint, PREFS_HREF } from './me-prefs.js';

export const PAGE = SEARCH_PAGE;
const GROUPS = { featured: 'Polecane', label: 'Etykiety', collection: 'Kolekcje', genre: 'Gatunki', decade: 'Dekady' };

export async function browseView(root, ctx) {
  const q = (ctx.query.get('q') || '').trim();
  return q ? searchResults(root, ctx) : browseAll(root, ctx);
}

async function browseAll(root, { signal }) {
  const [health, cats, home] = await Promise.all([api.health(), api.categories(), loadHome().catch(() => HOME_DEFAULT)]); // bez układu zostaje domyślny
  showTotal(health.tracks);
  const hello = welcome();
  if (hello) root.append(hello);
  if (!health.tracks) { root.append(emptyLibrary()); return; }

  root.append(h('div.page-head', h('div',
    h('h1', { text: 'Przeglądaj' }),
    h('div.sub', { text: `${nTracks(health.tracks)} ${session.canDownload ? 'do odsłuchania i pobrania' : 'do odsłuchania'}` }))));

  if (home.hint) root.append(prefsHint());

  const items = cats.items || [];
  const tiles = (kind) => { const group = items.filter((c) => c.kind === kind); return group.length ? section(GROUPS[kind], h('div.cat-grid', group.map(categoryTile)), { testid: `browse-${kind}` }) : null; };
  const shelf = async (id, title) => {
    if (!items.some((c) => c.id === id)) return null;
    const r = await api.tracks({ category: id, limit: 12 }, signal);
    return r.items.length ? section(title, productShelf(r.items), { href: categoryHref(id), testid: `browse-${id}` }) : null;
  };
  const mine = async (id, title, found, link) => { const { items: list } = session.user ? await found() : { items: [] }; return list.length ? section(title, productShelf(list), { ...link, testid: `browse-${id}` }) : null; };
  const make = {
    new: () => shelf('new', 'Nowości'), popular: () => shelf('popular', 'Popularne'), recent: () => recentShelf(signal), foryou: () => forYouShelf(signal),
    mygenres: () => (session.features.has('prefs') ? mine('mygenres', 'Twoje gatunki', () => accounts.newFromGenres(12, signal), { href: PREFS_HREF, linkLabel: 'Zmień gatunki' }) : null),
    followed: () => (session.features.has('follow') ? mine('followed', 'Nowe u obserwowanych', () => accounts.newFromFollowed({ limit: 12 }, signal), { href: '#/me/dla-ciebie' }) : null),
    packs: () => home.packs && section('Paczki', h('div.pshelf.pack-shelf', home.packs.map(packCard)), { href: '#/packs', testid: 'browse-packs' }),
    picked: () => home.picked && section(home.picked.title, productShelf(home.picked.items), { href: home.picked.href, testid: 'browse-picked' }),
  };
  // Sekcje ładują się naraz, a błąd jednej nie psuje strony.
  const parts = await Promise.all(home.sections.map(async (id) => {
    try { return await (GROUPS[id] ? tiles(id) : make[id]?.()); } catch (e) { if (e.name === 'AbortError') throw e; return null; }
  }));
  root.append(...parts.filter(Boolean));
}

/** Kilka polecanych dla zalogowanego; null, dopóki nie wiadomo, co lubi (same popularne to nie polecenie). */
async function forYouShelf(signal) {
  if (!session.user || !session.features.has('recommend')) return null;
  const items = (await accounts.recommended(12, signal)).items.filter((r) => r.reason.kind !== 'popular');
  if (items.length < 3) return null;
  return section('Dla Ciebie', h('div.pshelf', items.map((r) => productCard(r.track, { note: WHY[r.reason.kind]?.(r.reason.name) }))), { href: '#/me', testid: 'browse-foryou' });
}

/** Wyniki wyszukiwania. Kolejne zapytania podmieniają treść dopiero, gdy przyjdzie odpowiedź: lista nie miga przy pisaniu. */
async function searchResults(root, { query, signal }) {
  const title = h('h1');
  const count = h('div.sub', { testid: 'search-count', role: 'status' });
  const notes = h('div', { testid: 'search-notes' });
  const body = h('div');
  root.append(h('div.page-head', h('div', title, count, notes)), body);
  let turn = 0;
  let ctrl = null;
  let stopPaging = null;
  let cards = new Map(); // id -> {t, el}; ten sam utwór zachowuje kafel, więc okładka nie wczytuje się od nowa

  async function show(q) {
    const my = ++turn;
    ctrl?.abort();
    ctrl = new AbortController();
    const { signal: stop } = ctrl;
    const [res, artists] = await Promise.all([
      api.tracks({ q, limit: firstLimit(PAGE) }, stop),
      api.artists().catch(() => ({ items: [] })),
    ]);
    // Spóźniona odpowiedź nie może zastąpić nowszej, nawet gdy przerwanie zapytania nie zdążyło zadziałać.
    if (my !== turn || signal.aborted) throw new DOMException('Nieaktualne', 'AbortError');
    stopPaging?.();
    draw(q, res, artists.items, stop);
  }

  function draw(q, res, artists, stop) {
    // Filtry widać już jako etykiety pod polem; nagłówek powtarza tylko słowa.
    const words = chips(q).length ? plainText(q) : q;
    title.textContent = words ? `Wyniki dla „${words}”` : 'Wyniki wyszukiwania';
    count.textContent = nTracks(res.total);
    showTotal(res.total);
    notes.replaceChildren(...(res.query?.notes || []).map((text) => h('p.search-note', icon('info'), h('span', { text }))));
    const fq = fold(plainWords(q));
    const who = fq && !chips(q).length
      ? artists.filter((a) => fold(a.name).includes(fq)).sort((a, b) => b.track_count - a.track_count).slice(0, 8) : [];
    const parts = [];
    if (who.length) {
      parts.push(section('Wykonawcy', h('div.chips-artists', who.map((a) => h('a.artist-chip', { href: artistHref(a.name), testid: 'search-artist' },
        artistCover(a, 64), h('span', { text: a.name }), h('small', { text: nTracks(a.track_count) })))), { testid: 'search-artists' }));
    }
    if (!res.items.length) {
      cards = new Map();
      reportMissing(q, stop);
      if (!who.length) parts.push(nothing(q, stop)); else { const hint = requestHint(q); if (hint) parts.push(hint); }
      body.replaceChildren(...parts);
      stopPaging = null;
      return;
    }
    const next = new Map();
    const grid = h('div.pgrid', res.items.map((t) => {
      const old = cards.get(t.id);
      const same = old && JSON.stringify(old.t.match) === JSON.stringify(t.match);
      next.set(t.id, same ? old : { t, el: productCard(t) });
      return next.get(t.id).el;
    }));
    cards = next;
    const results = section('Utwory', grid, { testid: 'search-results' });
    const pick = res.total > 1 && selectButton((max) => api.allTracks({ q }, max));
    const buttons = [canWatch() && watchButton(() => ({ q })), saveLiveButton(() => ({ q }), (l) => navigate(listHref(l))), pick].filter(Boolean);
    for (const b of buttons) b.classList.add('sm');
    if (buttons.length) results.querySelector('.section-head').append(h('div.head-actions', buttons));
    parts.push(results);
    body.replaceChildren(...parts);
    const hint = words && requestHint(q);
    if (hint) grid.after(hint);
    stopPaging = paged(body, grid, res, (offset) => api.tracks({ q, limit: PAGE, offset }, stop));
  }

  await show((query.get('q') || '').trim());
  return Object.assign(() => { ctrl.abort(); stopPaging?.(); }, {
    accepts: (next) => !!(next.get('q') || '').trim(),
    update: (_params, next) => show((next.get('q') || '').trim()),
  });
}

/** Przy literówce: link do poprawionej frazy. Pojawia się, gdy serwer coś znajdzie. */
function didYouMean(q, signal) {
  const host = h('p.did-you-mean', { testid: 'suggest', role: 'status', hidden: true });
  api.suggest(q, signal).then(({ suggestion: s }) => {
    if (!s) return;
    host.replaceChildren('Czy chodziło Ci o: ', h('a', { href: `#/?${new URLSearchParams({ q: s.q })}`, testid: 'suggest-link', text: s.q }), ` (${nTracks(s.total)})?`);
    host.hidden = false;
  }).catch(() => {}); // sama podpowiedź
  return host;
}

/** Brak wyników: podpowiada, bez którego filtra coś by się znalazło, i pozwala poczekać, aż się pojawi. */
function nothing(q, signal) {
  const wait = canWatch() ? watchButton(() => ({ q }), { labels: ['Daj znać, gdy się pojawi', 'Damy znać, gdy się pojawi'] }) : null;
  const filters = chips(q).slice(0, 6);
  const home = h('a.btn', { href: '#/' }, icon('home'), 'Przeglądaj kategorie');
  if (!filters.length) return emptyState('search', 'Nic nie znaleziono', `Brak utworów i wykonawców pasujących do „${q}”. Sprawdź pisownię albo wpisz mniej słów.`, [didYouMean(q, signal), h('div.empty-tips', requestButton(q, 'btn primary'), wait, home)]);
  const tips = h('div.empty-tips', { testid: 'empty-tips' }, home);
  Promise.all(filters.map(async (f) => ({ ...f, n: f.rest ? (await api.tracks({ q: f.rest, limit: 1 }, signal)).total : 0 }))).then((all) => {
    const found = all.filter((f) => f.n).sort((a, b) => b.n - a.n);
    tips.replaceChildren(...(found.length ? found.map((f) => h('a.btn', { href: `#/?${new URLSearchParams({ q: f.rest })}`, testid: 'empty-tip' },
      icon('close'), `Usuń „${f.text}”: ${nTracks(f.n)}`)) : [home]));
  }).catch(() => {}); // sama podpowiedź: bez niej zostaje link do kategorii
  return emptyState('search', 'Nic nie znaleziono', filters.length > 1 ? 'Żaden utwór nie spełnia wszystkich warunków naraz.' : 'Żaden utwór nie spełnia tego warunku.', [tips, wait && h('div.empty-tips', wait)]);
}

/** Dokładanie kolejnych stron do siatki; zwraca funkcję sprzątającą. */
export function paged(host, grid, first, load) {
  let n = first.items.length;
  saveCount(n);
  if (n >= first.total) return () => {};
  return infinite(host, async () => {
    const r = await load(n);
    appendProducts(grid, r.items);
    n += r.items.length;
    saveCount(n);
    return r.items.length > 0 && n < r.total;
  });
}
