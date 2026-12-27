// Atrapa „Kończących się dostępów” (docs/API.md, /api/settings/ending). Woła ją accounts-mock.js.
import { day, fullAccess } from './users-mock.js';

const pl = (d) => d.split('-').reverse().join('.');
const months = (from, n) => { const [y, m, d] = from.split('-').map(Number), last = new Date(y, m - 1 + n + 1, 0); return new Date(last.getFullYear(), last.getMonth(), Math.min(d, last.getDate())).toLocaleDateString('sv-SE'); };
const BY = { '30d': (d) => day(30, d), '3m': (d) => months(d, 3), '1y': (d) => months(d, 12) };

export function endingFetch({ path, method, body, url, u, db, done, json, err }) {
  if (!path.startsWith('/api/settings/ending')) return null;
  if (u?.role !== 'admin') return err(u ? 403 : 401, 'Tylko administrator');
  const s = (db.ending ||= { reminder: true }), today = day(0);
  const groupOf = (x) => (db.groups || []).find((g) => g.id === x.group_id) || null;
  if (path.endsWith('/extend')) {
    if (body.by === 'date' && body.until < today) return err(422, 'Ten dzień już minął');
    const people = body.people.map(({ id, access_until: from }) => {
      const x = db.users.find((y) => y.id === id), g = x && groupOf(x), out = { id, name: x?.name ?? null, from, to: null, group: g?.name || null, reason: null };
      if (!x) return { ...out, reason: 'Nie znaleziono konta' };
      if (x.blocked) return { ...out, reason: 'Konto jest zablokowane' };
      if (x.access_until !== from) return { ...out, reason: 'Dostęp tej osoby zmienił się w międzyczasie' };
      if (g && !body.leave_group) return { ...out, reason: `Termin ustala grupa „${g.name}”` };
      if (body.by === 'date' && fullAccess(x) && body.until <= from) return { ...out, reason: `Dostęp trwa już do ${pl(from)}` };
      const to = body.by === 'forever' ? null : body.by === 'date' ? body.until : BY[body.by](fullAccess(x) ? from : today);
      if (!body.check) {
        const log = (action, detail = null) => (db.log ||= []).unshift({ id: db.nextId++, at: new Date().toISOString(), actor: u.name, action, target: x.name, detail });
        if (g) log('group_off');
        log('access_on', to && `do ${pl(to)}`);
        Object.assign(x, { access_until: to, group_id: null });
      }
      return { ...out, to };
    });
    return done(json({ changed: people.filter((p) => !p.reason).length, people }));
  }
  if (method === 'PUT') { s.reminder = body.reminder; return done(json({ reminder: s.reminder })); }
  const days = +url.searchParams.get('days') || 14;
  const part = (first, last, sign) => {
    const items = db.users.filter((x) => x.role !== 'admin' && !x.blocked && x.can_download && x.access_until >= first && x.access_until <= last).sort((a, b) => sign * a.access_until.localeCompare(b.access_until))
      .map((x) => ({ id: x.id, name: x.name, email: x.email, access_until: x.access_until, days: Math.round((Date.parse(x.access_until) - Date.parse(today)) / 864e5), group: groupOf(x)?.name || null }));
    return { total: items.length, items };
  };
  return json({ reminder: s.reminder, days, soon: part(today, day(days), 1), ended: part(day(-days), day(-1), -1) });
}
