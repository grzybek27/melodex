// Atrapa kont, ulubionych i list (docs/KONTA.md). Woła ją mock.js, więc działa tylko z ?mock=1. Stan trwa w obrębie karty.
// Konta: admin@example.com / admin (administrator), ola@example.com / haslo-ola
//   &setup=1 → świeża instalacja bez kont     &claim=1 → stara instalacja: samo hasło administratora „admin”

const qs = new URLSearchParams(location.search);
const KEY = 'melodex-mock-accounts';
const now = () => new Date().toISOString();
const DAY = 86400e3;
const ago = (days) => new Date(Date.now() - days * DAY).toISOString();

function seed() {
  const fresh = qs.get('setup') === '1', claim = qs.get('claim') === '1';
  const db = { nextId: 100, me: null, registration: true, fails: [], users: [], favorites: {}, lists: [], tokens: {}, claimPassword: claim ? 'admin' : null };
  if (fresh || claim) return db;
  db.users = [
    { id: 1, email: 'admin@example.com', name: 'Bartek', role: 'admin', can_download: true, password: 'admin', blocked: false, created_at: ago(90) },
    { id: 2, email: 'ola@example.com', name: 'Ola', role: 'user', can_download: false, password: 'haslo-ola', blocked: false, created_at: ago(20) },
    { id: 3, email: 'marek@example.com', name: 'Marek Zieliński', role: 'user', can_download: true, password: 'haslo-marek', blocked: true, created_at: ago(5) },
  ];
  const item = (item_id, track_id, saved = {}) => ({ item_id, track_id, added_by: 2, added_at: ago(3), ...saved });
  db.favorites = { 2: [item(1, 3), item(2, 8), item(3, 12)] };
  db.lists = [
    { id: 10, owner: 2, name: 'Na imprezę', description: 'Szybkie kawałki na sobotę.', updated_at: ago(1), items: [item(11, 1), item(12, 5), item(13, 9), item(14, 14), item(15, 999999, { title: 'Stare nagranie', artist: 'Nieznany zespół' })] },
    { id: 11, owner: 2, name: 'Do śpiewania', description: '', updated_at: ago(8), items: [] },
  ];
  return db;
}

let db = JSON.parse(sessionStorage.getItem(KEY) || 'null') || seed();
const save = () => sessionStorage.setItem(KEY, JSON.stringify(db));
const me = () => db.users.find((u) => u.id === db.me && !u.blocked) || null;
export const isAdmin = () => me()?.role === 'admin';
export const adminPassword = () => (isAdmin() ? me().password : null);
export const canDownload = () => isAdmin() || !!me()?.can_download;

const pubUser = (u) => ({ id: u.id, name: u.name, email: u.email, role: u.role, can_download: u.role === 'admin' || u.can_download, avatar_url: null, created_at: u.created_at });

/** Zwraca Response albo null, gdy ścieżka nie dotyczy kont. `tools`: {json, err, empty, getTrack(id)} z mock.js. */
export function accountsFetch(url, method, body, { json, err, empty, getTrack }) {
  const path = url.pathname.slice(url.pathname.indexOf('/api/'));
  if (!/^\/api\/(auth|me|lists|users|settings\/accounts)(\/|$)/.test(path)) return null;
  const done = (r) => { save(); return r; };
  const at = (m, p) => method === m && path === p;
  const match = (m, re) => (method === m ? re.exec(path) : null);
  let m;

  const bad = (d) => {
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(d?.email || '')) return 'Nieprawidłowy adres e-mail';
    if (!d.name?.trim() || d.name.trim().length > 40) return 'Nazwa musi mieć od 1 do 40 znaków';
    if ([...(d.password || '')].length < 6) return 'Hasło musi mieć co najmniej 6 znaków';
    return null;
  };
  const byEmail = (e) => db.users.find((u) => u.email === String(e || '').trim().toLowerCase());
  const create = (d, role) => {
    const u = { id: db.nextId++, email: d.email.trim().toLowerCase(), name: d.name.trim(), role, can_download: false, password: d.password, blocked: false, created_at: now() };
    db.users.push(u);
    db.me = u.id;
    return u;
  };
  const limited = () => (db.fails = db.fails.filter((t) => Date.now() - t < 60e3)).length >= 5;

  // ---------- logowanie i rejestracja ----------
  const setup = db.claimPassword ? 'claim' : db.users.length ? null : 'new';
  if (at('GET', '/api/auth/me')) return json({ user: me() && pubUser(me()), setup, registration: db.registration && !setup, mail: false, access: canDownload() ? 'full' : 'demo' });
  if (at('POST', '/api/auth/setup')) {
    if (!setup) return err(409, 'Administrator jest już ustawiony');
    if (setup === 'claim') {
      if (limited()) return err(429, 'Za dużo nieudanych prób. Spróbuj za minutę.');
      if (body.password !== db.claimPassword) { db.fails.push(Date.now()); return done(err(403, 'Nieprawidłowe obecne hasło')); }
    }
    const e = bad({ ...body, password: setup === 'claim' ? 'dowolne-stare' : body.password });
    if (e) return err(422, e);
    db.claimPassword = null;
    return done(json(pubUser(create(body, 'admin')), 201));
  }
  if (at('POST', '/api/auth/register')) {
    if (!db.registration || setup) return err(403, 'Zakładanie kont jest wyłączone');
    const e = bad(body);
    if (e) return err(422, e);
    if (byEmail(body.email)) return err(409, 'Ten adres ma już konto');
    return done(json(pubUser(create(body, 'user')), 201));
  }
  if (at('POST', '/api/auth/login')) {
    if (limited()) return err(429, 'Za dużo nieudanych prób. Spróbuj za minutę.');
    const u = byEmail(body.email);
    if (!u || u.password !== body.password) { db.fails.push(Date.now()); return done(err(401, 'Nieprawidłowy e-mail lub hasło')); }
    if (u.blocked) return err(403, 'To konto jest zablokowane');
    db.fails = [];
    db.me = u.id;
    return done(json(pubUser(u)));
  }
  if (at('POST', '/api/auth/logout')) { db.me = null; return done(empty()); }
  if (at('POST', '/api/auth/reset')) {
    const id = Object.hasOwn(db.tokens, body.token) ? db.tokens[body.token] : null;
    const u = db.users.find((x) => x.id === id);
    if (!u) return err(404, 'Link jest nieprawidłowy albo wygasł');
    if ([...body.new_password].length < 6) return err(422, 'Hasło musi mieć co najmniej 6 znaków');
    u.password = body.new_password;
    delete db.tokens[body.token];
    if (db.me === u.id) db.me = null;
    return done(empty());
  }

  // ---------- od tego miejsca potrzebna jest sesja ----------
  const u = me();
  if (!u) return err(401, 'Zaloguj się');
  if (at('PUT', '/api/auth/password')) {
    if (body.current_password !== u.password) return err(403, 'Nieprawidłowe obecne hasło');
    if ([...body.new_password].length < 6) return err(422, 'Hasło musi mieć co najmniej 6 znaków');
    u.password = body.new_password;
    return done(empty());
  }

  const fav = db.favorites[u.id] ||= [];
  const userRef = (id) => { const x = db.users.find((y) => y.id === id); return x ? { id: x.id, name: x.name } : null; };
  const outItem = (i) => {
    const track = getTrack(i.track_id);
    return { item_id: i.item_id, track, title: track?.title ?? i.title, artist: track?.artist ?? i.artist, added_by: userRef(i.added_by), added_at: i.added_at };
  };
  const summary = (l) => {
    const tracks = l.items.map((i) => getTrack(i.track_id)).filter(Boolean);
    return {
      id: l.id, name: l.name, description: l.description, visibility: 'private', role: 'owner', owner: userRef(l.owner),
      track_count: l.items.length, total_duration: tracks.reduce((s, t) => s + (t.duration || 0), 0),
      cover_track_ids: tracks.filter((t) => t.has_cover).slice(0, 4).map((t) => t.id), updated_at: l.updated_at,
    };
  };
  const mine = () => db.lists.filter((l) => l.owner === u.id).sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  const newItem = (track_id) => ({ item_id: db.nextId++, track_id, added_by: u.id, added_at: now() });

  if (at('GET', '/api/me/library')) return json({ favorites: fav.filter((i) => getTrack(i.track_id)).map((i) => i.track_id), lists: mine().map(summary) });
  if (at('GET', '/api/me/favorites')) return json({ items: fav.map(outItem) });
  if ((m = match('PUT', /^\/api\/me\/favorites\/(\d+)$/))) {
    if (!getTrack(+m[1])) return err(404, 'Nie znaleziono utworu');
    if (!fav.some((i) => i.track_id === +m[1])) fav.unshift(newItem(+m[1]));
    return done(empty());
  }
  if ((m = match('DELETE', /^\/api\/me\/favorites\/(\d+)$/))) {
    db.favorites[u.id] = fav.filter((i) => i.track_id !== +m[1]);
    return done(empty());
  }

  const badList = (d) => ('name' in d && (!d.name?.trim() || d.name.trim().length > 80) ? 'Nazwa listy musi mieć od 1 do 80 znaków' : (d.description || '').length > 300 ? 'Opis może mieć najwyżej 300 znaków' : null);
  if (at('GET', '/api/lists')) return json({ items: mine().map(summary) });
  if (at('POST', '/api/lists')) {
    const e = badList({ name: '', ...body });
    if (e) return err(422, e);
    const l = { id: db.nextId++, owner: u.id, name: body.name.trim(), description: (body.description || '').trim(), updated_at: now(), items: [] };
    db.lists.push(l);
    return done(json(summary(l), 201));
  }
  if ((m = /^\/api\/lists\/(\w+)(\/items)?$/.exec(path))) {
    const l = mine().find((x) => String(x.id) === m[1]);
    if (!l) return err(404, 'Nie znaleziono listy');
    if (!m[2]) {
      if (method === 'GET') return json({ ...summary(l), items: l.items.map(outItem) });
      if (method === 'DELETE') { db.lists = db.lists.filter((x) => x !== l); return done(empty()); }
      if (method === 'PATCH') {
        const e = badList(body);
        if (e) return err(422, e);
        for (const k of ['name', 'description']) if (k in body) l[k] = body[k].trim();
        l.updated_at = now();
        return done(json(summary(l)));
      }
    } else if (method === 'POST') {
      const fresh = [...new Set(body.track_ids)].filter((id) => getTrack(id) && !l.items.some((i) => i.track_id === id));
      l.items.push(...fresh.map(newItem));
      if (fresh.length) l.updated_at = now();
      return done(json({ added: fresh.length, skipped: body.track_ids.length - fresh.length }));
    } else if (method === 'DELETE') {
      l.items = l.items.filter((i) => !body.item_ids.includes(i.item_id));
      l.updated_at = now();
      return done(empty());
    }
  }

  // ---------- administrator ----------
  if (u.role !== 'admin') return err(403, 'Tylko administrator');
  if (path === '/api/settings/accounts') {
    if (method === 'PUT') { db.registration = !!body.registration; save(); }
    return json({ registration: db.registration });
  }
  if (at('GET', '/api/users')) {
    const q = (url.searchParams.get('q') || '').trim().toLowerCase();
    const off = +url.searchParams.get('offset') || 0, limit = +url.searchParams.get('limit') || 50;
    const found = db.users.filter((x) => `${x.name} ${x.email}`.toLowerCase().includes(q));
    return json({ total: found.length, items: found.slice(off, off + limit).map((x) => ({ ...pubUser(x), blocked: x.blocked })) });
  }
  if ((m = /^\/api\/users\/(\d+)(\/reset-link)?$/.exec(path))) {
    const x = db.users.find((y) => y.id === +m[1]);
    if (!x) return err(404, 'Nie znaleziono konta');
    if (m[2] && method === 'POST') {
      const token = `mock-${x.id}-${db.nextId++}`;
      db.tokens[token] = x.id;
      return done(json({ token, path: `#/reset/${token}`, expires_at: ago(-1) }));
    }
    const last = x.role === 'admin' && !x.blocked && db.users.filter((y) => y.role === 'admin' && !y.blocked).length === 1;
    if (last && (method === 'DELETE' || body?.blocked || body?.role === 'user')) return err(409, 'Musi zostać co najmniej jeden aktywny administrator');
    if (method === 'DELETE') {
      db.users = db.users.filter((y) => y !== x);
      db.lists = db.lists.filter((l) => l.owner !== x.id);
      delete db.favorites[x.id];
      return done(empty());
    }
    if (method === 'PATCH') {
      if ('role' in body) x.role = body.role;
      if ('can_download' in body) x.can_download = body.can_download;
      if ('blocked' in body) x.blocked = body.blocked;
      return done(json({ ...pubUser(x), blocked: x.blocked }));
    }
  }
  return err(404, 'Nie znaleziono');
}
