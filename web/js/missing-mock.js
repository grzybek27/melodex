// Atrapa „Czego szukają klienci” (docs/API.md, /api/search/missing i /api/settings/missing). Woła ją accounts-mock.js.
import { day } from './users-mock.js';

const seed = () => ({ enabled: true, rows: [['bohemian rhapsody', 6, 0], ['zenek martyniuk - przez twe oczy', 4, -2], ['abba dancing queen', 3, -1], ['kryzysowa narzeczona', 2, -5], ['kolęda na trąbkę', 1, -20], ['stary hit z wakacji', 5, -60]].map(([phrase, count, at]) => ({ phrase, count, day: day(at) })) });
export const missingOf = (db) => (db.missing ||= seed());
export const missingFeatures = (db, admin) => (!admin && missingOf(db).enabled ? ['missing-searches'] : []);

export function missingFetch({ path, method, body, url, u, db, done, json, err, empty, find }) {
  const s = missingOf(db), found = (q) => find(new URLSearchParams({ q, limit: 1 })).total;
  if (path === '/api/search/missing') {
    const phrase = body.q.toLowerCase().trim().split(/\s+/).join(' ');
    if (s.enabled && u?.role !== 'admin' && !/@|(\d[\s-]*){7}/.test(phrase) && !found(phrase)) {
      const row = s.rows.find((r) => r.phrase === phrase && r.day === day(0));
      if (row) row.count++; else s.rows.push({ phrase, count: 1, day: day(0) });
    }
    return done(empty());
  }
  if (!path.startsWith('/api/settings/missing')) return null;
  if (u?.role !== 'admin') return err(u ? 403 : 401, 'Tylko administrator');
  if (method === 'PUT') { s.enabled = body.enabled; return done(json({ enabled: s.enabled })); }
  if (method === 'DELETE') { s.rows = []; return done(empty()); }
  if (method === 'POST') { s.rows = s.rows.filter((r) => r.phrase !== body.phrase); return done(empty()); }
  const period = url.searchParams.get('period') || '30', sums = new Map();
  for (const r of s.rows.filter((x) => x.day > day(-period))) {
    const x = sums.get(r.phrase) || { phrase: r.phrase, count: 0, last: '' };
    sums.set(r.phrase, { ...x, count: x.count + r.count, last: x.last > r.day ? x.last : r.day });
  }
  const all = [...sums.values()].sort((a, b) => b.count - a.count || b.last.localeCompare(a.last)), off = +url.searchParams.get('offset') || 0;
  return json({ enabled: s.enabled, period, total: all.length, items: all.slice(off, off + (+url.searchParams.get('limit') || 25)).map((x) => ({ ...x, found: found(x.phrase) })) });
}
