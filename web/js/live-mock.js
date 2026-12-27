// Atrapa list, które same się uzupełniają (docs/KONTA.md). Stan jest w `db` z accounts-mock.js.
import { conditions } from './query.js';

export const LIVE_PATHS = /^\/api\/(live-lists(\/|$)|settings\/live-lists$)/;
const SORT = { new: ['added', 'desc'], title: ['title', 'asc'], artist: ['artist', 'asc'], popular: ['downloads', 'desc'] };
const MANUAL = 'Ta lista sama się uzupełnia według warunków. Żeby układać ją ręcznie albo z innymi, zamień ją na zwykłą listę.';
const KEYS = ['q', 'category', 'sort', 'limit'];

export const liveOptions = (db) => (db.live ||= { on: true, limit: 20 });

/** Zamiast pozycji listy: utwory, które pasują teraz. `find(params)`: odpowiedź /api/tracks jako obiekt. */
export function liveEntries(rule, find) {
  const [sort, order] = SORT[rule.sort];
  const p = new URLSearchParams({ q: rule.q, sort, order, limit: rule.limit });
  if (rule.category) p.set('category', rule.category);
  return (find(p).items || []).map((t) => ({ item_id: t.id, track_id: t.id, added_by: null, added_at: t.added_at }));
}

/** Zmiana ręczna, której taka lista nie przyjmuje. */
export const liveRefusal = (l, path, method) => (l.rule && (/\/(items|order)$/.test(path) || (/\/invite$/.test(path) && method === 'POST')) ? MANUAL : null);

export function liveFetch({ path, method, body, u, db, done, json, err, find, categoryName, describe, summary, badList, now }) {
  if (path === '/api/settings/live-lists') {
    if (u.role !== 'admin') return err(403, 'Tylko administrator');
    if (method === 'PUT') Object.assign(liveOptions(db), body);
    return done(json(liveOptions(db)));
  }
  const m = /^\/api\/live-lists(?:\/(\d+))?(?:\/(freeze|preview))?$/.exec(path);
  const l = m?.[1] && db.lists.find((x) => x.id === +m[1] && x.owner === u.id);
  if (!m || (m[1] && !l)) return err(404, 'Nie znaleziono listy');
  if (m[2] === 'freeze') {
    if (!l.rule) return err(409, 'To jest zwykła lista. Odśwież stronę');
    l.items = liveEntries(l.rule, find).map((i) => ({ item_id: db.nextId++, track_id: i.track_id, added_by: u.id, added_at: now() }));
    delete l.rule;
    l.updated_at = now();
    return done(json(summary(l)));
  }
  if (!liveOptions(db).on) return err(409, 'Administrator wyłączył listy, które same się uzupełniają. Odśwież stronę');
  const rule = { ...Object.fromEntries(KEYS.map((k) => [k, body.rule[k]])), q: body.rule.q.trim().replace(/\s+/g, ' ') };
  if (rule.q && (!conditions(rule.q).length || !/[\p{L}\d]/u.test(rule.q))) return err(422, 'Z tego tekstu nie da się ułożyć warunków. Wpisz słowa albo filtr, na przykład rok:2020');
  if (rule.category && !categoryName(rule.category)) return err(422, 'Tej kategorii nie ma już w katalogu. Wybierz inną');
  if (path.endsWith('/preview')) {
    const items = liveEntries(rule, find), p = new URLSearchParams({ q: rule.q, limit: 1 });
    if (rule.category) p.set('category', rule.category);
    const all = find(p);
    return json({ total: all.total, track_count: items.length, total_duration: 0, items: items.slice(0, 5).map((i) => describe(i).track), notes: all.query?.notes || [], rule: { ...rule, category_name: rule.category && categoryName(rule.category) } });
  }
  const e = badList({ name: '', ...body });
  if (e) return err(422, e);
  const d = { name: body.name.trim(), description: (body.description || '').trim(), rule, updated_at: now() };
  if (method === 'PUT') { Object.assign(l, d); return done(json(summary(l))); }
  const { limit } = liveOptions(db);
  if (db.lists.filter((x) => x.owner === u.id && x.rule).length >= limit) return err(422, `Limit list, które same się uzupełniają, to ${limit} na konto. Usuń jedną z nich albo zamień ją na zwykłą listę`);
  const made = { id: db.nextId++, owner: u.id, items: [], ...d };
  db.lists.push(made);
  return done(json(summary(made), 201));
}
