// Albumy wykonawcy złożone z tagów jego utworów.
import { h, nTracks, fold, artistHref } from '../util.js';
import { cover } from './cover.js';

const MIN = 2; // jeden utwór z tagiem to zwykle singiel, a nie album w tej bibliotece
// Wpisy programów i stron zamiast nazwy albumu.
const JUNK = /^(unknown( album)?|untitled( album)?|no album|none|null|undefined|n a|album|singles?|singiel|brak( albumu)?|bez (albumu|nazwy|tytulu)|nieznany( album)?|various( artists)?|rozni( wykonawcy)?|soundcloud|youtube|spotify|track|mp3)$/;
const SITE = /https?:|www\.|[a-z0-9-]\.(com|net|org|info|pl|ru|eu|to|cc|fm|biz)\b/i;

/** Ten sam album mimo innej wielkości liter i interpunkcji; '' = brak nazwy albo śmieć. */
export function albumKey(name) {
  const raw = String(name || '').trim();
  const words = fold(raw).replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
  if (JUNK.test(words) || SITE.test(raw)) return '';
  return words || raw.replace(/[-–—_.,?*#/\\\s]/g, ''); // „÷” to prawdziwy tytuł, „---” nie
}

/** Utwory -> [{key, name, tracks, year, cover_url}], najnowsze pierwsze. Utwory w albumie po numerze ścieżki. */
export function groupAlbums(tracks) {
  const groups = new Map();
  for (const t of tracks) {
    const key = albumKey(t.album);
    if (key) groups.set(key, [...(groups.get(key) || []), t]);
  }
  return [...groups].filter(([, list]) => list.length >= MIN).map(([key, list]) => {
    const years = list.map((t) => t.year).filter((y) => y >= 1900 && y <= 2100);
    const from = Math.min(...years), to = Math.max(...years);
    list.sort((a, b) => (a.track_no || 1e4) - (b.track_no || 1e4) || a.title.localeCompare(b.title, 'pl') || a.id - b.id);
    return { key, name: list[0].album.trim(), tracks: list, to: years.length ? to : 0, year: !years.length ? '' : from === to ? String(to) : `${from}–${to}`, cover_url: list.find((t) => t.cover_url)?.cover_url };
  }).sort((a, b) => b.to - a.to || a.name.localeCompare(b.name, 'pl'));
}

export const albumHref = (artist, name) => `${artistHref(artist)}?${new URLSearchParams({ album: name })}`;
export const albumCover = (a, size = 300, opts = {}) => cover({ url: a.cover_url, size, seed: a.name, label: a.name, ...opts });

export function albumTile(artist, a) {
  return h('a.card', { href: albumHref(artist, a.name), testid: 'album-tile' },
    h('div.card-cover-wrap', albumCover(a)),
    h('div.card-title', { text: a.name, title: a.name }),
    h('div.card-sub', { text: [a.year, nTracks(a.tracks.length)].filter(Boolean).join(' · ') }));
}
