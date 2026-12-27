// Atrapa własnych podstron (docs/API.md). Stan trwa w obrębie karty.
import { isAdmin, signedIn } from './accounts-mock.js';

const KEY = 'melodex-mock-pages';
const db = JSON.parse(sessionStorage.getItem(KEY) || 'null') || { on: true, next: 1, items: [] };
const save = () => sessionStorage.setItem(KEY, JSON.stringify(db));
export const PAGES_PATHS = /^\/api\/(settings\/)?pages(\/|$)/;

export function pagesFetch({ path, method, body, json, err }) {
  if (path === '/api/pages') return json({ items: db.on ? db.items.filter((p) => p.visible).map(({ slug, title, footer, signup }) => ({ slug, title, footer, signup })) : [] });
  let m = /^\/api\/pages\/([^/]+)$/.exec(path);
  if (m) {
    const p = db.items.find((x) => x.slug === decodeURIComponent(m[1]));
    return p && ((p.visible && db.on) || isAdmin()) ? json({ slug: p.slug, title: p.title, body: p.body, updated_at: p.updated_at, visible: p.visible, on: db.on }) : err(404, 'Nie ma takiej strony');
  }
  if (!isAdmin()) return err(signedIn() ? 403 : 401, 'Tylko administrator');
  const out = (extra = {}, status = 200) => { save(); return json({ ...extra, on: db.on, items: db.items }, status); };
  if (path === '/api/settings/pages') {
    if (method === 'GET') return out();
    if (method === 'PUT') { db.on = body.on; return out(); }
  }
  if (path === '/api/settings/pages/order') {
    if ([...body.ids].sort().join() !== db.items.map((p) => p.id).sort().join()) return err(409, 'Strony zmieniły się w międzyczasie. Odśwież je i spróbuj ponownie.');
    db.items = body.ids.map((id) => db.items.find((p) => p.id === id));
    return out();
  }
  m = /^\/api\/settings\/pages\/(\d+)$/.exec(path);
  const old = m && db.items.find((p) => p.id === Number(m[1]));
  if (m && !old) return err(404, 'Nie ma takiej strony');
  if (method === 'DELETE') { db.items = db.items.filter((p) => p !== old); return out(); }
  if (db.items.some((p) => p !== old && p.slug === body.slug)) return err(409, 'Ten adres ma już inna strona');
  if (body.visible && !body.body.trim()) return err(422, 'Treść jest pusta. Napisz ją, zanim pokażesz stronę');
  const page = { ...body, id: old?.id ?? db.next++, updated_at: new Date().toISOString() };
  db.items = old ? db.items.map((p) => (p === old ? page : p)) : [...db.items, page];
  return out({ page }, old ? 200 : 201);
}
