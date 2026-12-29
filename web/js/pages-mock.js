// Atrapa własnych podstron (docs/API.md). Stan trwa w obrębie karty.
import { isAdmin, signedIn } from './accounts-mock.js';

const KEY = 'melodex-mock-pages';
const db = JSON.parse(sessionStorage.getItem(KEY) || 'null') || { on: true, next: 1, items: [] };
const save = () => sessionStorage.setItem(KEY, JSON.stringify(db));
export const PAGES_PATHS = /^\/api\/(settings\/)?pages(\/|$)/;

export const CONSENT_PATHS = /^\/api\/me\/consents(\/|$)/;

// ---------- zgody: jak backend/melodex/consents.py ----------
const active = () => (db.on ? db.items.filter((p) => p.visible && p.consent && p.version) : []);
const given = () => (db.consents ||= []);
export const wantedConsents = () => active().map(({ id, slug, title, version }) => ({ id, slug, title, version }));
export const consentsOf = (user) => given().filter((c) => c.user === user).map(({ page_id, title, version, at }) => ({ page_id, title, version, at })).reverse();
export const dueConsents = (user) => active().flatMap((p) => {
  const had = Math.max(0, ...given().filter((c) => c.user === user && c.page_id === p.id).map((c) => c.version));
  return had < p.required ? [{ id: p.id, slug: p.slug, title: p.title, version: p.version, again: had > 0 }] : [];
});
export const allAccepted = (needed, got = []) => needed.every((p) => got.some((a) => a.id === p.id && a.version === p.version));
export function storeConsents(user, got = []) {
  for (const p of active()) if (got.some((a) => a.id === p.id && a.version === p.version)) given().push({ user, page_id: p.id, version: p.version, title: p.title, at: new Date().toISOString() });
  save();
}
export function consentsFetch({ path, method, body, u, json, err }) {
  if (!u) return err(401, 'Zaloguj się');
  const m = /(\d+)\/(\d+)$/.exec(path);
  if (m) {
    const v = (db.versions || []).find((x) => x.page_id === Number(m[1]) && x.version === Number(m[2]));
    return v && consentsOf(u.id).some((c) => c.page_id === v.page_id && c.version === v.version) ? json(v) : err(404, 'Nie ma takiej zgody');
  }
  if (method === 'POST') {
    if (!allAccepted(dueConsents(u.id), body.accepted)) return err(409, 'Treść do akceptacji właśnie się zmieniła. Odśwież stronę i przeczytaj ją jeszcze raz.');
    storeConsents(u.id, body.accepted);
  }
  return json({ due: u.role === 'admin' ? [] : dueConsents(u.id), items: consentsOf(u.id) });
}
/** Nowa treść strony, która wymaga zgody, dostaje numer wersji. */
function track(page, renew) {
  const all = db.versions ||= [], last = all.find((v) => v.page_id === page.id && v.version === page.version);
  if (!page.visible || !page.consent || last?.body === page.body) return;
  page.version += 1;
  if (renew !== false || !last) page.required = page.version;
  all.push({ page_id: page.id, version: page.version, title: page.title, body: page.body, created_at: new Date().toISOString() });
}

export function pagesFetch({ path, method, body, json, err }) {
  if (path === '/api/pages') return json({ items: db.on ? db.items.filter((p) => p.visible).map(({ slug, title, footer, signup, consent }) => ({ slug, title, footer, signup, consent: !!consent })) : [], consents: wantedConsents() });
  let m = /^\/api\/pages\/([^/]+)$/.exec(path);
  if (m) {
    const p = db.items.find((x) => x.slug === decodeURIComponent(m[1]));
    return p && ((p.visible && db.on) || isAdmin()) ? json({ slug: p.slug, title: p.title, body: p.body, updated_at: p.updated_at, visible: p.visible, on: db.on }) : err(404, 'Nie ma takiej strony');
  }
  if (!isAdmin()) return err(signedIn() ? 403 : 401, 'Tylko administrator');
  const out = (extra = {}, status = 200) => { save(); return json({ ...extra, on: db.on, items: db.items.map((p) => ({ ...p, consents: p.consent && p.version ? { accepted: new Set(given().filter((c) => c.page_id === p.id && c.version >= p.required).map((c) => c.user)).size, accounts: 3 } : null })) }, status); };
  if (path === '/api/settings/pages') {
    if (method === 'GET') return out();
    if (method === 'PUT') { db.on = body.on; return out(); }
  }
  if (path === '/api/settings/pages/order') {
    if ([...body.ids].sort().join() !== db.items.map((p) => p.id).sort().join()) return err(409, 'Strony zmieniły się w międzyczasie. Odśwież je i spróbuj ponownie.');
    db.items = body.ids.map((id) => db.items.find((p) => p.id === id));
    return out();
  }
  m = /^\/api\/settings\/pages\/(\d+)\/versions$/.exec(path);
  if (m) return json({ items: (db.versions || []).filter((v) => v.page_id === Number(m[1])).map((v) => ({ ...v, accepted: given().filter((c) => c.page_id === v.page_id && c.version === v.version).length })).reverse() });
  m = /^\/api\/settings\/pages\/(\d+)$/.exec(path);
  const old = m && db.items.find((p) => p.id === Number(m[1]));
  if (m && !old) return err(404, 'Nie ma takiej strony');
  if (method === 'DELETE') { db.items = db.items.filter((p) => p !== old); return out(); }
  if (db.items.some((p) => p !== old && p.slug === body.slug)) return err(409, 'Ten adres ma już inna strona');
  if (body.visible && !body.body.trim()) return err(422, 'Treść jest pusta. Napisz ją, zanim pokażesz stronę');
  const { renew, ...cells } = body;
  const page = { ...cells, id: old?.id ?? db.next++, version: old?.version || 0, required: old?.required || 0, updated_at: new Date().toISOString() };
  track(page, renew);
  db.items = old ? db.items.map((p) => (p === old ? page : p)) : [...db.items, page];
  return out({ page }, old ? 200 : 201);
}
