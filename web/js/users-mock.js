// Atrapa panelu użytkowników (docs/API.md, „Zarządzanie kontami”). Woła ją accounts-mock.js.
import { fold } from './util.js';

const DAY = 86400e3;
const ago = (days) => new Date(Date.now() - days * DAY).toISOString();
const OWN = 'To Twoje konto. Rolę, blokadę i usunięcie może zmienić tylko inny administrator.';
const LAST_ADMIN = 'Musi zostać co najmniej jeden aktywny administrator';

/** Powtarzalne konta 1001, 1002…: co piąte bez logowania, co dziesiąte zablokowane, co czwarte z pełnym dostępem. */
export const manyUsers = (n) => Array.from({ length: n }, (_, i) => i + 1).map((i) => ({
  id: 1000 + i, email: `osoba${i}@example.com`, name: `Osoba ${i}`, role: 'user', can_download: i % 4 === 0, password: `haslo-${i}`, blocked: i % 10 === 0,
  created_at: ago(40 + i), last_active: i % 5 === 0 ? null : ago(i),
}));

/** Jak access.full() na serwerze: administrator albo pełny dostęp, którego termin jeszcze nie minął. */
export const fullAccess = (x) => x.role === 'admin' || (!!x.can_download && (!x.access_until || x.access_until >= new Date().toLocaleDateString('sv-SE')));

/** Woła tylko administrator (`u`). Zwraca Response albo null. */
export function usersFetch({ path, method, body, url, u, db, done, json, err, empty, pubUser, quotaOf }) {
  const at = (m, p) => method === m && path === p;
  const get = (k) => url.searchParams.get(k) || '';
  const out = (x) => ({ ...pubUser(x), blocked: x.blocked, last_active: x.last_active || null });
  const full = fullAccess;
  const recent = (iso) => !!iso && Date.now() - Date.parse(iso) < 30 * DAY;
  const log = (action, target, detail = null) => { (db.log ||= []).unshift({ id: db.nextId++, at: ago(0), actor: u.name, action, target: target.name, detail }); };
  const link = (x) => {
    const token = `mock-${x.id}-${db.nextId++}`;
    db.tokens[token] = x.id;
    return { token, path: `#/reset/${token}`, expires_at: ago(-1) };
  };
  const lastAdmin = (x) => x.role === 'admin' && !x.blocked && !db.users.some((y) => y !== x && y.role === 'admin' && !y.blocked && y.last_active);
  /** Powód odmowy albo null; jak users._apply na serwerze. */
  const refuse = (x, d) => {
    if (d.access_until && d.access_until < new Date().toLocaleDateString('sv-SE')) return 'Ten dzień już minął';
    if (x.role === 'admin' && d.download_limit) return 'Administrator nie ma limitu pobrań';
    const risky = ('blocked' in d && d.blocked !== x.blocked) || ('role' in d && d.role !== x.role);
    return risky && x === u ? OWN : (d.blocked || d.role === 'user') && lastAdmin(x) ? LAST_ADMIN : null;
  };
  const apply = (x, d) => {
    const names = { role: d.role === 'admin' ? 'role_admin' : 'role_user', blocked: d.blocked ? 'blocked' : 'unblocked' };
    const keys = Object.keys(names).filter((k) => k in d && d[k] !== x[k]);
    for (const k of keys) { x[k] = d[k]; log(names[k], x); }
    if (d.blocked) db.devices[x.id] = [];
    let changed = keys.length > 0;
    const until = d.access_until || null, limit = d.download_limit || null;
    if ('can_download' in d && (x.can_download !== d.can_download || (x.access_until || null) !== until)) {
      Object.assign(x, { can_download: d.can_download, access_until: until });
      log(d.can_download ? 'access_on' : 'access_off', x, until && `do ${until.split('-').reverse().join('.')}`);
      changed = true;
    }
    if ('download_limit' in d && JSON.stringify(x.download_limit || null) !== JSON.stringify(limit)) {
      x.download_limit = limit;
      log(limit ? 'limit_on' : 'limit_off', x, limit && `${limit.count} na ${limit.period === 'day' ? 'dzień' : 'miesiąc'}`);
      changed = true;
    }
    return changed;
  };
  db.devices ||= { 2: [{ id: 71, device: 'Chrome, Android', ip: '192.168.1.31', created_at: ago(18), last_seen: ago(1) }, { id: 72, device: 'Firefox, Windows', ip: '192.168.1.32', created_at: ago(9), last_seen: ago(3) }] };
  let m;

  if (at('GET', '/api/users')) {
    const words = fold(get('q')).split(/\s+/).filter(Boolean);
    const activity = { active: (x) => recent(x.last_active), inactive: (x) => !!x.last_active && !recent(x.last_active), never: (x) => !x.last_active }[get('activity')];
    const found = db.users.filter((x) => words.every((w) => fold(`${x.name} ${x.email}`).includes(w)) && (!get('role') || x.role === get('role'))
      && (!get('access') || full(x) === (get('access') === 'full')) && (!get('blocked') || x.blocked === (get('blocked') === 'true')) && (!activity || activity(x)));
    const by = { newest: (a, b) => b.created_at.localeCompare(a.created_at), name: (a, b) => fold(a.name).localeCompare(fold(b.name)), active: (a, b) => (b.last_active || '').localeCompare(a.last_active || '') }[get('sort')];
    if (by) found.sort(by);
    const off = +get('offset'), limit = +get('limit') || 50;
    return json({ total: found.length, items: found.slice(off, off + limit).map(out) });
  }
  if (at('GET', '/api/users/summary')) {
    const n = (f) => db.users.filter(f).length;
    return json({ total: db.users.length, new: n((x) => recent(x.created_at)), active: n((x) => recent(x.last_active)), full: n(full), blocked: n((x) => x.blocked) });
  }
  if (at('GET', '/api/users/log')) {
    const all = db.log || [], off = +get('offset');
    return json({ total: all.length, items: all.slice(off, off + (+get('limit') || 20)) });
  }
  if (at('POST', '/api/users')) {
    const email = String(body.email || '').trim().toLowerCase(), name = String(body.name || '').trim();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return err(422, 'Nieprawidłowy adres e-mail');
    if (!name || name.length > 40) return err(422, 'Nazwa musi mieć od 1 do 40 znaków');
    if (db.users.some((x) => x.email === email)) return err(409, 'Ten adres ma już konto');
    const x = { id: db.nextId++, email, name, role: body.role || 'user', can_download: !!body.can_download, access_until: body.access_until || null, download_limit: body.download_limit || null, password: null, blocked: false, created_at: ago(0), last_active: null };
    db.users.push(x);
    log('created', x);
    return done(json({ user: out(x), link: link(x) }, 201));
  }
  if (at('POST', '/api/users/bulk')) {
    const { ids, ...d } = body, r = { changed: 0, unchanged: 0, failed: [] };
    for (const id of new Set(ids)) {
      const x = db.users.find((y) => y.id === id);
      const why = !x ? 'Nie znaleziono konta' : x.role === 'admin' && (d.can_download === false || d.access_until) ? 'Administrator zawsze ma pełny dostęp' : refuse(x, d);
      if (why) r.failed.push({ id, name: x?.name ?? null, reason: why });
      else if (!(x.role === 'admin' && 'can_download' in d) && apply(x, d)) r.changed++;
      else r.unchanged++;
    }
    return done(json(r));
  }
  if (!(m = /^\/api\/users\/(\d+)(?:\/(reset-link|sessions))?$/.exec(path))) return null;
  const x = db.users.find((y) => y.id === +m[1]);
  if (!x) return err(404, 'Nie znaleziono konta');
  if (m[2] === 'reset-link' && method === 'POST') { log('reset_link', x); return done(json(link(x))); }
  if (m[2] === 'sessions' && method === 'DELETE') {
    const had = x === u ? db.panel.sessions : db.devices[x.id];
    if (had?.length) log('sessions_ended', x);
    if (x === u) db.panel.sessions = []; else db.devices[x.id] = [];
    return done(empty());
  }
  if (m[2]) return null;
  if (method === 'GET') {
    const own = [{ id: 1, current: true, device: 'Chrome, Windows', ip: '192.168.1.10', created_at: ago(1), last_seen: ago(0) }, ...db.panel.sessions.map((s) => ({ ...s, current: false }))];
    return json({ ...out(x), quota: quotaOf(x), sessions: x === u ? own : (db.devices[x.id] || []).map((s) => ({ ...s, current: false })),
      counts: { favorites: (db.favorites[x.id] || []).length, lists: db.lists.filter((l) => l.owner === x.id).length, comments: db.panel.comments.filter((c) => c.user === x.id).length,
        requests: db.panel.requests.items.filter((r) => x.id in r.votes).length } });
  }
  if (method === 'DELETE') {
    if (x === u) return err(409, OWN);
    if (lastAdmin(x)) return err(409, LAST_ADMIN);
    log('deleted', x);
    db.users = db.users.filter((y) => y !== x);
    db.lists = db.lists.filter((l) => l.owner !== x.id);
    delete db.favorites[x.id];
    return done(empty());
  }
  if (method === 'PATCH') {
    const why = refuse(x, body);
    if (why) return err(why.startsWith('Ten dzień') ? 422 : 409, why);
    apply(x, body);
    return done(json(out(x)));
  }
  return null;
}
