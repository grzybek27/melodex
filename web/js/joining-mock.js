// Atrapa próśb o dostęp i kodów (docs/API.md, „Prośby i kody”). Woła ją accounts-mock.js.
import { inboxAdd } from './inbox-mock.js';
import { emailFor, staff } from './helpers-mock.js';
import { day, joinGroup } from './users-mock.js';

const iso = (days = 0) => new Date(Date.now() + days * 86400e3).toISOString();
const key = (c) => String(c).replace(/[\s-]/g, '').toUpperCase();
const ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
const random = () => Array.from({ length: 3 }, () => Array.from({ length: 4 }, () => ALPHABET[Math.floor(Math.random() * ALPHABET.length)]).join('')).join('-');
export const joiningOf = (db) => (db.joining ||= { requests: true, codes: true, asks: [], made: [] });
export const joiningFeatures = (db, u) => (!u || u.role === 'admin' ? [] : [joiningOf(db).requests && 'access-request', joiningOf(db).codes && 'access-codes'].filter(Boolean));
export const myRequest = (db, u, full) => {
  const r = joiningOf(db).asks.find((x) => x.user === u.id);
  return !r || full(u) || r.status === 'granted' ? null : { status: r.status, note: r.note, created_at: r.created_at, answer: r.answer || '', again_at: r.again_at || null };
};

export function joiningFetch({ path, method, body, url, u, db, done, json, err, empty, full }) {
  const j = joiningOf(db), at = (m, p) => method === m && path === p;
  const state = (c) => (!c.active ? 'off' : c.valid_until && c.valid_until < day(0) ? 'expired' : c.max_uses !== null && c.uses.length >= c.max_uses ? 'used' : 'active');
  if (at('POST', '/api/me/access-request')) {
    if (!u) return err(401, 'Zaloguj się');
    if (!j.requests) return err(409, 'Prośby o dostęp są wyłączone');
    j.asks = [...j.asks.filter((x) => x.user !== u.id), { user: u.id, status: 'open', note: body.note.trim(), created_at: iso() }];
    return done(json(myRequest(db, u, full)));
  }
  if (at('DELETE', '/api/me/access-request')) { j.asks = j.asks.filter((x) => x.user !== u?.id); return done(empty()); }
  if (at('POST', '/api/me/code')) {
    if (!u) return err(401, 'Zaloguj się');
    const c = j.made.find((x) => key(x.code) === key(body.code));
    if (!c) return err(404, 'Nie ma takiego kodu. Sprawdź, czy jest dobrze przepisany.');
    if (c.uses.some((x) => x.id === u.id)) return err(409, 'Ten kod masz już wykorzystany');
    const why = { off: 'Ten kod jest wyłączony', expired: 'Ten kod stracił ważność', used: 'Ten kod został już wykorzystany' }[state(c)];
    if (why) return err(409, why);
    const g = (db.groups || []).find((x) => x.id === c.group_id), x = { ...u };
    if (g) joinGroup(x, g); else Object.assign(x, { group_id: null, can_download: true, access_until: c.days ? day(c.days, full(u) && u.access_until > day(0) ? u.access_until : null) : null, download_limit: c.download_limit });
    if (full(u) && (x.access_until || '9') < (u.access_until || '9')) return err(409, 'Masz już dostęp dłuższy niż ten z kodu. Kod zostaje do wykorzystania.');
    if (!body.check) { Object.assign(u, x); c.uses.push({ id: u.id, name: u.name, at: iso() }); }
    return done(json({ access_until: x.access_until || null, download_limit: x.download_limit || null, group: g?.visible ? g.name : null }));
  }
  if (!path.startsWith('/api/settings/joining')) return null;
  if (!(path.includes('/requests') ? staff(db, u, 'access') : u?.role === 'admin')) return err(u ? 403 : 401, 'Tylko administrator');
  const waiting = () => j.asks.filter((x) => x.status === 'open').map((r) => ({ r, x: db.users.find((y) => y.id === r.user) })).filter(({ x }) => x && !x.blocked && !full(x));
  const asks = () => ({ total: waiting().length, groups: (db.groups || []).filter((g) => g.can_download), items: waiting().map(({ r, x }) => ({ user: { id: x.id, name: x.name, email: emailFor(db, u, x.email), created_at: x.created_at, access_until: x.access_until || null }, note: r.note, created_at: r.created_at })) });
  if (path === '/api/settings/joining') {
    if (method === 'PUT') Object.assign(j, body);
    return done(json({ requests: j.requests, codes: j.codes, waiting: waiting().length }));
  }
  let m;
  if (at('GET', '/api/settings/joining/requests')) return json(asks());
  if (method === 'POST' && (m = /requests\/(\d+)$/.exec(path))) {
    const r = j.asks.find((x) => x.user === +m[1] && x.status === 'open'), x = db.users.find((y) => y.id === +m[1]);
    if (x === u) return err(409, 'O Twoim dostępie decyduje administrator');
    if (!r || !x) return err(404, 'Ta prośba już nie czeka. Odśwież listę.');
    if (body.access_until && body.access_until < day(0)) return err(422, 'Ten dzień już minął');
    if (body.decision === 'grant') {
      const g = (db.groups || []).find((y) => y.id === body.group_id);
      if (g) joinGroup(x, g); else Object.assign(x, { group_id: null, can_download: true, access_until: body.access_until || null, download_limit: body.download_limit || null });
    }
    Object.assign(r, { status: body.decision === 'grant' ? 'granted' : 'declined', answer: body.answer, again_at: iso(7) });
    const ok = body.decision === 'grant';
    inboxAdd(x.id, 'access_reply', { ok, until: (ok && x.access_until) || null, text: body.answer || null });
    return done(json(asks()));
  }
  const out = ({ uses, ...c }) => ({ ...c, state: state({ ...c, uses }), used: uses.length, group: c.group_id ? { id: c.group_id, name: db.groups.find((g) => g.id === c.group_id)?.name } : null });
  if (at('GET', '/api/settings/joining/codes')) {
    const off = +url.searchParams.get('offset') || 0, all = [...j.made].reverse();
    return json({ total: all.length, items: all.slice(off, off + (+url.searchParams.get('limit') || 20)).map(out) });
  }
  if (at('POST', '/api/settings/joining/codes')) {
    if (body.code && (key(body.code).length < 6 || !/^[\p{L}\d]+$/u.test(key(body.code)))) return err(422, 'Kod musi mieć od 6 do 30 liter i cyfr');
    if (body.code && j.made.some((c) => key(c.code) === key(body.code))) return err(409, 'Taki kod już istnieje');
    if (body.valid_until && body.valid_until < day(0)) return err(422, 'Ten dzień już minął');
    const made = Array.from({ length: body.count }, () => ({ id: db.nextId++, code: body.code || random(), note: body.note, group_id: body.group_id || null, days: body.days ?? null, download_limit: body.download_limit || null, max_uses: body.max_uses, valid_until: body.valid_until, active: true, created_at: iso(), uses: [] }));
    j.made.push(...made);
    return done(json({ items: made.map(out).reverse() }, 201));
  }
  if ((m = /codes\/(\d+)(\/uses)?$/.exec(path))) {
    const c = j.made.find((x) => x.id === +m[1]);
    if (!c) return err(404, 'Nie ma już tego kodu');
    if (m[2]) return json({ items: c.uses });
    if (method === 'DELETE') j.made = j.made.filter((x) => x !== c); else c.active = body.active;
    return done(empty());
  }
  return null;
}
