// Atrapa kont, ulubionych i list (docs/KONTA.md). Woła ją mock.js, więc działa tylko z ?mock=1. Stan trwa w obrębie karty.
// Konta: admin@example.com / admin (administrator), ola@example.com / haslo-ola
//   &setup=1 → świeża instalacja bez kont     &claim=1 → stara instalacja: samo hasło administratora „admin”

//   &users=60 → tyle dodatkowych kont do panelu użytkowników
//   &stage=1 → serwer bez etapów 2–4    &stage=2 → bez etapów 3 i 4
import { filesFeatures } from './files-mock.js';
import { smartOrder } from './smart-order-mock.js';
import { CONSENT_PATHS, allAccepted, consentsFetch, dueConsents, storeConsents, wantedConsents } from './pages-mock.js';
import { serverAlert } from './status-mock.js';
import { inboxBadge, inboxFeatures } from './inbox-mock.js';
import { newsOf, seedPanel, panelFetch, libraryExtras, ratingOf, logTo, PANEL_FEATURES, PANEL_PATHS } from './panel-mock.js';
import { joiningFetch, joiningFeatures, myRequest } from './joining-mock.js';
import { endingFetch } from './ending-mock.js';
import { duetOf, duetsFetch } from './duets-mock.js';
import { trackLinksFetch } from './track-links-mock.js';
import { journalFetch, sharingFetch } from './journal-mock.js';
import { missingFetch, missingFeatures } from './missing-mock.js';
import { reportsFetch, reportFeatures } from './reports-mock.js';
import { usersFetch, manyUsers, fullAccess } from './users-mock.js';
import { deskOf, helpersFetch, isHelper } from './helpers-mock.js';
import { noticesFetch } from './notices-mock.js';
import { versionRights } from './demo-mock.js';
import { prefsLook, prefsOptions } from './prefs-mock.js';
import { trackSections } from './home-mock.js';
import { stageFetch, stageFields } from './stage-mock.js';
import { liveFetch, liveEntries, liveOptions, liveRefusal, LIVE_PATHS } from './live-mock.js';
import { deleteToTrash, trashFetch, trashOn, TRASH_PATHS } from './list-trash-mock.js';
import { watchesFetch, watchCount, watchLibrary, watchOptions, WATCH_PATHS } from './watches-mock.js';
import { fold } from './util.js';
import { ARRANGE_PATHS, arrangementsFetch } from './arrange-mock.js';
import { LOOP_PATHS, loopsFetch } from './loops-mock.js';
import { myVoice } from './voice-mock.js';
import { previewFetch, previewOut, shownAs } from './preview-mock.js';

const qs = new URLSearchParams(location.search);
const STAGE = Number(qs.get('stage') || 4);
const KEY = 'melodex-mock-accounts';
const now = () => new Date().toISOString();
const DAY = 86400e3;
const ago = (days) => new Date(Date.now() - days * DAY).toISOString();

function seed() {
  const fresh = qs.get('setup') === '1', claim = qs.get('claim') === '1';
  const db = { nextId: 100, me: null, registration: true, fails: [], users: [], favorites: {}, lists: [], tokens: {}, claimPassword: claim ? 'admin' : null, panel: seedPanel() };
  if (fresh || claim) return db;
  db.users = [
    { id: 1, email: 'admin@example.com', name: 'Anna', role: 'admin', can_download: true, password: 'admin', blocked: false, created_at: ago(90), last_active: ago(0) },
    { id: 2, email: 'ola@example.com', name: 'Ola', role: 'user', can_download: false, password: 'haslo-ola', blocked: false, created_at: ago(20), last_active: ago(1) },
    { id: 3, email: 'marek@example.com', name: 'Marek Zieliński', role: 'user', can_download: true, password: 'haslo-marek', blocked: true, created_at: ago(5), last_active: ago(4) },
    ...manyUsers(Number(qs.get('users') || 0)),
  ];
  const item = (item_id, track_id, saved = {}) => ({ item_id, track_id, added_by: 2, added_at: ago(3), ...saved });
  db.favorites = { 2: [item(1, 3), item(2, 8), item(3, 12)] };
  db.lists = [
    { id: 10, owner: 2, name: 'Na imprezę', description: 'Szybkie kawałki na sobotę.', updated_at: ago(1), items: [item(11, 1), item(12, 5), item(13, 9), item(14, 14), item(15, 999999, { title: 'Stare nagranie', artist: 'Nieznany zespół' })] },
    { id: 11, owner: 2, name: 'Do śpiewania', description: '', updated_at: ago(8), items: [] },
    { id: 12, owner: 1, name: 'Klasyka parkietu', description: 'Same pewniaki.', updated_at: ago(2), visibility: 'public', share: 'mock-public', items: [2, 4, 6, 7].map((t, i) => item(20 + i, t, { added_by: 1 })) },
    { id: 13, owner: 1, name: 'Wspólna składanka', description: '', updated_at: ago(4), invite: 'mock-invite', items: [item(30, 8, { added_by: 1 }), item(31, 10, { added_by: 1 })] },
  ];
  return db;
}

let db = JSON.parse(sessionStorage.getItem(KEY) || 'null') || seed();
const save = () => sessionStorage.setItem(KEY, JSON.stringify(db));
const real = () => db.users.find((u) => u.id === db.me && !u.blocked) || null;
const me = () => shownAs(db, real());
/** Podgląd jako klient; mock.js pyta o to przed wszystkim innym. */
export const previewed = (o) => previewFetch({ ...o, db, real: real(), save });
export const isAdmin = () => me()?.role === 'admin';
export const adminPassword = () => (isAdmin() ? me().password : null);
export const signedIn = () => !!me();
export const userId = () => me()?.id ?? null;
/** Dla atrap w innych plikach: stan, zalogowana osoba i zapis. */
export const mockState = () => ({ db, me: me(), save, full: me() && fullAccess(me()) });
export const myGroup = () => me()?.group_id || null;
export const canDownload = () => !!me() && fullAccess(me());
const limitName = (l) => `${l.count} na ${l.period === 'day' ? 'dzień' : 'miesiąc'}`;
const quotaOf = (u) => {
  if (!u || u.role === 'admin' || !u.download_limit) return null;
  const d = new Date(), next = u.download_limit.period === 'day' ? new Date(d.getFullYear(), d.getMonth(), d.getDate() + 1) : new Date(d.getFullYear(), d.getMonth() + 1, 1);
  const used = (db.downloaded?.[u.id] || []).length;
  return { ...u.download_limit, used, left: Math.max(0, u.download_limit.count - used), resets_at: next.toISOString() };
};
/** Zalicza pobrania do limitu; zwraca powód odmowy albo null. `check` tylko sprawdza. */
export function takeDownloads(items, check = false) {
  const q = quotaOf(me());
  if (!q) return null;
  const had = ((db.downloaded ||= {})[db.me] ||= []), fresh = [...new Set(items)].filter((i) => !had.includes(i));
  if (fresh.length > q.left) return q.left ? `Za dużo utworów naraz: ${fresh.length}, a w limicie zostało ${q.left} (${limitName(q)}).` : `Limit pobrań jest wyczerpany (${limitName(q)}).`;
  if (!check) { had.push(...fresh); save(); }
  return null;
}

export const trackRating = (id) => (STAGE < 4 ? null : ratingOf(db, id));
export const logUse = (kind, track) => { logTo(db, me(), kind, track); save(); };
export const switches = { duet: true, demo: true, pitch: true, bpm: true, content: true, tempo: true, metronome: true, mixer: true, karaoke: false, mixdown: true, stage: true, stage_text: false, clean: true, cleanmix: true, clean_smooth: false, matching: true, voice: true, labels: true, tv: true, loops: true, paste: true, gapless: true, arrange: true, smart_order: true, retempo: true, instruments: new URLSearchParams(location.search).has('instr') };
const LISTENER = ['tempo', 'metronome', 'mixer', 'karaoke', 'mixdown', 'stage', 'stage_text', 'clean', 'cleanmix', 'matching', 'voice', 'labels', 'tv', 'loops', 'paste', 'gapless', 'arrange', 'smart_order', 'retempo', 'duet']; // administrator ma je zawsze, reszta z pełnym dostępem według przełącznika
export const offered = (f) => (f !== 'voice' || switches.pitch) && (f !== 'loops' || (signedIn() && (switches.tempo || isAdmin()))) && (f !== 'retempo' || switches.tempo || isAdmin()) && (f !== 'smart_order' || switches.pitch || switches.bpm) && (!['tv', 'duet'].includes(f) || switches.karaoke || isAdmin()) && (isAdmin() || ((['clean', 'matching', 'voice', 'labels', 'gapless'].includes(f) || (['stage', 'paste', 'smart_order'].includes(f) ? signedIn() : canDownload())) && switches[f]));
const features = () => (STAGE === 1 ? undefined : ['list-order', 'list-share', 'list-import', 'navidrome', ...(STAGE < 4 ? [] : [...PANEL_FEATURES, ...(me() && db.dataExport !== false ? ['my-data'] : []), ...(db.linkPreview === false ? [] : ['link_preview']), ...(Object.values(prefsOptions()).some(Boolean) ? ['prefs'] : []), ...inboxFeatures(), ...(liveOptions(db).on ? ['live-lists'] : []), ...(trashOn(db) ? ['list_trash'] : []), ...(watchOptions(db).on ? ['watches'] : []), ...(db.panel.commentsOn ? ['comments'] : []), ...(db.panel.requests?.on ? ['requests', ...(db.panel.requests.links === false ? [] : ['request-links'])] : [])]), ...Object.keys(switches).filter((k) => (k === 'instruments' ? switches[k] && canDownload() : LISTENER.includes(k) ? offered(k) && (k !== 'clean' || signedIn() || trackSections().includes('clean')) : switches[k] || (k === 'content' && isAdmin()))), ...(me() && STAGE === 4 ? [...versionRights(canDownload(), switches), ...joiningFeatures(db, me()), ...(me().role !== 'admin' && db.support?.on !== false ? ['support'] : [])] : []), ...(STAGE === 4 ? [...filesFeatures(isAdmin()), ...missingFeatures(db, isAdmin()), ...reportFeatures(db, me())] : [])]);

const pubUser = (u) => ({ id: u.id, name: u.name, email: u.email, role: u.role, helper: isHelper(u), can_download: fullAccess(u), access_until: u.role === 'admin' ? null : u.access_until || null, download_limit: u.role === 'admin' ? null : u.download_limit || null, avatar_url: db.panel.avatars[u.id] || null, created_at: u.created_at, clean: !!u.clean, clean_kinds: (u.clean && u.clean_kinds) || ['vulgar', 'sex', 'violence', 'drugs', 'alcohol', 'hate', 'selfharm'] });

/** Zwraca Response albo null, gdy ścieżka nie dotyczy kont. `tools`: {json, err, empty, getTrack(id), unseen(id)} z mock.js. */
export function accountsFetch(url, method, body, { json, err, empty, getTrack, unseen, allTracks, keyOf, textOf, find, categoryName }) {
  const path = url.pathname.slice(url.pathname.indexOf('/api/'));
  if (!/^\/api\/(auth|me|lists|shared|invites|users|settings\/accounts|settings\/notices|settings\/groups|settings\/helpers|settings\/joining|settings\/ending|settings\/sharing|settings\/track-links|settings\/journal|full|settings\/missing|settings\/reports|tracks\/\d+\/reports|search\/missing)(\/|$)/.test(path) && !PANEL_PATHS.test(path) && !LIVE_PATHS.test(path) && !TRASH_PATHS.test(path) && !WATCH_PATHS.test(path)) return null;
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
    const u = { id: db.nextId++, email: d.email.trim().toLowerCase(), name: d.name.trim(), role, can_download: !!db.newAccess?.can_download, access_until: null, download_limit: db.newAccess?.download_limit || null, password: d.password, blocked: false, created_at: now(), last_active: now() };
    db.users.push(u);
    db.me = u.id;
    return u;
  };
  const limited = () => (db.fails = db.fails.filter((t) => Date.now() - t < 60e3)).length >= 5;

  // ---------- logowanie i rejestracja ----------
  const setup = db.claimPassword ? 'claim' : db.users.length ? null : 'new';
  if (at('GET', '/api/auth/me')) return json({ user: me() && pubUser(me()), ...(me() ? { quota: quotaOf(me()), group: (db.groups || []).find((g) => g.id === me().group_id && g.visible)?.name || null, access_request: myRequest(db, me(), fullAccess) } : {}), ...(me() && STAGE === 4 ? { news: { ...newsOf(db, me(), allTracks), watched: watchCount(db, me().id) }, prefs: prefsLook(), ...inboxBadge(allTracks) } : {}), ...(real()?.role === 'admin' && db.preview ? { preview: previewOut(db) } : {}), ...(me() && me().role !== 'admin' && !db.preview && dueConsents(me().id).length ? { consents_due: dueConsents(me().id) } : {}), ...(isAdmin() ? { server_alert: serverAlert } : {}), ...(deskOf(db, me(), fullAccess) ? { desk: deskOf(db, me(), fullAccess) } : {}), setup, registration: db.registration && !setup, mail: !!db.panel.mail?.enabled, features: features(), access: canDownload() ? 'full' : 'demo' });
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
    if (!allAccepted(wantedConsents(), body.accepted)) return err(422, 'Aby założyć konto, zaakceptuj wymagane dokumenty');
    const made = create(body, 'user');
    storeConsents(made.id, body.accepted);
    return done(json(pubUser(made), 201));
  }
  if (at('POST', '/api/auth/login')) {
    if (limited()) return err(429, 'Za dużo nieudanych prób. Spróbuj za minutę.');
    const u = byEmail(body.email);
    if (!u || u.password !== body.password) { db.fails.push(Date.now()); return done(err(401, 'Nieprawidłowy e-mail lub hasło')); }
    if (u.blocked) return err(403, 'To konto jest zablokowane');
    db.fails = [];
    db.me = u.id;
    u.last_active = now();
    return done(json(pubUser(u)));
  }
  if (at('POST', '/api/auth/logout')) { db.me = db.preview = null; return done(empty()); }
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

  const u = me();
  if (at('GET', '/api/me/export')) return !u ? err(401, 'Zaloguj się') : db.dataExport === false ? err(403, 'Pobieranie danych jest wyłączone. Napisz do obsługi sklepu.') : new Response(new Blob([JSON.stringify({ konto: pubUser(u) })]), { headers: { 'Content-Type': 'application/zip' } });
  if (CONSENT_PATHS.test(path)) return consentsFetch({ path, method, body, u, json, err });
  if (WATCH_PATHS.test(path)) return watchesFetch({ path, method, body, url, u, db, done, json, err, empty, categoryName });
  const forJoining = joiningFetch({ path, method, body, url, u, db, done, json, err, empty, full: fullAccess });
  if (forJoining) return forJoining;
  const forNew = endingFetch({ path, method, body, url, u, db, done, json, err }) || missingFetch({ path, method, body, url, u, db, done, json, err, empty, find }) || reportsFetch({ path, method, body, url, u, db, done, json, err, empty, getTrack });
  if (forNew) return forNew;
  const forCare = duetsFetch({ path, method, body, u, db, done, json, err, empty, can: canDownload() && offered('duet') }) || trackLinksFetch({ path, method, body, url, u, db, done, json, err, empty, getTrack })
    || sharingFetch({ path, method, body, u, db, done, json, err, empty }) || journalFetch({ path, method, body, url, u, db, done, json, err });
  if (forCare) return forCare;
  const forPanel = panelFetch({ path, method, body, url, u, db, done, json, err, empty, getTrack, allTracks, pubUser, limited });
  if (forPanel) return forPanel;
  const userRef = (id) => { const x = db.users.find((y) => y.id === id); return x ? { id: x.id, name: x.name } : null; };
  const roleIn = (l) => (l.owner === u?.id ? 'owner' : u && l.members?.includes(u.id) ? 'editor' : 'viewer');
  const outItem = (i) => {
    const track = getTrack(i.track_id);
    return { item_id: i.item_id, track, title: track?.title ?? i.title, artist: track?.artist ?? i.artist, added_by: userRef(i.added_by), added_at: i.added_at };
  };
  const entries = (l) => (l.rule ? liveEntries(l.rule, find) : l.items).filter((i) => !unseen(i.track_id));
  const away = (items) => (items || []).filter((i) => unseen(i.track_id)).length;
  const summary = (l) => {
    const items = entries(l), tracks = items.map((i) => getTrack(i.track_id)).filter(Boolean);
    return {
      id: l.id, name: l.name, description: l.description, visibility: l.visibility || 'private', role: roleIn(l), owner: userRef(l.owner),
      track_count: items.length, total_duration: tracks.reduce((s, t) => s + (t.duration || 0), 0),
      cover_track_ids: tracks.filter((t) => t.has_cover).slice(0, 4).map((t) => t.id), updated_at: l.updated_at,
      ...(l.rule && { live: true, ...(roleIn(l) === 'owner' && { rule: { ...l.rule, category_name: l.rule.category && categoryName(l.rule.category) } }) }),
    };
  };

  // ---------- listy udostępnione: także dla gościa ----------
  if (at('GET', '/api/shared')) {
    const q = (url.searchParams.get('q') || '').trim().toLowerCase(), off = +url.searchParams.get('offset') || 0, limit = +url.searchParams.get('limit') || 24;
    const found = db.lists.filter((l) => l.visibility === 'public' && `${l.name} ${userRef(l.owner)?.name}`.toLowerCase().includes(q)).sort((a, b) => b.updated_at.localeCompare(a.updated_at));
    return json({ total: found.length, items: found.slice(off, off + limit).map((l) => ({ ...summary(l), share_token: l.share })) });
  }
  if ((m = match('GET', /^\/api\/shared\/([\w-]+)$/))) {
    const l = db.lists.find((x) => x.share === m[1] && (x.visibility || 'private') !== 'private');
    return l ? json({ ...summary(l), items: entries(l).map((i) => ({ ...outItem(i), added_by: null })) }) : err(404, 'Nie znaleziono listy');
  }
  if ((m = /^\/api\/invites\/([\w-]+)$/.exec(path))) {
    const l = db.lists.find((x) => x.invite === m[1]);
    if (!l) return err(404, 'Nie znaleziono zaproszenia');
    if (method === 'GET') return json({ list: { name: l.name, owner: userRef(l.owner) } });
    if (!u) return err(401, 'Zaloguj się');
    if (roleIn(l) === 'viewer') (l.members ||= []).push(u.id);
    return done(json(summary(l)));
  }

  // ---------- od tego miejsca potrzebna jest sesja ----------
  if (!u) return err(401, 'Zaloguj się');
  if (at('PUT', '/api/auth/password')) {
    if (body.current_password !== u.password) return err(403, 'Nieprawidłowe obecne hasło');
    if ([...body.new_password].length < 6) return err(422, 'Hasło musi mieć co najmniej 6 znaków');
    u.password = body.new_password;
    return done(empty());
  }

  const fav = db.favorites[u.id] ||= [];
  const mine = () => db.lists.filter((l) => roleIn(l) !== 'viewer').sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  const newItem = (track_id) => ({ item_id: db.nextId++, track_id, added_by: u.id, added_at: now() });

  if (at('GET', '/api/me/library')) return json({ favorites: fav.filter((i) => getTrack(i.track_id)).map((i) => i.track_id), lists: mine().map(summary), ...(STAGE < 4 ? {} : { ...libraryExtras(db, u), watches: watchLibrary(db, u.id), voice: db.voices?.[u.id] || null }) });
  if (path === '/api/me/voice') return done(myVoice({ method, body, voices: db.voices ||= {}, user: u.id, allowed: offered('voice'), json, err, empty }));
  if (ARRANGE_PATHS.test(path)) return done(arrangementsFetch({ path, method, body, all: db.arrangements ||= [], user: u.id, allowed: offered('arrange'), getTrack, newId: () => db.nextId++, json, err, empty }));
  if (LOOP_PATHS.test(path)) return done(loopsFetch({ path, method, body, all: db.loops ||= [], user: u.id, allowed: offered('loops'), getTrack, newId: () => db.nextId++, json, err, empty }));
  if (at('GET', '/api/me/favorites')) return json({ items: fav.filter((i) => !unseen(i.track_id)).map(outItem), unavailable: away(fav) });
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
  if (LIVE_PATHS.test(path)) return liveFetch({ path, method, body, u, db, done, json, err, find, categoryName, describe: outItem, summary, badList, now });
  if (TRASH_PATHS.test(path)) return trashFetch({ path, method, body, u, db, done, json, err, empty, summary });
  if ((m = /^\/api\/lists\/(\d+)\//.exec(path))) {
    const l = mine().find((x) => x.id === +m[1]), why = l && liveRefusal(l, path, method);
    if (why) return err(409, why);
  }
  if (at('GET', '/api/lists')) return json({ items: mine().map(summary) });
  if (at('POST', '/api/lists')) {
    const e = badList({ name: '', ...body });
    if (e) return err(422, e);
    const l = { id: db.nextId++, owner: u.id, name: body.name.trim(), description: (body.description || '').trim(), updated_at: now(), items: [] };
    db.lists.push(l);
    return done(json(summary(l), 201));
  }
  if (at('POST', '/api/lists/paste')) {
    if (!offered('paste')) return err(404, 'Układanie listy ze spisu jest wyłączone');
    const all = Array.from({ length: 200 }, (_, i) => getTrack(i + 1)).filter(Boolean), out = (t) => ({ id: t.id, title: t.title, artist: t.artist, duration: t.duration });
    return json({ items: body.lines.map((line) => { // prawdziwe reguły są w backend/melodex/paste.py; atrapa zna tylko tyle, ile pokazuje strona
      const text = line.replace(/^\s*\d+[.)]\s*/, '').trim(), words = fold(text).split(/[^\p{L}\d]+/u).filter(Boolean);
      const rest = (t) => fold(`${t.artist} ${t.title}`).split(/[^\p{L}\d]+/u).filter(Boolean);
      const hits = words.length ? all.filter((t) => words.every((w) => rest(t).includes(w))).slice(0, 6) : [];
      const [artist, title] = text.includes(' – ') ? text.split(' – ') : [null, text];
      return { text, artist, title, choice: hits.length === 1 ? hits[0].id : null, tracks: hits.map(out) };
    }).filter((x) => x.text && !x.text.endsWith(':')) });
  }
  if (at('POST', '/api/lists/match')) {
    const norm = (s) => String(s || '').toLowerCase().trim();
    const all = Array.from({ length: 200 }, (_, i) => getTrack(i + 1)).filter(Boolean);
    return json({ track_ids: body.entries.map((e) => all.find((t) => norm(t.title) === norm(e.title) && (!e.artist || norm(t.artist) === norm(e.artist)))?.id ?? null) });
  }
  if ((m = /^\/api\/lists\/(\w+)\/(order|smart-order|membership|share)(?:\/(link|invite|members\/(\d+)))?$/.exec(path))) {
    const l = mine().find((x) => String(x.id) === m[1]);
    if (!l) return err(404, 'Nie znaleziono listy');
    if (m[2] === 'smart-order') {
      if (!offered('smart_order')) return err(404, 'Układanie kolejności listy jest wyłączone');
      return json(smartOrder(l.items.map((i) => {
        const t = getTrack(i.track_id), k = t && switches.pitch ? keyOf(t.id) : null; // pierwsze pytanie zleca rozpoznanie, następne zna wynik
        return { item_id: i.item_id, key: k?.key || null, waiting: k?.status === 'processing', bpm: t?.bpm?.value ?? null, sure: t?.bpm?.sure !== false };
      }), body));
    }
    if (m[2] === 'order') {
      const by = new Map(l.items.map((i) => [i.item_id, i]));
      if (body.item_ids.length !== by.size || body.item_ids.some((id) => !by.has(id))) return err(409, 'Lista zmieniła się w międzyczasie');
      l.items = body.item_ids.map((id) => by.get(id));
      l.updated_at = now();
      return done(empty());
    }
    if (m[2] === 'membership') { l.members = (l.members || []).filter((id) => id !== u.id); return done(empty()); }
    if (l.owner !== u.id) return err(403, 'Tylko właściciel może udostępniać listę');
    if (method === 'PATCH') {
      l.visibility = body.visibility;
      if (l.visibility !== 'private') l.share ||= `mock-s${db.nextId++}`;
    } else if (m[3] === 'link') l.share = `mock-s${db.nextId++}`;
    else if (m[3] === 'invite') l.invite = method === 'DELETE' ? null : `mock-i${db.nextId++}`;
    else if (m[4]) l.members = (l.members || []).filter((id) => id !== +m[4]);
    return done(json({ visibility: l.visibility || 'private', share_token: l.share || null, invite_token: l.invite || null, members: (l.members || []).map(userRef).filter(Boolean) }));
  }
  const forStage = stageFetch({ path, method, body, url, u, db, mine, done, json, err, outItem, offered, keyOf, textOf });
  if (forStage) return forStage;
  if ((m = /^\/api\/lists\/(\w+)(\/items)?$/.exec(path))) {
    const l = mine().find((x) => String(x.id) === m[1]);
    if (!l) return err(404, 'Nie znaleziono listy');
    if (!m[2]) {
      if (method !== 'GET' && l.owner !== u.id) return err(403, 'Tylko właściciel może to zrobić');
      if (method === 'GET') return json({ ...summary(l), share_token: l.visibility === 'public' ? l.share : null, items: entries(l).map((i) => ({ ...outItem(i), ...stageFields(i) })), unavailable: away(l.items) });
      if (method === 'DELETE') return deleteToTrash(l, { url, db, done, json, err, now, summary });
      if (method === 'PATCH') {
        const e = badList(body);
        if (e) return err(422, e);
        for (const k of ['name', 'description']) if (k in body) l[k] = body[k].trim();
        l.updated_at = now();
        return done(json(summary(l)));
      }
    } else if (method === 'POST') {
      const fresh = [...new Set(body.track_ids)].filter((id) => getTrack(id) && !l.items.some((i) => i.track_id === id));
      l.items.push(...fresh.map((id) => ({ ...newItem(id), ...stageFields(body.stage?.find((s) => s.track_id === id)) })));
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
  if (path === '/api/settings/helpers') return helpersFetch({ method, body, db, done, json });
  if (path === '/api/settings/accounts') {
    if (method === 'PUT') {
      if ('registration' in body) db.registration = !!body.registration;
      if ('new_access' in body) db.newAccess = body.new_access;
      if ('requests' in body) db.panel.requests.on = !!body.requests;
      if ('request_links' in body) db.panel.requests.links = !!body.request_links;
      if ('data_export' in body) db.dataExport = !!body.data_export;
      if ('comments' in body) db.panel.commentsOn = !!body.comments;
      save();
    }
    return json({ registration: db.registration, comments: db.panel.commentsOn, requests: db.panel.requests.on, request_links: db.panel.requests.links !== false, data_export: db.dataExport !== false, new_access: { can_download: false, days: null, download_limit: null, group_id: null, ...db.newAccess } });
  }
  return noticesFetch({ path, method, body, db, done, json, err }) || usersFetch({ path, method, body, url, u, db, done, json, err, empty, pubUser, quotaOf }) || err(404, 'Nie znaleziono');
}

/** Podział na głosy tej osoby: `{duet}` do odpowiedzi z tekstem karaoke albo nic. */
export const myDuet = (trackId) => duetOf(db, offered('duet') && me(), trackId);
