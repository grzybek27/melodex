// Atrapa linków do pełnych utworów (docs/API.md, „Pełny utwór z linku”). Woła ją accounts-mock.js.
import { day } from './users-mock.js';

const row = (id, track, token, d) => ({ id, track, token, note: '', until: day(7), plays: 0, plays_max: null, created_at: new Date(Date.now() - 864e5).toISOString(), last_at: null, author: 'Anna', ...d });
const seed = () => ({ on: true, next: 10, rows: [
  row(3, 5, 'wazny', { note: 'Studio tańca', plays: 1, plays_max: 3, last_at: new Date(Date.now() - 72e5).toISOString() }), row(2, 8, 'zuzyty', { note: '<b>Radio</b>', plays: 1, plays_max: 1 }), row(1, 4, 'dawny', { until: day(-3), plays: 12 })] });

export function trackLinksFetch({ path, method, body, url, u, db, done, json, err, empty, getTrack }) {
  const s = (db.trackLinks ||= seed()), today = day(0), URL_ = '/api/settings/track-links';
  const spent = (r) => r.plays_max != null && r.plays >= r.plays_max, left = (r) => (r.plays_max == null ? null : Math.max(0, r.plays_max - r.plays));

  const open = /^\/api\/full\/([^/]+)(\/listen)?$/.exec(path);
  if (open) {
    const r = s.on && s.rows.find((x) => x.token === decodeURIComponent(open[1])), t = r && getTrack(r.track);
    if (!t) return err(404, 'Ten link już nie działa. Poproś o nowy osobę, która go wysłała.');
    if (r.until < today) return err(404, 'Termin tego linku minął. Poproś o nowy osobę, która go wysłała.');
    if (!open[2]) return json({ track: { title: t.title, artist: t.artist, album: t.album, duration: t.duration, format: t.format, cover_url: t.cover_url }, until: r.until, left: left(r) });
    if (spent(r)) return err(409, 'Wszystkie odsłuchy z tego linku są już wykorzystane. Poproś o nowy osobę, która go wysłała.');
    r.plays++; r.last_at = new Date().toISOString();
    return done(json({ stream_url: `/api/full/${r.token}/stream?pass=${Math.floor(Date.now() / 1000) + 2 * t.duration + 900}.abc`, left: left(r) }));
  }
  if (!path.startsWith(URL_)) return null;
  if (u?.role !== 'admin') return err(u ? 403 : 401, 'Tylko administrator');
  const out = (r) => { const t = getTrack(r.track); return { ...r, token: undefined, path: `#/pelny/${r.token}`, track: { id: r.track, title: t?.title || 'Usunięty utwór', artist: t?.artist || '' }, state: !t ? 'gone' : r.until < today ? 'expired' : spent(r) ? 'spent' : 'ok' }; };
  const whole = (id) => json({ on: s.on, items: s.rows.filter((r) => !id || r.track === id).map(out) });
  const one = path.slice(URL_.length + 1);
  if (one && method === 'DELETE') { s.rows = s.rows.filter((x) => x.id !== +one); return done(empty()); }
  if (method === 'PUT') { s.on = body.on; return done(whole()); }
  if (method === 'DELETE') { s.rows = s.rows.filter((r) => out(r).state === 'ok'); return done(whole()); }
  if (method === 'POST') {
    if (!s.on) return err(409, 'Linki do pełnych utworów są wyłączone w ustawieniach');
    const r = row(s.next++, body.track_id, `nowy${s.next}`, { note: body.note, until: day(body.days), plays_max: body.plays, created_at: new Date().toISOString(), author: u.name });
    s.rows.unshift(r);
    return done(json(out(r), 201));
  }
  return whole(+url.searchParams.get('track_id'));
}
