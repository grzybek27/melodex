// Atrapa zapisywania w plikach i kosza (docs/API.md, /api/settings/files). Zadania trwają naprawdę, po STEP na plik.
const STEP = 220;
// &files=on → zapis w plikach jest od razu włączony. Nazwa podmienianego pliku decyduje o wyniku: „uszkodzony”, „inna-dlugosc”, „gorszy”.
const cfg = { on: new URLSearchParams(location.search).get('files') === 'on', asr: false, tools: true };
export const filesOn = () => cfg.on;
export const filesFeatures = (admin) => (admin && cfg.on && cfg.tools ? ['file_tools'] : []);
/** Utwory przeniesione do kosza wprost ze sklepu. */
export const trashed = new Set();
const sends = new Map();
const BIN = 'melodex-kosz';
let binFolder = null;
let pending = null, copies = null, writes = [], trash = [], job = null, next = 1;
const MUSIC = '/mnt/muzyka';
const LYRICS = 'Pierwsza linijka tej piosenki / a to już jej druga linijka';

const mark = (x) => `m${x.id}`;
function seed(tracks) {
  const of = (i, t) => {
    const all = [{ field: 'title', old: `${t.title} (Official Video)`, new: t.title }, { field: 'artist', old: t.artist.toUpperCase(), new: t.artist }, { field: 'album', old: null, new: t.album || 'Składanka' },
      { field: 'year', old: 1999, new: t.year || 2004 }, { field: 'genre', old: 'Other', new: t.genre || 'Dance' }, { field: 'cover', old: i % 2 === 0, new: true }, { field: 'lyrics', old: null, new: LYRICS, timed: i % 3 === 0, source: 'manual' }];
    return i === 0 ? all : all.filter((_, k) => (k + i) % 4 === 0);
  };
  pending = tracks.slice(0, 27).map((t, i) => ({ id: t.id, track: t, path: `${MUSIC}/${i % 5 ? 'Muzyka' : 'Bardzo długa nazwa folderu z albumami i składankami 2004-2026'}/${t._file}`, fields: of(i, t) }));
  pending.push({ id: tracks[30].id, asr: true, track: tracks[30], path: `${MUSIC}/Muzyka/${tracks[30]._file}`, fields: [{ field: 'lyrics', old: null, new: LYRICS, timed: true, source: 'asr' }] });
  copies = tracks.slice(31, 36).map((t, i) => ({ id: t.id + 500000, title: t.title, artist: t.artist, path: `${MUSIC}/Pobrane/${t._file}`, format: 'mp3', bitrate: i % 2 ? 128 : 192, size: Math.round(t.duration * 16000),
    kept: { id: t.id, title: t.title, artist: t.artist, path: `${MUSIC}/FLAC/${t._file.replace(/\.\w+$/, '.flac')}`, format: 'flac', bitrate: 936, size: Math.round(t.duration * 117000) } }));
}

const ACT = {
  write(p) { pending = pending.filter((x) => x !== p); writes.unshift({ id: next++, track_id: p.id, title: p.track.title, artist: p.track.artist, at: new Date().toISOString(), path: p.path, fields: p.fields, can_undo: true, from: p }); },
  undo(w) { writes = writes.filter((x) => x !== w); pending.unshift(w.from); },
  trash(c) { if (c.kind === 'track') trashed.add(c.id); copies = copies.filter((x) => x !== c); job.made.push(next); trash.unshift({ id: next++, kind: c.kind || 'copy', file: `${MUSIC}/.${BIN}/0a1b2c3d-${c.path.split('/').pop()}`, title: c.title, artist: c.artist, path: c.path, size: c.size, at: new Date().toISOString(), kept: c.kept, from: c }); },
  restore(t) {
    trash = trash.filter((x) => x !== t);
    if (t.kind === 'track') trashed.delete(t.from.id);
    else if (t.kind === 'swap') { const { track } = t.from, was = { format: track.format, bitrate: track.bitrate, size: track.size }; Object.assign(track, t.from.old); ACT.swap({ ...t.from, now: { ...track }, old: was }); }
    else if (!t.from.decided) copies.unshift(t.from);
  },
  swap(c) { Object.assign(c.track, c.now); job.made.push(next); trash.unshift({ id: next++, kind: 'swap', title: c.title, artist: c.artist, path: c.path, file: `${MUSIC}/.${BIN}/0a1b2c3d-${c.path.split('/').pop()}`, size: c.old.size, at: new Date().toISOString(), kept: { id: c.id, title: c.title, artist: c.artist, path: c.path }, from: c }); },
  delete(t) { trash = trash.filter((x) => x !== t); },
};
function settle() {
  if (!job || job.finished_at) return;
  const due = Math.min(job.queue.length, Math.floor((Date.now() - job.start) / STEP));
  while (job.at < due && !job.finished_at) {
    const x = job.queue[job.at++], label = `${x.artist || x.track.artist} – ${x.title || x.track.title}`;
    if (x.title?.includes('zajęty') || (job.kind === 'write' && job.at === 3)) { job.failed += 1; job.errors.push({ id: x.id, label, message: 'Plik jest teraz otwarty w innym programie. Spróbuj później.' }); } else { ACT[job.kind](x); job.done += 1; }
    if (job.stopping) break;
  }
  if (job.at >= job.queue.length || job.stopping) job.finished_at = new Date().toISOString();
}
const jobOut = () => {
  if (!job) return null;
  const { queue, at, start, ...j } = job, x = !job.finished_at && queue[at];
  return { ...j, current: x ? `${x.artist || x.track.artist} – ${x.title || x.track.title}` : null };
};

/** Zbędne kopie z „Porównaj kopie”. */
export function dropCopies(files) {
  job = { kind: 'trash', total: files.length, done: 0, failed: 0, errors: [], made: [], started_at: new Date().toISOString(), finished_at: null, stopping: false, halted: null, at: 0, start: Date.now(),
    queue: files.map((f) => ({ id: f.track.id, decided: true, title: f.track.title, artist: f.track.artist, path: f.path, size: f.track.size, kept: f.kept })) };
  return jobOut();
}

export function filesFetch({ path, method, body, params, tracks, pub, json, err }) {
  if (!pending) seed(tracks);
  settle();
  const sub = path.slice('/api/settings/files'.length), busy = job && !job.finished_at;
  if (!sub && method === 'PUT') Object.assign(cfg, body);
  const waiting = pending.filter((p) => cfg.asr || !p.asr), sum = (l) => l.reduce((n, x) => n + x.size, 0);
  const folders = () => [{ path: `${MUSIC}`, state: 'ok', message: null, help: null },
    { path: '/mnt/archiwum', state: 'readonly', message: 'Folder jest podłączony tylko do odczytu.', help: 'Na serwerze Proxmox wyłącz „Read-only” przy tym folderze w zasobach kontenera (w pliku ustawień to „ro=1”), a potem uruchom kontener ponownie.' }];
  const state = () => json({ ...cfg, folders: cfg.on && !busy ? folders() : null, job: jobOut(), pending: cfg.on && !busy ? waiting.length : null, copies: cfg.on && !busy ? copies.length : null,
    history: { total: writes.length, bytes: writes.length * 41000 }, trash: { total: trash.length, bytes: sum(trash), folder: binFolder, places: binFolder ? [`${binFolder}/${BIN}`] : [`${MUSIC}/.${BIN}`, `/mnt/archiwum/.${BIN}`], problem: null, apart: binFolder && cfg.on && !busy ? ['/mnt/archiwum'] : [] } });
  const start = (kind, queue) => {
    if (busy) return err(409, 'Poczekaj, aż skończy się poprzednie zadanie.');
    if (!queue.length || queue.includes(undefined)) return err(409, 'Lista zmieniła się w tej chwili. Sprawdź ją jeszcze raz.');
    job = { kind, total: queue.length, done: 0, failed: 0, errors: [], made: [], started_at: new Date().toISOString(), finished_at: null, stopping: false, halted: null, queue, at: 0, start: Date.now() };
    return json({ job: jobOut() }, 202);
  };
  const from = Number(params.get('offset')) || 0, page = (l) => l.slice(from, from + (Number(params.get('limit')) || 20)).map(({ from: _, asr, ...x }) => x);
  const find = (l) => body.ids.map((id) => l.find((x) => x.id === id));
  if (!sub) return state();
  if (sub === '/job' && method !== 'DELETE') return json({ job: jobOut() });
  const plain = (t) => ({ id: t.id, title: t.title, artist: t.artist, path: `${MUSIC}/Muzyka/${t._file}`, size: t.size });
  if (sub === '/trash/tracks') return start('trash', body.tracks.map((id) => { const t = tracks.find((x) => x.id === id); return t && { ...plain(t), kind: 'track', kept: null }; }));
  if (sub.startsWith('/replace')) {
    const [, , id, act] = sub.split('/'), s = sends.get(id);
    if (!id) { const key = String(next++).padStart(32, '0'); sends.set(key, { ...body, received: 0 }); return json({ id: key, received: 0 }, 201); }
    if (!s) return err(404, 'Serwer nie pamięta już tego przesyłania. Zacznij je od nowa.');
    if (method === 'DELETE') { sends.delete(id); return new Response(null, { status: 204 }); }
    if (method === 'PUT') { s.received = Math.min(s.size, s.received + body.bytes); return json({ received: s.received }); }
    if (method === 'GET') return json({ id, name: s.name, size: s.size, received: s.received });
    const t = tracks.find((x) => x.id === s.track_id), format = s.name.split('.').pop().toLowerCase(), worse = s.name.includes('gorszy'), long = s.name.includes('inna-dlugosc');
    const now = { format, bitrate: worse ? 96 : format === 'flac' ? 936 : 320, size: Math.round(t.duration * (worse ? 12000 : 117000)) };
    if (act === 'check') {
      if (s.name.includes('uszkodzony')) return err(422, 'Tego pliku nie da się odtworzyć. To nie jest nagranie albo plik jest uszkodzony.');
      return json({ id, track_id: t.id, old: { ...pub(t) }, new: { ...now, duration: t.duration + (long ? 41 : 0), title: 'track01', artist: 'Unknown', sample_rate: 44100 }, warnings: [...(long ? ['length'] : []), ...(worse ? ['bitrate'] : [])], same_as: null });
    }
    sends.delete(id);
    return start('swap', [{ ...plain(t), track: t, now, old: { format: t.format, bitrate: t.bitrate, size: t.size } }]);
  }
  if (sub === '/job') { if (busy) job.stopping = true; else job = null; return json({ job: jobOut() }); }
  if (sub === '/check') return json({ folders: folders() });
  if (sub === '/pending') return json({ total: waiting.length, mark: `p${waiting.length}`, items: page(waiting).map((p) => ({ track: pub(p.track), path: p.path, mark: mark(p), fields: p.fields })) });
  if (sub === '/write') return start('write', body.items ? body.items.map((i) => waiting.find((p) => p.id === i.id)) : waiting);
  if (sub === '/history') { if (method === 'DELETE') { writes = []; return state(); } return json({ total: writes.length, bytes: writes.length * 41000, items: page(writes) }); }
  if (sub === '/history/undo') return start('undo', find(writes));
  if (sub === '/copies') return json({ total: copies.length, bytes: sum(copies), mark: `c${copies.length}`, items: page(copies) });
  if (sub === '/trash' && method === 'POST') return start('trash', body.ids ? find(copies) : [...copies]);
  if (sub === '/trash' && method === 'PUT') {
    if (body.folder && !/^\/mnt(\/|$)/.test(body.folder)) return err(422, `Kosz ${body.folder} jest na innym dysku niż Twoja muzyka, a Melodex nie kopiuje plików między dyskami. Wybierz kosz na tym samym dysku albo udziale co muzyka.`);
    binFolder = body.folder;
    return state();
  }
  if (sub === '/trash') return json({ total: trash.length, bytes: sum(trash), items: page(trash) });
  if (sub === '/trash/restore') return start('restore', find(trash));
  if (sub === '/trash/delete') return body.confirm === 'na zawsze' ? start('delete', find(trash)) : err(422, 'Brak potwierdzenia');
  return err(404, 'Not Found');
}
