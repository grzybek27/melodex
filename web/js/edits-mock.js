// Atrapa poprawiania opisów (tylko ?mock=1). Dwa utwory są poprawione od początku: w katalogu widać już dobre nazwy.
const BULK = ['artist', 'album', 'year', 'genre'], FIELDS = ['title', ...BULK, 'track_no'];
const LIMITS = { title: 300, artist: 300, album: 300, genre: 100 };
const edits = new Map(); // id utworu -> {at, file: {pole: wartość z pliku}}
let tracks = [];
let lastBulk = null; // {id, at, values, before: [[utwór, {pole: null | [wartość, at]}]]}
let shared = null; // {name, url}: okładka czekająca na zapis

export function initEdits(all) {
  tracks = all;
  const seed = (title, file, at) => edits.set(all.find((t) => t.title === title).id, { at, file });
  seed('Eple', { title: 'royksopp_eple_final2', year: null }, '2026-12-20T18:00:00Z');
  seed('Yellow', { artist: 'ColdplayVEVO' }, '2026-12-22T09:15:00Z');
}

const current = (t, f) => (f === 'cover' ? t.cover_url : t[f]) ?? null;
const inFile = (t, f) => { const file = edits.get(t.id)?.file; return file && f in file ? file[f] : current(t, f); };
const isEdited = (t, f) => !!edits.get(t.id) && f in edits.get(t.id).file;

function write(t, f, value) {
  if (f === 'cover') { t.cover_url = value; t.has_cover = !!value; } else t[f] = value;
}
function set(t, f, value) {
  const file = inFile(t, f);
  if (value === file) { reset(t, f); return; }
  const e = edits.get(t.id) || { file: {} };
  edits.set(t.id, { at: new Date().toISOString(), file: { ...e.file, [f]: file } });
  write(t, f, value);
}
function reset(t, f) {
  if (!isEdited(t, f)) return;
  const e = edits.get(t.id);
  write(t, f, e.file[f]);
  delete e.file[f];
  if (!Object.keys(e.file).length) edits.delete(t.id);
}
const describe = (t) => ({ id: t.id, genre_source: 'file', fields: Object.fromEntries(FIELDS.map((f) => [f, { value: current(t, f), file: inFile(t, f), edited: isEdited(t, f) }])),
  cover: { edited: isEdited(t, 'cover'), file: !!inFile(t, 'cover'), file_url: inFile(t, 'cover') } });

function clean(body) {
  const out = {};
  for (const f of FIELDS.filter((x) => x in body)) {
    const v = f === 'year' || f === 'track_no' ? body[f] : String(body[f] ?? '').trim().replace(/\s+/g, ' ') || null;
    if (!v && (f === 'title' || f === 'artist')) return `${f === 'title' ? 'Tytuł' : 'Wykonawca'} nie może być pusty`;
    if (f === 'track_no' ? v !== null && !(v >= 1 && v <= 9999) : f === 'year' ? v !== null && !(v >= 1000 && v <= 2999) : (v || '').length > LIMITS[f]) return 'Nieprawidłowa wartość';
    out[f] = v;
  }
  return out;
}

/** Wiele naraz: /api/edits/preview, /api/edits/cover, /api/edits i /api/edits/undo. */
function bulkFetch(path, body, { json, err }) {
  if (path === '/api/edits/cover') { shared = { name: `w-${Date.now()}`, url: body.dataUrl }; return json({ cover: shared.name }); }
  if (path === '/api/edits/undo') {
    if (lastBulk?.id !== body.id) return err(409, 'Tej zmiany nie da się już cofnąć');
    let restored = 0, skipped = 0;
    for (const [t, before] of lastBulk.before) {
      const mine = Object.entries(before).filter(([f]) => current(t, f) === lastBulk.values[f]);
      if (mine.length < Object.keys(before).length) skipped++;
      for (const [f, old] of mine) if (old) set(t, f, old[0]); else reset(t, f);
      if (mine.length) restored++;
    }
    lastBulk = null;
    return json({ restored, skipped });
  }
  const found = body.ids.map((id) => tracks.find((t) => t.id === id));
  if (found.includes(undefined)) return err(409, 'Części zaznaczonych utworów nie ma już w bibliotece. Odśwież stronę i zaznacz je jeszcze raz');
  const values = clean(body);
  if (typeof values === 'string') return err(422, values);
  if (body.cover) values.cover = path.endsWith('preview') ? '' : shared.url;
  const due = (t) => Object.keys(values).filter((f) => current(t, f) !== values[f]);
  const changes = (f) => found.filter((t) => due(t).includes(f)).length;
  const changed = found.filter((t) => due(t).length);
  if (path === '/api/edits/preview') {
    const covers = new Set(found.map((t) => t.cover_url || null)), one = covers.size === 1;
    return json({ total: found.length, changed: changed.length, cover: { mixed: !one, track_id: one && found[0].cover_url ? found[0].id : null, changes: changes('cover') },
      fields: Object.fromEntries(BULK.map((f) => {
        const all = [...new Set(found.map((t) => current(t, f)))];
        return [f, { mixed: all.length > 1, value: all.length > 1 ? null : all[0], distinct: all.length, examples: all.slice(0, 3), changes: changes(f) }];
      })) });
  }
  if (!changed.length) return json({ changed: 0, undo: null });
  const at = new Date().toISOString();
  lastBulk = { id: `u${Date.now()}`, at, values, before: changed.map((t) => [t, Object.fromEntries(due(t).map((f) => [f, isEdited(t, f) ? [current(t, f), at] : null]))]) };
  changed.forEach((t) => due(t).forEach((f) => set(t, f, values[f])));
  return json({ changed: changed.length, undo: lastBulk.id });
}

/** Odpowiedź albo null, gdy to nie jest adres poprawek. */
export function editsFetch(u, path, method, body, { json, err, denied, pub }) {
  const m = /^\/api\/tracks\/(\d+)\/(edits|cover)$/.exec(path);
  if (!(m && (m[2] === 'edits' || method !== 'GET')) && path !== '/api/settings/edits' && !path.startsWith('/api/edits')) return null;
  if (denied) return denied;
  if (path.startsWith('/api/edits')) return bulkFetch(path, body, { json, err });
  if (!m) {
    const all = [...edits].map(([id, e]) => ({ e, t: tracks.find((x) => x.id === id) })).sort((a, b) => b.e.at.localeCompare(a.e.at));
    const from = Number(u.searchParams.get('offset')) || 0, n = Number(u.searchParams.get('limit')) || 20;
    return json({ total: all.length, last_bulk: lastBulk && { id: lastBulk.id, at: lastBulk.at, tracks: lastBulk.before.length, fields: [...BULK, 'cover'].filter((f) => f in lastBulk.values) }, items: all.slice(from, from + n).map(({ e, t }) => ({ track: pub(t), at: e.at,
      fields: [...FIELDS, 'cover'].filter((f) => f in e.file).map((f) => ({ field: f, value: f === 'cover' ? true : current(t, f), file: f === 'cover' ? !!e.file.cover : e.file[f] })) })) });
  }
  const t = tracks.find((x) => x.id === Number(m[1]));
  if (!t) return err(404, 'Nie znaleziono utworu');
  if (m[2] === 'cover') {
    if (method === 'DELETE') reset(t, 'cover');
    else if (/^data:image\/(jpeg|png|webp|svg\+xml)[;,]/.test(body?.dataUrl || '')) set(t, 'cover', body.dataUrl);
    else return err(422, 'Wybierz obraz JPG, PNG albo WebP, najwyżej 24 megapikseli');
  } else if (method === 'DELETE') [...FIELDS, 'cover'].forEach((f) => reset(t, f));
  else if (method === 'PATCH') {
    const changes = clean(body);
    if (typeof changes === 'string') return err(422, changes);
    (body.reset || []).forEach((f) => reset(t, f));
    Object.entries(changes).forEach(([f, v]) => set(t, f, v));
  }
  return json(describe(t));
}
