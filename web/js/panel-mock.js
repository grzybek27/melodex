// Atrapa etapów 3 i 4 (docs/KONTA.md): historia, profil, obserwowani, polecane, tonacje, oceny, komentarze i poczta. Woła ją accounts-mock.js.
import { logStaff, staff } from './helpers-mock.js';
import { chosenGenres } from './prefs-mock.js';
import { requestNews, requestsFetch, seedRequests, REQUEST_PATHS } from './requests-mock.js';

const DAY = 86400e3;
const ago = (ms) => new Date(Date.now() - ms).toISOString();

/** Przykładowe dane; klucze to id kont z accounts-mock.js. */
export function seedPanel() {
  const plays = Array.from({ length: 70 }, (_, i) => ({ id: 1000 + i, kind: i % 9 === 8 ? 'download' : 'play', track_id: [3, 8, 12, 3, 5, 21, 8, 3, 30, 14][i % 10], at: ago(i * i * 0.09 * 3600e3 + 600e3), seconds: 30 + (i * 37) % 160 }));
  plays[4] = { ...plays[4], track_id: 999999, title: 'Stare nagranie', artist: 'Nieznany zespół' };
  return {
    history: { 2: plays }, historyOff: {}, avatars: {}, following: { 2: { Coldplay: ago(400 * DAY) } }, seen: {}, keys: { 1: { 5: 2 } },
    ratings: { 3: { 1: 5, 2: 4 }, 8: { 1: 3 }, 5: { 1: 4, 3: 5 } },
    comments: [
      { id: 501, target: 'track:5', user: 2, text: 'Refren siedzi w głowie cały dzień.', at: ago(2 * DAY), reports: [] },
      { id: 502, target: 'track:5', user: 3, text: 'Zablokowany nie jest widoczny.', at: ago(DAY), reports: [] },
      { id: 503, target: 'track:8', user: 2, text: 'Kup tanie bilety: <b>spam</b> http://spam.example', at: ago(5 * 3600e3), reports: [1] },
      { id: 504, target: 'list:12', user: 2, text: 'Świetny zestaw na sobotę!', at: ago(3 * DAY), reports: [] },
      ...Array.from({ length: 24 }, (_, i) => ({ id: 600 + i, target: 'track:12', user: 1 + (i % 2), text: `Komentarz numer ${i + 1}`, at: ago((30 - i) * 3600e3), reports: [] })),
    ],
    commentsOn: true, mail: null, requests: seedRequests(),
    sessions: [{ id: 's2', device: 'Safari, iPhone', ip: '192.168.1.24', created_at: ago(12 * DAY), last_seen: ago(3 * 3600e3) }, { id: 's3', device: 'Firefox, Windows', ip: '10.0.0.8', created_at: ago(40 * DAY), last_seen: ago(9 * DAY) }],
  };
}

/** `&similar=0`: Navidrome bez analizy brzmienia. */
export const noSimilar = new URLSearchParams(location.search).get('similar') === '0';
export const PANEL_FEATURES = ['history', 'profile', 'follow', 'recommend', 'track-key', 'ratings', 'mail', ...(noSimilar ? [] : ['similar'])];
export const PANEL_PATHS = /^\/api\/(tracks\/\d+\/(rating|comments)|comments|requests|settings\/mail|settings\/speaker)(\/|$)/;

export function ratingOf(db, trackId) {
  const v = Object.values(db.panel.ratings[trackId] || {});
  return v.length ? { average: Math.round((v.reduce((a, b) => a + b, 0) / v.length) * 10) / 10, count: v.length } : null;
}

export function logTo(db, user, kind, track) {
  const p = db.panel;
  if (!user || p.historyOff[user.id]) return;
  const mine = p.history[user.id] ||= [], last = mine[0];
  if (kind === 'play' && last?.track_id === track.id && last.kind === 'play' && Date.now() - Date.parse(last.at) < 10e3) return;
  mine.unshift({ id: db.nextId++, kind, track_id: track.id, at: ago(0), seconds: 0 });
}

/** Do kiedy ta osoba widziała nowości wykonawcy: w „Dla Ciebie” (wszyscy naraz) albo pod dzwonkiem (jeden). */
export const seenAt = (p, u, artist) => [p.following[u.id]?.[artist], p.seen[u.id], p.seenBy?.[u.id]?.[artist]].filter(Boolean).sort().pop();

export function newsOf(db, u, allTracks) {
  const p = db.panel, fol = p.following[u.id] || {};
  const main = (t) => t.main_artist || t.artist;
  return { support: db.support?.on === false ? 0 : (db.support?.threads || []).filter((t) => t.user === u.id && t.news).length, requests: requestNews(p, u).length, followed: allTracks().filter((t) => fol[main(t)] && t.added_at > seenAt(p, u, main(t))).length };
}

export const libraryExtras = (db, u) => ({
  following: Object.keys(db.panel.following[u.id] || {}), keys: db.panel.keys[u.id] || {},
  ratings: Object.fromEntries(Object.entries(db.panel.ratings).filter(([, r]) => r[u.id]).map(([id, r]) => [id, r[u.id]])),
});

/** Zwraca Response albo null, gdy adres nie należy do tych etapów. */
export function panelFetch({ path, method, body, url, u, db, done, json, err, empty, getTrack, allTracks, pubUser, limited }) {
  const p = db.panel;
  const at = (m, x) => method === m && path === x;
  const num = (k, d) => +(url.searchParams.get(k) ?? d);
  const page = (list, d = 50) => { const o = num('offset', 0); return list.slice(o, o + num('limit', d)); };
  let m;

  if (REQUEST_PATHS.test(path)) return requestsFetch({ path, method, body, url, u, db, done, json, err, empty, getTrack, allTracks });
  // ---------- także dla gościa ----------
  if (at('POST', '/api/auth/forgot')) return p.mail?.enabled ? json({}, 202) : err(409, 'Poczta jest wyłączona');
  const author = (id) => { const x = db.users.find((y) => y.id === id); return x && !x.blocked ? { id: x.id, name: x.name, avatar_url: p.avatars[x.id] || null } : null; };
  const listOf = (c) => db.lists.find((l) => c.target === `list:${l.id}`);
  const comment = (c) => ({ id: c.id, author: author(c.user), text: c.text, created_at: c.at, can_delete: !!u && (staff(db, u, 'comments') || c.user === u.id || listOf(c)?.owner === u.id), reported: !!u && c.reports.includes(u.id) });
  if ((m = /^\/api\/(tracks|shared)\/([\w-]+)\/comments$/.exec(path))) {
    const l = m[1] === 'shared' && db.lists.find((x) => x.share === m[2] && x.visibility === 'public');
    if (!p.commentsOn || (m[1] === 'shared' && !l)) return err(404, 'Nie znaleziono');
    const target = l ? `list:${l.id}` : `track:${m[2]}`;
    if (method === 'GET') {
      const all = p.comments.filter((c) => c.target === target && author(c.user)).sort((a, b) => b.at.localeCompare(a.at) || b.id - a.id);
      return json({ total: all.length, items: page(all, 20).map(comment) });
    }
    if (!u) return err(401, 'Zaloguj się');
    const text = String(body.text || '').trim();
    if (!text || text.length > 1000) return err(422, 'Komentarz musi mieć od 1 do 1000 znaków');
    if (p.comments.filter((c) => c.user === u.id && Date.now() - Date.parse(c.at) < 60e3).length >= 5) return err(429, 'Za dużo komentarzy naraz. Odczekaj minutę.');
    const c = { id: db.nextId++, target, user: u.id, text, at: ago(0), reports: [] };
    p.comments.push(c);
    return done(json(comment(c), 201));
  }

  if (!/^\/api\/(me(\/|$)|comments\/|tracks\/\d+\/rating$|settings\/mail)/.test(path) || /^\/api\/me\/(library|favorites|deleted-lists|voice|loops|arrangements)/.test(path)) return null;
  if (!u) return err(401, 'Zaloguj się');

  // ---------- oceny i komentarze ----------
  if ((m = /^\/api\/tracks\/(\d+)\/rating$/.exec(path))) {
    const r = p.ratings[m[1]] ||= {};
    if (method === 'DELETE') delete r[u.id];
    else if (Number.isInteger(body.value) && body.value >= 1 && body.value <= 5) r[u.id] = body.value;
    else return err(422, 'Ocena musi być od 1 do 5');
    return done(json(ratingOf(db, m[1]) || { average: 0, count: 0 }));
  }
  if (at('GET', '/api/comments/reported')) {
    if (!staff(db, u, 'comments')) return err(403, 'Tylko administrator');
    const all = p.comments.filter((c) => c.reports.length && author(c.user));
    return json({ total: all.length, items: page(all, 20).map((c) => {
      const l = listOf(c), t = !l && getTrack(+c.target.slice(6));
      return { ...comment(c), reports: c.reports.length, target: l ? { kind: 'list', id: l.id, name: l.name, share_token: l.share } : { kind: 'track', id: +c.target.slice(6), name: t ? `${t.artist} – ${t.title}` : null } };
    }) });
  }
  if ((m = /^\/api\/comments\/(\d+)(?:\/(report|dismiss))?$/.exec(path))) {
    const c = p.comments.find((x) => x.id === +m[1]);
    if (!c) return err(404, 'Nie znaleziono komentarza');
    if (m[2] === 'report') { if (!c.reports.includes(u.id)) c.reports.push(u.id); return done(empty()); }
    if (m[2] === 'dismiss') { if (!staff(db, u, 'comments')) return err(403, 'Tylko administrator'); c.reports = []; return done(empty()); }
    if (!comment(c).can_delete) return err(403, 'To nie jest Twój komentarz');
    p.comments = p.comments.filter((x) => x !== c);
    if (c.user !== u.id && listOf(c)?.owner !== u.id) logStaff(db, u, 'comment_deleted', author(c.user)?.name || '', `„${c.text.slice(0, 80)}”`);
    return done(empty());
  }

  // ---------- poczta ----------
  if (path.startsWith('/api/settings/mail')) {
    if (u.role !== 'admin') return err(403, 'Tylko administrator');
    if (method === 'POST') return p.mail.host.includes('zly') ? err(422, 'Nie można połączyć się z serwerem poczty') : json({ to: u.email });
    if (method === 'DELETE') p.mail = null;
    if (method === 'PUT') { const { password, ...rest } = body; p.mail = { ...rest, has_password: !!password || !!p.mail?.has_password }; }
    return done(json(p.mail || { enabled: false, host: '', port: 587, security: 'starttls', username: '', has_password: false, from_address: '', site_url: '' }));
  }

  // ---------- historia ----------
  const hist = p.history[u.id] ||= [];
  if (at('GET', '/api/me/history')) {
    const all = hist.filter((x) => x.kind === (url.searchParams.get('kind') || 'play'));
    return json({ enabled: !p.historyOff[u.id], total: all.length, items: page(all).map((x) => { const t = getTrack(x.track_id); return { id: x.id, kind: x.kind, at: x.at, track: t, title: t?.title ?? x.title, artist: t?.artist ?? x.artist }; }) });
  }
  if (at('DELETE', '/api/me/history')) { p.history[u.id] = []; return done(empty()); }
  if ((m = /^\/api\/me\/history\/(\d+)$/.exec(path)) && method === 'DELETE') { p.history[u.id] = hist.filter((x) => x.id !== +m[1]); return done(empty()); }
  if (at('PUT', '/api/me/history/settings')) { p.historyOff[u.id] = !body.enabled; return done(json({ enabled: !!body.enabled })); }
  if (at('POST', '/api/me/listened')) { const x = hist.find((y) => y.kind === 'play' && y.track_id === body.track_id); if (x) x.seconds += body.seconds; return done(empty()); }
  if (at('GET', '/api/me/stats')) {
    const days = num('days', 30), from = days ? Date.now() - days * DAY : 0;
    const all = hist.filter((x) => Date.parse(x.at) >= from), plays = all.filter((x) => x.kind === 'play');
    const count = (key) => { const c = new Map(); for (const x of plays) { const k = key(x); if (k != null) c.set(k, (c.get(k) || 0) + 1); } return [...c].sort((a, b) => b[1] - a[1]).slice(0, 10); };
    const local = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${days === 30 ? String(d.getDate()).padStart(2, '0') : '01'}`;
    const names = days === 30 ? Array.from({ length: 30 }, (_, i) => local(new Date(Date.now() - (29 - i) * DAY))) : Array.from({ length: 12 }, (_, i) => { const d = new Date(); d.setDate(1); d.setMonth(d.getMonth() - 11 + i); return local(d); });
    return json({ plays: plays.length, downloads: all.length - plays.length, seconds: plays.reduce((s, x) => s + x.seconds, 0),
      days: names.map((date) => { const d = plays.filter((x) => local(new Date(x.at)) === date); return { date, plays: d.length, seconds: d.reduce((s, x) => s + x.seconds, 0) }; }),
      artists: count((x) => getTrack(x.track_id)?.main_artist).map(([name, n]) => ({ name, plays: n })), tracks: count((x) => (getTrack(x.track_id) ? x.track_id : null)).map(([id, n]) => ({ track: getTrack(id), plays: n })) });
  }

  // ---------- profil ----------
  const wrong = () => { if (limited()) return err(429, 'Za dużo nieudanych prób. Spróbuj za minutę.'); if (body.password === u.password) return null; db.fails.push(Date.now()); return done(err(403, 'Nieprawidłowe obecne hasło')); };
  if (at('PATCH', '/api/me')) { if ('clean' in body) { u.clean = body.clean; if (body.clean_kinds) u.clean_kinds = body.clean_kinds; } if (body.name === undefined && 'clean' in body) return done(json(pubUser(u))); if (!body.name?.trim() || body.name.trim().length > 40) return err(422, 'Nazwa musi mieć od 1 do 40 znaków'); u.name = body.name.trim(); return done(json(pubUser(u))); }
  if (at('PUT', '/api/me/email')) {
    const e = wrong(); if (e) return e;
    const mail = body.email.trim().toLowerCase();
    if (db.users.some((x) => x !== u && x.email === mail)) return err(409, 'Ten adres ma już konto');
    u.email = mail;
    return done(json(pubUser(u)));
  }
  if (path === '/api/me/avatar') { if (method === 'PUT') p.avatars[u.id] = body.dataUrl; else delete p.avatars[u.id]; return done(json(pubUser(u))); }
  if (at('GET', '/api/me/sessions')) return json({ items: [{ id: 's1', current: true, device: 'Chrome, Windows', ip: '192.168.1.10', created_at: ago(DAY), last_seen: ago(0) }, ...p.sessions.map((s) => ({ ...s, current: false }))] });
  if (at('DELETE', '/api/me/sessions')) { p.sessions = []; return done(empty()); }
  if ((m = /^\/api\/me\/sessions\/(\w+)$/.exec(path))) { p.sessions = p.sessions.filter((s) => s.id !== m[1]); return done(empty()); }
  if (at('DELETE', '/api/me')) {
    const e = wrong(); if (e) return e;
    if (u.role === 'admin' && db.users.filter((x) => x.role === 'admin' && !x.blocked).length === 1) return err(409, 'Jesteś jedynym administratorem. Najpierw nadaj tę rolę komuś innemu.');
    db.users = db.users.filter((x) => x !== u);
    db.lists = db.lists.filter((l) => l.owner !== u.id);
    p.comments = p.comments.filter((c) => c.user !== u.id);
    db.me = null;
    return done(empty());
  }

  // ---------- obserwowani i polecane ----------
  const fol = p.following[u.id] ||= {};
  const byArtist = (a) => allTracks().filter((t) => t.main_artist === a);
  const fresh = (a, since) => byArtist(a).filter((t) => t.added_at > since);
  if (at('GET', '/api/me/following')) return json({ items: Object.keys(fol).sort().map((a) => { const t = byArtist(a); return { artist: a, track_count: t.length, new_count: fresh(a, seenAt(p, u, a)).length, cover_track_ids: t.filter((x) => x.has_cover).slice(0, 4).map((x) => x.id) }; }) });
  if (path === '/api/me/following') { const a = url.searchParams.get('artist'); if (method === 'PUT') fol[a] ||= ago(0); else delete fol[a]; return done(empty()); }
  if (at('GET', '/api/me/following/new')) { const all = Object.entries(fol).flatMap(([a, since]) => fresh(a, since)).sort((a, b) => b.added_at.localeCompare(a.added_at)); return json({ total: all.length, items: page(all) }); }
  if (at('POST', '/api/me/following/seen')) { p.seen[u.id] = ago(0); return done(empty()); }
  if (at('GET', '/api/me/recommended')) {
    const fav = (db.favorites[u.id] || []).map((i) => i.track_id), liked = fav.map(getTrack).filter(Boolean);
    const artists = new Set(liked.map((t) => t.main_artist)), genres = new Set(liked.map((t) => t.genre).filter(Boolean));
    const mine = new Set(chosenGenres());
    const why = (t) => (artists.has(t.main_artist) ? { kind: 'artist', name: t.main_artist } : genres.has(t.genre) ? (t.id % 2 && !noSimilar ? { kind: 'similar', name: liked.find((x) => x.genre === t.genre).title } : { kind: 'genre', name: t.genre }) : mine.has(t.genre) ? { kind: 'chosen', name: t.genre } : null);
    let items = allTracks().filter((t) => !fav.includes(t.id)).map((track) => ({ track, reason: why(track) })).filter((x) => x.reason);
    if (!items.length) items = allTracks().slice(0, 12).map((track) => ({ track, reason: { kind: 'popular', name: null } }));
    return json({ items: items.sort((a, b) => a.reason.kind.localeCompare(b.reason.kind)).slice(0, num('limit', 24)) });
  }
  if ((m = /^\/api\/me\/keys\/(\d+)$/.exec(path))) { const k = p.keys[u.id] ||= {}; if (method === 'PUT' && body.semitones) k[m[1]] = body.semitones; else delete k[m[1]]; return done(empty()); }
  return err(404, 'Nie znaleziono');
}
