// Strona główna sklepu: kafle kategorii („Przeglądaj wszystko”), a przy wpisanej frazie — wyniki wyszukiwania.
import { api } from '../api.js';
import { h, nTracks, artistHref, fold } from '../util.js';
import { icon } from '../components/icons.js';
import { section, emptyState, infinite } from '../components/ui.js';
import { categoryTile, productShelf, productCard, appendProducts, categoryHref } from '../components/product.js';
import { artistCover } from '../components/cover.js';
import { selectButton } from '../components/select.js';
import { recentShelf } from '../components/recent.js';
import { emptyLibrary } from './common.js';
import { firstLimit, saveCount } from '../scroll.js';
import { SEARCH_PAGE, showTotal } from '../components/search.js';
import { chips, plainWords, plainText } from '../query.js';
import { session } from '../session.js';
import { welcome } from '../brand.js';
import { accounts } from '../accounts-api.js';
import { requestButton, requestHint } from '../components/request-track.js';
import { WHY } from './me-foryou.js';

export const PAGE = SEARCH_PAGE;
const GROUPS = [
  ['featured', 'Polecane'],
  ['collection', 'Kolekcje'],
  ['genre', 'Gatunki'],
  ['decade', 'Dekady'],
];

export async function browseView(root, ctx) {
  const q = (ctx.query.get('q') || '').trim();
  return q ? searchResults(root, ctx) : browseAll(root, ctx);
}

async function browseAll(root, { signal }) {
  const [health, cats] = await Promise.all([api.health(), api.categories()]);
  const extra = [recentShelf(signal), forYouShelf(signal)].map((p) => p.catch((e) => { if (e.name === 'AbortError') throw e; return null; })); // dodatek: jego błąd nie psuje strony
  extra.forEach((p) => p.catch(() => {}));
  showTotal(health.tracks);
  const hello = welcome();
  if (hello) root.append(hello);
  if (!health.tracks) { root.append(emptyLibrary()); return; }

  root.append(h('div.page-head', h('div',
    h('h1', { text: 'Przeglądaj' }),
    h('div.sub', { text: `${nTracks(health.tracks)} ${session.canDownload ? 'do odsłuchania i pobrania' : 'do odsłuchania'}` }))));

  const items = cats.items || [];
  for (const [kind, title] of GROUPS) {
    const group = items.filter((c) => c.kind === kind);
    if (!group.length) continue;
    root.append(section(title, h('div.cat-grid', group.map(categoryTile)), { testid: `browse-${kind}` }));
    // Tuż pod „Polecane”: półka z najnowszymi utworami — od razu widać towar, nie tylko kategorie.
    if (kind === 'featured' && items.some((c) => c.id === 'new')) {
      try {
        const r = await api.tracks({ category: 'new', limit: 12 }, signal);
        if (r.items.length) root.append(section('Nowości', productShelf(r.items), { href: categoryHref('new'), testid: 'browse-new' }));
      } catch (e) { if (e.name === 'AbortError') throw e; /* kategorie są ważniejsze niż półka */ }
    }
    if (kind === 'featured') for (const shelf of await Promise.all(extra)) if (shelf) root.append(shelf);
  }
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
    if (pick) { pick.classList.add('sm'); results.querySelector('.section-head').append(pick); }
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

/** Brak wyników: podpowiada, bez którego filtra coś by się znalazło. */
function nothing(q, signal) {
  const filters = chips(q).slice(0, 6);
  const home = h('a.btn', { href: '#/' }, icon('home'), 'Przeglądaj kategorie');
  if (!filters.length) return emptyState('search', 'Nic nie znaleziono', `Brak utworów i wykonawców pasujących do „${q}”. Sprawdź pisownię albo wpisz mniej słów.`, [didYouMean(q, signal), h('div.empty-tips', requestButton(q, 'btn primary'), home)]);
  const tips = h('div.empty-tips', { testid: 'empty-tips' }, home);
  Promise.all(filters.map(async (f) => ({ ...f, n: f.rest ? (await api.tracks({ q: f.rest, limit: 1 }, signal)).total : 0 }))).then((all) => {
    const found = all.filter((f) => f.n).sort((a, b) => b.n - a.n);
    tips.replaceChildren(...(found.length ? found.map((f) => h('a.btn', { href: `#/?${new URLSearchParams({ q: f.rest })}`, testid: 'empty-tip' },
      icon('close'), `Usuń „${f.text}”: ${nTracks(f.n)}`)) : [home]));
  }).catch(() => {}); // sama podpowiedź: bez niej zostaje link do kategorii
  return emptyState('search', 'Nic nie znaleziono', filters.length > 1 ? 'Żaden utwór nie spełnia wszystkich warunków naraz.' : 'Żaden utwór nie spełnia tego warunku.', tips);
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
