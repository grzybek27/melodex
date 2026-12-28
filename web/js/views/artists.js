// Wykonawcy: siatka z indeksem liter i filtrem oraz strona wykonawcy: najpopularniejsze, albumy, wszystkie utwory i podobni.
import { api, ZIP_MAX } from '../api.js';
import { h, nTracks, nArtists, fmtLong, artistHref, debounce, fold } from '../util.js';
import { icon } from '../components/icons.js';
import { artistCover, applyGradient } from '../components/cover.js';
import { emptyState, section } from '../components/ui.js';
import { productGrid, productShelf } from '../components/product.js';
import { followButton } from '../components/follow.js';
import { selectButton } from '../components/select.js';
import { sortControl } from '../components/sort-control.js';
import { shareButton } from '../components/share.js';
import { groupAlbums, albumKey, albumTile, albumCover, albumHref } from '../components/albums.js';
import { visibilityButton } from '../components/visibility.js';
import { similarArtists } from '../components/similar-artists.js';
import { downloadZip } from '../components/actions.js';
import { toastError } from '../components/toast.js';
import { parseHash } from '../router.js';
import { firstLimit } from '../scroll.js';
import { PAGE, paged } from './browse.js';
import { session } from '../session.js';
import { setTitle } from '../brand.js';
import { emptyLibrary } from './common.js';

export { fold };

export function artistCard(a) {
  return h('a.card.round', { href: artistHref(a.name), testid: 'artist-card' },
    h('div.card-cover-wrap', artistCover(a, 300)),
    h('div.card-title', { text: a.name, title: a.name }),
    h('div.card-sub', { text: nTracks(a.track_count) }));
}

const seconds = (tracks) => tracks.reduce((a, t) => a + (t.duration || 0), 0);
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

const UNKNOWN = 'Nieznany wykonawca'; // zbiór utworów bez tagów, a nie jeden wykonawca
const TOP = 5;
const popularity = (t) => (t.downloads || 0) + (t.plays || 0);
const byPopularity = (tracks) => [...tracks].sort((a, b) => popularity(b) - popularity(a) || a.title.localeCompare(b.title, 'pl') || a.id - b.id);

export async function artistView(root, { params, query, signal }) {
  const name = params.name, wanted = query.get('album') || '', { path } = parseHash();
  const known = name !== UNKNOWN;
  const sort = sortControl('artist-sort', { first: 'Tytuł A–Z', skip: ['title:asc', 'artist:asc'] });
  const read = (q) => ({ artist: name, sort: 'title', order: 'asc', ...sort.read(q) });
  let filter = read(query);

  // Cały dorobek naraz (zwykle do kilkudziesięciu utworów): są z niego albumy, najpopularniejsze i kolejne strony siatki.
  const slices = (all) => ({ all, first: { items: all.slice(0, firstLimit(PAGE)), total: all.length }, more: (offset) => ({ items: all.slice(offset, offset + PAGE), total: all.length }) });
  const load = async (f) => (known ? slices(await api.allTracks(f)) : {
    first: await api.tracks({ ...f, limit: firstLimit(PAGE) }, signal),
    more: (offset) => api.tracks({ ...f, limit: PAGE, offset }, signal),
  });
  let [{ items }, data] = await Promise.all([api.artists(), load(filter)]);
  const all = data.all || data.first.items;
  if (!all.length) {
    root.append(emptyState('mic', 'Nie znaleziono wykonawcy', `W bibliotece nie ma wykonawcy „${name}”.`, h('a.btn', { href: '#/artists', text: 'Wszyscy wykonawcy' })));
    return;
  }
  const albums = known ? groupAlbums(all) : [];
  const album = wanted && albums.find((a) => a.key === albumKey(wanted));
  if (wanted && !album) {
    root.append(emptyState('note', 'Nie ma takiego albumu', `Wśród utworów wykonawcy „${name}” nie ma albumu „${wanted}”.`, h('a.btn', { href: artistHref(name), text: 'Wszystkie utwory wykonawcy' })));
    return;
  }
  if (album) data = slices(album.tracks);

  // Stary link/zakładka z pełnym zapisem („X feat. Y”) nie jest na liście: backend dopasowuje artist LUB main_artist.
  const info = items.find((a) => a.name === name) || { name, track_count: data.first.total, total_duration: seconds(all), cover_track_id: (all.find((t) => t.has_cover) || all[0]).id };
  const hero = h('header.hero', { testid: album ? 'album-hero' : 'artist-hero' },
    album ? h('div.hero-cover', albumCover(album, 400, { eager: true })) : h('div.hero-cover.round', artistCover(info, 400, { eager: true })),
    h('div.hero-text',
      h('div.hero-kicker', { text: album ? 'Album' : 'Wykonawca' }),
      h('h1', { text: album ? album.name : name }),
      album ? h('div.hero-meta', h('a.hero-artist', { href: artistHref(name), text: name, testid: 'album-artist' }), album.year ? ` · ${album.year}` : '', ' · ', h('b', { text: nTracks(album.tracks.length) }), ` · ${fmtLong(seconds(album.tracks))}`)
        : h('div.hero-meta', h('b', { text: nTracks(info.track_count) }), ` · ${fmtLong(info.total_duration)}`)));
  applyGradient(hero, album ? album.name : name);

  const every = (max) => data.all || api.allTracks(filter, max);
  const zipBtn = h('button.btn', { type: 'button', testid: 'artist-zip' }, icon('zip'), album ? 'Pobierz album (ZIP)' : 'Pobierz wszystkie (ZIP)');
  zipBtn.addEventListener('click', async () => {
    zipBtn.disabled = true;
    try { await downloadZip(await every(ZIP_MAX + 1)); } catch (e) { toastError(e); } finally { zipBtn.disabled = false; }
  });
  const share = known && shareButton(album ? albumHref(name, album.name) : artistHref(name), album
    ? { name: `${name} – ${album.name}`, title: 'Udostępnij album', linkLabel: 'Link do albumu', testid: 'share-album', linkTestid: 'album-link' }
    : { name, title: 'Udostępnij wykonawcę', linkLabel: 'Link do wykonawcy', testid: 'share-artist', linkTestid: 'artist-link' });
  root.append(hero, h('div.actions',
    album ? h('a.btn', { href: artistHref(name), testid: 'album-back' }, icon('mic'), 'Cały wykonawca') : null,
    known && !album && session.features.has('follow') ? followButton(name) : null,
    data.first.total > 1 ? selectButton(every) : null, session.canDownload ? zipBtn : null, share, album && session.isAdmin ? visibilityButton(album.tracks, 'Widoczność albumu') : null));

  const body = h('div', { testid: 'artist-tracks' });
  if (album) root.append(body);
  else {
    const top = byPopularity(all).filter(popularity).slice(0, TOP);
    if (known && all.length >= TOP * 2 && top.length >= 3) root.append(section('Najpopularniejsze', productShelf(top), { testid: 'artist-top' }));
    if (albums.length) root.append(section('Albumy', h('div.tile-shelf', albums.map((a) => albumTile(name, a))), { testid: 'artist-albums' }));
    const list = section('Wszystkie utwory', body);
    list.classList.add('artist-list');
    if (data.first.total > 1) list.querySelector('.section-head').append(sort.el);
    root.append(list);
  }

  let stopPaging = null, turn = 0;
  const draw = () => {
    setTitle(`${album ? `${album.name} · ` : ''}${name}`);
    stopPaging?.();
    const grid = productGrid(data.first.items);
    body.replaceChildren(grid);
    stopPaging = paged(body, grid, data.first, data.more);
  };
  draw();

  if (known && !album) {
    const host = h('div');
    root.append(host);
    similarArtists(name, byPopularity(all), signal).then((found) => { // dodatek: jego błąd nie psuje strony
      if (found.length && !signal.aborted) host.append(section('Podobni wykonawcy', h('div.tile-shelf', found.map(artistCard)), { testid: 'similar-artists' }));
    }).catch((e) => { if (e.name !== 'AbortError') console.warn(e); });
  }

  return Object.assign(() => stopPaging?.(), {
    accepts: (next) => parseHash().path === path && (next.get('album') || '') === wanted,
    update: async (_params, next) => {
      if (album) { draw(); return; } // album ma własną kolejność
      const my = ++turn, f = read(next), got = await load(f);
      if (my !== turn || signal.aborted) throw new DOMException('Nieaktualne', 'AbortError');
      filter = f;
      data = got;
      draw();
    },
  });
}
