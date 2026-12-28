// Kategoria sklepu: nagłówek, sortowanie, szybkie filtry i siatka kafli produktów.
import { api, ZIP_MAX } from '../api.js';
import { h, nTracks, fmtNum } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { productGrid, kindLabel, categoryIcon } from '../components/product.js';
import { applyGradient } from '../components/cover.js';
import { selectButton } from '../components/select.js';
import { saveLiveButton } from '../components/live-list.js';
import { watchButton, watchKind } from '../components/watch.js';
import { listHref } from '../components/lists.js';
import { sortControl } from '../components/sort-control.js';
import { quickFilters, readFilters, filterQuery, filterFacts } from '../components/quick-filters.js';
import { downloadZip } from '../components/actions.js';
import { toastError } from '../components/toast.js';
import { parseHash, navigate } from '../router.js';
import { firstLimit } from '../scroll.js';
import { PAGE, paged } from './browse.js';
import { session } from '../session.js';
import { setTitle } from '../brand.js';

export async function categoryView(root, { params, query, signal }) {
  const id = params.id, { path } = parseHash();
  const { items } = await api.categories();
  let cat = items.find((c) => c.id === id)
    || (id.startsWith('genre:') ? { id, kind: 'genre', name: id.slice(6) } : undefined); // mały gatunek nie ma kafla na stronie głównej

  const sort = sortControl('category-sort');
  let filters, filter;
  // Bez wybranego sortowania nie wysyłamy sort/order — backend używa domyślnego dla kategorii.
  const read = (q) => { filters = readFilters(q); filter = { category: id, ...sort.read(q), q: filterQuery(filters) }; };
  read(query);

  // Które filtry mają sens, widać po utworach kategorii; gdy cała mieści się na pierwszej stronie, wystarczy ona.
  const whole = !filter.q && cat?.track_count <= PAGE;
  const sample = whole ? null : api.categoryFacts(id, filterFacts).catch(() => null); // bez niej strona działa, tylko bez propozycji
  let first;
  try { first = await api.tracks({ ...filter, limit: firstLimit(PAGE) }, signal); } catch (e) {
    if (e.status !== 422) throw e;
    root.append(emptyState('search', 'Nie ma takiej kategorii', 'Mogła zniknąć po zmianie biblioteki.', h('a.btn', { href: '#/', text: 'Wszystkie kategorie' })));
    return;
  }
  const facts = whole ? filterFacts(first) : await sample;

  // Stary link do kolekcji ma inne id niż lista kategorii, więc nazwę bierzemy z utworu.
  if (!cat && id.startsWith('folder:') && first.items.length) {
    const { collection } = await api.track(first.items[0].id, signal);
    if (collection) cat = { ...collection, kind: 'collection' };
  }

  const name = cat?.name || 'Kategoria';
  const count = h('b', { testid: 'category-count', role: 'status' });
  const hero = h('header.hero.hero-slim', { testid: 'category-hero' },
    h('div.hero-icon', { 'aria-hidden': 'true' }, icon(cat ? categoryIcon(cat) : 'note')),
    h('div.hero-text',
      cat ? h('div.hero-kicker', { text: kindLabel(cat.kind) }) : null,
      h('h1', { text: name }),
      cat?.kind === 'featured' && cat.description ? h('div.hero-desc', { text: cat.description }) : null,
      h('div.hero-meta', count)));
  applyGradient(hero, id);

  const zipLabel = h('span');
  const zip = h('button.btn', { type: 'button', testid: 'category-zip' }, icon('zip'), zipLabel);
  zip.addEventListener('click', async () => {
    zip.disabled = true;
    try { await downloadZip((await api.allTracks(filter, ZIP_MAX)).slice(0, ZIP_MAX)); } catch (e) { toastError(e); } finally { zip.disabled = false; }
  });

  const bar = quickFilters(facts);
  const watch = cat && watchKind(cat.id) ? watchButton(() => ({ q: filter.q, category: cat.id, category_name: name })) : null;
  const actions = h('div.toolbar-actions', watch, selectButton((max) => api.allTracks(filter, max)), saveLiveButton(() => ({ q: filter.q, category: id, sort: filter.sort, name }), (l) => navigate(listHref(l))), session.canDownload ? zip : null);
  const body = h('div');
  root.append(hero, h('div.toolbar', sort.el, actions), bar.el, body);

  let stopPaging = null;
  function draw(res) {
    const now = filter; // kolejne strony mają te same filtry, co pierwsza
    const all = facts?.total ?? cat?.track_count;
    setTitle(name);
    count.textContent = now.q && all != null ? `${nTracks(res.total)} z ${fmtNum(all)}` : nTracks(res.total);
    zipLabel.textContent = res.total > ZIP_MAX ? `Pobierz pierwsze ${ZIP_MAX} (ZIP)` : 'Pobierz wszystkie (ZIP)';
    actions.hidden = !res.items.length;
    watch?.paint(); // z innymi filtrami to inne obserwowanie
    bar.paint(filters);
    stopPaging?.();
    const grid = productGrid(res.items);
    body.replaceChildren(res.items.length ? grid
      : now.q ? emptyState('search', 'Nic nie pasuje do filtrów', 'Zmień je albo wyczyść, żeby zobaczyć całą kategorię.', h('button.btn', { type: 'button', testid: 'filter-reset', text: 'Wyczyść filtry', on: { click: bar.clear } }))
        : emptyState('note', 'Brak utworów', 'Ta kategoria jest teraz pusta.'));
    stopPaging = paged(body, grid, res, (offset) => api.tracks({ ...now, limit: PAGE, offset }, signal));
  }
  draw(first);

  let turn = 0;
  return Object.assign(() => stopPaging?.(), {
    accepts: () => parseHash().path === path,
    update: async (_params, next) => {
      const my = ++turn;
      read(next);
      const res = await api.tracks({ ...filter, limit: firstLimit(PAGE) }, signal);
      if (my !== turn || signal.aborted) throw new DOMException('Nieaktualne', 'AbortError'); // w drodze jest już nowsza lista
      draw(res);
    },
  });
}
