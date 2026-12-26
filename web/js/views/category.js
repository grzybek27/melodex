// Kategoria sklepu: nagłówek, sortowanie i siatka kafli produktów.
import { api, ZIP_MAX } from '../api.js';
import { h, nTracks } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { productGrid, kindLabel, categoryIcon } from '../components/product.js';
import { applyGradient } from '../components/cover.js';
import { selectButton } from '../components/select.js';
import { downloadZip } from '../components/actions.js';
import { toastError } from '../components/toast.js';
import { replaceQuery, render } from '../router.js';
import { firstLimit } from '../scroll.js';
import { PAGE, paged } from './browse.js';
import { session } from '../session.js';

const SORTS = {
  '': 'Domyślnie',
  'title:asc': 'Tytuł A–Z',
  'artist:asc': 'Wykonawca A–Z',
  'added:desc': 'Najnowsze',
  'downloads:desc': 'Najczęściej pobierane',
  'rating:desc': 'Najwyżej oceniane',
  'duration:asc': 'Najkrótsze',
  'duration:desc': 'Najdłuższe',
};

export async function categoryView(root, { params, query, signal }) {
  const id = params.id;
  const { items } = await api.categories();
  let cat = items.find((c) => c.id === id)
    || (id.startsWith('genre:') ? { id, kind: 'genre', name: id.slice(6) } : undefined); // mały gatunek nie ma kafla na stronie głównej

  const key = `${query.get('sort') || ''}:${query.get('order') || ''}`;
  const sel = key in SORTS ? key : '';
  // Bez wybranego sortowania nie wysyłamy sort/order — backend używa domyślnego dla kategorii.
  const sort = sel ? { sort: sel.split(':')[0], order: sel.split(':')[1] } : {};
  const filter = { category: id, ...sort };

  let first;
  try { first = await api.tracks({ ...filter, limit: firstLimit(PAGE) }, signal); } catch (e) {
    if (e.status !== 422) throw e;
    root.append(emptyState('search', 'Nie ma takiej kategorii', 'Mogła zniknąć po zmianie biblioteki.', h('a.btn', { href: '#/', text: 'Wszystkie kategorie' })));
    return;
  }

  // Stary link do kolekcji ma inne id niż lista kategorii, więc nazwę bierzemy z utworu.
  if (!cat && id.startsWith('folder:') && first.items.length) {
    const { collection } = await api.track(first.items[0].id, signal);
    if (collection) cat = { ...collection, kind: 'collection' };
  }

  const name = cat?.name || 'Kategoria';
  const total = cat?.track_count ?? first.total;
  document.title = `${name} — Melodex`;
  const hero = h('header.hero.hero-slim', { testid: 'category-hero' },
    h('div.hero-icon', { 'aria-hidden': 'true' }, icon(cat ? categoryIcon(cat) : 'note')),
    h('div.hero-text',
      cat ? h('div.hero-kicker', { text: kindLabel(cat.kind) }) : null,
      h('h1', { text: name }),
      cat?.kind === 'featured' && cat.description ? h('div.hero-desc', { text: cat.description }) : null,
      h('div.hero-meta', h('b', { testid: 'category-count', text: nTracks(total) }))));
  applyGradient(hero, id);

  const select = h('select.field', { id: 'category-sort', testid: 'category-sort' },
    Object.entries(SORTS).filter(([v]) => v !== 'rating:desc' || session.features.has('ratings')).map(([v, label]) => h('option', { value: v, text: label, selected: v === sel })));
  select.value = sel;
  select.addEventListener('change', () => {
    const p = new URLSearchParams();
    if (select.value) { const [s, o] = select.value.split(':'); p.set('sort', s); p.set('order', o); }
    replaceQuery(p);
    render();
  });

  const zip = h('button.btn', { type: 'button', testid: 'category-zip' }, icon('zip'), total > ZIP_MAX ? `Pobierz pierwsze ${ZIP_MAX} (ZIP)` : 'Pobierz wszystkie (ZIP)');
  zip.addEventListener('click', async () => {
    zip.disabled = true;
    try { await downloadZip((await api.allTracks(filter, ZIP_MAX)).slice(0, ZIP_MAX)); } catch (e) { toastError(e); } finally { zip.disabled = false; }
  });

  const grid = productGrid(first.items);
  root.append(hero,
    h('div.toolbar', h('label.sort-label', { for: 'category-sort' }, h('span', { text: 'Sortuj' }), select),
      first.items.length ? h('div.toolbar-actions', selectButton((max) => api.allTracks(filter, max)), session.canDownload ? zip : null) : null),
    first.items.length ? grid : emptyState('note', 'Brak utworów', 'Ta kategoria jest teraz pusta.'));
  return paged(root, grid, first, (offset) => api.tracks({ ...filter, limit: PAGE, offset }, signal));
}
