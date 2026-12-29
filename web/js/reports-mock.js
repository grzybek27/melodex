// Atrapa „Pomyłek w utworach” (docs/API.md, „Zgłaszanie pomyłek”). Woła ją accounts-mock.js.
const ago = (hours) => new Date(Date.now() - hours * 3600e3).toISOString();
const seed = () => ({ on: true, next: 100, rows: [
  { id: 1, track: 5, user: 2, kind: 'mute', at: 65.2, note: 'Słychać przekleństwo w drugiej zwrotce.', created_at: ago(5), done: false },
  { id: 2, track: 5, user: 3, kind: 'lyrics', at: null, note: 'To tekst innej piosenki', created_at: ago(30), done: false },
  { id: 3, track: 8, user: 2, kind: 'tags', at: null, note: '<img src=x onerror=alert(1)> literówka w tytule', created_at: ago(50), done: false },
  { id: 4, track: 99999, user: 2, kind: 'tempo', at: null, note: '', created_at: ago(90), done: false, name: 'Dawny Zespół – Skasowany utwór' }] });
export const reportsOf = (db) => (db.reports ||= seed());
export const reportFeatures = (db, u) => (u && u.role !== 'admin' && reportsOf(db).on ? ['track-reports'] : []);

export function reportsFetch({ path, method, body, url, u, db, done, json, err, empty, getTrack }) {
  const s = reportsOf(db), sent = path.match(/^\/api\/tracks\/(\d+)\/reports$/);
  if (sent && method === 'POST') {
    if (!u) return err(401, 'Zaloguj się');
    if (!s.on || u.role === 'admin') return err(409, 'Zgłaszanie pomyłek jest wyłączone');
    s.rows.push({ id: s.next++, track: Number(sent[1]), user: u.id, kind: body.kind, at: body.at ?? null, note: body.note, created_at: ago(0), done: false });
    return done(empty());
  }
  if (!path.startsWith('/api/settings/reports')) return null;
  if (u?.role !== 'admin') return err(u ? 403 : 401, 'Tylko administrator');
  if (method === 'PUT') { s.on = body.on; return done(json({ on: s.on })); }
  if (method === 'POST') { for (const r of s.rows) if (body.ids.includes(r.id)) r.done = body.done; return done(empty()); }
  const groups = new Map();
  for (const r of s.rows.filter((x) => !x.done)) groups.set(r.track, [...(groups.get(r.track) || []), r]);
  const all = [...groups].sort(([, a], [, b]) => new Set(b.map((r) => r.user)).size - new Set(a.map((r) => r.user)).size || b.at(-1).id - a.at(-1).id);
  const off = +url.searchParams.get('offset') || 0, who = (id) => { const x = db.users.find((y) => y.id === id); return { id, name: x?.name, email: x?.email }; };
  return json({ on: s.on, total: all.length, items: all.slice(off, off + (+url.searchParams.get('limit') || 20)).map(([id, rows]) => { const t = getTrack(id); return { track: t, name: t ? `${t.artist} – ${t.title}` : rows[0].name, reports: rows.map(({ id: n, kind, at, note, created_at, user }) => ({ id: n, kind, at, note, created_at, user: who(user) })) }; }) });
}
