// Atrapa backendu — ładowana przez api.js WYŁĄCZNIE, gdy adres strony zawiera ?mock=1.
// Zwraca prawdziwe obiekty Response zgodne z docs/API.md, więc UI wykonuje te same ścieżki kodu.
// Konta w trybie mock: patrz accounts-mock.js
//
// Dodatkowe przełączniki QA (wymagają ?mock=1):
//   &empty=1           → biblioteka z 0 utworów (pusty stan)
//   &fail=stats,tracks → endpointy, których ścieżka zawiera któreś słowo, zwracają HTTP 500
//   &todo=none | all   → pulpit bez spraw albo ze wszystkimi rodzajami naraz
//   &steps=1           → „Pierwsze kroki” na Pulpicie, jak w nowym sklepie
//   &server=problems → problemy w „Stanie serwera” i znacznik w menu; &server=empty → brak danych
//   &slow=1            → ~1,2 s opóźnienia przy każdym wywołaniu (stany ładowania)
//   &queue=many        → stan kolejki separacji, lista w queue-mock.js
//   &stems=old         → kontener separacji: old | offline | not_installed (stems-mock.js)
//   &uploads=on        → włączone wgrywanie utworów; nazwy plików i ich wyniki w uploads-mock.js

import { tokenize } from './query.js';
import { fold } from './util.js';

import { accountsFetch, myDuet, switches, offered, isAdmin, canDownload, signedIn, adminPassword, trackRating, logUse, takeDownloads, previewed } from './accounts-mock.js';
import { serverStatus } from './status-mock.js';
import { versionsFetch, stemsState } from './demo-mock.js';
import { instrumentsFetch } from './instruments-mock.js';
import { STEMS_WORKER, choiceName, stemsChoices, stemsFetch, stemsStatus } from './stems-mock.js';
import { dashboard } from './dashboard-mock.js';
import { firstStepsFetch } from './first-steps-mock.js';
import { linkPreviewFetch } from './link-preview-mock.js';
import { queueFetch } from './queue-mock.js';
import { backupFetch } from './backup-mock.js';
import { brandFetch, BRAND_PATHS } from './brand-mock.js';
import { homeFetch, trackSections } from './home-mock.js';
import { inboxFetch, INBOX_PATHS } from './inbox-mock.js';
import { messagesFetch, MESSAGES_PATHS } from './messages-mock.js';
import { packsFetch, PACKS_PATHS } from './packs-mock.js';
import { pagesFetch, PAGES_PATHS } from './pages-mock.js';
import { prefsFetch, PREFS_PATHS } from './prefs-mock.js';
import { trendsFetch } from './trends-mock.js';
import { initEdits, editsFetch } from './edits-mock.js';
import { isUnseen, hiddenOf, visibilityFetch } from './visibility-mock.js';
import { noSimilar } from './panel-mock.js';
import { initWatches } from './watches-mock.js';
import { contentFetch, contentOf, contentWhere, CONTENT_HINT } from './content-mock.js';
import { cleanFetch, cleanDemo, cleanLabel, cleanMix, reviewFetch } from './clean-mock.js';
import { bpmFetch, beatsOf, bpmOf, bpmWhere, BPM_HINT } from './bpm-mock.js';
import { filesFetch, trashed } from './files-mock.js';
import { filenamesFetch, filenamesStop } from './filenames-mock.js';
import { mergedCopies, mergesFetch, qualityFetch } from './quality-mock.js';
import { soundFetch } from './sound-mock.js';
import { tvFetch } from './tv-mock.js';
import { labelsFetch, labelsOf, labelRule, labelWhere, labelCategories } from './labels-mock.js';
import { artistMergesFetch } from './artist-merges-mock.js';
import { tidyFetch } from './tidy-mock.js';
import { retimedFetch } from './smart-order-mock.js';
import { arrangedFetch } from './arrange-mock.js';
import { genresFetch } from './genres-mock.js';
import { gapsFetch } from './gaps-mock.js';
import { albumsFetch } from './albums-mock.js';
import { matchesOf } from './matching-mock.js';
import { trackVoice } from './voice-mock.js';
import { keyName } from './views/pitch.js';
import { uploadsFetch, uploadsFolder, UPLOADS_OWN, UPLOADS_PATHS } from './uploads-mock.js';

const qs = new URLSearchParams(location.search);
const EMPTY = qs.get('empty') === '1';
const FAIL = (qs.get('fail') || '').split(',').map((x) => x.trim()).filter(Boolean);
const SLOW = qs.get('slow') === '1';

// ---------- deterministic PRNG ----------
function mulberry32(a) {
  return function rnd() {
    a |= 0; a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const rnd = mulberry32(20261224);
const pick = (arr) => arr[Math.floor(rnd() * arr.length)];

// ---------- fixtures ----------
const CATALOGUE = [
  ['Dawid Podsiadło', ['Małomiasteczkowy', 'Nie ma fal', 'Trofea', 'Let You Down']],
  ['Sanah', ['Szampan', 'Melodia', 'Ten Stan', 'Ostatnia nadzieja']],
  ['Kwiat Jabłoni', ['Dziś późno pójdę spać', 'Mogło być nic', 'Wodymidaj']],
  ['Taco Hemingway', ['Następna stacja', 'Polskie Tango', 'Szlugi i kalafiory']],
  ['Myslovitz', ['Długość dźwięku samotności', 'Chciałbym umrzeć z miłości']],
  ['Lady Pank', ['Mniej niż zero', 'Zawsze tam, gdzie ty', 'Kryzysowa narzeczona']],
  ['Brodka', ['Granda', 'Varsovie']],
  ['Ralph Kamiński', ['Kosmiczne energie', 'Wszystkiego najlepszego']],
  ['Basshunter', ['Boten Anna', 'Now You\u2019re Gone', 'All I Ever Wanted', 'DotA']],
  ['ItaloBrothers', ['Stamp On The Ground', 'Summer Air', 'My Life Is A Party', 'Love Is War', 'Radio Hello']],
  ['Daft Punk', ['One More Time', 'Harder, Better, Faster, Stronger', 'Get Lucky', 'Instant Crush']],
  ['Dua Lipa', ['Levitating', 'Don\u2019t Start Now', 'New Rules']],
  ['Avicii', ['Levels', 'Wake Me Up', 'Hey Brother', 'The Nights']],
  ['Imagine Dragons', ['Radioactive', 'Believer', 'Demons']],
  ['Coldplay', ['Viva La Vida', 'Yellow', 'Clocks']],
  ['Röyksopp', ['Eple', 'What Else Is There?']],
  ['Nieznany wykonawca', ['Nagranie 01', 'Utwór bez tagów']],
  ['Test <b>&amp; "Escaping"</b>', ['<img src=x onerror=alert(1)> Tytuł z <script>']],
];
const GENRES = ['Pop', 'Dance', 'Rock', 'Hip-Hop', 'Elektronika', 'Alternatywa', null];
const BITRATES = [128, 192, 256, 320, 320, 320, null];
const FORMATS = ['mp3', 'mp3', 'mp3', 'mp3', 'flac', 'm4a', 'ogg'];

function coverDataUrl(seed) {
  const r = mulberry32(seed);
  const h1 = Math.floor(r() * 360), h2 = (h1 + 60 + Math.floor(r() * 120)) % 360;
  const circles = Array.from({ length: 5 }, (_, i) =>
    `<circle cx="${(r() * 300).toFixed(0)}" cy="${(r() * 300).toFixed(0)}" r="${(40 + r() * 110).toFixed(0)}" fill="hsl(${(h1 + i * 37) % 360} 70% ${40 + i * 6}%)" opacity="0.55"/>`).join('');
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300" viewBox="0 0 300 300"><rect width="300" height="300" fill="hsl(${h2} 45% 18%)"/>${circles}<rect x="40" y="250" width="220" height="6" rx="3" fill="#fff" opacity="0.35"/></svg>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

const TRACKS = [];
{
  let id = 1;
  const now = Date.parse('2026-12-24T10:00:00Z');
  for (const [artist, titles] of CATALOGUE) {
    for (const title of titles) {
      const fmt = pick(FORMATS);
      const bitrate = fmt === 'flac' ? 1000 + Math.floor(rnd() * 400) : pick(BITRATES);
      const duration = Math.round((95 + rnd() * 260) * 10) / 10;
      const size = Math.round(duration * ((bitrate || 192) * 1000) / 8);
      const hasCover = rnd() > 0.3 && artist !== 'Nieznany wykonawca';
      const t = {
        id,
        title,
        artist,
        album: rnd() > 0.5 ? `${title.split(' ')[0]} (Single)` : null,
        genre: pick(GENRES),
        year: rnd() > 0.3 ? 1985 + Math.floor(rnd() * 41) : null,
        track_no: rnd() > 0.6 ? 1 + Math.floor(rnd() * 12) : null,
        duration,
        bitrate,
        sample_rate: pick([44100, 44100, 48000]),
        size,
        format: fmt,
        has_cover: hasCover,
        added_at: new Date(now - Math.floor(rnd() * 400) * 86400000 - Math.floor(rnd() * 86400000)).toISOString().replace(/\.\d{3}Z$/, 'Z'),
        plays: Math.floor(rnd() ** 2 * 60),
        downloads: Math.floor(rnd() ** 3 * 25),
        cover_url: null,
        stream_url: `/api/tracks/${id}/stream`,
        download_url: `/api/tracks/${id}/download`,
        _file: `${artist} - ${title}.${fmt}`,
      };
      if (hasCover) {
        // Every 9th "has_cover" track points at a URL that 404s → tests <img> error fallback.
        t.cover_url = id % 9 === 0 ? `/api/tracks/${id}/cover` : coverDataUrl(id * 7919);
      }
      TRACKS.push(t);
      id++;
    }
  }
  // pad up to ~60 with a few extra dance tracks so pagination/scroll has something to do
  const extra = ['Ekstaza', 'Noc w mieście', 'Lato 2026', 'Zimowa fala', 'Pulse', 'Neon Rain'];
  for (const title of extra) {
    TRACKS.push({ ...TRACKS[30], id, title, artist: 'ItaloBrothers', has_cover: false, cover_url: null,
      plays: Math.floor(rnd() * 10), downloads: Math.floor(rnd() * 5),
      stream_url: `/api/tracks/${id}/stream`, download_url: `/api/tracks/${id}/download`,
      _file: `ItaloBrothers - ${title}.mp3`, duration: Math.round((150 + rnd() * 120) * 10) / 10 });
    id++;
  }
  // v1.1: inne wersje (ten sam wykonawca i inne wykonania) oraz długi set DJ.
  const versions = [
    ['Basshunter', 'Boten Anna (Extended Mix)', 330], ['Basshunter', 'Boten Anna (Radio Edit)', 190],
    ['Inny DJ', 'Boten Anna (Club Remix)', 360], ['Avicii', 'Levels (Skrillex Remix)', 260],
    ['DJ Testowy', 'Sylwester 2026 — set na żywo', 3725],
  ];
  for (const [artist, title, duration] of versions) {
    TRACKS.push({ ...TRACKS[33], id, title, artist, has_cover: false, cover_url: null, genre: 'Dance', format: 'mp3', bitrate: 320,
      plays: Math.floor(rnd() * 10), downloads: Math.floor(rnd() * 5), duration, size: Math.round(duration * 40000),
      stream_url: `/api/tracks/${id}/stream`, download_url: `/api/tracks/${id}/download`, _file: `${artist} - ${title}.mp3` });
    id++;
  }
}

// Zmyślone teksty (na potrzeby testów wyszukiwania po słowach piosenki).
const LYRICS = {
  Melodia: 'Zielony parasol tańczy na dachu\na księżyc liczy srebrne guziki\n<b>zażółć</b> gęślą jaźń & śpiewaj dalej\nniech próbny refren wraca o świcie',
  Granda: 'Latarnia mruga do pustej ulicy\nkot w kapeluszu gra na grzebieniu\nraz jeszcze srebrne guziki dzwonią',
  Yellow: 'Paper lantern hums a borrowed tune\nseven quiet robots learn to dance\nand the test verse ends too soon',
};
for (const t of TRACKS) if (LYRICS[t.title]) t._lyrics = LYRICS[t.title];

// Albumy jednego wykonawcy: dwa prawdziwe (w tym różny zapis nazwy), tag bez treści i utwory bez albumu.
const ALBUMS = { 'Radio Hello': ['Kwadrat', 1], 'My Life Is A Party': ['KWADRAT', 2], 'Summer Air': ['Kwadrat', 3], Pulse: ['Trójkąt & „Koło”', 1], Ekstaza: ['Trójkąt & „Koło”', 2], 'Neon Rain': ['Unknown Album', 1], 'Zimowa fala': ['Unknown Album', 2] };
for (const t of TRACKS) if (t.artist === 'ItaloBrothers') [t.album, t.track_no] = ALBUMS[t.title] || [null, null];

initEdits(TRACKS);
initWatches((p) => listTracks(p, (x) => x));

// ---------- mutable state ----------
const FS = {
  '/music': ['Rock', 'Pop', 'Disco Polo', 'Elektronika'],
  '/music/Elektronika': ['House', 'Techno'],
  '/mnt': ['nas'],
  '/mnt/nas': ['Muzyka', 'Backup'],
  '/mnt/nas/Muzyka': ['FLAC', 'MP3'],
  '/media': ['usb'],
};
const state = {
  stems: { enabled: true, access: 'admin', max_minutes: 15 },
  asr: { enabled: true, auto: 'demo', max_minutes: 10 },
  demo: { duration: 30, limit_mb: 1024 },
  processing: { schedule: { when: 'off', at: '01:00', day: 0, date: null, until: null, scope: 'new', tasks: ['lyrics', 'key', 'demo'] }, run: null, last: null },
  settings: { library_dirs: ['/music'], scan_interval: 60, allowed_roots: ['/music', '/mnt', '/media'] },
  loginFails: [],
  scan: { running: false, processed: TRACKS.length, total: TRACKS.length, last_scan: '2026-12-24T09:30:00Z', added: 0, removed: 0, updated: 0, startedAt: 0 },
};

function visibleTracks() {
  const all = EMPTY || state.settings.library_dirs.length === 0 ? [] : TRACKS;
  return all.filter((t) => !isUnseen(t.id) && !trashed.has(t.id));
}

function dirExists(p) {
  if (FS[p]) return true;
  const parent = p.slice(0, p.lastIndexOf('/')) || '/';
  const name = p.slice(p.lastIndexOf('/') + 1);
  return (FS[parent] || []).includes(name);
}
const inRoots = (p) => state.settings.allowed_roots.some((r) => p === r || p.startsWith(r + '/'));

// ---------- helpers ----------
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
// Jak backend: main_artist = artist bez „ft./feat./featuring …” (&, x i przecinki nie są dzielone).
const mainArtist = (a) => String(a).replace(/\s*[([]?\s*\b(?:ft|feat|featuring)\b\.?\s.*$/i, '').trim() || a;
const pub = (t) => { const { _file, _lyrics, ...rest } = t; return { ...rest, has_lyrics: !!_lyrics, main_artist: mainArtist(t.artist), rating: trackRating(t.id), ...(switches.content ? { content: contentOf(t) } : {}), ...(switches.bpm ? { bpm: bpmOf(t) } : {}), ...(isAdmin() ? hiddenOf(t.id) : {}) }; };
const unseen = isUnseen;
const known = (id) => (unseen(id) || trashed.has(id) ? undefined : TRACKS.find((x) => x.id === id));
function json(data, status = 200, headers = {}) {
  return new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json', ...headers } });
}
const err = (status, detail) => json({ detail }, status);
const empty = (status = 204) => new Response(null, { status });

// Wyszukiwanie: uproszczony odpowiednik backend/melodex/search.py (ta sama składnia, prostsza trafność).
const splitWords = (s) => fold(s).split(/[^\p{L}\p{N}]+/u).filter(Boolean);
const HINTS = { year: 'rok podaj jako 1999, 1990-1999 albo >2005', duration: 'czas podaj w minutach, np. <4:00 albo 3-5', bitrate: 'bitrate podaj w kb/s, np. >=256',
  format: 'znane formaty to aac, flac, m4a, mp3, ogg, opus, wav', has: 'możliwe wartości to „tekst” i „okładka”', content: CONTENT_HINT, bpm: BPM_HINT };
const TEXTS = { title: (t) => t.title, artist: (t) => t.artist, album: (t) => t.album, filename: (t) => t._file, genre: (t) => t.genre, lyrics: (t) => t._lyrics };

function hasPhrase(text, words, prefix) {
  const have = splitWords(text || '');
  return have.some((_, i) => words.every((w, k) => (prefix && k === words.length - 1 ? have[i + k]?.startsWith(w) : have[i + k] === w)));
}
/** Człon -> {neg, words, where(t)} albo {note} albo null (pole bez wartości). */
function compile(k) {
  const v = fold(k.value).trim();
  if (k.field === 'label') return v ? { where: offered('labels') ? labelWhere(v) : () => false } : null;
  if (k.field in HINTS) {
    if (!v) return null;
    const note = { note: `Pominięto „${k.raw}”: ${HINTS[k.field]}` };
    if (k.field === 'has') return { tekst: { where: (t) => !!t._lyrics }, okladka: { where: (t) => t.has_cover } }[v] || note;
    if (k.field === 'content') return (switches.content || isAdmin()) && contentWhere(v) ? { where: contentWhere(v) } : note;
    if (k.field === 'bpm' && !switches.bpm) return { note: `Pominięto „${k.raw}”: tempo utworów jest wyłączone` };
    if (k.field === 'bpm' && bpmWhere(v)) return { where: bpmWhere(v) };
    if (k.field === 'format') {
      const list = v.split(',');
      return list.every((f) => ['aac', 'flac', 'm4a', 'mp3', 'ogg', 'opus', 'wav'].includes(f)) ? { where: (t) => list.includes(t.format) } : note;
    }
    const read = (x) => {
      if (k.field !== 'duration') return /^\d{1,6}$/.test(x) ? [Number(x), Number(x) + 1] : null;
      if (/^\d+(:\d{1,2}){1,2}$/.test(x)) { const s = x.split(':').reduce((a, b) => a * 60 + Number(b), 0); return [s, s + 1]; }
      return /^\d+$/.test(x) ? [x * 60, x * 60 + 60] : null;
    };
    const of = k.field === 'bpm' ? (t) => bpmOf(t) && Math.round(bpmOf(t).value) : (t) => t[k.field];
    const cmp = (test) => ({ where: (t) => of(t) != null && test(of(t)) });
    const [, op, rest] = /^(<=|>=|<|>|=)?\s*(.*)$/s.exec(v);
    const r = !op && /^(.*?)\s*(?:\.\.|[-–—])\s*(.*)$/s.exec(rest);
    if (r) {
      const lo = r[1] ? read(r[1]) : [-Infinity], hi = r[2] ? read(r[2]) : [Infinity];
      return lo && hi && (r[1] || r[2]) ? cmp((x) => x >= Math.min(lo[0], hi[0]) && x <= Math.max(lo[0], hi[0])) : note;
    }
    const p = read(rest);
    if (!p) return note;
    return cmp({ '<=': (x) => x <= p[0], '>=': (x) => x >= p[0], '<': (x) => x < p[0], '>': (x) => x > p[0] }[op] || ((x) => x >= p[0] && x < p[1]));
  }
  const words = splitWords(k.value);
  if (!words.length) return null;
  const prefix = !k.quoted || ['title', 'artist', 'album', 'filename'].includes(k.field);
  const inside = (t, keys) => keys.some((f) => hasPhrase(TEXTS[f](t), words, prefix));
  return { text: true, field: k.field, words, prefix, inside, where: (t) => inside(t, k.field ? [k.field] : Object.keys(TEXTS)) };
}

function parseQuery(q) {
  const groups = [], filters = [], notes = [];
  let either = false, touched = false;
  for (const k of tokenize(q)) {
    if (k.op) { either = groups.length > 0; continue; }
    touched ||= !!k.field;
    const c = compile(k);
    if (c?.note) notes.push(c.note);
    if (!c || c.note) continue;
    c.neg = k.neg;
    if (either) groups.at(-1).push(c); else groups.push([c]);
    either = false;
    if (k.field || k.neg) filters.push({ field: k.field, label: '', text: k.raw, negated: k.neg });
  }
  return { groups, filters, notes, nothing: !groups.length && !notes.length && !touched };
}
const META_TIERS = [['title'], ['title', 'artist'], ['title', 'artist', 'album', 'filename', 'genre']];
/** 0 = tytuł … 3 = tylko tekst piosenki. */
function tier(t, groups) {
  const terms = groups.filter((g) => g.every((c) => c.text && !c.neg));
  const i = META_TIERS.findIndex((keys) => terms.every((g) => g.some((c) => (c.field ? c.field !== 'lyrics' && c.where(t) : c.inside(t, keys)))));
  return i < 0 ? META_TIERS.length : i;
}
function snippet(t, groups) {
  const terms = groups.flat().filter((c) => c.text && !c.neg && (!c.field || c.field === 'lyrics'));
  const list = t._lyrics.split(/\s+/);
  const hit = (i) => terms.some((c) => c.words.some((w, k) => splitWords(list[i]).some((x) => (c.prefix && k === c.words.length - 1 ? x.startsWith(w) : x === w))));
  const first = Math.max(0, list.findIndex((_, i) => hit(i)));
  const from = Math.max(0, Math.min(first - 4, list.length - 12));
  const parts = from ? [{ t: '… ', hit: false }] : [];
  for (let i = from; i < Math.min(list.length, from + 12); i++) parts.push({ t: list[i], hit: hit(i) }, { t: ' ', hit: false });
  if (from + 12 < list.length) parts.push({ t: '…', hit: false });
  return parts;
}

function bucket(list, keyFn, names) {
  const m = new Map(names ? names.map((n) => [n, 0]) : []);
  for (const t of list) {
    const k = keyFn(t);
    if (k === null || k === undefined) continue;
    m.set(k, (m.get(k) || 0) + 1);
  }
  return [...m].map(([name, count]) => ({ name, count }));
}

function computeStats() {
  const list = visibleTracks();
  const top = (arr, n) => [...arr].sort((a, b) => b.count - a.count || a.name.localeCompare(b.name)).slice(0, n);
  const durName = (d) => (d < 120 ? '<2 min' : d < 180 ? '2–3 min' : d < 240 ? '3–4 min' : d < 300 ? '4–5 min' : '>5 min');
  const brName = (b) => (b === null ? null : b > 320 ? 'lossless' : String(b));
  const bitrates = bucket(list, (t) => brName(t.bitrate)).sort((a, b) => (parseInt(a.name, 10) || 9999) - (parseInt(b.name, 10) || 9999));
  return {
    tracks: list.length,
    artists: new Set(list.map((t) => t.artist)).size,
    albums: new Set(list.map((t) => t.album).filter(Boolean)).size,
    genres: new Set(list.map((t) => t.genre).filter(Boolean)).size,
    total_duration: list.reduce((a, t) => a + t.duration, 0),
    total_size: list.reduce((a, t) => a + t.size, 0),
    formats: top(bucket(list, (t) => t.format), 10),
    bitrates,
    durations: list.length ? bucket(list, (t) => durName(t.duration), ['<2 min', '2–3 min', '3–4 min', '4–5 min', '>5 min']) : [],
    top_artists: top(bucket(list, (t) => t.artist), 10),
    top_genres: top(bucket(list, (t) => t.genre), 10),
    years: bucket(list, (t) => (t.year ? String(t.year) : null)).sort((a, b) => a.name.localeCompare(b.name)),
    most_played: [...list].filter((t) => t.plays > 0).sort((a, b) => b.plays - a.plays).slice(0, 10).map(pub),
    most_downloaded: [...list].filter((t) => t.downloads > 0).sort((a, b) => b.downloads - a.downloads).slice(0, 10).map(pub),
    recently_added: [...list].sort((a, b) => b.added_at.localeCompare(a.added_at)).slice(0, 12).map(pub),
  };
}

/** Uproszczona wersja serwerowej podpowiedzi: jedna brakująca, zbędna albo zamieniona litera w nazwie wykonawcy. */
function suggest(q) {
  const near = (a, b) => { if (Math.abs(a.length - b.length) > 1) return false; const s = (x) => [...x].sort().join(''); if (a.length === b.length) return s(a) === s(b); const [l, k] = a.length > b.length ? [a, b] : [b, a]; return [...l].some((_, i) => l.slice(0, i) + l.slice(i + 1) === k); };
  const name = [...new Set(visibleTracks().map((t) => mainArtist(t.artist)))].find((a) => near(a.toLowerCase(), q.trim().toLowerCase()));
  return name ? { q: name.toLowerCase(), total: visibleTracks().filter((t) => mainArtist(t.artist) === name).length } : null;
}

/** `out`: json() dla przeglądarki albo sam obiekt dla innych części atrapy. */
function listTracks(p, out = json) {
  let list = visibleTracks().slice();
  const q = p.get('q')?.trim();
  const query = q ? parseQuery(q) : null;
  if (p.get('artist')) list = list.filter((t) => t.artist === p.get('artist') || mainArtist(t.artist) === p.get('artist'));
  if (p.get('genre')) list = list.filter((t) => t.genre === p.get('genre'));
  let def = { sort: 'title', order: 'asc' };
  if (p.get('category')) {
    const c = categoryRule(p.get('category'));
    if (!c) return err(422, `Nieznana kategoria: ${p.get('category')}`);
    list = c.pick(list);
    def = c;
  }
  if (query) list = query.nothing ? [] : list.filter((t) => query.groups.every((g) => g.some((c) => !!c.where(t) !== c.neg)));
  const ranked = query?.groups.some((g) => g.every((c) => c.text && !c.neg));
  const byRelevance = ranked && (p.get('sort') || 'relevance') === 'relevance';
  const sort = byRelevance ? 'title' : (p.get('sort') || 'relevance') === 'relevance' ? def.sort : p.get('sort');
  const dir = (p.get('order') || (p.get('sort') ? 'asc' : def.order)) === 'desc' ? -1 : 1;
  const coll = new Intl.Collator('pl');
  const key = {
    title: (a, b) => coll.compare(a.title, b.title),
    artist: (a, b) => coll.compare(a.artist, b.artist) || coll.compare(a.title, b.title),
    added: (a, b) => a.added_at.localeCompare(b.added_at),
    duration: (a, b) => a.duration - b.duration,
    plays: (a, b) => a.plays - b.plays,
    downloads: (a, b) => a.downloads - b.downloads,
    rating: (a, b) => (trackRating(a.id)?.average || 0) - (trackRating(b.id)?.average || 0),
  }[sort];
  if (sort === 'random') {
    for (let i = list.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [list[i], list[j]] = [list[j], list[i]]; }
  } else if (key) list.sort((a, b) => dir * key(a, b));
  else return err(422, `Nieprawidłowa wartość sort: ${sort}`);
  const rank = new Map(ranked ? list.map((t) => [t, tier(t, query.groups)]) : []);
  if (byRelevance) {
    const exact = (t) => (splitWords(t.title).join(' ') === splitWords(q).join(' ') ? -1 : rank.get(t));
    list.sort((a, b) => exact(a) - exact(b));
  }
  const limit = Math.min(500, Math.max(1, parseInt(p.get('limit') || '50', 10)));
  const offset = Math.max(0, parseInt(p.get('offset') || '0', 10));
  const items = list.slice(offset, offset + limit).map((t) => (rank.get(t) === META_TIERS.length && t._lyrics
    ? { ...pub(t), match: { field: 'lyrics', snippet: snippet(t, query.groups) } } : pub(t)));
  return out({ total: list.length, limit, offset, items, ...(query ? { query: { filters: query.filters, notes: query.notes } } : {}) });
}

function waveform(t) {
  const r = mulberry32(t.id * 104729);
  const peaks = [];
  for (let i = 0; i < 200; i++) {
    const x = i / 199;
    const env = Math.min(1, x * 8) * Math.min(1, (1 - x) * 6);
    const section = 0.55 + 0.35 * Math.sin(x * Math.PI * 3 + t.id);
    peaks.push(Math.round(Math.max(0.04, Math.min(1, env * section * (0.65 + r() * 0.35))) * 1000) / 1000);
  }
  return { peaks, duration: t.duration };
}

const withLyrics = () => visibleTracks().filter((t) => t._lyrics).length;
function scanStatus() {
  const s = state.scan;
  if (s.running) {
    const processed = Math.min(s.total, Math.floor((Date.now() - s.startedAt) / 1000 * 18));
    s.processed = processed;
    if (processed >= s.total) {
      Object.assign(s, { running: false, last_scan: new Date().toISOString().replace(/\.\d{3}Z$/, 'Z'), added: 2, removed: 0, updated: 1 });
    }
  }
  const { startedAt, ...out } = s;
  return { ...out, with_lyrics: withLyrics() };
}
function startScanState() {
  Object.assign(state.scan, { running: true, processed: 0, total: visibleTracks().length || 0, startedAt: Date.now(), added: 0, removed: 0, updated: 0 });
  if (!state.scan.total) Object.assign(state.scan, { running: false, last_scan: new Date().toISOString().replace(/\.\d{3}Z$/, 'Z') });
}

// ---------- v1.1: kategorie, inne wersje, transpozycja ----------
const FEATURED = [
  { id: 'new', name: 'Nowości', description: 'Ostatnio dodane do biblioteki', sort: 'added', order: 'desc',
    pick: (l) => l.slice().sort((a, b) => b.added_at.localeCompare(a.added_at)).slice(0, 50) },
  { id: 'popular', name: 'Najczęściej pobierane', description: 'Utwory, które pobieracie najchętniej', sort: 'downloads', order: 'desc',
    pick: (l) => l.filter((t) => t.downloads > 0) },
  { id: 'remix', name: 'Remiksy', description: 'Remiksy, bootlegi i nowe wersje znanych utworów', sort: 'title', order: 'asc',
    pick: (l) => l.filter((t) => /remix|rmx|bootleg|mashup/i.test(t.title)) },
  { id: 'extended', name: 'Wersje rozszerzone', description: 'Extended i club mixy', sort: 'title', order: 'asc',
    pick: (l) => l.filter((t) => /extended|club mix|original mix/i.test(t.title)) },
  { id: 'sets', name: 'Sety DJ', description: 'Długie nagrania od 20 minut', sort: 'duration', order: 'desc',
    pick: (l) => l.filter((t) => t.duration >= 1200) },
  { id: 'hifi', name: 'Hi-Fi', description: '256 kb/s i więcej lub pliki bezstratne', sort: 'title', order: 'asc',
    pick: (l) => l.filter((t) => (t.bitrate || 0) >= 256 || ['flac', 'wav'].includes(t.format)) },
];

// Kolekcja atrapy; drugie id to dawny link ze ścieżką folderu.
const COLLECTION = { id: 'folder:3f9a1c20b7d4', name: 'Hity na lato', old: 'folder:/music/Hity na lato' };
const inCollection = (t) => t.id >= 5 && t.id <= 9;

function categoryRule(id) {
  if (id === COLLECTION.id || id === COLLECTION.old) return { sort: 'title', order: 'asc', pick: (l) => l.filter(inCollection) };
  const f = FEATURED.find((c) => c.id === id);
  if (f) return f;
  if (offered('labels') && labelRule(id)) return labelRule(id);
  let m;
  if ((m = /^genre:(.+)$/.exec(id))) return { sort: 'title', order: 'asc', pick: (l) => l.filter((t) => t.genre === m[1]) };
  if ((m = /^decade:(\d{4})$/.exec(id))) {
    const d = Number(m[1]);
    return { sort: 'title', order: 'asc', pick: (l) => l.filter((t) => t.year && t.year >= d && t.year < d + 10) };
  }
  return null;
}

function listCategories() {
  const all = visibleTracks();
  const out = [];
  const add = (c, kind, list) => {
    if (list.length < (kind === 'label' ? 1 : 3)) return;
    out.push({ id: c.id, kind, name: c.name, description: c.description || null, track_count: list.length,
      cover_ids: list.filter((t) => t.cover_url && t.cover_url.startsWith('data:')).slice(0, 4).map((t) => t.id) });
  };
  for (const c of FEATURED) add(c, 'featured', c.pick(all));
  if (offered('labels')) for (const c of labelCategories()) add(c, 'label', labelRule(c.id).pick(all));
  add(COLLECTION, 'collection', all.filter(inCollection));
  for (const g of [...new Set(all.map((t) => t.genre).filter(Boolean))].sort()) {
    add({ id: `genre:${g}`, name: g }, 'genre', all.filter((t) => t.genre === g));
  }
  for (const d of [...new Set(all.filter((t) => t.year).map((t) => Math.floor(t.year / 10) * 10))].sort()) {
    add({ id: `decade:${d}`, name: `Lata ${d}.` }, 'decade', categoryRule(`decade:${d}`).pick(all));
  }
  return out;
}

function songKey(title) {
  const k = fold(title.replace(/[([].*?[)\]]/g, ' ').replace(/\b(remix|mix|edit|extended|club|radio|original|version)\b/gi, ' '))
    .replace(/[^a-z0-9]/g, '');
  return k.length >= 5 ? k : null;
}

const demos = new Map(); // id -> {manual, readyAt}
const pitchJobs = new Map(); // `${id}:${n}` -> {start}
const PITCH_MS = 3000;

const mixJobs = new Map(); // `${id}:${nazwa}` -> czas zlecenia
const stemJobs = new Map(); // id utworu -> czas zlecenia
const stemModels = new Map(); // id utworu -> wybrany model
// Rozpoznawanie tekstu (symulowane): 4 s na utwór, utwór 2 zawsze kończy się błędem.
const asrJobs = new Map(), asrTexts = new Map(), asrManual = new Map(), asrModel = new Map();
const ASR_MODELS = [{ id: 'cohere', name: 'Cohere Transcribe 2.0', ready: true, languages: ['en', 'pl'] }, { id: 'whisper', name: 'Whisper large-v3', ready: true, languages: [] }];
/** Tekst z czasami; utwór 3 go nie ma. */
const tvLines = (id) => (id === 3 ? [] : ASR_LINES.map((text, i) => ({ start: 2 + i * 2 + (i > 1 ? 8 : 0), end: 4 + i * 2 + (i > 1 ? 8 : 0), text })));
const ASR_LINES = ['Idę przed siebie, świt otwiera drzwi', 'Miasto jeszcze śpi, a ja liczę dni', 'Zostań tu ze mną, zanim zgaśnie noc', 'Zostań tu ze mną, mamy całą moc'];
function lyricsState(t) {
  const start = asrJobs.get(t.id), p = start ? Math.min(1, (Date.now() - start) / 4000) : 0;
  let status = start ? (p < 0.1 ? 'queued' : 'processing') : 'none';
  if (p >= 1 && t.id === 2) status = 'error';
  else if (p >= 1) {
    asrJobs.delete(t.id);
    asrTexts.set(t.id, { source: 'asr', text: ASR_LINES.join('\n'), lines: ASR_LINES.map((text, i) => ({ start: 12 + i * 4.5, end: 16 + i * 4.5, text, unsure: i % 3 ? [] : [1] })), model: ASR_MODELS.find((m) => m.id === asrModel.get(t.id))?.name || null, updated_at: new Date().toISOString() });
    status = 'none';
  }
  const file = t._lyrics && { source: 'file', text: t._lyrics, lines: [], model: null, updated_at: '2026-12-24T09:30:00Z' };
  return { status, progress: status === 'processing' ? p : 0, queue_position: 0, lyrics: asrManual.get(t.id) || file || asrTexts.get(t.id) || null };
}
const stemKept = new Set(); // rozdzielane od nowa: dotychczasowe ścieżki działają do końca
function stemJob(t) {
  const start = stemJobs.get(t.id);
  const p = start ? Math.min(1, (Date.now() - start) / 12000) : 0;
  const status = !start ? 'none' : t.id === 2 && p > 0.4 ? 'error' : p >= 1 ? 'ready' : 'processing';
  if (status === 'ready') stemKept.delete(t.id);
  const have = status === 'ready' || stemKept.has(t.id);
  const base = `/api/tracks/${t.id}/stems`;
  const flac = STEMS_WORKER.config.output === 'flac';
  return { status, progress: p, error: status === 'error' ? 'Nie udało się rozdzielić utworu' : null, queue_position: 0, model: have ? choiceName(stemModels.get(t.id)) : null, model_id: stemModels.get(t.id) || 'kim',
    mix_url: have ? `${base}/mix/stream` : null,
    mix_level_url: have && STEMS_WORKER.config.level ? `${base}/mix_level/stream` : null,
    stems: !have ? [] : [['vocals', 'Wokal'], ['instrumental', 'Podkład'], ...(STEMS_WORKER.config.level ? [['instrumental_level', 'Podkład wyrównany']] : [])].map(([id, label]) => (
      { id, label, size: flac ? 26000000 : 9600000, format: flac ? 'flac' : 'mp3', stream_url: `${base}/${id}/stream`, download_url: `${base}/${id}/download` })) };
}
function pitchLabel(n) {
  const a = Math.abs(n);
  const w = a === 1 ? 'półton' : a >= 2 && a <= 4 ? 'półtony' : 'półtonów';
  return `${n > 0 ? '+' : '−'}${a} ${w}`;
}
function pitchJob(t, n) {
  const job = pitchJobs.get(`${t.id}:${n}`);
  if (!job) return null;
  const p = Math.min(1, (Date.now() - job.start) / PITCH_MS);
  const failing = t.id === 2; // stały przypadek błędu do testów UI
  const status = failing && p >= 0.5 ? 'error' : p >= 1 ? 'ready' : p < 0.1 ? 'queued' : 'processing';
  const base = `/api/tracks/${t.id}/pitch/${n}`;
  return { semitones: n, label: pitchLabel(n), status, progress: status === 'ready' ? 1 : status === 'error' ? 0 : Math.round(p * 1000) / 1000,
    error: status === 'error' ? 'Nie udało się przetworzyć pliku (symulowany błąd).' : null,
    stream_url: status === 'ready' ? `${base}/stream` : null, download_url: status === 'ready' ? `${base}/download` : null };
}

// Tonacje: utwór 3 bez wyniku, co czwarty niepewny, pierwsze zapytanie zawsze „w trakcie”.
const keyLabel = ({ tonic, mode }) => `${'C Cis D Es E F Fis G Gis A B H'.split(' ')[tonic]}-${mode === 'minor' ? 'moll' : 'dur'}`.replace(/^\w/, (c) => (mode === 'minor' ? c.toLowerCase() : c));
const mockKeys = new Map(); // id -> {asked, manual}
/** `peek`: wynik bez zlecania, jak z bazy. */
function trackKey(t, peek = false) {
  const k = mockKeys.get(t.id) || {};
  const seen = k.asked || peek;
  if (!peek) mockKeys.set(t.id, { ...k, asked: true });
  const out = { status: 'ready', key: null, source: null, confidence: null, alternative: null };
  if (k.manual) return { ...out, key: k.manual, source: 'manual', confidence: 1 };
  if (!seen) return { ...out, status: 'processing' };
  if (t.id === 3) return { ...out, status: 'error' };
  const tonic = (t.id * 7 + 10) % 12;
  const key = { tonic, mode: t.id % 2 ? 'minor' : 'major' };
  return { ...out, key, source: 'auto', confidence: t.id % 4 ? 0.82 : 0.41,
    alternative: key.mode === 'minor' ? { tonic: (tonic + 3) % 12, mode: 'major' } : { tonic: (tonic + 9) % 12, mode: 'minor' } };
}
const knownKey = (t) => { const { key, confidence } = trackKey(t, true); return key && { ...key, name: keyName(key), sure: confidence >= 0.6 }; };

// ---------- router ----------
export async function mockFetch(input, init = {}) {
  const u = new URL(typeof input === 'string' ? input : input.url, location.href);
  const path = u.pathname.slice(u.pathname.indexOf('/api/'));
  const method = (init.method || 'GET').toUpperCase();
  const body = init.body instanceof Blob ? { dataUrl: await new Promise((done) => { const r = new FileReader(); r.onload = () => done(r.result); r.readAsDataURL(init.body); }) } : init.body ? JSON.parse(init.body) : null;

  await sleep(SLOW ? 1200 : 90 + Math.random() * 160);
  if (init.signal && init.signal.aborted) throw new DOMException('Aborted', 'AbortError');
  if (FAIL.some((f) => path.includes(f))) return err(500, `Symulowany błąd serwera (${path})`);

  const forPreview = previewed({ path, method, body, json, err, empty });
  if (forPreview) return forPreview;
  if (INBOX_PATHS.test(path)) return inboxFetch({ path, method, body, json, err, empty, allTracks: () => visibleTracks().map(pub) });
  if (MESSAGES_PATHS.test(path)) return messagesFetch({ path, method, body, url: u, json, err, empty, getTrack: known });
  if (PREFS_PATHS.test(path)) return prefsFetch({ path, method, body, url: u, json, err, empty, allTracks: () => visibleTracks().map(pub) });
  if (/^\/api\/(me\/)?tv(\/|$)/.test(path)) return tvFetch({ path, method, body, url: u, json, err, empty, signedIn: signedIn(), offered: offered('tv'), full: canDownload(), tracks: visibleTracks().map(pub), stems: state.stems.enabled, lines: (id) => ({ lines: tvLines(id), ...myDuet(id) }) });
  const forAccounts = accountsFetch(u, method, body, { json, err, empty, unseen, getTrack: (id) => { const t = known(id); return t ? pub(t) : null; }, allTracks: () => visibleTracks().map(pub),
    keyOf: (id) => trackKey(TRACKS.find((x) => x.id === id)), textOf: (id) => TRACKS.find((x) => x.id === id)?._lyrics || (id % 4 === 1 ? null : [...ASR_LINES, '', ...ASR_LINES, '', ...ASR_LINES, '', ...ASR_LINES, '', ...ASR_LINES].join('\n')),
    find: (p) => listTracks(p, (x) => x), categoryName: (id) => [...FEATURED, COLLECTION].find((c) => c.id === id)?.name || (offered('labels') && labelRule(id)?.name) || (/^genre:/.test(id) ? id.slice(6) : /^decade:/.test(id) ? `Lata ${id.slice(7)}.` : null) });
  if (forAccounts) return forAccounts;
  if (path === '/api/download/zip' && !canDownload()) return err(403, 'Pobieranie wymaga zgody administratora');
  if (method === 'HEAD' && /\/(download|file)$/.test(path)) { const why = takeDownloads([path], true); return why ? err(429, why) : empty(200); }

  const tooManyFails = () => (state.loginFails = state.loginFails.filter((x) => Date.now() - x < 60000)).length >= 5;
  let m;
  const needAuth = () => (isAdmin() ? null : err(401, 'Wymagane zalogowanie administratora.'));

  if (['/api/home', '/api/settings/home', '/api/settings/track-page', '/api/settings/notice'].includes(path)) return homeFetch({ path, method, body, json, err, tracks: () => visibleTracks().map(pub), ask: async (p) => (await mockFetch(p)).json() });
  if (PACKS_PATHS.test(path)) return packsFetch({ path, method, body, json, err, empty, tracks: visibleTracks().map(pub) });
  if (PAGES_PATHS.test(path)) return pagesFetch({ path, method, body, json, err });
  if (BRAND_PATHS.test(path)) return (path.startsWith('/api/settings/') && needAuth()) || brandFetch({ path, method, body, url: u, json, err });
  if (UPLOADS_PATHS.test(path)) return needAuth() || uploadsFetch({ path, method, body, url: u, json, err, empty, library: state.settings, inRoots, dirExists, tracks: TRACKS, pub, logout: () => mockFetch('/api/auth/logout', { method: 'POST' }) });
  if (path === '/api/health') return json({ status: 'ok', version: '1.0.0-mock', tracks: visibleTracks().length, with_lyrics: withLyrics() });

  // ---- separacja (symulowana; utwór 2 zawsze kończy się błędem, 12 s na utwór) ----
  if (path === '/api/stems') return json({ available: state.stems.enabled, models: isAdmin() ? stemsChoices() : [], model: isAdmin() ? STEMS_WORKER.config.separation_model : null, can_order: state.stems.enabled && (isAdmin() || state.stems.access === 'everyone'), max_minutes: state.stems.max_minutes });
  if ((m = /^\/api\/tracks\/(\d+)\/stems$/.exec(path))) {
    const t = visibleTracks().find((x) => x.id === Number(m[1]));
    if (!t) return err(404, 'Nie znaleziono utworu.');
    if (method === 'POST') {
      if (!isAdmin() && state.stems.access !== 'everyone') return err(401, 'Separację może zlecić tylko administrator');
      if (!STEMS_WORKER.model.ready) return err(503, 'Model separacji nie jest pobrany');
      if (!stemJobs.has(t.id) || t.id === 2 || body?.again) { if (stemJob(t).status === 'ready') stemKept.add(t.id); stemJobs.set(t.id, Date.now()); stemModels.set(t.id, body?.model || STEMS_WORKER.config.separation_model); }
      return json(stemJob(t), 202);
    }
    return json(stemJob(t));
  }
  if ((m = /^\/api\/tracks\/(\d+)\/instruments$/.exec(path))) {
    const t = visibleTracks().find((x) => x.id === Number(m[1]));
    return !switches.instruments ? err(404, 'Wersje bez perkusji i bez basu są wyłączone') : !t ? err(404, 'Nie znaleziono utworu.')
      : instrumentsFetch({ t, method, can: isAdmin() || state.stems.access === 'everyone', minutes: state.stems.max_minutes, json, err });
  }
  if ((m = /^\/api\/tracks\/(\d+)\/karaoke$/.exec(path))) {
    if (!offered('karaoke')) return err(403, 'Karaoke jest wyłączone');
    return json({ lines: tvLines(Number(m[1])), ...myDuet(Number(m[1])) });
  }
  // Mikser w innej tonacji i własny miks (3 s); utwór 7 kończy się błędem.
  if ((m = /^\/api\/tracks\/(\d+)\/arranged(?:\/(-?\d+-[0-9a-f]{16}))?$/.exec(path))) return offered('arrange') ? arrangedFetch({ id: m[1], name: m[2], method, body, label: (n) => `${n > 0 ? '+' : '−'}${Math.abs(n)} półt.`, json, err }) : err(404, 'Własny układ utworu jest wyłączony');
  if ((m = /^\/api\/tracks\/(\d+)\/retimed(?:\/(-?\d+-\d{3,4}))?$/.exec(path))) return offered('retempo') ? retimedFetch({ id: m[1], name: m[2], method, body, label: (n) => `${n > 0 ? '+' : '−'}${Math.abs(n)} półt.`, json, err }) : err(404, 'Pobieranie w innym tempie jest wyłączone');
  if ((m = /^\/api\/tracks\/(\d+)\/mixes(?:\/([\dvicw-]+))?$/.exec(path))) {
    if (!offered(body ? (body.vocals == null ? 'mixer' : 'mixdown') : 'mixer')) return err(403, 'Mikser jest wyłączony');
    const quiet = body?.remove?.length ? cleanMix(TRACKS.find((x) => x.id === Number(m[1])), body.remove) : { mask: 0 };
    if (!quiet) return err(409, 'Najpierw przygotuj wersję z wyciszeniami w części „Bez niepożądanych treści”');
    const levels = body && body.vocals != null ? [body.vocals, body.instrumental] : null;
    const name = m[2] || `${body.semitones}${levels ? `v${levels[0]}i${levels[1]}` : ''}${body.levelled ? 'w' : ''}${quiet.mask ? `c${quiet.mask}` : ''}`;
    const n = parseInt(name, 10), v = /v(\d+)i(\d+)/.exec(name), id = `${m[1]}:${name}`;
    if (body && !mixJobs.has(id)) mixJobs.set(id, Date.now());
    const label = [v && (v[1] === '0' && v[2] === '100' ? 'bez wokalu' : v[2] === '0' && v[1] === '100' ? 'sam wokal' : `wokal ${v[1]}%, podkład ${v[2]}%`), v && v[2] !== '0' && name.includes('w') && 'podkład wyrównany', n && pitchLabel(n), /c\d/.test(name) && cleanLabel(parseInt(/c(\d+)/.exec(name)[1], 10))].filter(Boolean).join(', ');
    const p = mixJobs.has(id) ? Math.min(1, (Date.now() - mixJobs.get(id)) / PITCH_MS) : 0;
    const status = !mixJobs.has(id) ? 'none' : m[1] === '7' && p > 0.4 ? 'error' : p >= 1 ? 'ready' : 'processing';
    if (status === 'error') mixJobs.delete(id);
    return json({ name, label, status, progress: p, error: status === 'error' ? 'Nie udało się przetworzyć utworu' : null, url: status === 'ready' ? `/api/tracks/${m[1]}/mixes/${name}/file` : null, ...(quiet.mask ? { unplaced: quiet.unplaced } : {}) }, body && status !== 'ready' ? 202 : 200);
  }
  if ((m = /^\/api\/tracks\/(\d+)\/lyrics$/.exec(path))) {
    const a = needAuth(); if (a) return a;
    const t = visibleTracks().find((x) => x.id === Number(m[1]));
    if (!t) return err(404, 'Nie znaleziono utworu.');
    if (method === 'POST') { asrJobs.set(t.id, Date.now()); asrModel.set(t.id, u.searchParams.get('model') || 'cohere'); return json(lyricsState(t), 202); }
    if (method === 'DELETE' && u.searchParams.get('only') === 'job') { lyricsState(t); asrJobs.delete(t.id); return new Response(null, { status: 204 }); }
    if (method === 'PUT') {
      if (typeof body?.text === 'string') {
        const timed = [...body.text.matchAll(/^\[(\d+):(\d+(?:\.\d+)?)\]\s*(.*)$/gm)].map((x) => ({ start: x[1] * 60 + Number(x[2]), text: x[3].trim() })).filter((x) => x.text);
        const text = timed.length ? timed.map((x) => x.text).join('\n') : body.text.trim();
        if (new Set(text.toLowerCase().match(/\p{L}{2,}/gu)).size < 3) return err(422, 'To nie wygląda na tekst piosenki. Wklej co najmniej kilka różnych słów.');
        asrManual.set(t.id, { source: 'manual', text, lines: timed.map((x, i) => ({ ...x, end: timed[i + 1]?.start ?? x.start + 5 })), model: null, updated_at: new Date().toISOString() });
        return json(lyricsState(t));
      }
      const lines = body?.lines?.map((l) => ({ start: l.start, end: l.end, text: String(l.text).trim(), unsure: [] }));
      if (!lines?.length) return err(422, 'Tekst jest pusty');
      asrManual.set(t.id, { source: 'manual', text: lines.map((l) => l.text).join('\n'), lines, model: null, updated_at: new Date().toISOString() });
      return json(lyricsState(t));
    }
    if (method === 'DELETE' && asrManual.delete(t.id)) return new Response(null, { status: 204 }); // wraca tekst rozpoznany
    if (method === 'DELETE') return asrJobs.delete(t.id) || asrTexts.delete(t.id) ? new Response(null, { status: 204 }) : err(404, 'Brak rozpoznanego tekstu');
    return json(lyricsState(t));
  }
  if (path.startsWith('/api/settings/navidrome')) {
    const a = needAuth(); if (a) return a;
    const n = (state.navidrome ||= { url: null, username: null, password: null, start: 0, last: null });
    if (method === 'PUT') {
      const password = body.password ?? n.password;
      if (password !== 'navidrome') return err(422, 'Navidrome odrzucił nazwę użytkownika lub hasło'); // jedyne dobre hasło atrapy
      Object.assign(n, { url: body.url.replace(/\/+$/, ''), username: body.username, password, start: Date.now() });
    } else if (method === 'DELETE') Object.assign(n, { url: null, username: null, password: null, start: 0, last: null });
    else if (method === 'POST') n.start = Date.now();
    const total = visibleTracks().length, p = n.start ? Math.min(1, (Date.now() - n.start) / 9000) : 0;
    if (p === 1) { n.last = new Date(n.start + 9000).toISOString(); n.start = 0; }
    const matched = n.last ? total - 6 : Math.floor(p * (total - 6));
    return json({ url: n.url, username: n.username, has_password: !!n.password, state: { syncing: !!n.start, processed: Math.floor(p * total), total: n.start && p < 0.2 ? 0 : total, genres: n.last ? 6 : 0, matched, tracks: total, last_sync: n.last, error: null, similar: n.last && !noSimilar ? { linked: 48 } : null } });
  }
  if (path.startsWith('/api/settings/processing')) {
    const a = needAuth(); if (a) return a;
    const PACE_MOCK = { lyrics: 268.4, key: 3.4, demo: 5.1, clean: 352 };
    const p = state.processing, total = visibleTracks().length;
    const end = (reason) => { p.last = { ...p.run.meta, finished: new Date().toISOString(), reason }; p.run = null; };
    if (p.run && Date.now() - p.run.at > 20000) end('done'); // cała biblioteka atrapy trwa 20 s
    if (method === 'POST') {
      if (p.run) return err(409, 'Przygotowywanie już trwa');
      p.run = { at: Date.now(), tasks: body.tasks, meta: { source: 'manual', started: new Date().toISOString() } };
    } else if (method === 'DELETE') { if (p.run) end('stopped'); return new Response(null, { status: 204 }); }
    if (body?.features) {
      const { stems, lyrics, ...own } = body.features;
      Object.assign(switches, own);
      if (stems !== undefined) state.stems.enabled = stemsState.enabled = stems;
      if (lyrics !== undefined) state.asr.enabled = lyrics;
    }
    if (body?.schedule) {
      if (body.schedule.when === 'once' && !(new Date(`${body.schedule.date}T${body.schedule.at}`) > new Date())) return err(422, 'Podaj termin w przyszłości');
      p.schedule = { ...p.schedule, ...body.schedule };
    }
    const local = (d) => new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    const next = new Date(); next.setDate(next.getDate() + 1); next.setHours(...p.schedule.at.split(':'), 0, 0);
    const share = p.run ? 1 - (Date.now() - p.run.at) / 20000 : 0;
    return json({
      features: { ...switches, stems: state.stems.enabled, lyrics: state.asr.enabled }, schedule: p.schedule, now: local(new Date()),
      next: ['daily', 'weekly'].includes(p.schedule.when) ? local(next) : p.schedule.when === 'once' ? `${p.schedule.date}T${p.schedule.at}` : null,
      run: p.run && { source: 'manual', started: p.run.meta.started, until: null, scanning: false, scope: 'all', left: Object.fromEntries(p.run.tasks.map((t) => [t, Math.ceil(total * share)])),
        progress: Object.fromEntries(p.run.tasks.map((t) => [t, { done: total - Math.ceil(total * share), failed: 0, left: Math.ceil(total * share), average: PACE_MOCK[t], seconds: Math.ceil(total * share) * PACE_MOCK[t] }])),
        seconds: Math.ceil(total * share) * Math.max(...p.run.tasks.map((t) => PACE_MOCK[t])), finish: local(new Date(Date.now() + 1000 * Math.ceil(total * share) * Math.max(...p.run.tasks.map((t) => PACE_MOCK[t])))) },
      last: p.last, library: { total, lyrics_ready: true, clean_ready: true, clean_space: { files: 9, used_bytes: 74e6, limit_bytes: (state.pitchCache?.kept_limit_mb ?? 4096) * 1048576, needs_bytes: 96e6 }, left: { lyrics: 31, key: 40, demo: 22, clean: 12 }, estimate: { lyrics: { average: 268.4, seconds: 8320 }, key: { average: 3.4, seconds: 136 }, demo: { average: null, seconds: null }, clean: { average: 352, seconds: 4224 } }, lyrics_seconds: 610000, lyrics_pace: 1.4, voiced: 14, matchable: visibleTracks().filter((t) => bpmOf(t)?.sure && knownKey(t)?.sure).length },
    }, method === 'POST' ? 202 : 200);
  }
  if (path === '/api/settings/demo') {
    const a = needAuth(); if (a) return a;
    if (body && 'duration' in body && !(body.duration >= 15 && body.duration <= 60)) return err(422, 'Długość dema musi być w zakresie 15–60 s');
    if (method === 'PUT') Object.assign(state.demo, body);
    const total = visibleTracks().length, ready = Math.min(total, 40 + Math.floor((Date.now() - (state.demoStart ||= Date.now())) / 3000));
    return json({ ...state.demo, min_duration: 15, max_duration: 60, state: { running: !!state.processing.run && ready < total, total, ready, to_analyze: total - ready, to_render: 0, failed: 0 }, files: ready, used_bytes: 29e6, min_limit_mb: 100, max_limit_mb: 1048576, free_bytes: 6.6e9 });
  }
  if (path === '/api/settings/lyrics') {
    const a = needAuth(); if (a) return a;
    if (method === 'PUT') Object.assign(state.asr, body);
    const left = visibleTracks().filter((t) => !t._lyrics && !asrTexts.has(t.id) && t.duration <= state.asr.max_minutes * 60);
    return json({ ...state.asr, ready: true, models: ASR_MODELS, waiting: asrJobs.size, errors: 0, recognized: asrTexts.size, left: left.length, left_seconds: left.reduce((n, t) => n + t.duration, 0) });
  }
  if (path.startsWith('/api/settings/merges') || path === '/api/settings/artist-merges') {
    const a = needAuth(); if (a) return a;
    const call = { path, method, body, params: u.searchParams, tracks: visibleTracks(), pub, mainArtist, json, err };
    return path === '/api/settings/artist-merges' ? artistMergesFetch(call) : mergesFetch(call);
  }
  if (path.startsWith('/api/settings/filenames')) {
    const a = needAuth(); if (a) return a;
    return filenamesFetch({ path, method, body, params: u.searchParams, tracks: visibleTracks(), pub, json, err });
  }
  if (path.startsWith('/api/settings/files')) {
    const a = needAuth(); if (a) return a;
    const other = path === '/api/settings/files/job' && method === 'DELETE' && filenamesStop();
    if (other) return json(other);
    return filesFetch({ path, method, body, params: u.searchParams, tracks: visibleTracks(), pub, json, err });
  }
  if (path.startsWith('/api/settings/tidy')) {
    const a = needAuth(); if (a) return a;
    return tidyFetch({ path, method, body, params: u.searchParams, tracks: visibleTracks(), json, err });
  }
  if (path.startsWith('/api/settings/genres')) {
    const a = needAuth(); if (a) return a;
    return genresFetch({ path, method, body, params: u.searchParams, tracks: visibleTracks(), pub, json, err });
  }
  if (path.startsWith('/api/settings/gaps')) {
    const a = needAuth(); if (a) return a;
    return gapsFetch({ path, method, body, tracks: visibleTracks(), pub, textOf: (t) => lyricsState(t).lyrics?.text, json, err,
      copyCover: (t, url) => editsFetch(u, `/api/tracks/${t.id}/cover`, 'PUT', { dataUrl: url }, { json, err, pub }) });
  }
  if (path.startsWith('/api/settings/albums')) {
    const a = needAuth(); if (a) return a;
    return albumsFetch({ path, method, body, params: u.searchParams, tracks: visibleTracks(), pub, json, err });
  }
  if (path.startsWith('/api/settings/quality')) {
    const a = needAuth(); if (a) return a;
    return qualityFetch({ path, method, body, params: u.searchParams, tracks: visibleTracks(), pub, json, err });
  }
  if (path.startsWith('/api/settings/sound')) {
    const a = needAuth(); if (a) return a;
    return soundFetch({ path, method, body, params: u.searchParams, tracks: visibleTracks(), gone: mergedCopies(), pub, json, err });
  }
  if ((m = /^\/api\/tracks\/(\d+)\/clean(\/places)?$/.exec(path))) {
    const a = m[2] && needAuth(); if (a) return a;
    const t = visibleTracks().find((x) => x.id === Number(m[1]));
    return t ? cleanFetch({ t, places: !!m[2], method, body, params: u.searchParams, offered, marks: isAdmin() || switches.content, admin: isAdmin(), full: canDownload(), stemJobs, stemKept, everyone: state.stems.access === 'everyone', json, err }) : err(404, 'Nie znaleziono utworu');
  }
  if ((m = /^\/api\/tracks\/(\d+)\/beats$/.exec(path))) return offered('metronome') || offered('arrange') ? json(beatsOf(known(Number(m[1])))) : err(403, 'Metronom jest wyłączony');
  if (/^\/api\/(settings|tracks\/\d+)\/bpm$/.test(path)) {
    return switches.bpm || path.startsWith('/api/settings') ? bpmFetch({ path, method, body, tracks: visibleTracks(), admin: isAdmin(), json, err }) : err(404, 'Tempo utworów jest wyłączone');
  }
  if (path === '/api/settings/clean/review') return needAuth() || reviewFetch({ method, body, params: u.searchParams, tracks: visibleTracks(), pub, json });
  if (/^\/api\/(settings\/content|tracks\/\d+\/content)/.test(path)) {
    const a = needAuth(); if (a) return a;
    return contentFetch({ path, method, body, query: u.searchParams, tracks: visibleTracks(), json, err });
  }
  if (path === '/api/settings/keys') {
    const a = needAuth(); if (a) return a;
    const all = visibleTracks().filter((t) => t.id % 4 === 0 && !mockKeys.get(t.id)?.manual);
    const from = Number(u.searchParams.get('offset')) || 0, n = Number(u.searchParams.get('limit')) || 20;
    return json({ total: all.length, known: visibleTracks().length - 1, tracks: visibleTracks().length, items: all.slice(from, from + n).map((t) => {
      mockKeys.set(t.id, { ...mockKeys.get(t.id), asked: true });
      const k = trackKey(t), named = (x) => ({ ...x, name: keyLabel(x) });
      return { track: t, key: named(k.key), alternative: named(k.alternative), confidence: k.confidence };
    }) });
  }
  if (path === '/api/settings/pitch') {
    const a = needAuth(); if (a) return a;
    const s = (state.pitchCache ||= { limit_mb: 2048, kept_limit_mb: 4096, location: null, movedAt: 0 });
    if (method === 'PUT') {
      if ('location' in body) {
        if (body.location === '/music') return err(422, 'Folder /music jest zamontowany tylko do odczytu');
        if (body.location !== s.location) s.movedAt = Date.now();
        s.location = body.location;
      }
      if (body.limit_mb) s.limit_mb = body.limit_mb;
      if (body.kept_limit_mb) s.kept_limit_mb = body.kept_limit_mb;
    }
    const def = '/opt/melodex/data/cache/pitch';
    return json({ limit_mb: s.limit_mb, location: s.location, path: s.location ? `${s.location}/melodex-tonacje` : def, default_path: def, min_limit_mb: 100, max_limit_mb: 1048576,
      warning: null, files: 14, used_bytes: 152e6, kept_files: 9, kept_bytes: 74e6, kept_limit_mb: s.kept_limit_mb, free_bytes: 6.9e9, moving: Date.now() - s.movedAt < 2000 });
  }
  if (path.startsWith('/api/settings/trends')) return needAuth() || trendsFetch({ path, method, body, params: u.searchParams, json, err, tracks: visibleTracks(), cleared: state.statsBackup });
  if (path.startsWith('/api/settings/stats')) {
    const a = needAuth(); if (a) return a;
    const sum = (list) => ({ plays: list.reduce((n, x) => n + x.plays, 0), downloads: list.reduce((n, x) => n + x.downloads, 0) });
    if (path.endsWith('/reset')) {
      if (!body?.plays && !body?.downloads) return err(422, 'Wybierz, co wyczyścić: odsłuchy, pobrania albo jedno i drugie');
      if (tooManyFails()) return err(429, 'Za dużo nieudanych prób. Spróbuj za minutę.');
      if (body.password !== adminPassword()) { state.loginFails.push(Date.now()); return err(403, 'Nieprawidłowe hasło administratora'); }
      const items = visibleTracks().map((t) => ({ t, plays: body.plays ? t.plays : 0, downloads: body.downloads ? t.downloads : 0 })).filter((x) => x.plays || x.downloads);
      if (items.length) state.statsBackup = { at: new Date().toISOString(), items };
      for (const x of items) { x.t.plays -= x.plays; x.t.downloads -= x.downloads; }
    } else if (path.endsWith('/undo')) {
      if (!state.statsBackup) return err(409, 'Nie ma czyszczenia, które można cofnąć');
      for (const x of state.statsBackup.items) { x.t.plays += x.plays; x.t.downloads += x.downloads; }
      state.statsBackup = null;
    }
    const b = state.statsBackup;
    return json({ ...sum(visibleTracks()), undo: b ? { at: b.at, ...sum(b.items) } : null });
  }
  if (path.startsWith('/api/settings/backup')) {
    const a = needAuth(); if (a) return a;
    const r = backupFetch({ path, method, body, json, err, password: adminPassword(), limited: tooManyFails, failed: () => state.loginFails.push(Date.now()),
      logout: () => accountsFetch(new URL('/api/auth/logout', location.href), 'POST', null, { json, err, empty }) });
    if (r) return r;
  }
  if (path === '/api/settings/dashboard') return needAuth() || json(await dashboard(mockFetch));
  if (path === '/api/settings/link-preview') return needAuth() || linkPreviewFetch({ method, body, json, err, ask: async (p) => (await mockFetch(p)).json() });
  if (path === '/api/settings/first-steps') return needAuth() || firstStepsFetch({ method, body, json, err, ask: async (p) => (await mockFetch(p)).json() });
  if (path === '/api/settings/status') return needAuth() || json(serverStatus());
  if (path.startsWith('/api/settings/update')) {
    const a = needAuth(); if (a) return a;
    const s = (state.updates ||= { enabled: false, time: '04:00', start: 0 });
    if (method === 'PUT') { s.enabled = body.enabled ?? s.enabled; s.time = body.time ?? s.time; }
    if (path.endsWith('/run')) s.start = Date.now();
    if (path.endsWith('/log')) {
      const old = '=== 2026-12-26 04:07:12 ===\n ✔️  Melodex 1.3.0 (a1b2c3d): brak nowych zmian\n';
      if (u.searchParams.get('part') === 'stems') return json({ text: `=== 2026-12-26 04:09:40 ===\n ✔️  Melodex Stems 1.2.2 (a1b2c3d): brak nowych zmian\n${s.start ? '=== 2026-12-26 12:00:00 ===\n ⏳ Pobieranie Melodex Stems (a1b2c3d)...\n' : ''}` });
      const steps = [' ⏳ Pobieranie Melodex (a1b2c3d)...', ' ⏳ Środowisko Python (venv + pip)...', ' ⏳ Podmiana aplikacji...', ' ✔️  Melodex: 1.3.0 → 1.3.0 (a1b2c3d). Dane i ustawienia zachowane.'];
      return json({ text: s.start ? `${old}=== 2026-12-26 12:00:00 ===\n${steps.slice(0, 1 + Math.floor((Date.now() - s.start) / 1000)).join('\n')}\n` : old });
    }
    const part = (version, name, ms) => ({ state: 'online', version, commit: 'a1b2c3d', supported: true, pending: false, busy: false,
      last: s.start && { state: Date.now() - s.start < ms ? 'running' : 'ok', at: new Date(s.start).toISOString(), message: `${name} ${version} (a1b2c3d): brak nowych zmian` } });
    return json({ enabled: s.enabled, time: s.time, server_time: new Date().toTimeString().slice(0, 5), melodex: part('1.3.0', 'Melodex', 3000), stems: part('1.2.2', 'Melodex Stems', 6000) });
  }
  if (path === '/api/settings/stems') {
    const a = needAuth(); if (a) return a;
    if (method === 'PUT') { const { worker, ...rest } = body; Object.assign(state.stems, rest); Object.assign(STEMS_WORKER.config, worker); }
    return json({ ...state.stems, ...stemsStatus() });
  }
  if (path.startsWith('/api/settings/stems/queue')) return needAuth() || queueFetch({ path, method, body, url: u, tracks: TRACKS, json, err });
  if (path.startsWith('/api/settings/stems/')) { const r = needAuth() || stemsFetch({ path, method, body, url: u, tracks: TRACKS, json, err }); if (r) return r; }
  if (path === '/api/tracks' && method === 'GET') return listTracks(u.searchParams);
  if (path === '/api/suggest') return json({ suggestion: suggest(u.searchParams.get('q') || '') });
  if (path === '/api/categories') return json({ items: listCategories() });
  if (/^\/api\/(settings\/)?labels(\/|$)/.test(path)) return needAuth() || labelsFetch({ path, method, body, json, err, empty, tracks: visibleTracks() });
  if (path === '/api/visibility' || path === '/api/settings/visibility') return needAuth() || visibilityFetch({ path, method, body, params: u.searchParams, json, err, tracks: visibleTracks(), pub });
  const edited = editsFetch(u, path, method, body, { json, err, denied: needAuth(), pub });
  if (edited) return edited;
  const versions = versionsFetch(u, path, method, body, { json, err, track: (id) => visibleTracks().find((x) => x.id === id), on: switches, who: { admin: isAdmin(), full: canDownload(), signedIn: signedIn() } });
  if (versions) return versions;
  if ((m = /^\/api\/tracks\/(\d+)\/demo(\/info)?$/.exec(path))) {
    const t = known(Number(m[1]));
    if (!t) return err(404, 'Nie znaleziono utworu');
    if (method !== 'GET') { const a = needAuth(); if (a) return a; }
    const d = demos.get(t.id) || {};
    if (method === 'PUT') {
      if (!(body.start >= 0) || body.start + (body.duration || 30) > t.duration) return err(422, 'Demo nie mieści się w utworze');
      if (body.duration && (body.duration < 15 || body.duration > 60)) return err(422, 'Długość dema musi być w zakresie 15–60 s');
      demos.set(t.id, { manual: { start: body.start, duration: body.duration || 30 }, readyAt: Date.now() + 700 });
    } else if (method === 'DELETE') demos.set(t.id, { readyAt: Date.now() + 700 });
    else if (!m[2] && !d.readyAt) { demos.set(t.id, { ...d, readyAt: Date.now() + 700 }); return json({ status: 'processing' }, 202); }
    const now = demos.get(t.id) || {};
    const status = !now.readyAt ? 'none' : now.readyAt > Date.now() ? 'processing' : 'ready';
    const range = now.manual || (status === 'none' ? { start: null, duration: null } : { start: Math.round(t.duration * 0.35), duration: 30 });
    return json({ status, ...range, source: now.manual ? 'manual' : range.start == null ? null : 'audio', confidence: now.manual ? 1 : 0.7, ...(u.searchParams.get('clean') === 'true' ? cleanDemo(t, { stemJobs, stemKept }, u.searchParams.getAll('kinds'), isAdmin() || switches.content, range) : {}) });
  }
  if ((m = /^\/api\/tracks\/(\d+)\/key$/.exec(path))) {
    const t = visibleTracks().find((x) => x.id === Number(m[1]));
    if (!t) return err(404, 'Nie znaleziono utworu.');
    if (method === 'PUT') {
      const a = needAuth(); if (a) return a;
      mockKeys.set(t.id, { asked: true, manual: body.key });
    }
    return json(trackKey(t));
  }
  if ((m = /^\/api\/tracks\/(\d+)\/pitch(?:\/(-?\d+)(?:\/(stream|download))?)?$/.exec(path))) {
    const t = visibleTracks().find((x) => x.id === Number(m[1]));
    if (!t) return err(404, 'Nie znaleziono utworu.');
    if (!m[2] && method === 'POST') {
      const n = body && body.semitones;
      if (!Number.isInteger(n) || n === 0 || Math.abs(n) > 6) return err(422, 'Liczba półtonów musi być w zakresie −6…+6 (bez 0).');
      const key = `${t.id}:${n}`;
      const cur = pitchJob(t, n);
      if (!cur || cur.status === 'error') {
        const running = [...pitchJobs.entries()].filter(([k]) => { const [i, s] = k.split(':'); const j = pitchJob(TRACKS.find((x) => x.id === Number(i)), Number(s)); return j && (j.status === 'queued' || j.status === 'processing'); });
        if (running.length >= 4) return err(429, 'Serwer przetwarza już 4 utwory — spróbuj za chwilę.');
        pitchJobs.set(key, { start: Date.now() });
      }
      const job = pitchJob(t, n);
      return json(job, job.status === 'ready' ? 200 : 202);
    }
    if (!m[2]) {
      const items = [];
      for (let n = 6; n >= -6; n--) { const j = n && pitchJob(t, n); if (j && j.status !== 'error') items.push(j); }
      return json({ items });
    }
    const job = m[2] ? pitchJob(t, Number(m[2])) : null;
    if (!job) return err(404, 'Ta tonacja nie była zlecana.');
    if (!m[3]) return json(job);
    if (job.status !== 'ready') return err(409, 'Plik w tej tonacji nie jest jeszcze gotowy.');
    return err(404, 'W trybie mock audio jest generowane w przeglądarce.');
  }
  if ((m = /^\/api\/tracks\/(\d+)(?:\/(\w+))?$/.exec(path))) {
    const t = visibleTracks().find((x) => x.id === Number(m[1]));
    if (!t) return err(404, 'Nie znaleziono utworu.');
    const sub = m[2];
    if (!sub) {
      const n = visibleTracks().filter(inCollection).length;
      return json({ ...pub(t), labels: offered('labels') ? labelsOf(t.id) : [], sections: trackSections(), collection: inCollection(t) && n >= 3 ? { id: COLLECTION.id, name: COLLECTION.name, track_count: n } : null });
    }
    if (sub === 'versions') {
      const k = songKey(t.title);
      if (!k) return json({ items: [] });
      const me = fold(mainArtist(t.artist));
      const items = visibleTracks().filter((x) => x.id !== t.id && songKey(x.title) === k)
        .map((x) => ({ ...pub(x), same_artist: fold(mainArtist(x.artist)) === me }))
        .sort((a, b) => (b.same_artist - a.same_artist) || (b.downloads - a.downloads) || a.title.localeCompare(b.title, 'pl'));
      return json({ items: items.slice(0, 24) });
    }
    if (sub === 'matches') {
      if (!offered('matching')) return err(404, 'Podpowiedzi, co pasuje do utworu, są wyłączone');
      return json(matchesOf(t, { tracks: visibleTracks(), keyOf: switches.pitch ? knownKey : null, bpmOf: switches.bpm ? bpmOf : null, songOf: (x) => songKey(x.title), artistOf: (x) => mainArtist(x.artist), pub, limit: Number(u.searchParams.get('limit')) || 12 }));
    }
    if (sub === 'voice') return offered('voice') ? json(trackVoice(t, stemJob(t))) : err(404, 'Dopasowanie tonacji do głosu jest wyłączone');
    if (sub === 'similar') { // co siódmy utwór nie ma analizy, a przy 13 Navidrome nie odpowiada
      if (t.id === 13) return err(503, 'Navidrome nie odpowiada');
      const limit = Number(u.searchParams.get('limit')) || 12;
      const items = t.id % 7 ? visibleTracks().filter((x) => x.id !== t.id && songKey(x.title) !== songKey(t.title)).sort((a, b) => ((a.id * t.id * 31) % 97) - ((b.id * t.id * 31) % 97)) : [];
      return json({ items: items.slice(0, limit).map((x, i) => ({ ...pub(x), similarity: Math.max(0, 0.98 - i * 0.01) })) });
    }
    if (sub === 'path') { // jak przy podobnych: 13 to awaria, co siódmy bez analizy; dwóch utworów drogi nie ma w bibliotece
      const end = visibleTracks().find((x) => x.id === Number(u.searchParams.get('to'))), n = Number(u.searchParams.get('count'));
      if (!end) return err(404, 'Nie znaleziono utworu');
      if (t.id === 13) return err(503, 'Navidrome chwilowo nie odpowiada');
      if (!(t.id % 7) || !(end.id % 7)) return err(409, 'Nie da się ułożyć drogi między tymi utworami. Któregoś nie ma w Navidrome albo nie jest tam jeszcze zanalizowany.');
      const middle = visibleTracks().filter((x) => x.id !== t.id && x.id !== end.id).slice(0, n - 4);
      return json({ items: [t, ...middle, end].map(pub), total: middle.length + 4 });
    }
    if (sub === 'waveform') { await sleep(300); return json(waveform(t)); }
    if (sub === 'play' && method === 'POST') { t.plays++; logUse('play', t); return empty(204); }
    if (sub === 'cover') return err(404, 'Brak okładki.');
    return err(404, 'Nie znaleziono.');
  }
  if (path === '/api/download/zip' && method === 'POST') {
    const ids = (body && body.ids) || [];
    if (!ids.length) return err(422, 'Lista ids jest pusta.');
    if (ids.length > 200) return err(422, 'Maksymalnie 200 utworów w jednym archiwum.');
    const why = takeDownloads(ids.map((id) => `/api/tracks/${id}/download`));
    if (why) return err(429, why);
    const files = ids.map((id) => TRACKS.find((t) => t.id === id)).filter(Boolean).map((t) => {
      t.downloads++;
      return { name: `${t.artist} - ${t.title}.${t.format}.txt`, data: new TextEncoder().encode(`Melodex – plik demonstracyjny (tryb mock)\n${t.artist} – ${t.title}\n`) };
    });
    const blob = makeZip(files);
    const name = `melodex-${files.length}-utworow.zip`;
    return new Response(blob, { status: 200, headers: {
      'Content-Type': 'application/zip', 'Content-Length': String(blob.size),
      'Content-Disposition': `attachment; filename="${name}"; filename*=UTF-8''${encodeURIComponent(name)}`,
    } });
  }
  if (path === '/api/artists') {
    const map = new Map();
    for (const t of visibleTracks()) {
      const key = mainArtist(t.artist);
      const a = map.get(key) || { name: key, track_count: 0, total_duration: 0, cover_track_id: null };
      a.track_count++; a.total_duration += t.duration;
      if (!a.cover_track_id && t.has_cover && t.cover_url && t.cover_url.startsWith('data:')) a.cover_track_id = t.id;
      map.set(key, a);
    }
    return json({ items: [...map.values()].sort((a, b) => a.name.localeCompare(b.name, 'pl')) });
  }
  if (path === '/api/genres') return json({ items: bucket(visibleTracks(), (t) => t.genre).map(({ name, count }) => ({ name, track_count: count })) });
  if (path === '/api/stats') return json(computeStats());
  if (path === '/api/scan' && method === 'GET') return json(scanStatus());
  if (path === '/api/scan' && method === 'POST') {
    const a = needAuth(); if (a) return a;
    if (scanStatus().running) return err(409, 'Skanowanie już trwa.');
    startScanState();
    return json(scanStatus(), 202);
  }

  // ---- admin ----
  if (path === '/api/admin/me') return json({ authenticated: isAdmin() });
  if (path === '/api/settings') {
    const a = needAuth(); if (a) return a;
    const out = () => { const uploads_folder = uploadsFolder(state.settings); return json({ ...state.settings, uploads_folder }); };
    if (method === 'GET') return out();
    if (method === 'PUT') {
      const dirs = Array.isArray(body && body.library_dirs) ? body.library_dirs : null;
      const interval = body && body.scan_interval;
      if (!dirs) return err(422, 'Pole library_dirs jest wymagane.');
      for (const d of dirs) {
        if (d === UPLOADS_OWN) continue;
        if (!inRoots(d)) return err(422, `Folder poza dozwolonymi lokalizacjami: ${d}`);
        if (!dirExists(d)) return err(422, `Folder nie istnieje: ${d}`);
      }
      if (![0, 15, 30, 60, 360, 1440].includes(interval) && !(Number.isInteger(interval) && interval >= 0)) {
        return err(422, 'Nieprawidłowy interwał skanowania.');
      }
      state.settings = { ...state.settings, library_dirs: [...new Set(dirs)], scan_interval: interval };
      startScanState();
      return out();
    }
  }
  if (path === '/api/fs') {
    const a = needAuth(); if (a) return a;
    const p = u.searchParams.get('path');
    if (!p) return json({ path: null, parent: null, dirs: state.settings.allowed_roots.map((r) => ({ name: r, path: r })) });
    const norm = p.replace(/\/+$/, '') || '/';
    if (!inRoots(norm)) return err(422, `Ścieżka poza dozwolonymi lokalizacjami: ${norm}`);
    if (!dirExists(norm)) return err(404, `Folder nie istnieje: ${norm}`);
    const isRoot = state.settings.allowed_roots.includes(norm);
    const parent = isRoot ? null : norm.slice(0, norm.lastIndexOf('/')) || null;
    return json({ path: norm, parent, dirs: (FS[norm] || []).map((name) => ({ name, path: `${norm}/${name}` })) });
  }
  return err(404, `Mock: brak endpointu ${method} ${path}`);
}

// ---------- synthetic audio ----------
const audioCache = new Map();

/** Plik miksera: kanały 0-1 „wokal” (ton 440 Hz), 2-3 podkład. */
function quadWav(seed, seconds = 24, rate = 22050) {
  const pcm = new Int16Array(wavBuffer(seed, seconds, rate), 44), n = pcm.length;
  const buf = new ArrayBuffer(44 + n * 8), v = new DataView(buf), out = new Int16Array(buf, 44);
  new Uint8Array(buf).set(new Uint8Array(wavBuffer(seed, 0, rate), 0, 44));
  v.setUint32(4, 36 + n * 8, true); v.setUint16(22, 4, true); v.setUint32(28, rate * 8, true); v.setUint16(32, 8, true); v.setUint32(40, n * 8, true);
  for (let i = 0; i < n; i++) {
    out[i * 4] = out[i * 4 + 1] = Math.sin(2 * Math.PI * 440 * i / rate) * 9000;
    out[i * 4 + 2] = out[i * 4 + 3] = pcm[i];
  }
  return new Blob([buf], { type: 'audio/wav' });
}

const makeWav = (...a) => new Blob([wavBuffer(...a)], { type: 'audio/wav' });
function wavBuffer(seed, seconds = 24, rate = 22050) {
  const n = seconds * rate;
  const data = new Int16Array(n);
  const r = mulberry32(seed);
  const root = 110 * 2 ** (Math.floor(r() * 12) / 12);
  const prog = [0, 5, 7, 3].map((x) => (x === 3 ? 9 : x)); // I–IV–V–vi
  const bpm = 112 + Math.floor(r() * 20);
  const beat = 60 / bpm;
  for (let i = 0; i < n; i++) {
    const t = i / rate;
    const b = t / beat;
    const bar = Math.floor(b / 4) % 4;
    const chordRoot = root * 2 ** (prog[bar] / 12);
    const bt = (b % 1) * beat; // time inside beat
    // kick
    const kick = Math.sin(2 * Math.PI * (50 + 90 * Math.exp(-bt * 30)) * bt) * Math.exp(-bt * 9) * 0.55;
    // hi-hat on off-beats
    const ob = ((b + 0.5) % 1) * beat;
    const hat = (r() * 2 - 1) * Math.exp(-ob * 60) * 0.12;
    // bass
    const bass = Math.sin(2 * Math.PI * chordRoot / 2 * t) * 0.22 * (0.6 + 0.4 * Math.exp(-bt * 4));
    // arpeggio (16th notes over major/minor triad)
    const step = Math.floor(b * 4) % 4;
    const minor = prog[bar] === 9;
    const iv = [0, minor ? 3 : 4, 7, 12][step];
    const f = chordRoot * 2 * 2 ** (iv / 12);
    const at = ((b * 4) % 1) * beat / 4;
    const env = Math.exp(-at * 14);
    const arp = (Math.sin(2 * Math.PI * f * t) + 0.4 * Math.sin(4 * Math.PI * f * t) + 0.2 * Math.sin(6 * Math.PI * f * t)) * env * 0.16;
    // pad
    const pad = (Math.sin(2 * Math.PI * chordRoot * 2 * t) + Math.sin(2 * Math.PI * chordRoot * 3 * t) * 0.5) * 0.05;
    const fade = Math.min(1, t * 2, (seconds - t) * 2);
    data[i] = Math.max(-1, Math.min(1, (kick + hat + bass + arp + pad) * fade)) * 32000;
  }
  const buf = new ArrayBuffer(44 + n * 2);
  const v = new DataView(buf);
  const str = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  str(0, 'RIFF'); v.setUint32(4, 36 + n * 2, true); str(8, 'WAVE');
  str(12, 'fmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  str(36, 'data'); v.setUint32(40, n * 2, true);
  new Int16Array(buf, 44).set(data);
  return buf;
}

/** blob: URL with a ~24 s synthetic loop for the given track. Keeps at most 3 cached. */
export function mockStreamUrl(track) {
  if (track.mix) return URL.createObjectURL(quadWav(track.id * 31337));
  if (audioCache.has(track.id)) return audioCache.get(track.id);
  const url = URL.createObjectURL(makeWav(track.id * 31337));
  audioCache.set(track.id, url);
  if (audioCache.size > 3) {
    const [oldId, oldUrl] = audioCache.entries().next().value;
    audioCache.delete(oldId);
    URL.revokeObjectURL(oldUrl);
  }
  return url;
}

/** Okładka wykonawcy (cover_track_id) w trybie mock: data:-URL utworu lub null -> placeholder. */
export function mockCoverUrl(id) {
  const t = TRACKS.find((x) => x.id === id);
  return t && t.cover_url && t.cover_url.startsWith('data:') ? t.cover_url : null;
}

export async function mockTrackFile(track) {
  const t = TRACKS.find((x) => x.id === track.id), why = takeDownloads([track.download_url]);
  if (why) throw new Error(why);
  if (t) t.downloads++;
  return { blob: makeWav(track.id * 31337, 8), filename: `${track.artist} - ${track.title} (demo).wav` };
}

// ---------- minimal ZIP (store, no compression) ----------
const CRC_TABLE = (() => {
  const tbl = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    tbl[n] = c >>> 0;
  }
  return tbl;
})();
function crc32(bytes) {
  let c = 0xffffffff;
  for (let i = 0; i < bytes.length; i++) c = CRC_TABLE[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
function makeZip(files) {
  const enc = new TextEncoder();
  const parts = [];
  const central = [];
  let offset = 0;
  for (const f of files) {
    const name = enc.encode(f.name.replace(/[\\/:*?"<>|]/g, '_'));
    const crc = crc32(f.data);
    const lh = new DataView(new ArrayBuffer(30));
    lh.setUint32(0, 0x04034b50, true); lh.setUint16(4, 20, true); lh.setUint16(6, 0x0800, true);
    lh.setUint16(8, 0, true); lh.setUint32(14, crc, true);
    lh.setUint32(18, f.data.length, true); lh.setUint32(22, f.data.length, true);
    lh.setUint16(26, name.length, true);
    parts.push(lh.buffer, name, f.data);
    const ch = new DataView(new ArrayBuffer(46));
    ch.setUint32(0, 0x02014b50, true); ch.setUint16(4, 20, true); ch.setUint16(6, 20, true);
    ch.setUint16(8, 0x0800, true); ch.setUint32(16, crc, true);
    ch.setUint32(20, f.data.length, true); ch.setUint32(24, f.data.length, true);
    ch.setUint16(28, name.length, true); ch.setUint32(42, offset, true);
    central.push(ch.buffer, name);
    offset += 30 + name.length + f.data.length;
  }
  const cdSize = central.reduce((a, p) => a + (p.byteLength ?? p.length), 0);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true); end.setUint16(8, files.length, true); end.setUint16(10, files.length, true);
  end.setUint32(12, cdSize, true); end.setUint32(16, offset, true);
  return new Blob([...parts, ...central, end.buffer], { type: 'application/zip' });
}
