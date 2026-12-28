// Atrapa paczek utworów (docs/API.md). Stan trwa w obrębie karty. ?gone=5: utworu 5 nie ma już w bibliotece.
import { isAdmin, signedIn } from './accounts-mock.js';
import { isHidden } from './visibility-mock.js';

const KEY = 'melodex-mock-packs', MAX = 200;
const GONE = Number(new URLSearchParams(location.search).get('gone') || 0);
const db = JSON.parse(sessionStorage.getItem(KEY) || 'null') || { on: true, next: 1, items: [] };
const save = () => sessionStorage.setItem(KEY, JSON.stringify(db));
export const PACKS_PATHS = /^\/api\/(settings\/)?packs(\/|$)/;

const present = (id) => id !== GONE && (isAdmin() || !isHidden(id));
const shown = () => (db.on ? db.items.filter((p) => p.visible && p.items.some((i) => present(i.id))) : []);
export const packsAvailable = () => shown().length > 0;

function summary(p, tracks) {
  const here = p.items.filter((i) => present(i.id)).map((i) => tracks.find((t) => t.id === i.id)).filter(Boolean);
  return { id: p.id, name: p.name, description: p.description, visible: p.visible, track_count: here.length, missing: isAdmin() ? p.items.length - here.length : 0, hidden: here.filter((t) => t.hidden).length, total_duration: here.reduce((s, t) => s + t.duration, 0),
    cover_url: p.cover || null, cover_track_ids: here.filter((t) => t.cover_url).slice(0, 4).map((t) => t.id), updated_at: p.updated_at };
}
export const shopPacks = (tracks) => shown().map((p) => summary(p, tracks));

export function packsFetch({ path, method, body, json, err, empty, tracks }) {
  const detail = (p) => ({ ...summary(p, tracks), on: db.on, items: p.items.filter((i) => present(i.id) || isAdmin()).map((i) => { const t = tracks.find((x) => x.id === i.id); return { item_id: i.item_id, track: present(i.id) ? t : null, title: t.title, artist: t.artist }; }) });
  const settings = () => { save(); return json({ on: db.on, max_tracks: MAX, items: db.items.map((p) => summary(p, tracks)) }); };
  if (path === '/api/packs' && method === 'GET') return json({ items: shopPacks(tracks) });
  const m = /^\/api\/packs\/([^/]+)(\/items|\/order|\/cover)?$/.exec(path);
  const p = m && db.items.find((x) => x.id === Number(m[1]));
  if (m && method === 'GET') return p && ((p.visible && db.on) || isAdmin()) ? json(detail(p)) : err(404, 'Nie ma takiej paczki');
  if (!isAdmin()) return err(signedIn() ? 403 : 401, 'Tylko administrator');
  const add = (x, ids) => {
    const fresh = [...new Set(ids)].filter((id) => tracks.some((t) => t.id === id) && !x.items.some((i) => i.id === id));
    if (x.items.length + fresh.length > MAX) return null;
    x.items.push(...fresh.map((id) => ({ id, item_id: db.next++ })));
    return fresh.length;
  };
  if (path === '/api/settings/packs') { if (method === 'PUT') db.on = body.on; return settings(); }
  if (path === '/api/settings/packs/order') { db.items = body.ids.map((id) => db.items.find((x) => x.id === id)); return settings(); }
  if (path === '/api/packs') {
    const fresh = { id: db.next++, name: body.name, description: body.description || '', visible: false, items: [], updated_at: new Date().toISOString() };
    if (add(fresh, body.track_ids || []) == null) return err(422, `Paczka może mieć najwyżej ${MAX} utworów, bo tyle mieści jedno archiwum ZIP`);
    db.items.unshift(fresh);
    save();
    return json(detail(fresh), 201);
  }
  if (!p) return err(404, 'Nie ma takiej paczki');
  const done = (extra) => { p.updated_at = new Date().toISOString(); save(); return json(extra ? { ...extra, pack: detail(p) } : detail(p)); };
  if (!m[2]) {
    if (method === 'DELETE') { db.items = db.items.filter((x) => x !== p); save(); return empty(); }
    if (body.visible && !p.items.some((i) => present(i.id))) return err(422, 'Dodaj do paczki choć jeden utwór, zanim ją pokażesz');
    Object.assign(p, body);
    return done();
  }
  if (m[2] === '/cover') { p.cover = method === 'PUT' ? body.dataUrl : null; return done(); }
  if (m[2] === '/order') { p.items = body.item_ids.map((id) => p.items.find((i) => i.item_id === id)); return done(); }
  if (method === 'DELETE') { p.items = p.items.filter((i) => !body.item_ids.includes(i.item_id)); return done(); }
  const n = add(p, body.track_ids);
  return n == null ? err(422, `Paczka może mieć najwyżej ${MAX} utworów, bo tyle mieści jedno archiwum ZIP`) : done({ added: n });
}
