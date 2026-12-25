// Strona główna sklepu: kafle kategorii („Przeglądaj wszystko”), a przy wpisanej frazie — wyniki wyszukiwania.
import { api } from '../api.js';
import { h, nTracks, artistHref } from '../util.js';
import { icon } from '../components/icons.js';
import { section, emptyState, infinite } from '../components/ui.js';
import { categoryTile, productShelf, productGrid, appendProducts, categoryHref } from '../components/product.js';
import { artistCover } from '../components/cover.js';
import { emptyLibrary } from './common.js';
import { firstLimit, saveCount } from '../scroll.js';
import { fold } from './artists.js';

export const PAGE = 60;
const GROUPS = [
  ['featured', 'Polecane'],
  ['collection', 'Kolekcje'],
  ['genre', 'Gatunki'],
  ['decade', 'Dekady'],
];

export async function browseView(root, ctx) {
  const q = (ctx.query.get('q') || '').trim();
  return q ? searchResults(root, q, ctx) : browseAll(root, ctx);
}

async function browseAll(root, { signal }) {
  const [health, cats] = await Promise.all([api.health(), api.categories()]);
  if (!health.tracks) { root.append(emptyLibrary()); return; }

  root.append(h('div.page-head', h('div',
    h('h1', { text: 'Przeglądaj' }),
    h('div.sub', { text: `${nTracks(health.tracks)} do odsłuchania i pobrania` }))));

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
  }
}

async function searchResults(root, q, { signal }) {
  const [res, artists] = await Promise.all([
    api.tracks({ q, limit: firstLimit(PAGE) }, signal),
    api.artists().catch(() => ({ items: [] })),
  ]);
  const fq = fold(q);
  const who = artists.items.filter((a) => fold(a.name).includes(fq)).sort((a, b) => b.track_count - a.track_count).slice(0, 8);

  root.append(h('div.page-head', h('div',
    h('h1', { text: `Wyniki dla „${q}”` }),
    h('div.sub', { testid: 'search-count', text: nTracks(res.total) }))));

  if (who.length) {
    root.append(section('Wykonawcy', h('div.chips-artists', who.map((a) => h('a.artist-chip', { href: artistHref(a.name), testid: 'search-artist' },
      artistCover(a, 64), h('span', { text: a.name }), h('small', { text: nTracks(a.track_count) })))), { testid: 'search-artists' }));
  }
  if (!res.items.length) {
    if (!who.length) root.append(emptyState('search', 'Nic nie znaleziono', `Brak utworów i wykonawców pasujących do „${q}”. Sprawdź pisownię albo wpisz mniej słów.`,
      h('a.btn', { href: '#/' }, icon('home'), 'Przeglądaj kategorie')));
    return;
  }
  const grid = productGrid(res.items);
  root.append(section('Utwory', grid, { testid: 'search-results' }));
  return paged(root, grid, res, (offset) => api.tracks({ q, limit: PAGE, offset }, signal));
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
