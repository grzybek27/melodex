// Atrapa własnego układu utworu (tylko ?mock=1); reguły jak w backend/melodex/arrange.py. Gotowa wersja gra zmyślony dźwięk oryginału.
export const ARRANGE_PATHS = /^\/api\/me\/arrangements\/(\d+)(?:\/(\d+))?$/;
const jobs = new Map(), STEPS = 3;

export function arrangementsFetch({ path, method, body, all, user, allowed, getTrack, newId, json, err, empty }) {
  const [, track, id] = ARRANGE_PATHS.exec(path).map(Number);
  const out = ({ user: _u, track: _t, ...x }) => x, mine = all.filter((x) => x.user === user && x.track === track), found = mine.find((x) => x.id === id);
  if (method === 'DELETE') { if (found) all.splice(all.indexOf(found), 1); return empty(204); }
  if (!getTrack(track)) return err(404, 'Nie znaleziono utworu');
  if (method === 'GET') return json({ items: mine.map(out) });
  if (!allowed) return err(404, 'Własny układ utworu jest wyłączony');
  const x = { name: String(body.name || '').trim(), parts: body.parts, ending: !!body.ending, semitones: body.semitones || 0 };
  if (!x.name) return err(422, 'Wpisz nazwę układu');
  if (method === 'PUT') return found ? json(out(Object.assign(found, x))) : err(404, 'Tego układu już nie ma. Odśwież stronę.');
  const made = { id: newId(), user, track, ...x };
  all.push(made);
  return json(out(made), 201);
}

/** /api/tracks/{id}/arranged[/{name}] */
export function arrangedFetch({ id, name, method, body, label, json, err }) {
  if (method === 'POST') {
    name = `${body.semitones || 0}-${[...JSON.stringify([body.parts, body.ending])].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7).toString(16).padStart(16, '0')}`;
    if (!jobs.has(`${id}/${name}`)) jobs.set(`${id}/${name}`, 0);
  }
  const key = `${id}/${name}`, step = jobs.get(key), n = Number(name?.split(/-(?=[0-9a-f]{16}$)/)[0]);
  if (step == null) return err(404, 'Tej wersji już nie ma. Przygotuj ją ponownie');
  if (method === 'GET') jobs.set(key, step + 1);
  const ready = step >= STEPS, url = `/api/tracks/${id}/arranged/${name}`;
  return json({ name, label: `własny układ${n ? `, ${label(n)}` : ''}`, status: ready ? 'ready' : step ? 'processing' : 'queued', progress: ready ? 1 : step / STEPS, error: null, stream_url: ready ? `${url}/stream` : null, download_url: ready ? `${url}/file` : null }, ready ? 200 : 202);
}
