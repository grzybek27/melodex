// „Podobni wykonawcy” z tego, co jest w bibliotece: najpierw brzmienie (Navidrome), bez niego wspólny gatunek.
import { api } from '../api.js';
import { session } from '../session.js';

const MIN = 3, MAX = 12;
const NO_GENRE = /^(other|unknown|inne|misc|genre)$/i; // jak IGNORED_GENRES na serwerze
const who = (t) => t.main_artist || t.artist;

/** Zwraca pozycje z /api/artists, od najbardziej podobnych. `tracks`: utwory wykonawcy, najpopularniejsze pierwsze. Najwyżej 3 zapytania. */
export async function similarArtists(name, tracks, signal) {
  const known = new Map((await api.artists()).items.map((a) => [a.name, a]));
  known.delete(name);
  known.delete('Nieznany wykonawca');
  const rank = (items, score) => {
    const sums = new Map();
    for (const t of items) if (known.has(who(t))) sums.set(who(t), (sums.get(who(t)) || 0) + (t.similarity || 1));
    return [...sums].map(([n, sum]) => ({ a: known.get(n), score: score(sum, known.get(n)) }))
      .sort((x, y) => y.score - x.score || x.a.name.localeCompare(y.a.name, 'pl')).slice(0, MAX).map((x) => x.a);
  };

  let found = [];
  if (session.features.has('similar')) {
    const near = await Promise.all(tracks.slice(0, 2).map((t) => api.similar(t.id, 50, signal).then((r) => r.items, (e) => { if (e.name === 'AbortError') throw e; return []; })));
    found = rank(near.flat(), (sum) => sum);
  }
  if (found.length >= MIN) return found;

  const genres = new Map();
  for (const { genre: g } of tracks) if (g && !NO_GENRE.test(g.trim())) genres.set(g, (genres.get(g) || 0) + 1);
  const [genre] = [...genres].sort((a, b) => b[1] - a[1])[0] || [];
  if (!genre) return found;
  const { items } = await api.tracks({ genre, limit: 300, sort: 'downloads', order: 'desc' }, signal);
  // Wyżej ci, którzy grają głównie ten gatunek, niż ci z jednym takim utworem na wiele innych.
  const same = rank(items, (n, a) => (n * n) / a.track_count);
  return same.length > found.length ? same : found;
}
