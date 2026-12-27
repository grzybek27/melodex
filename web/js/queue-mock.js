// Atrapa kolejki kontenera separacji (docs/API.md, StemsQueue i QueueView). Woła ją mock.js.
// Stan wybiera adres: ?mock=1&queue=empty|paused|failed|many|old|outdated|offline|not_installed; bez tego kolejka pracuje.
import { fold } from './util.js';

const MODE = new URLSearchParams(location.search).get('queue') || '';
const GB = 1024 ** 3, START = Date.now();
const PACE = { stems: 3.5, lyrics: 0.66 };
const FAILED_MANY = ['Zabrakło pamięci w kontenerze separacji. Przydziel mu więcej RAM i spróbuj ponownie.', 'Nie da się odczytać tego pliku. Sprawdź, czy utwór się odtwarza.',
  'Nie udało się rozpoznać tekstu.'];
let db = null;

const ref = (x) => `${x.kind}:${x.key}`;
const job = (t, i, more = {}) => ({ kind: i % 2 ? 'lyrics' : 'stems', key: `${t.id}_${i + 1}`, track_id: t.id, title: t.title, artist: t.artist, cover_url: t.cover_url,
  part: false, duration: 200, background: false, ...more });

function build(tracks) {
  const at = (i) => tracks[i % tracks.length];
  const s = { paused: MODE === 'paused', now: [], waiting: [], failed: [], library: 0,
    recent: Array.from({ length: 20 }, (_, i) => ({ ...job(at(i + 20), i), seconds: i % 2 ? 132 : 700, finished: new Date(START - (i + 1) * 13 * 60e3).toISOString() })) };
  if (MODE === 'empty') return { ...s, recent: [] };
  s.now = [job(at(0), 0)];
  if (MODE === 'many') {
    s.waiting = Array.from({ length: 3000 }, (_, i) => job(at(i + 1), i + 1, i < 4 ? {} : { kind: 'lyrics', background: i >= 20 }));
    s.library = 2980;
  } else s.waiting = Array.from({ length: 12 }, (_, i) => job(at(i + 1), i + 1, { part: i === 1, background: i > 6 }));
  s.failed = MODE === 'failed' ? FAILED_MANY.map((error, i) => ({ ...job(at(i + 13), i + 13, i < 2 ? { kind: 'stems' } : { kind: 'lyrics' }), error, retry: i !== 1 }))
    : [{ ...job(at(13), 13), error: 'Nie udało się rozpoznać tekstu', retry: true }];
  return s;
}

function view(s, get) {
  const old = MODE === 'old', pace = old ? { stems: null, lyrics: null } : PACE;
  const passed = (Date.now() - START) / 1000, progress = old ? Math.min(0.9, 0.42 + passed / 100) : 0.42;
  const now = s.now.map((x) => ({ ...x, progress, elapsed: old ? null : Math.round(310 + passed), left: old ? null : 428 }));
  let ahead = old && now.length ? null : now.length * 428;
  const all = s.waiting.map((x, i) => {
    const takes = old ? null : Math.round(pace[x.kind] * x.duration), starts = ahead;
    ahead = ahead == null || takes == null ? null : ahead + takes;
    return { ...x, position: i + 1, starts_in: s.paused ? null : starts, takes };
  });
  const kind = get('kind') || 'all', words = fold(get('q') || '').split(/\s+/).filter(Boolean), offset = Number(get('offset') || 0);
  const found = all.filter((x) => (kind === 'all' || x.kind === kind) && words.every((w) => fold(`${x.title} ${x.artist}`).split(/[^\p{L}\p{N}]+/u).some((n) => n.startsWith(w))));
  return { state: 'online', paused: s.paused, now, waiting: { total: all.length, matched: found.length, offset, items: found.slice(offset, offset + Number(get('limit') || 25)) },
    failed: { total: s.failed.length, items: s.failed }, recent: old ? null : s.recent, seconds: ahead, pace, library: all.filter((x) => x.background).length && s.library, until: null, worker: worker() };
}
const worker = () => ({ version: '1.2.2', cpus: 4, threads: 0, cpu: null, memory: { total: 8 * GB, available: 5 * GB }, disk: { total: 20 * GB, free: 15 * GB }, active: 'stems', queued: 3 });

/** Kształt sprzed pełnego widoku (GET /queue i odpowiedzi zmian). */
function plain(s) {
  const items = [...s.now.map((x) => ({ ...x, status: 'processing', progress: 0.42, error: null })), ...s.waiting.map((x) => ({ ...x, status: 'queued', progress: 0, error: null })),
    ...s.failed.map((x) => ({ ...x, status: 'error', progress: 0 }))].map(({ cover_url: _c, retry: _r, ...x }) => x);
  return { state: 'online', paused: s.paused, total: items.length, items: items.slice(0, 200) };
}

export function queueFetch({ path, method, body, url, tracks, json, err }) {
  db ||= build(tracks);
  const rest = path.slice('/api/settings/stems/queue'.length), off = ['offline', 'not_installed', 'outdated'].includes(MODE);
  if (rest === '/view') globalThis.__queueAsks = (globalThis.__queueAsks || 0) + 1; // QA: ukryta karta nie odpytuje
  if (off && method === 'GET') {
    if (!rest) return json({ state: MODE, paused: false, total: 0, items: [] });
    return json({ state: MODE, paused: false, now: [], waiting: { total: 0, matched: 0, offset: 0, items: [] }, failed: { total: 0, items: [] }, recent: null, seconds: null,
      pace: { stems: null, lyrics: null }, library: 0, until: null, worker: MODE === 'outdated' ? worker() : null });
  }
  if (off) return MODE === 'outdated' ? err(409, 'Zaktualizuj kontener separacji, żeby zarządzać kolejką') : err(503, 'Kontener separacji nie odpowiada');
  if (rest === '/view') return json(view(db, (k) => url.searchParams.get(k)));

  const first = (keys) => {
    const moved = keys.map((k) => db.waiting.find((x) => ref(x) === k)).filter(Boolean);
    db.waiting = [...moved.map((x) => ({ ...x, background: false })), ...db.waiting.filter((x) => !moved.includes(x))];
    return moved.length;
  };
  const remove = (keys) => {
    const gone = new Set(keys);
    for (const part of ['now', 'waiting', 'failed']) db[part] = db[part].filter((x) => !gone.has(ref(x)));
    if (!db.now.length && !db.paused && db.waiting.length) db.now = [db.waiting.shift()];
    return keys.length;
  };
  if (rest === '/batch') {
    const keys = body.failed ? db.failed.map(ref) : body.items.map(ref);
    let done, message = 'Część zadań już nie czeka';
    if (body.action === 'first') done = first(keys);
    else if (body.action === 'remove') done = remove(keys);
    else {
      const again = db.failed.filter((x) => keys.includes(ref(x)) && x.retry);
      db.failed = db.failed.filter((x) => !again.includes(x));
      db.waiting.push(...again.map(({ error: _e, retry: _r, ...x }) => x));
      done = again.length; message = 'Tego nie da się już ponowić: utwór zniknął albo nikt nie czeka na wynik.';
    }
    return json({ done, skipped: keys.length - done, message: done < keys.length ? message : null });
  }
  if (method === 'PUT') db.paused = body.paused;
  else if (!rest && method === 'DELETE') { db.waiting = []; db.failed = []; db.library = 0; }
  else if (rest) {
    const [, kind, key, up] = rest.split('/');
    if (up) { if (!first([`${kind}:${key}`])) return err(409, 'To zadanie już nie czeka'); } else remove([`${kind}:${key}`]);
  }
  return json(plain(db));
}
