// Atrapa wgrywania utworów (docs/API.md, „Wgrywanie utworów”). Ustawienia, listę i odpowiedzi podaje przez mock.js, a wysyłanie z postępem przez send().
// &uploads=on → wgrywanie jest włączone i coś już wgrano. O wyniku decyduje nazwa pliku:
//   „uszkodzony” nie jest dźwiękiem, „powtórka” już jest w sklepie, „duże-części” trafia na pośrednika z limitem 512 KB, „bez-sieci” gubi połączenie, dopóki trwa window.__offline;
//   tylko za pierwszym razem dla każdego pliku: „zrywa” gubi połączenie w połowie, „pełny” trafia na brak miejsca, „wygasa” na koniec sesji, „odłączony” na odłączony dysk.
// window.__hold zatrzymuje wysyłanie w miejscu, żeby test mógł się przyjrzeć.
import { arrived } from './visibility-mock.js';

export const UPLOADS_PATHS = /^\/api\/(settings\/)?uploads(\/|$)/;
export const UPLOADS_OWN = '/opt/melodex/data/wgrane';

const GB = 1024 ** 3, MAX = 2 * GB, LIMIT = 512 * 1024, STEPS = 10, STEP_MS = 90;
const FORMATS = ['.aac', '.flac', '.m4a', '.mp3', '.ogg', '.opus', '.wav'];
const ROOM = { [UPLOADS_OWN]: 12.4 * GB, '/mnt/nas/Backup': 640 * GB };
const s = { on: false, folder: null, problem: null, start: new URLSearchParams(location.search).get('uploads') === 'on' };
const jobs = new Map(), done = [], met = new Set(); // done: {track, file, at}, od najnowszych; met: kłopoty, które już były
const once = (name, word) => name.includes(word) && !met.has(name) && !!met.add(name);
const now = () => new Date().toISOString().replace(/\.\d{3}Z$/, 'Z');
const sleep = (ms, signal) => new Promise((ok, no) => { setTimeout(() => (signal?.aborted ? no(new DOMException('Przerwano', 'AbortError')) : ok()), ms); });

/** To, co w prawdziwej stronie robi XMLHttpRequest: {status, body} i postęp wysyłania części. */
export async function send(method, url, { json, blob, onProgress, signal } = {}) {
  const { mockFetch } = await import('./mock.js'), job = jobs.get(url.split(/[/?]/)[3]), lost = { status: 0, body: null };
  const offline = () => window.__offline && job?.name.includes('bez-sieci');
  for (let i = 1; blob && i <= STEPS; i++) {
    do await sleep(STEP_MS, signal); while (window.__hold);
    if (offline()) return lost;
    onProgress?.(Math.round((blob.size * i) / STEPS));
    if (i === STEPS / 2 && job && once(job.name, 'zrywa')) { // połowa części zdążyła dotrzeć
      job.received += Math.floor(blob.size / 2);
      return lost;
    }
  }
  if (signal?.aborted) throw new DOMException('Przerwano', 'AbortError');
  if (offline()) return lost;
  const r = await mockFetch(url, { method, signal, body: blob ? JSON.stringify({ bytes: blob.size }) : json && JSON.stringify(json) });
  return { status: r.status, body: await r.json().catch(() => null) };
}

/** Folder na wgrane utwory, dopóki należy do biblioteki (pole `uploads_folder` w /api/settings). */
export function uploadsFolder(library) {
  if (s.start) { // dopiero teraz, bo potrzebna jest gotowa lista folderów
    Object.assign(s, { start: false, on: true, folder: UPLOADS_OWN });
    library.library_dirs = [...library.library_dirs, UPLOADS_OWN];
  }
  if (s.on && !library.library_dirs.includes(s.folder)) s.on = false;
  return s.on ? s.folder : null;
}

function clash(folder, { library, inRoots, dirExists }) {
  if (folder === UPLOADS_OWN) return null;
  if (!inRoots(folder)) return `Folder poza dozwolonymi lokalizacjami: ${folder}`;
  if (!dirExists(folder)) return `Folder nie istnieje: ${folder}`;
  for (const d of library.library_dirs) {
    if (d === folder && d !== s.folder) return `W folderze ${d} jest Twoja muzyka, a Melodex niczego w niej nie zmienia. Wybierz osobny folder.`;
    if (folder.startsWith(`${d}/`)) return `Ten folder leży wewnątrz folderu z muzyką ${d}. Wybierz osobny folder, poza nim.`;
    if (d.startsWith(`${folder}/`)) return `W tym folderze leży folder z muzyką ${d}. Wybierz osobny folder.`;
  }
  return folder.startsWith('/media/usb') ? `Folder ${folder} jest zamontowany tylko do odczytu` : null;
}

/** „Wykonawca - Tytuł.mp3” → nowy utwór w katalogu. */
function store(job, tracks) {
  const [, stem, ext] = /^(.*)\.(\w+)$/.exec(job.name), [, artist, title] = /^(.+?) - (.+)$/.exec(stem) || [null, 'Nieznany wykonawca', stem];
  const id = Math.max(...tracks.map((t) => t.id)) + 1;
  const t = { ...tracks[30], id, title, artist, album: null, genre: 'Pop', year: null, track_no: null, bitrate: ext === 'flac' ? 1011 : 320, size: job.size, format: ext.toLowerCase(), has_cover: false, cover_url: null,
    added_at: now(), plays: 0, downloads: 0, stream_url: `/api/tracks/${id}/stream`, download_url: `/api/tracks/${id}/download`, _file: job.name, _lyrics: undefined };
  tracks.push(t);
  arrived(id);
  done.unshift({ track: t, file: job.name, at: now() });
  return t;
}
const base = (x) => x.replace(/\s*[([].*$/, '').toLowerCase();

export async function uploadsFetch({ path, method, body, url, json, err, empty, library, inRoots, dirExists, tracks, pub, logout }) {
  uploadsFolder(library);
  const room = () => (ROOM[s.folder] ?? 90 * GB) - done.reduce((n, x) => n + x.track.size, 0);
  const settings = () => json({ on: s.on, folder: s.folder, problem: s.on ? s.problem : null, room_bytes: s.on && !s.problem ? room() : null, own_folder: UPLOADS_OWN, own_room_bytes: ROOM[UPLOADS_OWN],
    reserve_bytes: GB, max_bytes: MAX, part_bytes: 8 * 1024 ** 2, formats: FORMATS });
  if (path === '/api/settings/uploads/check') {
    const why = clash(body.folder, { library, inRoots, dirExists });
    return why ? err(422, why) : json({ folder: body.folder, room_bytes: ROOM[body.folder] ?? 90 * GB, has_audio: body.folder === '/mnt/nas/Muzyka' });
  }
  if (path === '/api/settings/uploads') {
    if (method === 'GET') return settings();
    if (!body.on) { s.on = false; return settings(); }
    const folder = body.folder || s.folder, why = clash(folder, { library, inRoots, dirExists });
    if (why) return err(422, why);
    if (!library.library_dirs.includes(folder)) library.library_dirs = [...library.library_dirs, folder];
    Object.assign(s, { on: true, folder, problem: null });
    return settings();
  }

  if (path === '/api/uploads' && method === 'GET') {
    if (!done.length && new URLSearchParams(location.search).get('uploads') === 'on' && !s.seeded) { // starsze, żeby było co pokazać
      s.seeded = true;
      done.push(...tracks.slice(10, 23).map((t, i) => ({ track: t, file: t._file, at: new Date(Date.now() - (i + 1) * 47 * 3600e3).toISOString() })));
    }
    const at = Number(url.searchParams.get('offset')), list = s.on ? done : [];
    return json({ total: list.length, items: list.slice(at, at + Number(url.searchParams.get('limit'))).map((x) => ({ ...x, track: pub(x.track) })) });
  }
  if (!s.on) return err(409, 'Wgrywanie utworów jest wyłączone');
  if (s.problem) return err(409, s.problem);
  const [, , , id, last] = path.split('/');
  if (id === 'tracks') {
    const i = done.findIndex((x) => x.track.id === Number(last));
    if (i < 0) return err(404, 'Nie ma takiego wgranego pliku');
    tracks.splice(tracks.indexOf(done[i].track), 1);
    done.splice(i, 1);
    return empty();
  }
  if (!id) {
    if (once(body.name, 'pełny')) return json({ detail: 'Na dysku brakuje miejsca. Plik ma 700 MB, a zmieści się jeszcze 512 MB (1,0 GB zawsze zostaje w zapasie).', space: true }, 409);
    const next = `${jobs.size + 1}`.padStart(32, '0');
    jobs.set(next, { name: body.name, size: body.size, received: 0 });
    return json({ id: next, received: 0 }, 201);
  }
  const job = jobs.get(id);
  if (!job) return err(404, 'Serwer nie pamięta już tego przesyłania. Zacznij je od nowa.');
  if (method === 'GET') return json({ id, ...job });
  if (method === 'DELETE') { jobs.delete(id); return empty(); }
  if (method === 'PUT') {
    if (once(job.name, 'wygasa')) { await logout(); return err(401, 'Zaloguj się'); }
    if (once(job.name, 'odłączony')) { s.problem = `Folder ${s.folder} nie istnieje. Sprawdź, czy jego dysk jest podłączony, albo wybierz inny folder.`; return err(409, s.problem); }
    if (job.name.includes('duże-części') && body.bytes > LIMIT) return new Response('<h1>413</h1>', { status: 413 });
    if (Number(url.searchParams.get('offset')) !== job.received) return json({ detail: 'Ta część nie pasuje do tego, co już dotarło', received: job.received }, 409);
    job.received += body.bytes;
    return json({ received: job.received });
  }
  if (job.received !== job.size) return json({ detail: 'Plik nie dotarł jeszcze w całości', received: job.received }, 409);
  jobs.delete(id);
  if (job.name.includes('uszkodzony')) return err(422, 'Tego pliku nie da się odtworzyć. To nie jest nagranie albo plik jest uszkodzony.');
  const same = job.name.includes('powtórka') ? tracks[0] : done.find((x) => x.file === job.name && x.track.size === job.size)?.track;
  if (same) return json({ status: 'duplicate', track: pub(same), file: null, versions: [] });
  const t = store(job, tracks);
  return json({ status: 'added', track: pub(t), file: t._file, versions: tracks.filter((x) => x !== t && x.artist === t.artist && base(x.title) === base(t.title)).slice(0, 3).map(pub) });
}
