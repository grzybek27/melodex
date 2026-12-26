// Wykonawcy: siatka z indeksem liter i filtrem oraz strona wykonawcy z kaflami utworów.
import { api } from '../api.js';
import { h, nTracks, nArtists, fmtLong, artistHref, debounce, fold } from '../util.js';
import { icon } from '../components/icons.js';
import { artistCover, applyGradient } from '../components/cover.js';
import { emptyState } from '../components/ui.js';
import { productGrid } from '../components/product.js';
import { followButton } from '../components/follow.js';
import { selectButton } from '../components/select.js';
import { downloadZip } from '../components/actions.js';
import { toastError } from '../components/toast.js';
import { firstLimit } from '../scroll.js';
import { PAGE, paged } from './browse.js';
import { session } from '../session.js';
import { emptyLibrary } from './common.js';

export { fold };

export function artistCard(a) {
  return h('a.card.round', { href: artistHref(a.name), testid: 'artist-card' },
    h('div.card-cover-wrap', artistCover(a, 300)),
    h('div.card-title', { text: a.name, title: a.name }),
    h('div.card-sub', { text: nTracks(a.track_count) }));
}

const letterOf = (name) => {
  const c = fold(name).charAt(0).toUpperCase();
  return /[A-Z]/.test(c) ? c : '#';
};

export async function artistsView(root) {
  const { items } = await api.artists();
  if (!items.length) { root.append(emptyLibrary()); return; }

  const filter = h('input.filter-input', { type: 'search', placeholder: 'Filtruj wykonawców', 'aria-label': 'Filtruj wykonawców', testid: 'artist-filter' });
  const grid = h('div.grid');
  const alpha = h('nav.alpha', { 'aria-label': 'Skocz do litery' });
  const sub = h('div.sub');
  root.append(h('div.page-head', h('div', h('h1', { text: 'Wykonawcy' }), sub), filter), alpha, grid);

  const draw = (q) => {
    const fq = fold(q.trim());
    const list = fq ? items.filter((a) => fold(a.name).includes(fq)) : items;
    sub.textContent = nArtists(list.length);
    const groups = new Map();
    for (const a of list) {
      const L = letterOf(a.name);
      if (!groups.has(L)) groups.set(L, []);
      groups.get(L).push(a);
    }
    const letters = [...groups.keys()].sort((x, y) => (x === '#' ? 1 : y === '#' ? -1 : x.localeCompare(y)));
    // Pierwsza partia od razu, reszta w kolejnej klatce — szybki pierwszy render przy setkach wykonawców.
    grid.replaceChildren();
    if (!list.length) { grid.append(emptyState('search', 'Brak wykonawców', `Nic nie pasuje do „${q}”.`)); }
    const frag = document.createDocumentFragment();
    for (const L of letters) {
      frag.append(h('h2.alpha-head', { id: `letter-${L === '#' ? 'num' : L}`, text: L }));
      for (const a of groups.get(L)) frag.append(artistCard(a));
    }
    grid.append(frag);
    alpha.replaceChildren(...'ABCDEFGHIJKLMNOPQRSTUVWXYZ#'.split('').map((L) => h('button', {
      type: 'button', text: L, disabled: !groups.has(L), 'aria-label': `Litera ${L}`,
      on: { click: () => document.getElementById(`letter-${L === '#' ? 'num' : L}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' }) },
    })));
  };
  filter.addEventListener('input', debounce(() => draw(filter.value), 150));
  draw('');
}

export async function artistView(root, { params, signal }) {
  const name = params.name;
  document.title = `${name} — Melodex`;
  const { items } = await api.artists();
  let info = items.find((a) => a.name === name);
  if (!info) {
    // Stary link/zakładka z pełnym zapisem („X feat. Y”): backend dopasowuje artist LUB main_artist.
    const probe = await api.tracks({ artist: name, limit: 500 }, signal);
    if (probe.total) {
      const first = probe.items[0];
      info = {
        name, track_count: probe.total,
        total_duration: probe.items.reduce((a, t) => a + (t.duration || 0), 0),
        cover_track_id: (probe.items.find((t) => t.has_cover) || first).id,
      };
    }
  }
  if (!info) {
    root.append(emptyState('mic', 'Nie znaleziono wykonawcy', `W bibliotece nie ma wykonawcy „${name}”.`, h('a.btn', { href: '#/artists', text: 'Wszyscy wykonawcy' })));
    return;
  }

  const hero = h('header.hero', { testid: 'artist-hero' },
    h('div.hero-cover.round', artistCover(info, 400, { eager: true })),
    h('div.hero-text',
      h('div.hero-kicker', { text: 'Wykonawca' }),
      h('h1', { text: name }),
      h('div.hero-meta', h('b', { text: nTracks(info.track_count) }), ` · ${fmtLong(info.total_duration)}`)));
  applyGradient(hero, name);

  const all = () => api.allTracks({ artist: name, sort: 'title' });
  const zipBtn = h('button.btn', { type: 'button', testid: 'artist-zip' }, icon('zip'), 'Pobierz wszystkie (ZIP)');
  zipBtn.addEventListener('click', async () => {
    zipBtn.disabled = true;
    try { await downloadZip(await all()); } catch (e) { toastError(e); } finally { zipBtn.disabled = false; }
  });

  const filter = { artist: name, sort: 'title', order: 'asc' };
  const first = await api.tracks({ ...filter, limit: firstLimit(PAGE) }, signal);
  const grid = productGrid(first.items);
  const can = session.features.has('follow') && name !== 'Nieznany wykonawca';
  root.append(hero, h('div.actions', can ? followButton(name) : null, first.total > 1 ? selectButton((max) => api.allTracks(filter, max)) : null, session.canDownload ? zipBtn : null), grid);
  return paged(root, grid, first, (offset) => api.tracks({ ...filter, limit: PAGE, offset }, signal));
}
