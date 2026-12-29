// Atrapa zgłoszeń brakujących utworów. Woła ją panel-mock.js.
import { fold } from './util.js';
import { logStaff, staff } from './helpers-mock.js';
import { hiddenOf, isHidden, isUnseen } from './visibility-mock.js';

const ago = (h) => new Date(Date.now() - h * 3600e3).toISOString();
const STATUSES = ['new', 'talks', 'added', 'rejected'];
export const REQUEST_PATHS = /^\/api\/((me\/)?requests|settings\/speaker)(\/|$)/;

/** votes: {id konta: uwaga albo null} */
export const seedRequests = () => ({
  on: true, news: { 2: [803] },
  items: [
    { id: 801, title: 'Latarnie', artist: 'Północny Peron', status: 'new', track: null, reply: null, created_at: ago(200), updated_at: ago(200), votes: { 1: null, 2: 'Najlepiej wersja koncertowa.' } },
    { id: 802, title: 'Ostatni tramwaj', artist: 'Północny Peron', status: 'talks', track: null, reply: 'Rozmawiamy z zespołem.', created_at: ago(150), updated_at: ago(20), votes: { 1: null } },
    { id: 803, title: 'Szklane góry', artist: 'Kwartet Zimowy', status: 'added', track: 5, reply: null, created_at: ago(400), updated_at: ago(50), votes: { 2: null } },
    { id: 804, title: 'Latarnie (na żywo)', artist: 'Północny Peron', status: 'new', track: null, reply: null, created_at: ago(30), updated_at: ago(30), votes: { 1: null } },
    { id: 805, title: 'Bardzo długi tytuł utworu, którego nikt nie pamięta w całości, ale wszyscy nucą', artist: 'Orkiestra Miejska', status: 'rejected', track: null, reply: 'Nie udało się ustalić, kto ma prawa.', created_at: ago(600), updated_at: ago(300), votes: { 2: null } },
  ],
});

/** Zmyślone utwory Spotify: numer kończący się na X nie istnieje, na U nie odpowiada, a zaczynający się od L to „Latarnie”. Playlisty tak samo. */
function spotifyOf(text) {
  const m = /^https:\/\/open\.spotify\.com\/(?:intl-[a-z]+\/)?(track|album|playlist)\/([0-9A-Za-z]{22})(?:\?.*)?$/.exec(text.trim());
  if (!m) return { error: 'To nie jest link do Spotify. Powinien zaczynać się od https://open.spotify.com/.' };
  if (m[1] === 'album') return { error: 'To link do albumu, a potrzebny jest link do utworu albo playlisty.' };
  const kind = m[1];
  if (m[2].endsWith('X')) return kind === 'playlist' ? { error: 'Spotify nie pokazuje takiej playlisty. Sprawdź link i to, czy playlista nie jest prywatna.' } : { error: 'W Spotify nie ma takiego utworu. Skopiuj link jeszcze raz.' };
  const url = `https://open.spotify.com/${kind}/${m[2]}`;
  return m[2].endsWith('U') ? { url, title: null, state: 'unknown', kind } : { url, title: kind === 'playlist' ? 'Letnie wieczory' : m[2][0] === 'L' ? 'Latarnie' : 'Zupełnie inny utwór', state: 'ok', kind };
}
const unseen = (r) => !!r.track && (isHidden(r.track) || isUnseen(r.track));
/** Odpowiedź czeka na pokazanie utworu. */
const waitsFor = (r, u) => u.role !== 'admin' && unseen(r);
/** Zgłoszenia z odpowiedzią, której ta osoba jeszcze nie widziała. */
export const requestNews = (panel, u) => (panel.requests?.news?.[u.id] || []).map((id) => panel.requests.items.find((r) => r.id === id)).filter((r) => r && !waitsFor(r, u));
const withSame = (s, title) => s && { ...s, same: s.kind !== 'playlist' && s.title && title ? norm(s.title).includes(norm(title)) || norm(title).includes(norm(s.title)) : null };

const norm = (s) => fold(s).replace(/[^\p{L}\p{N}]/gu, '');
const keyOf = (title, artist, link) => (link?.kind === 'playlist' ? link.url : `${norm(title)}|${norm(artist)}`);

export function requestsFetch({ path, method, body, url, u, db, done, json, err, empty, getTrack, allTracks }) {
  const s = db.panel.requests ||= seedRequests();
  if (!u) return err(401, 'Zaloguj się');
  const live = (id) => { const x = db.users.find((y) => y.id === +id); return x && !x.blocked ? x : null; };
  const votes = (r) => Object.keys(r.votes).filter(live).length;
  const visible = (r) => votes(r) || r.status !== 'new';
  const admin = u.role === 'admin', waits = (r) => waitsFor(r, u);
  const track = (id) => { const t = id && getTrack(id); return t ? { id: t.id, title: t.title, artist: t.artist, ...(admin ? { hidden: null, ...hiddenOf(t.id) } : {}) } : null; };
  /** Obsługa (administrator, pomocnik) zna prawdziwy stan, także gdy utwór jest jeszcze ukryty. */
  const out = (r, real = false) => ({ id: r.id, title: r.title, artist: r.artist, status: waits(r) && !real ? 'talks' : r.status, votes: votes(r), voted: u.id in r.votes, track: track(r.track), reply: waits(r) && !real ? null : r.reply, spotify: withSame(r.spotify, r.title) || null, created_at: r.created_at, updated_at: r.updated_at });
  const at = (m, x) => method === m && path === x;
  const p = url.searchParams;
  const same = (title, artist, link, but) => s.items.find((r) => r !== but && keyOf(r.title, r.artist, r.spotify) === keyOf(title, artist, link));
  const off = () => err(403, 'Zgłaszanie utworów jest wyłączone');

  if (at('GET', '/api/me/requests')) return json({ items: s.items.filter((r) => u.id in r.votes).sort((a, b) => b.id - a.id).map((r) => ({ ...out(r), note: r.votes[u.id], voted_at: r.created_at, news: !waits(r) && (s.news[u.id] || []).includes(r.id) })) });
  if (at('POST', '/api/me/requests/seen')) { s.news[u.id] = (s.news[u.id] || []).filter((id) => s.items.some((r) => r.id === id && waits(r))); return done(empty()); }
  if (at('GET', '/api/requests/matches')) {
    if (!s.on) return off();
    const words = fold(p.get('title') || '').split(/\s+/).filter(Boolean);
    const hit = (r) => words.length && words.filter((w) => fold(r.title).split(/\s+/).includes(w)).length / words.length >= 0.5;
    return json({ items: s.items.filter((r) => visible(r) && r.status !== 'rejected' && r.spotify?.kind !== 'playlist' && hit(r)).slice(0, 5).map((r) => out(r)) });
  }
  if (at('POST', '/api/requests/link')) {
    const x = spotifyOf(body.url);
    return s.links === false ? err(403, 'Linki do Spotify są wyłączone') : x.error ? err(422, x.error) : json(withSame(x, body.title));
  }
  if (at('POST', '/api/requests/batch')) {
    if (!s.on) return off();
    for (const x of body.items) if (!same(x.title, x.artist, null)) s.items.push({ id: db.nextId++ + 1000, title: x.title, artist: x.artist, status: 'new', track: null, reply: null, created_at: ago(0), updated_at: ago(0), votes: { [u.id]: null } });
    return done(json({ sent: body.items.length, known: 0, left: 0 }));
  }
  if (at('POST', '/api/requests')) {
    if (!s.on) return off();
    const link = body.spotify ? spotifyOf(body.spotify) : null;
    if (link?.error) return err(422, link.error);
    const whole = link?.kind === 'playlist';
    const title = whole ? link.title || 'Playlista ze Spotify' : String(body.title || '').trim(), artist = whole ? '' : String(body.artist || '').trim(), note = String(body.note || '').trim() || null;
    if (!title || title.length > 200) return err(422, 'Tytuł musi mieć od 1 do 200 znaków, bez znaków sterujących');
    let r = same(title, artist, link);
    const created = !r;
    if (r?.status === 'added' && track(r.track)) return err(409, 'Ten utwór jest już w katalogu');
    if (!r) { r = { id: db.nextId++ + 1000, title, artist, status: 'new', track: null, reply: null, created_at: ago(0), updated_at: ago(0), votes: {} }; s.items.push(r); }
    if (link && r.spotify?.state !== 'ok') r.spotify = link;
    r.votes[u.id] = note || r.votes[u.id] || null;
    return done(json({ ...out(r), created }, created ? 201 : 200));
  }
  const m = /^\/api\/requests\/(\d+)(?:\/(vote|merge))?$/.exec(path);
  const r = m && s.items.find((x) => x.id === +m[1]);
  if (m?.[2] === 'vote') {
    if (method === 'DELETE') { if (r) delete r.votes[u.id]; return done(empty()); }
    if (!s.on) return off();
    if (!r) return err(404, 'Nie znaleziono zgłoszenia');
    r.votes[u.id] ??= null;
    return done(empty());
  }

  // --- nagłośnienie: atrapa gra w pamięci, każdy utwór trwa 200 s ---
  const sp = db.panel.speaker ||= { cfg: null, on: false, note: null, again: true, order: [], start: 0, paused: null, filter: {} };
  if (path === '/api/settings/speaker') {
    if (!admin) return err(403, 'Tylko administrator');
    if (method === 'PUT') {
      if ((body.password ?? sp.cfg?.password) !== 'glosnik') return err(422, 'Odtwarzacz odrzucił login lub hasło'); // jedyne dobre hasło atrapy
      Object.assign(sp, { cfg: { url: body.url.replace(/\/+$/, ''), username: body.username, password: 'glosnik' }, on: false });
    } else if (method === 'DELETE') Object.assign(sp, { cfg: null, on: false });
    const answer = json({ url: sp.cfg?.url ?? null, username: sp.cfg?.username ?? null, has_password: !!sp.cfg });
    return method === 'GET' ? answer : done(answer);
  }
  if (!staff(db, u, 'requests')) return err(403, 'Tylko administrator');
  if (path === '/api/requests/speaker/status') {
    // Testy zmieniają stan przez sessionStorage; w podglądzie atrapy odtwarzacz zawsze działa.
    const x = sp.on && !sp.paused && s.items.find((y) => y.id === sp.order.at(-1)), state = sessionStorage.getItem('mock-speaker') || (x ? 'playing' : 'ready');
    const known = !['offline', 'refused'].includes(state);
    return json({ link: sp.cfg ? { state, name: known ? 'Biuro' : null, output: known ? 'Głośniki (tył serwera)' : null, song: x && known ? { title: x.spotify.title || x.title, artist: x.artist || 'Wykonawca ze Spotify' } : null, seen: state === 'refused' ? null : new Date(Date.now() - (state === 'offline' ? 3600e3 : 0)).toISOString() } : null });
  }
  if (path.startsWith('/api/requests/speaker')) {
    const f = sp.filter, all = s.items.filter((x) => visible(x) && x.spotify && (f.status ? x.status === f.status : ['new', 'talks'].includes(x.status)) && fold(`${x.title} ${x.artist}`).includes(fold(f.q || '')))
      .sort((a, b) => (f.sort === 'newest' ? 0 : votes(b) - votes(a)) || b.id - a.id);
    const go = (x) => {
      if (!x && sp.again && sp.order.length) { sp.order = []; [x] = all; }
      if (!x) { Object.assign(sp, { on: false, note: all.length ? 'To już wszystkie zgłoszenia ze Spotify.' : 'Żadne z tych zgłoszeń nie ma działającego linku do Spotify.' }); return; }
      sp.order = [...sp.order.filter((id) => id !== x.id), x.id]; sp.start = Date.now(); sp.paused = null;
    };
    const fresh = () => all.find((x) => !sp.order.includes(x.id)), act = path.split('/')[4];
    if (method === 'PUT') {
      if ('again' in body) sp.again = body.again;
      if (body.on === false) Object.assign(sp, { on: false, note: null });
      else if (body.on || body.id) {
        if (!sp.cfg) return err(409, 'Nagłośnienie nie jest połączone');
        if (!sp.on) sp.order = [];
        Object.assign(sp, { on: true, note: null });
        if (JSON.stringify(sp.filter) !== JSON.stringify({ q: body.q, status: body.status, sort: body.sort })) { sp.filter = { q: body.q, status: body.status, sort: body.sort }; return requestsFetch({ path, method, body, url, u, db, done, json, err, empty, getTrack, allTracks }); }
        go(body.id ? s.items.find((x) => x.id === body.id) : fresh());
      }
    } else if (sp.on && act === 'next') go(fresh());
    else if (sp.on && act === 'previous') { sp.order.pop(); go(all.find((x) => x.id === sp.order.at(-1))); }
    else if (sp.on && act === 'pause') sp.paused = Date.now();
    else if (sp.on && act === 'resume') { sp.start += Date.now() - sp.paused; sp.paused = null; }
    else if (sp.on && !sp.paused && Date.now() - sp.start > 200e3) go(fresh());
    const x = sp.on && s.items.find((y) => y.id === sp.order.at(-1));
    return done(json({ configured: !!sp.cfg, on: sp.on, state: sp.on ? (sp.paused ? 'paused' : 'playing') : null, elsewhere: false, error: null, note: sp.note, again: sp.again, songs: x && x.spotify.kind === 'playlist' ? { at: 1, total: 48 } : null, done: sp.order.length, total: Math.max(all.length, sp.order.length),
      request: x ? { id: x.id, title: x.title, artist: x.artist, votes: votes(x), kind: x.spotify.kind, url: x.spotify.url } : null, song: x ? { title: x.spotify.title || x.title, artist: x.artist || 'Wykonawca ze Spotify', position: ((sp.paused || Date.now()) - sp.start) / 1000, length: 200 } : null }));
  }
  if (at('GET', '/api/requests')) {
    const all = s.items.filter(visible), q = fold(p.get('q') || '').split(/\s+/).filter(Boolean), status = p.get('status');
    const found = all.filter((x) => (!status || x.status === status) && (!p.get('playable') || (x.spotify && (status || ['new', 'talks'].includes(x.status)))) && q.every((w) => fold(`${x.title} ${x.artist}`).includes(w)))
      .sort((a, b) => (p.get('sort') === 'newest' ? 0 : votes(b) - votes(a)) || b.id - a.id);
    const o = +(p.get('offset') || 0);
    return json({ total: found.length, counts: Object.fromEntries(STATUSES.map((x) => [x, all.filter((y) => y.status === x).length])),
      items: found.slice(o, o + +(p.get('limit') || 30)).map((x) => ({ ...out(x, true), waits: unseen(x),
        candidate: x.status === 'added' || x.spotify?.kind === 'playlist' ? null : track(allTracks().find((t) => norm(t.title) === norm(x.title))?.id),
        voters: Object.entries(x.votes).filter(([id]) => live(id)).map(([id, note]) => ({ name: live(id).name, note, at: x.created_at })).sort((a, b) => !a.note - !b.note) })) });
  }
  if (at('GET', '/api/requests/artists')) {
    const by = {};
    for (const x of s.items) if (x.artist && ['new', 'talks'].includes(x.status) && votes(x)) { const a = by[norm(x.artist)] ||= { artist: x.artist, who: new Set(), requests: 0 }; a.requests++; Object.keys(x.votes).filter(live).forEach((id) => a.who.add(id)); }
    return json({ items: Object.values(by).map((a) => ({ artist: a.artist, people: a.who.size, requests: a.requests })).sort((a, b) => b.people - a.people || b.requests - a.requests).slice(0, +(p.get('limit') || 10)) });
  }
  if (method === 'DELETE' && m) { if (r) logStaff(db, u, 'request_deleted', r.artist ? `${r.artist} – ${r.title}` : r.title); s.items = s.items.filter((x) => x !== r); return done(empty()); }
  if (!r) return err(404, 'Nie znaleziono zgłoszenia');
  if (m[2] === 'merge') {
    const to = s.items.find((x) => x.id === body.into && x !== r);
    if (!to) return err(404, 'Nie znaleziono zgłoszenia');
    for (const [id, note] of Object.entries(r.votes)) to.votes[id] = to.votes[id] || note;
    if (r.spotify?.kind !== 'playlist') to.spotify ||= r.spotify;
    s.items = s.items.filter((x) => x !== r);
    return done(empty());
  }
  if (method === 'PATCH') {
    const { track_id, spotify, ...rest } = body, link = spotify ? spotifyOf(spotify) : null;
    if (link?.error) return err(422, link.error);
    if (same(body.title ?? r.title, body.artist ?? r.artist, spotify === undefined ? r.spotify : link, r)) return err(409, 'Takie zgłoszenie już jest. Połącz oba zamiast zmieniać nazwę.');
    if (spotify !== undefined) r.spotify = link;
    const was = JSON.stringify([r.status, r.track, r.reply]);
    Object.assign(r, rest, { updated_at: ago(0) });
    if (track_id !== undefined) r.track = track_id;
    if (r.status !== 'added') r.track = null;
    r.reply ||= null;
    if (JSON.stringify([r.status, r.track, r.reply]) !== was) for (const id of Object.keys(r.votes)) if (+id !== u.id) s.news[id] = [...new Set([...(s.news[id] || []), r.id])];
    return done(empty());
  }
  return null;
}
