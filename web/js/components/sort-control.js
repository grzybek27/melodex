// Lista „Sortuj” na siatkach utworów. Wybór jest w adresie, więc przetrwa odświeżenie i „Wstecz”.
import { h } from '../util.js';
import { parseHash, replaceQuery, render } from '../router.js';
import { session } from '../session.js';

const SORTS = {
  'title:asc': 'Tytuł A–Z',
  'artist:asc': 'Wykonawca A–Z',
  'added:desc': 'Najnowsze',
  'downloads:desc': 'Najczęściej pobierane',
  'rating:desc': 'Najwyżej oceniane',
  'duration:asc': 'Najkrótsze',
  'duration:desc': 'Najdłuższe',
};

/** Nowe parametry adresu bez wpisu w historii. Widok z `update` tylko podmienia listę: zostaje fokus i miejsce na stronie. */
export async function applyQuery(query) {
  const main = document.getElementById('main'), top = main.scrollTop, { path } = parseHash();
  replaceQuery(query);
  await render({ soft: true });
  if (parseHash().path === path) main.scrollTop = top;
}

/** `first`: nazwa domyślnej kolejności, `skip`: pozycje bez sensu na tej stronie. `read(query)` ustawia listę i zwraca {sort, order} albo {}. */
export function sortControl(id, { first = 'Domyślnie', skip = [] } = {}) {
  const items = Object.entries(SORTS).filter(([v]) => !skip.includes(v) && (v !== 'rating:desc' || session.features.has('ratings')));
  const select = h('select.field', { id, testid: id }, [['', first], ...items].map(([value, text]) => h('option', { value, text })));
  select.addEventListener('change', () => {
    const p = parseHash().query, [sort, order] = select.value.split(':');
    p.delete('sort'); p.delete('order');
    if (sort) { p.set('sort', sort); p.set('order', order); }
    applyQuery(p);
  });
  const read = (query) => {
    const [sort, order] = [query.get('sort') || '', query.get('order') || ''];
    const known = items.some(([v]) => v === `${sort}:${order}`);
    select.value = known ? `${sort}:${order}` : '';
    return known ? { sort, order } : {};
  };
  return { el: h('label.sort-label', { for: id }, h('span', { text: 'Sortuj' }), select), read };
}
