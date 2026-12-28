// Atrapa rozmów z obsługą i wiadomości do klientów (docs/API.md, „Wiadomości”). Niczego nie wysyła.
import { mockState } from './accounts-mock.js';
import { emailFor, staff } from './helpers-mock.js';
import { inboxPost, inboxSeen, inboxWithdraw, rings } from './inbox-mock.js';

export const MESSAGES_PATHS = /^\/api\/(me|settings)\/(support|broadcasts)(\/|$)/;
const now = () => new Date().toISOString();
const LINK = /^(#\/|https?:\/\/[^\s/?#]+)\S*$/i;

export function messagesFetch({ path, method, body, url, json, err, empty, getTrack }) {
  const { db, me, save } = mockState();
  if (!me) return err(401, 'Zaloguj się');
  const sup = db.support ||= { on: true, threads: [] }, cast = db.broadcasts ||= { on: true, sent: [] };
  const done = (r) => { save(); return r; };
  const admin = path.startsWith('/api/settings/');
  const forHelper = path.startsWith('/api/settings/support') && !(method === 'PUT' || method === 'DELETE');
  if (admin && !(forHelper ? staff(db, me, 'support') : me.role === 'admin')) return err(403, 'Tylko administrator');
  const page = (all, size) => { const off = +url.searchParams.get('offset') || 0; return all.slice(off, off + (+url.searchParams.get('limit') || size)); };
  const userOf = (t) => db.users.find((u) => u.id === t.user);

  // ---------- wiadomości do klientów ----------
  if (path.startsWith('/api/settings/broadcasts')) {
    const audience = (group) => db.users.filter((u) => u.role === 'user' && !u.blocked && (!group || u.group_id === group));
    if (path.endsWith('/broadcasts')) { if (method === 'PUT') cast.on = body.on; return done(json({ on: cast.on, bell: rings('broadcast') })); }
    if (path.endsWith('/audience')) return json({ count: audience(+url.searchParams.get('group_id')).length });
    if (method === 'POST') {
      if (!body.title.trim() || !body.text.trim()) return err(422, 'Wpisz treść');
      if (body.link && !LINK.test(body.link)) return err(422, 'Link musi zaczynać się od https:// albo od #/ (miejsce w sklepie)');
      if (!cast.on) return err(409, 'Wiadomości do klientów są wyłączone');
      if (!rings('broadcast')) return err(409, 'Dzwonek nie pokazuje teraz tych wiadomości, więc nikt by jej nie zobaczył. Najpierw go włącz.');
      const to = audience(body.group_id);
      if (!to.length) return err(409, 'Nie ma do kogo wysłać tej wiadomości');
      const b = { id: db.nextId++, title: body.title.trim(), text: body.text.trim(), link: body.link || null, group: (db.groups || []).find((g) => g.id === body.group_id)?.name || null, count: to.length, sent_at: now(), state: 'sent' };
      cast.sent.unshift(b);
      inboxPost(to.map((u) => u.id), 'broadcast', { title: b.title, text: b.text, link: b.link }, `broadcast:${b.id}`);
      return done(json(b, 201));
    }
    if (method === 'DELETE') {
      const b = cast.sent.find((x) => x.id === +path.split('/').pop());
      if (!b) return err(404, 'Tej wiadomości już nie ma. Odśwież stronę.');
      b.state = 'withdrawn';
      inboxWithdraw(`broadcast:${b.id}`);
      return done(empty());
    }
    return json({ total: cast.sent.length, items: page(cast.sent, 10) });
  }

  // ---------- rozmowy ----------
  const waits = (t) => t.waiting && !t.closed && !userOf(t).blocked;
  const waiting = () => (sup.on ? sup.threads.filter(waits).length : 0);
  const out = ({ user, news, messages, ...t }) => { // eslint-disable-line no-unused-vars
    const last = messages[messages.length - 1], u = userOf({ user });
    return { ...t, last: { staff: last.staff, text: last.text.slice(0, 160), ...(admin && { author: author(last) }) }, ...(admin ? { user: { id: u.id, name: u.name, email: emailFor(db, me, u.email), blocked: !!u.blocked } } : { news }) };
  };
  const author = (x) => (x.staff && x.author && x.author.id !== me.id ? x.author.name : null);
  const whole = (t) => ({ ...out(t), messages: t.messages.map(({ author: who, ...x }) => (admin ? { ...x, author: author({ ...x, author: who }) } : x)) });
  const newest = (a, b) => b.updated_at.localeCompare(a.updated_at) || b.id - a.id;
  const say = (t, staff, text) => { t.messages.push({ id: db.nextId++, staff, text: text.trim(), at: now(), ...(staff && { author: { id: me.id, name: me.name } }) }); t.updated_at = now(); t.waiting = !staff; };
  sup.threads = sup.threads.filter(userOf);
  if (path === '/api/settings/support') {
    if (method === 'PUT') sup.on = body.on;
    return done(json({ on: sup.on, bell: rings('support_reply'), mail: !!db.panel.mail?.enabled, waiting: waiting() }));
  }
  if (path === '/api/settings/support/threads') {
    const all = sup.threads.filter((t) => t.closed === (url.searchParams.get('state') === 'closed')).sort((a, b) => waits(b) - waits(a) || newest(a, b));
    return json({ total: all.length, waiting: waiting(), items: page(all, 20).map(out) });
  }
  const mine = sup.threads.filter((t) => t.user === me.id).sort(newest);
  if (path === '/api/me/support') {
    if (method === 'GET') return json({ items: mine.map(out) });
    if (!sup.on) return err(409, 'Wiadomości do obsługi są wyłączone');
    if (mine.filter((t) => !t.closed).length >= 5) return err(409, 'Masz już 5 otwartych rozmów. Dopisz się do jednej z nich.');
    const track = body.track_id && getTrack(body.track_id);
    const t = { id: db.nextId++, user: me.id, subject: body.subject.trim(), track: track ? { id: track.id, name: `${track.artist} – ${track.title}` } : null, closed: false, waiting: true, news: false, created_at: now(), updated_at: now(), messages: [] };
    say(t, false, body.text);
    sup.threads.push(t);
    return done(json(whole(t), 201));
  }
  const id = +(/\/support\/(?:threads\/)?(\d+)/.exec(path)?.[1] || 0), t = (admin ? sup.threads : mine).find((x) => x.id === id), key = `support:${id}`;
  if (!t) return err(404, 'Tej rozmowy już nie ma. Odśwież stronę.');
  if (path.endsWith('/seen')) { t.news = false; inboxSeen(me.id, key); return done(empty()); }
  if (method === 'DELETE') { sup.threads = sup.threads.filter((x) => x !== t); inboxWithdraw(key); return done(empty()); }
  if (method === 'PATCH') t.closed = body.closed;
  if (method === 'POST') {
    if (!sup.on) return err(409, 'Wiadomości do obsługi są wyłączone');
    say(t, admin, body.text);
    t.closed = admin && !!body.close;
    if (admin) { t.news = true; inboxPost([t.user], 'support_reply', { id, subject: t.subject, text: body.text.trim().slice(0, 160) }, key); }
  }
  return done(json(whole(t)));
}
