// Atrapa nazw plików z opisu (docs/API.md, /api/settings/filenames).
import { filesOn } from './files-mock.js';

const STEP = 180, FOLDER = '/mnt/muzyka/Muzyka';
let on = false, pending = null, done = [], job = null, next = 1;

function seed(tracks) {
  pending = tracks.slice(0, 26).map((t, i) => {
    const ext = t.format, clean = `${t.artist} - ${t.title}`.replace(/[\\/]/g, '-').replace(/[<>:"|?*]/g, ' ');
    const old = [`${String(i + 1).padStart(2, '0')}. ${t.title}`, `${t.title.toLowerCase().replaceAll(' ', '_')}-${t.artist.toLowerCase().replaceAll(' ', '_')}_(www.pobieralnia.example)_320kbps`, `track${i + 1}`][i % 3];
    return { id: t.id, mark: `n${t.id}`, track: t, folder: i % 5 ? FOLDER : '/mnt/muzyka/Bardzo długa nazwa folderu z albumami i składankami 2004-2026', old: `${old}.${ext}`, new: `${clean}${i === 4 ? ' (2)' : ''}.${ext}` };
  });
}
function settle() {
  if (!job || job.finished_at) return;
  const due = Math.min(job.queue.length, Math.floor((Date.now() - job.start) / STEP));
  while (job.at < due) {
    const x = job.queue[job.at++];
    if (job.kind === 'rename' && job.at === 3) { job.failed += 1; job.errors.push({ id: x.id, label: `${x.track.artist} – ${x.track.title}`, message: 'Plik jest teraz otwarty w innym programie. Spróbuj później.' }); } else {
      if (job.kind === 'rename') { pending = pending.filter((p) => p !== x); done.unshift({ id: next++, track_id: x.id, title: x.track.title, artist: x.track.artist, at: new Date().toISOString(), folder: x.folder, old: x.old, new: x.new, can_undo: true, from: x }); } else { done = done.filter((p) => p !== x); pending.unshift(x.from); }
      job.done += 1;
    }
    if (job.stopping) break;
  }
  if (job.at >= job.queue.length || job.stopping) job.finished_at = new Date().toISOString();
}
const jobOut = () => {
  if (!job) return null;
  const { queue, at, start, ...j } = job, x = !job.finished_at && queue[at], t = x && (x.track || x);
  return { ...j, current: t ? `${t.artist} – ${t.title}` : null };
};
/** Zatrzymanie i zamknięcie idą wspólną trasą /api/settings/files/job. null: to nie nasze zadanie. */
export function filenamesStop() {
  if (!job) return null;
  settle();
  if (job.finished_at) { job = null; return { job: null }; }
  job.stopping = true;
  return { job: jobOut() };
}

export function filenamesFetch({ path, method, body, params, tracks, pub, json, err }) {
  if (!pending) seed(tracks);
  settle();
  const sub = path.slice('/api/settings/filenames'.length), busy = !!job && !job.finished_at;
  const state = () => json({ on, files: filesOn(), busy, job: jobOut(), pending: on && filesOn() && !busy ? pending.length : null, history: done.length });
  const start = (kind, queue) => {
    if (busy) return err(409, 'Poczekaj, aż skończy się poprzednie zadanie.');
    if (!queue.length || queue.includes(undefined)) return err(409, 'Lista zmieniła się w tej chwili. Sprawdź ją jeszcze raz.');
    job = { kind, total: queue.length, done: 0, failed: 0, errors: [], started_at: new Date().toISOString(), finished_at: null, stopping: false, halted: null, queue, at: 0, start: Date.now() };
    return json({ job: jobOut() }, 202);
  };
  const from = Number(params.get('offset')) || 0, page = (l) => l.slice(from, from + (Number(params.get('limit')) || 20));
  if (!sub) {
    if (method === 'PUT') { if (body.on && !filesOn()) return err(409, 'Najpierw włącz „Zapisywanie w plikach”.'); on = body.on; }
    return state();
  }
  if (sub === '/history' && method === 'DELETE') { done = []; return state(); }
  if (sub === '/history') return json({ total: done.length, items: page(done).map(({ from: _, ...x }) => x) });
  if (!on || !filesOn()) return err(409, 'Zmienianie nazw plików jest wyłączone.');
  if (sub === '/pending') return json({ total: pending.length, mark: `all${pending.length}`, items: page(pending).map((x) => ({ ...x, track: pub(x.track) })) });
  if (sub === '/rename') return start('rename', body.items ? body.items.map((i) => pending.find((p) => p.id === i.id)) : [...pending]);
  if (sub === '/history/undo') return start('unrename', body.ids.map((id) => done.find((x) => x.id === id)));
  return err(404, 'Not Found');
}
