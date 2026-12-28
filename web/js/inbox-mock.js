// Atrapa powiadomień pod dzwonkiem i e-maila z nowościami (docs/KONTA.md). Stan trwa w obrębie karty. Niczego nie wysyła.
import { isAdmin, mockState, userId } from './accounts-mock.js';
import { newsOf, seenAt } from './panel-mock.js';
import { watchIds, watchNews, watchOptions, watchSeen } from './watches-mock.js';

const KEY = 'melodex-mock-inbox';
const KINDS = ['followed', 'watched', 'request', 'access', 'access_reply', 'support_reply', 'broadcast'], DAY = 86400e3;
const ago = (ms) => new Date(Date.now() - ms).toISOString();
const st = JSON.parse(sessionStorage.getItem(KEY) || 'null') || {
  next: 1, on: { on: true, followed: true, watched: true, request: true, access: true, access_reply: true, support_reply: true, broadcast: true }, off: {}, subs: { 3: 'week', 4: 'month' },
  rows: { 2: [{ id: 90, kind: 'access_reply', key: 'p:1', data: { ok: true, until: null, text: 'Miłego słuchania!' }, at: ago(9 * DAY), read: true }] },
  digest: { enabled: false, weekday: 4, hour: 17, count: 8, intro: '' }, state: null,
};
const store = () => sessionStorage.setItem(KEY, JSON.stringify(st));
const mailOn = () => !!mockState().db.panel.mail?.enabled;
const offered = () => KINDS.filter((k) => st.on.on && st.on[k] && (k !== 'watched' || watchOptions(mockState().db).on) && (k !== 'request' || mockState().db.panel.requests?.on)
  && (k !== 'support_reply' || mockState().db.support?.on !== false) && (k !== 'broadcast' || mockState().db.broadcasts?.on !== false));
export const rings = (kind) => st.on.on && st.on[kind];
const wanted = () => offered().filter((k) => !(st.off[userId()] || []).includes(k));
const digestOn = () => st.digest.enabled && mailOn();

export const INBOX_PATHS = /^\/api\/(me\/inbox(\/.*)?|me\/digest|digest\/unsubscribe\/.+|settings\/inbox|settings\/digest(\/.*)?)$/;
export const inboxFeatures = () => [...(offered().length ? ['inbox'] : []), ...(digestOn() ? ['digest'] : [])];

/** Jak inbox.sync na serwerze: nowości, odpowiedzi i termin wynikają ze stanu konta. */
function sync(allTracks) {
  const { db, me } = mockState(), p = db.panel, kinds = wanted(), want = {};
  if (kinds.includes('followed')) {
    for (const artist of Object.keys(p.following[me.id] || {})) {
      const fresh = allTracks().filter((t) => (t.main_artist || t.artist) === artist && t.added_at > seenAt(p, me, artist));
      if (fresh.length) want[`followed:${artist}`] = { kind: 'followed', data: { artist, count: fresh.length }, at: fresh.map((t) => t.added_at).sort().pop() };
    }
  }
  if (kinds.includes('watched')) {
    for (const { w, items } of watchNews(db, me.id)) want[`watched:${w.id}`] = { kind: 'watched', data: { id: w.id, q: w.q, category: w.category, category_name: w.category_name, count: items.length, after: w.seen }, at: items[0].added_at };
    const mine = watchIds(db, me.id).map((id) => `watched:${id}`);
    st.rows[me.id] = (st.rows[me.id] || []).filter((r) => r.kind !== 'watched' || mine.includes(r.key));
  }
  if (kinds.includes('request')) {
    for (const id of p.requests?.news?.[me.id] || []) {
      const r = p.requests.items.find((x) => x.id === id);
      if (r) want[`request:${id}`] = { kind: 'request', data: { id, title: r.title, artist: r.artist, status: r.status, reply: r.reply }, at: r.updated_at };
    }
  }
  const rows = st.rows[me.id] ||= [];
  for (const [key, w] of Object.entries(want)) {
    const old = rows.find((r) => r.key === key);
    if (!old) rows.push({ id: st.next++, key, read: false, ...w });
    else if (old.read || old.gone || JSON.stringify(old.data) !== JSON.stringify(w.data)) Object.assign(old, w, { read: false, gone: false });
  }
  for (const r of rows) if (['followed', 'watched', 'request'].includes(r.kind) && kinds.includes(r.kind) && !want[r.key]) r.read = true;
  const today = new Date().toLocaleDateString('sv'), until = me.role === 'admin' || !me.can_download ? null : me.access_until;
  const key = until && (until < today ? `access:${until}:ended` : until <= new Date(Date.now() + 7 * DAY).toLocaleDateString('sv') ? `access:${until}:soon` : null);
  if (kinds.includes('access')) {
    st.rows[me.id] = rows.filter((r) => r.kind !== 'access' || r.key === key);
    if (key && !rows.some((r) => r.key === key)) st.rows[me.id].push({ id: st.next++, kind: 'access', key, data: { until, ended: until < today }, at: ago(0), read: false });
  }
  store();
  return st.rows[me.id].filter((r) => !r.gone && kinds.includes(r.kind)).sort((a, b) => b.at.localeCompare(a.at));
}

/** Jak inbox.add na serwerze: wpis o zdarzeniu, o ile ta osoba go chce. */
export function inboxAdd(user, kind, data) {
  if (!offered().includes(kind) || (st.off[user] || []).includes(kind)) return;
  (st.rows[user] ||= []).push({ id: st.next++, kind, key: null, data, at: ago(0), read: false });
  store();
}

/** Jak inbox.post, inbox.withdraw i inbox.seen na serwerze. */
export function inboxPost(users, kind, data, key) {
  inboxWithdraw(key);
  for (const user of users) (st.rows[user] ||= []).push({ id: st.next++, kind, key, data, at: ago(0), read: false });
  store();
}
export function inboxWithdraw(key) {
  for (const user of Object.keys(st.rows)) st.rows[user] = st.rows[user].filter((r) => r.key !== key);
  store();
}
export function inboxSeen(user, key) {
  for (const r of st.rows[user] || []) if (r.key === key) r.read = true;
  store();
}

export function inboxBadge(allTracks) {
  if (!offered().length) return {};
  return { inbox: { unread: sync(allTracks).filter((r) => !r.read).length, kinds: wanted() } };
}

function settle(row) {
  const { db, me, save } = mockState(), p = db.panel, name = (row.key || '').slice((row.key || '').indexOf(':') + 1);
  if (!row.read && row.kind === 'followed') ((p.seenBy ||= {})[me.id] ||= {})[name] = ago(0);
  if (!row.read && row.kind === 'watched') watchSeen(db, me.id, +name, row.at);
  if (!row.read && row.kind === 'request') p.requests.news[me.id] = (p.requests.news[me.id] || []).filter((id) => id !== +name);
  if (row.kind === 'support_reply') db.support.threads.filter((t) => t.id === +name).forEach((t) => { t.news = false; });
  row.read = true;
  save();
}

/** Najbliższy termin według zegara, jak digest.next_slot. */
function slot(every) {
  const d = new Date();
  d.setHours(st.digest.hour, 0, 0, 0);
  do { if (d <= new Date() || (d.getDay() + 6) % 7 !== st.digest.weekday || (every === 'month' && d.getDate() > 7)) d.setDate(d.getDate() + 1); else break; } while (true); // eslint-disable-line no-constant-condition
  return `${d.toLocaleDateString('sv')}T${String(st.digest.hour).padStart(2, '0')}:00`;
}

export function inboxFetch({ path, method, body, json, err, empty, allTracks }) {
  const done = (r) => { store(); return r; };
  if (path.startsWith('/api/digest/unsubscribe/')) {
    if (path.endsWith('/zly')) return err(404, 'Ten link już nie działa. Wypiszesz się po zalogowaniu: Moja muzyka, Konto, Powiadomienia.');
    st.subs[2] = null;
    return done(empty());
  }
  const { db, me } = mockState();
  if (!me) return err(401, 'Zaloguj się');

  if (path.startsWith('/api/settings/')) {
    if (!isAdmin()) return err(403, 'Tylko administrator');
    if (path === '/api/settings/inbox') { if (method === 'PUT') Object.assign(st.on, body); return done(json(st.on)); }
    const tracks = allTracks().sort((a, b) => b.added_at.localeCompare(a.added_at)).slice(0, st.digest.count);
    if (path.endsWith('/preview')) {
      const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;');
      return json({ subject: `Melodex: ${tracks.length} nowych utworów`, text: '', recent: true, empty: false,
        html: `<body style="margin:0;padding:24px;background:#f3f3f6;font-family:Arial,sans-serif;color:#17171a"><h1 style="font-size:22px">Melodex</h1><p>Cześć ${esc(me.name)},</p>${st.digest.intro ? `<p>${esc(st.digest.intro)}</p>` : ''}<h2 style="font-size:16px">Nowe w sklepie</h2>${tracks.map((t) => `<p style="margin:0;padding:10px 0;border-bottom:1px solid #ddd"><b style="color:#6d28d9">${esc(t.title)}</b><br>${esc(t.artist)}</p>`).join('')}<p style="font-size:13px"><u>Wypisz się</u></p></body>` });
    }
    if (path.endsWith('/test')) return mailOn() ? json({ to: me.email }) : err(409, 'Najpierw włącz pocztę w Ustawieniach, w kategorii Konto');
    if (method === 'PUT') {
      if (body.enabled && !mailOn()) return err(409, 'Najpierw włącz pocztę w Ustawieniach, w kategorii Konto');
      Object.assign(st.digest, body, 'intro' in body ? { intro: body.intro.trim() } : {});
      st.state ||= { slot: '2026-12-18T17:00', at: ago(6 * DAY), sent: 41, empty: 0, failed: 1, waiting: 0, error: 'Serwer poczty odrzucił adres odbiorcy: 550 nie ma takiej skrzynki' };
    }
    const subs = Object.values(st.subs);
    return done(json({ ...st.digest, mail: mailOn(), subscribers: { week: subs.filter((s) => s === 'week').length, month: subs.filter((s) => s === 'month').length }, state: st.state,
      next: digestOn() ? { week: slot('week'), month: slot('month') } : null }));
  }

  if (path === '/api/me/digest') {
    if (method === 'PUT') { if (body.every && !digestOn()) return err(409, 'Administrator wyłączył e-maile z nowościami. Odśwież stronę'); st.subs[me.id] = body.every; }
    const every = st.subs[me.id] || null;
    return done(json({ offered: digestOn(), every, next: every && digestOn() ? slot(every) : null }));
  }

  const off = () => err(409, 'Administrator wyłączył te powiadomienia. Odśwież stronę');
  if (path === '/api/me/inbox/settings') {
    if (method === 'PUT') {
      if (Object.keys(body).some((k) => !offered().includes(k))) return off();
      const mine = new Set(st.off[me.id] || []);
      for (const [k, on] of Object.entries(body)) if (on) mine.delete(k); else mine.add(k);
      st.off[me.id] = [...mine];
    }
    return done(json(Object.fromEntries(offered().map((k) => [k, !(st.off[me.id] || []).includes(k)]))));
  }
  if (!offered().length) return off();
  const rows = sync(allTracks), id = +(path.match(/\/(\d+)$/)?.[1] || body?.id || 0);
  const picked = rows.filter((r) => !id || r.id === id);
  if (method === 'DELETE') { picked.forEach((r) => { settle(r); r.gone = true; }); return done(empty()); }
  if (method === 'POST') { picked.forEach(settle); if (!id && newsOf(db, me, allTracks).followed) db.panel.seen[me.id] = ago(0); }
  const items = sync(allTracks).map(({ key, gone, ...r }) => r); // eslint-disable-line no-unused-vars
  return json({ unread: items.filter((r) => !r.read).length, kinds: wanted(), items });
}
