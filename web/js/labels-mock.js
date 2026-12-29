// Atrapa etykiet (docs/API.md, „Etykiety”). Woła ją mock.js.
import { fold } from './util.js';

const all = []; // { id, name, tracks: Set(id utworu) }
let next = 1;
const key = (name) => fold(name).trim().replace(/\s+/g, ' ');

export const labelsOf = (id) => all.filter((l) => l.tracks.has(id)).map(({ id: label, name }) => ({ id: label, name }));
export const labelRule = (id) => { const l = all.find((x) => `label:${x.id}` === id); return l ? { name: l.name, sort: 'title', order: 'asc', pick: (list) => list.filter((t) => l.tracks.has(t.id)) } : null; };
export const labelWhere = (v) => { const l = all.find((x) => key(x.name) === key(v)); return (t) => !!l?.tracks.has(t.id); };
export const labelCategories = () => all.map((l) => ({ id: `label:${l.id}`, name: l.name }));

export function labelsFetch({ path, method, body, json, err, empty, tracks }) {
  const out = (more = {}) => ({ ...more, items: all.map((l) => ({ id: l.id, name: l.name, track_count: tracks.filter((t) => l.tracks.has(t.id)).length })), max: 100 });
  if (path === '/api/labels/of') return json({ total: body.ids.length, items: all.map((l) => ({ id: l.id, name: l.name, used: body.ids.filter((i) => l.tracks.has(i)).length })) });
  if (path === '/api/labels/tracks') {
    const changes = [];
    for (const c of body.changes) {
      const l = all.find((x) => x.id === c.label_id);
      if (!l) return err(409, 'Tej etykiety już nie ma. Odśwież stronę i spróbuj ponownie');
      const add = c.add.filter((i) => !l.tracks.has(i)), remove = c.remove.filter((i) => l.tracks.has(i));
      add.forEach((i) => l.tracks.add(i));
      remove.forEach((i) => l.tracks.delete(i));
      if (add.length || remove.length) changes.push({ label_id: l.id, add, remove });
    }
    return json({ changes });
  }
  const name = body?.name?.replace(/["„”“«»‟]/g, '').trim().replace(/\s+/g, ' ');
  const at = Number(path.split('/').pop()), l = all.find((x) => x.id === at);
  if (method === 'POST' || method === 'PATCH') {
    if (!name) return err(422, 'Wpisz nazwę etykiety');
    const same = all.find((x) => key(x.name) === key(name) && x !== l);
    if (same) return err(422, `Etykieta „${same.name}” już istnieje`);
  }
  if (method === 'POST') { all.push({ id: next++, name, tracks: new Set() }); return json(out({ id: next - 1 }), 201); }
  if (method === 'PUT') { all.sort((a, b) => body.ids.indexOf(a.id) - body.ids.indexOf(b.id)); return json(out()); }
  if (method === 'GET') return json(out());
  if (!l) return err(404, 'Tej etykiety już nie ma. Odśwież stronę');
  if (method === 'DELETE') { all.splice(all.indexOf(l), 1); return empty(); }
  l.name = name;
  return json(out());
}
