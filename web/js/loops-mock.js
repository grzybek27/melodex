// Atrapa zapisanych fragmentów (tylko ?mock=1); reguły jak w backend/melodex/loops.py. Woła ją accounts-mock.js.
export const LOOP_PATHS = /^\/api\/me\/loops\/(\d+)(?:\/(\d+))?$/;
const PER_TRACK = 50;

/** `all`: [{id, user, track, name, start, end, tempo}] */
export function loopsFetch({ path, method, body, all, user, allowed, getTrack, newId, json, err, empty }) {
  const [, track, id] = LOOP_PATHS.exec(path).map(Number);
  const out = ({ id: n, name, start, end, tempo }) => ({ id: n, name, start, end, tempo });
  const mine = () => all.filter((l) => l.user === user && l.track === track).sort((a, b) => a.start - b.start || a.end - b.end || a.id - b.id);
  const found = mine().find((l) => l.id === id);
  if (method === 'DELETE') { if (found) all.splice(all.indexOf(found), 1); return empty(204); }
  const t = getTrack(track);
  if (!t) return err(404, 'Nie znaleziono utworu');
  if (method === 'GET') return json({ items: mine().map(out) });
  if (!allowed) return err(404, 'Zapisywanie fragmentów jest wyłączone');
  const name = String(body.name || '').trim().replace(/\s+/g, ' '), { start, end, tempo = 100 } = body;
  if (!name) return err(422, 'Wpisz nazwę fragmentu');
  if (name.length > 60) return err(422, 'Nazwa może mieć najwyżej 60 znaków');
  if (!(start >= 0) || !(end - start >= 0.5)) return err(422, 'Fragment musi trwać przynajmniej pół sekundy');
  if (!Number.isInteger(tempo) || tempo < 50 || tempo > 150) return err(422, 'Tempo musi być od 50 do 150');
  if (method === 'PUT') {
    if (!found) return err(404, 'Tego fragmentu już nie ma. Odśwież stronę.');
    return json(out(Object.assign(found, { name, start, end, tempo })));
  }
  if (mine().length >= PER_TRACK) return err(409, `W jednym utworze możesz mieć najwyżej ${PER_TRACK} fragmentów. Usuń któryś, żeby zapisać nowy.`);
  const l = { id: newId(), user, track, name, start, end, tempo };
  all.push(l);
  return json(out(l), 201);
}
