// Atrapa karaoke na telewizorze (docs/API.md). Stan jest w localStorage, więc druga karta tej samej przeglądarki może być telewizorem.
import { fold } from './util.js';

const KEY = 'mockTv', MAKING = 2500;
const read = () => { try { return JSON.parse(localStorage.getItem(KEY)) || null; } catch { return null; } };
const write = (s) => { if (s) localStorage.setItem(KEY, JSON.stringify(s)); else localStorage.removeItem(KEY); return s; };
const newCode = () => String(Math.floor(100000 + Math.random() * 900000));
const fresh = () => ({ code: newCode(), paired: false, seen: Date.now(), rev: 0, track: null, semitones: 0, want: null, held: false, since: 0, error: null, vocals: 0, playing: false, seek: { n: 0, to: 0 }, state: 'idle', position: 0, duration: 0 });

/** Gotowa tonacja po 2,5 s; utwór 7 kończy się błędem. */
function settle(s) {
  if (s.want == null) return null;
  const p = (Date.now() - s.since) / MAKING;
  if (s.track.id === 7 && p > 0.4) Object.assign(s, { want: null, held: false, error: 'Nie udało się przetworzyć utworu', rev: s.rev + 1 });
  else if (p >= 1) Object.assign(s, { semitones: s.want, want: null, held: false, rev: s.rev + 1 });
  return s.want == null ? null : Math.min(1, p);
}

export function tvFetch({ path, method, body, url, json, err, empty, signedIn, offered, full, tracks, stems, lines }) {
  const s = read();
  if (path === '/api/tv' && method === 'DELETE') { write(null); return empty(); }
  if (path === '/api/tv') { const x = write({ ...(s || fresh()), seen: Date.now() }); return json(x.paired ? { paired: true } : { paired: false, code: x.code }); }
  if (path === '/api/tv/lines') return json({ lines: lines(Number(url.searchParams.get('track_id'))) });
  if (path === '/api/tv/sync') {
    if (!s) return err(401, 'Ten ekran nie jest już połączony');
    s.seen = Date.now();
    if (!s.paired) { write(s); return json({ paired: false, code: s.code }); }
    if (body.rev === s.rev && s.track) { s.state = body.state; s.position = body.position; s.duration = body.duration; if (s.state === 'ended') s.playing = false; }
    const progress = settle(s);
    write(s);
    const track = s.track && { id: s.track.id, title: s.track.title, artist: s.track.artist, duration: s.track.duration };
    return json({ paired: true, who: 'Ola', rev: s.rev, track, url: track && !s.held ? `/api/tv/audio/${track.id}/${s.semitones}` : null, semitones: s.semitones, want: s.want, progress, vocals: s.vocals, playing: s.playing, seek: s.seek, position: s.position });
  }

  if (!signedIn) return err(401, 'Zaloguj się');
  if (!full) return err(403, 'Pełne utwory i pobieranie wymagają zgody administratora');
  if (!offered) return err(403, 'Karaoke na telewizorze jest wyłączone');
  const out = () => {
    if (!s?.paired) return json({ paired: false });
    const progress = settle(s);
    write(s);
    return json({ paired: true, online: Date.now() - s.seen < 12000, track: s.track, semitones: s.semitones, want: s.want, progress, error: s.error, vocals: s.vocals, playing: s.playing, state: s.state, position: s.position, duration: s.duration || s.track?.duration || 0 });
  };
  const ready = tracks.filter((t) => lines(t.id).length).slice(0, 60);
  if (path === '/api/me/tv/tracks') {
    const q = fold(url.searchParams.get('q') || ''), at = Number(url.searchParams.get('offset') || 0), limit = Number(url.searchParams.get('limit') || 50);
    const found = ready.filter((t) => fold(`${t.artist} ${t.title}`).includes(q));
    return json({ state: stems ? 'online' : 'off', total: stems ? found.length : 0, offset: at, items: stems ? found.slice(at, at + limit) : [] });
  }
  if (method === 'GET') return out();
  if (method === 'DELETE') { if (s?.paired) write({ ...fresh(), seen: s.seen, rev: s.rev + 1 }); return empty(); }
  if (method === 'POST') {
    if (!s || s.paired || s.code !== String(body.code).replace(/\D/g, '')) return err(404, 'Nie ma ekranu z takim kodem. Sprawdź, czy telewizor nadal go pokazuje.');
    Object.assign(s, { paired: true, code: '', rev: s.rev + 1 });
    return out();
  }
  if (!s?.paired) return err(409, 'Telewizor nie jest połączony. Wpisz kod, który widać na ekranie.');
  s.rev++;
  if (body.track_id != null) Object.assign(s, { track: ready.find((t) => t.id === body.track_id), semitones: 0, want: null, held: false, error: null, playing: true, state: 'loading', position: 0, duration: 0, seek: { n: s.seek.n + 1, to: 0 } });
  if (body.vocals != null) s.vocals = body.vocals;
  if (body.seek != null) { s.seek = { n: s.seek.n + 1, to: body.seek }; s.position = body.seek; }
  if (body.playing != null) {
    if (body.playing && s.state === 'ended') { s.state = 'loading'; s.seek = { n: s.seek.n + 1, to: 0 }; s.position = 0; }
    s.playing = body.playing;
  }
  if (body.semitones != null) {
    s.error = null;
    if (!body.semitones || body.semitones === s.semitones) Object.assign(s, { semitones: body.semitones, want: null, held: false });
    else Object.assign(s, { want: body.semitones, since: Date.now(), held: body.track_id != null });
  }
  return out();
}
