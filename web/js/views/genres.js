// Gatunki biblioteki (z plików i z Navidrome) w głównych kategoriach.
import { api } from '../api.js';
import { h, plural, nTracks, debounce, fold, store } from '../util.js';
import { emptyState } from '../components/ui.js';
import { categoryTile } from '../components/product.js';
import { groupGenres } from '../genre-groups.js';
import { session } from '../session.js';
import { setTitle } from '../brand.js';

const SORTS = [['count', 'Najwięcej utworów'], ['name', 'Alfabetycznie']];

export async function genresView(root) {
  setTitle('Gatunki');
  // Okładki zna tylko lista kategorii; gatunki z kilkoma utworami mają zamiast nich ikonę.
  const [{ items }, cats] = await Promise.all([api.genres(), api.categories().catch(() => ({ items: [] }))]);
  const covers = new Map(cats.items.map((c) => [c.id, c.cover_ids]));
  const genres = items.map((g) => ({ id: `genre:${g.name}`, kind: 'genre', name: g.name, track_count: g.track_count, cover_ids: g.cover_ids || covers.get(`genre:${g.name}`) }));
  if (!genres.length) {
    root.append(h('div.page-head', h('h1', { text: 'Gatunki' })), emptyState('note', 'Utwory nie mają jeszcze gatunków',
      session.isAdmin ? 'Uzupełnij gatunki w plikach muzycznych i przeskanuj bibliotekę.' : 'Pojawią się tutaj, gdy administrator je uzupełni.'));
    return;
  }
  const filter = h('input.filter-input', { type: 'search', placeholder: 'Filtruj gatunki', 'aria-label': 'Filtruj gatunki', testid: 'genre-filter' });
  const sort = h('select.field', { id: 'genre-sort', testid: 'genre-sort' }, SORTS.map(([v, l]) => h('option', { value: v, text: l })));
  sort.value = store.get('genreSort', 'count');
  if (!sort.value) sort.value = 'count';
  const grid = h('div', { testid: 'genre-grid' }), sub = h('div.sub', { role: 'status', testid: 'genre-count' });
  const draw = () => {
    const q = fold(filter.value.trim());
    const list = genres.filter((g) => fold(g.name).includes(q))
      .sort((a, b) => (sort.value === 'count' && b.track_count - a.track_count) || a.name.localeCompare(b.name, 'pl'));
    sub.textContent = plural(list.length, 'gatunek', 'gatunki', 'gatunków');
    grid.replaceChildren(...(list.length ? groupGenres(list).map((g) => h('section.section', { testid: 'genre-group', 'aria-label': g.name },
      h('div.section-head', h('h2', { text: g.name }), h('span.muted', { text: nTracks(g.track_count) })), h('div.cat-grid', g.items.map(categoryTile)))) : [emptyState('search', 'Brak gatunków', `Nic nie pasuje do „${filter.value.trim()}”.`)]));
  };
  filter.addEventListener('input', debounce(draw, 150));
  sort.addEventListener('change', () => { store.set('genreSort', sort.value); draw(); });
  draw();
  root.append(h('div.page-head', h('div', h('h1', { text: 'Gatunki' }), sub), h('div.head-tools', filter, h('label.sr-only', { for: 'genre-sort', text: 'Sortuj gatunki' }), sort)), grid);
}
