// Atrapa podglądu jako klient (docs/API.md, /api/preview). Woła ją accounts-mock.js i mock.js; reguły jak w backend/melodex/preview.py.
import { joinGroup } from './users-mock.js';

const WORKS = /^\/api\/(preview|(auth|admin)\/logout|tracks\/\d+\/(demo|pitch|stems|instruments|mixes|clean)|download\/zip|lists\/match|live-lists\/preview)$/;
const QUIET = /^\/api\/(tracks\/\d+\/play|me\/(listened|(following|watches|requests)\/seen)|search\/missing)$/;

/** Zmyślone konto zamiast administratora `real`; null = gość. */
export function shownAs(db, real) {
  if (real?.role !== 'admin' || !db.preview) return real;
  if (db.preview.kind === 'guest') return null;
  const u = { id: -1, email: 'klient@example.com', name: 'Przykładowy klient', role: 'user', can_download: db.preview.kind === 'full', blocked: false, access_until: null, download_limit: null, created_at: new Date().toISOString() };
  const g = db.preview.kind === 'group' && db.groups?.find((x) => x.id === db.preview.group_id);
  return g ? joinGroup(u, g) : u;
}

export function previewOut(db) {
  if (!db.preview) return null;
  const g = db.preview.kind === 'group' && db.groups?.find((x) => x.id === db.preview.group_id);
  return { kind: db.preview.kind, group: g ? { id: g.id, name: g.name } : null };
}

/** `real`: prawdziwe konto. Zwraca Response, gdy to podgląd albo zapis w jego trakcie. */
export function previewFetch({ path, method, body, db, real, save, json, err, empty }) {
  const on = real?.role === 'admin' && db.preview;
  if (on && method !== 'GET' && method !== 'HEAD' && !WORKS.test(path)) return QUIET.test(path) ? empty() : err(403, 'To tylko podgląd, więc nic się nie zapisuje. Zakończ podgląd, żeby coś zmienić.');
  if (path !== '/api/preview') return null;
  if (!real) return err(401, 'Wymagane logowanie administratora');
  if (real.role !== 'admin') return err(403, 'Tylko administrator');
  if (method === 'GET') return json({ preview: previewOut(db), groups: db.groups || [] });
  if (method === 'PUT' && body.kind === 'group' && !db.groups?.some((g) => g.id === body.group_id)) return err(404, 'Tej grupy już nie ma. Odśwież stronę.');
  db.preview = method === 'PUT' ? body : null;
  save();
  return empty();
}
