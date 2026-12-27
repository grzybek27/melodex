// Atrapa poprawiania opisów (tylko ?mock=1). Dwa utwory są poprawione od początku: w katalogu widać już dobre nazwy.
const FIELDS = ['title', 'artist', 'album', 'year', 'genre'];
const LIMITS = { title: 300, artist: 300, album: 300, genre: 100 };
const edits = new Map(); // id utworu -> {at, file: {pole: wartość z pliku}}
let tracks = [];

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

/** Odpowiedź albo null, gdy to nie jest adres poprawek. */
export function editsFetch(u, path, method, body, { json, err, denied, pub }) {
  const m = /^\/api\/tracks\/(\d+)\/(edits|cover)$/.exec(path);
  if (!(m && (m[2] === 'edits' || method !== 'GET')) && path !== '/api/settings/edits') return null;
  if (denied) return denied;
  if (!m) {
    const all = [...edits].map(([id, e]) => ({ e, t: tracks.find((x) => x.id === id) })).sort((a, b) => b.e.at.localeCompare(a.e.at));
    const from = Number(u.searchParams.get('offset')) || 0, n = Number(u.searchParams.get('limit')) || 20;
    return json({ total: all.length, items: all.slice(from, from + n).map(({ e, t }) => ({ track: pub(t), at: e.at,
      fields: [...FIELDS, 'cover'].filter((f) => f in e.file).map((f) => ({ field: f, value: f === 'cover' ? true : current(t, f), file: f === 'cover' ? !!e.file.cover : e.file[f] })) })) });
  }
  const t = tracks.find((x) => x.id === Number(m[1]));
  if (!t) return err(404, 'Nie znaleziono utworu');
  if (m[2] === 'cover') {
    if (method === 'DELETE') reset(t, 'cover');
    else if (/^data:image\/(jpeg|png|webp);/.test(body?.dataUrl || '')) set(t, 'cover', body.dataUrl);
    else return err(422, 'Wybierz obraz JPG, PNG albo WebP, najwyżej 24 megapikseli');
  } else if (method === 'DELETE') [...FIELDS, 'cover'].forEach((f) => reset(t, f));
  else if (method === 'PATCH') {
    const changes = {};
    for (const f of FIELDS.filter((x) => x in body)) {
      const v = f === 'year' ? body.year : String(body[f] ?? '').trim().replace(/\s+/g, ' ') || null;
      if (!v && (f === 'title' || f === 'artist')) return err(422, `${f === 'title' ? 'Tytuł' : 'Wykonawca'} nie może być pusty`);
      if (f === 'year' ? v !== null && !(v >= 1000 && v <= 2999) : (v || '').length > LIMITS[f]) return err(422, 'Nieprawidłowa wartość');
      changes[f] = v;
    }
    (body.reset || []).forEach((f) => reset(t, f));
    Object.entries(changes).forEach(([f, v]) => set(t, f, v));
  }
  return json(describe(t));
}
