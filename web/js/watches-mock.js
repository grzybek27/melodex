// Atrapa obserwowania gatunków i wyszukiwań (docs/KONTA.md). Stan jest w `db` z accounts-mock.js.
// Katalog atrapy się nie zmienia, więc „nowe” powstają po zapisaniu obserwowania z dawnym `seen`, tak jak przy „Cofnij”.
import { conditions, tokenize } from './query.js';
import { fold } from './util.js';

export const WATCH_PATHS = /^\/api\/(me\/watches(\/|$)|settings\/watches$)/;
let find = () => ({ items: [], total: 0 });
/** Woła raz mock.js: `fn(params)` to odpowiedź /api/tracks jako obiekt. */
export function initWatches(fn) { find = fn; }

export const watchOptions = (db) => (db.watchSet ||= { on: true, limit: 20 });
const rowsOf = (db, user) => ((db.watches ||= {})[user] ||= []);
const matching = ({ q = '', category }, limit = 500) => {
  const p = new URLSearchParams({ q, sort: 'added', order: 'desc', limit });
  if (category) p.set('category', category);
  const { items = [], total = 0 } = find(p);
  return { items, total };
};
const fresh = (w, after = w.seen) => matching(w).items.filter((t) => t.added_at > after);
const newest = () => matching({}, 1).items[0]?.added_at || null;
const keyOf = (w) => `${w.category || ''}\n${tokenize(w.q).map((t) => (t.op ? t.raw : fold(t.raw))).join(' ')}`;
const describe = (w) => ({ id: w.id, q: w.q, category: w.category, category_name: w.category_name, gone: !!w.category && !matching({ category: w.category }, 1).total,
  total: matching(w, 1).total, new: fresh(w).length, since: w.since, seen: w.seen });

/** Obserwowania, w których coś doszło: do licznika i pod dzwonek. */
export const watchNews = (db, user) => (watchOptions(db).on ? rowsOf(db, user).map((w) => ({ w, items: fresh(w) })).filter((x) => x.items.length) : []);
export const watchCount = (db, user) => watchNews(db, user).reduce((n, x) => n + x.items.length, 0);
export const watchIds = (db, user) => rowsOf(db, user).map((w) => w.id);
export const watchLibrary = (db, user) => (watchOptions(db).on ? rowsOf(db, user).map(({ id, q, category }) => ({ id, q, category })) : []);
/** Bez `id`: wszystkie; do chwili `until`, ale nie dalej niż do ostatniego utworu w katalogu. */
export function watchSeen(db, user, id = null, until = null) {
  const last = newest() || '', to = until && until < last ? until : last;
  for (const w of rowsOf(db, user)) if ((!id || w.id === id) && w.seen < to) w.seen = to;
}

export function watchesFetch({ path, method, body, url, u, db, done, json, err, empty, categoryName }) {
  if (!u) return err(401, 'Zaloguj się');
  if (path === '/api/settings/watches') {
    if (u.role !== 'admin') return err(403, 'Tylko administrator');
    if (method === 'PUT') Object.assign(watchOptions(db), body);
    return done(json(watchOptions(db)));
  }
  if (!watchOptions(db).on) return err(409, 'Administrator wyłączył obserwowanie gatunków i wyszukiwań. Odśwież stronę');
  const rows = rowsOf(db, u.id);
  if (path === '/api/me/watches/seen') { watchSeen(db, u.id, body.id, body.until); return done(empty()); }
  if (path === '/api/me/watches' && method === 'GET') {
    return json({ items: rows.map(describe).sort((a, b) => (b.new > 0) - (a.new > 0) || (a.category_name || a.q).localeCompare(b.category_name || b.q)), until: newest() });
  }
  if (path === '/api/me/watches') {
    const q = (body.q || '').trim().replace(/\s+/g, ' '), category = body.category || null, now = new Date().toISOString().replace(/\.\d{3}Z$/, 'Z');
    if (category && !/^(genre|decade|folder):/.test(category)) return err(422, 'Tej kategorii nie da się obserwować');
    if (q && (!conditions(q).length || !/[\p{L}\d]/u.test(q))) return err(422, 'Z tego tekstu nie da się ułożyć warunków. Wpisz słowa albo filtr, na przykład rok:2020');
    if (category && !body.category_name && !matching({ category }, 1).total) return err(422, 'Tej kategorii nie ma już w katalogu. Wybierz inną');
    if (!q && !category) return err(422, 'Wybierz gatunek, dekadę albo kolekcję lub wpisz, czego szukasz');
    const same = rows.find((w) => keyOf(w) === keyOf({ q, category })), { limit } = watchOptions(db);
    if (same) return json(describe(same));
    if (rows.length >= limit) return err(422, `Limit obserwowanych gatunków, kolekcji i wyszukiwań to ${limit} na konto. Zrezygnuj z któregoś w „Mojej muzyce”, w zakładce „Dla Ciebie”`);
    const w = { id: db.nextId++, q, category, category_name: category && (body.category_name || categoryName(category)), since: body.since || now, seen: body.seen || newest() || now };
    rows.push(w);
    return done(json(describe(w), 201));
  }
  const [, id, sub] = /^\/api\/me\/watches\/(\d+)(\/new)?$/.exec(path) || [], w = rows.find((x) => x.id === +id);
  if (!w) return err(404, 'Nie obserwujesz już tego');
  if (method === 'DELETE') {
    db.watches[u.id] = rows.filter((x) => x !== w);
    return done(json({ q: w.q, category: w.category, category_name: w.category_name, since: w.since, seen: w.seen }));
  }
  if (!sub) return err(404, 'Nie znaleziono');
  const p = url.searchParams, all = fresh(w, p.get('after') || w.seen), from = +p.get('offset') || 0;
  return json({ watch: describe(w), total: all.length, items: all.slice(from, from + (+p.get('limit') || 50)) });
}
