// Atrapa „Dziennika zmian” i „Dzielenia konta” (docs/API.md, /api/settings/journal i /api/settings/sharing). Woła ją accounts-mock.js.
import { fold } from './util.js';

const ago = (hours) => new Date(Date.now() - hours * 3600e3).toISOString();
const AREAS = { settings: 'Ustawienia', tracks: 'Utwory', shop: 'Wygląd i treści', accounts: 'Konta i dostęp', service: 'Obsługa klientów', system: 'System' };
const seed = () => [
  ['settings', 'Funkcje', '', 'Karaoke: włączono, Mikser: wyłączono'], ['tracks', 'Poprawiono opis', 'Nocny Zespół – Świt', 'tytuł, gatunek'], ['service', 'Zmieniono zgłoszenie utworu', 'Zespół – Brakujący', 'w trakcie'],
  ['shop', 'Zmieniono podstronę', '<i>Regulamin</i>', ''], ['system', 'Utworzono kopię zapasową', '', ''],
  ...Array.from({ length: 24 }, (_, i) => ['tracks', 'Poprawiono tekst', `Wykonawca ${i + 1} – Utwór ${i + 1}`, ''])].map(([area, text, target, detail], i) => ({ id: `z${100 - i}`, at: ago(1 + i * 7), actor: i % 3 === 2 ? 'Kasia' : 'Anna', helper: i % 3 === 2, area, text, action: null, target, detail }));

export function journalFetch({ path, method, body, url, u, db, done, json, err }) {
  if (path !== '/api/settings/journal') return null;
  if (u?.role !== 'admin') return err(u ? 403 : 401, 'Tylko administrator');
  const s = (db.journal ||= { on: true, rows: seed() });
  if (method === 'PUT') { s.on = body.on; s.rows.unshift({ id: `z${db.nextId++}`, at: ago(0), actor: u.name, helper: false, area: 'system', text: 'Dziennik zmian', action: null, target: '', detail: body.on ? 'włączono' : 'wyłączono' }); return done(json({ on: s.on })); }
  const get = (k) => url.searchParams.get(k) || '';
  const all = [...s.rows, ...(db.log || []).map((e) => ({ id: `k${e.id}`, at: e.at, actor: e.actor, helper: false, area: 'accounts', text: null, action: e.action, target: e.target, detail: e.detail || '' }))].sort((a, b) => b.at.localeCompare(a.at));
  const words = fold(get('q')).split(/\s+/).filter(Boolean);
  const found = all.filter((e) => (!get('area') || e.area === get('area')) && (!get('actor') || e.actor === get('actor')) && words.every((w) => fold(`${e.text || ''} ${e.target} ${e.detail}`).includes(w)));
  const off = +get('offset') || 0;
  return json({ on: s.on, total: found.length, areas: Object.entries(AREAS).map(([id, name]) => ({ id, name })), actors: [...new Set(all.map((e) => e.actor))].sort(), items: found.slice(off, off + (+get('limit') || 50)) });
}

/** `?sharing=1` w adresie: dwa konta do sprawdzenia. */
const SHARED = new URLSearchParams(location.search).has('sharing');
export function sharingFetch({ path, method, body, u, db, done, json, err, empty }) {
  if (!path.startsWith('/api/settings/sharing')) return null;
  if (u?.role !== 'admin') return err(u ? 403 : 401, 'Tylko administrator');
  const s = (db.sharing ||= { on: true, limit: 3, fine: [] });
  const fine = /\/(\d+)\/fine$/.exec(path);
  if (fine) { s.fine.push(+fine[1]); return done(empty()); }
  if (method === 'PUT') Object.assign(s, body);
  const rows = !SHARED ? [] : [[2, 6, 4, 3, 2], [3, 4, 1, 1, 30]].map(([id, devices, addresses, days, h]) => ({ user: db.users.find((x) => x.id === id), since: ago(h + days * 24), last_at: ago(h), devices, addresses, days }));
  const items = s.on ? rows.filter((r) => r.user && r.devices > s.limit && !s.fine.includes(r.user.id)).map((r) => ({ ...r, user: { id: r.user.id, name: r.user.name, email: r.user.email } })) : [];
  return done(json({ on: s.on, limit: s.limit, items }));
}
