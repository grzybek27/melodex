// Atrapa listy braków (docs/API.md, /api/settings/gaps). Liczy na utworach atrapy, więc zapis zwykłą poprawką od razu zmniejsza listę.
const KINDS = ['cover', 'album', 'year', 'genre', 'lyrics'];
const skips = new Map(KINDS.map((k) => [k, new Set()]));
const NO_GENRE = 7; // co który utwór udaje, że nie ma gatunku
const noGenre = new Set(); // dopóki ktoś go nie wpisze
let enabled = true, seeded = false;

export function gapsFetch({ path, method, body, tracks, pub, textOf, json, err, copyCover }) {
  if (!seeded) { seeded = true; tracks.forEach((t) => { if (t.id % NO_GENRE === 3) { noGenre.add(t.id); t.genre = null; } }); }
  const lacks = { cover: (t) => !t.cover_url, album: (t) => !t.album || t.album === 'Unknown Album', year: (t) => !t.year, genre: (t) => !t.genre, lyrics: (t) => !textOf(t) };
  const queue = (k) => tracks.filter((t) => lacks[k](t) && !skips.get(k).has(t.id)).sort((a, b) => a.artist.localeCompare(b.artist, 'pl') || a.title.localeCompare(b.title, 'pl'));
  const summary = () => (enabled ? { enabled, tracks: tracks.length, counts: Object.fromEntries(KINDS.map((k) => [k, queue(k).length])),
    skipped: Object.fromEntries(KINDS.map((k) => [k, tracks.filter((t) => skips.get(k).has(t.id) && lacks[k](t)).length])) } : { enabled });
  const done = () => new Response(null, { status: 204 });
  if (path === '/api/settings/gaps') { if (method === 'PUT') enabled = body.enabled; return json(summary()); }
  if (!enabled) return err(409, 'Najpierw włącz listę braków');
  const [, , , , kind, id] = path.split('/');
  if (kind === 'skips') { if (method === 'DELETE') skips.get(id).clear(); else skips.get(body.kind).add(body.id); return done(); }
  const byId = (x) => tracks.find((t) => t.id === Number(x));
  if (kind === 'cover' && method === 'POST') return copyCover(byId(body.id), byId(body.source).cover_url);
  if (!id) return json({ ids: queue(kind).map((t) => t.id) });
  const t = byId(id);
  if (!t) return err(404, 'Nie znaleziono utworu');
  const mine = tracks.filter((x) => x !== t && x.artist === t.artist), out = { track: pub(t), missing: lacks[kind](t), hints: [], from: [], known: [] };
  if (kind === 'cover') out.from = mine.filter((x) => x.cover_url).slice(0, 6).map((x) => ({ id: x.id, title: x.title, artist: x.artist, album: x.album, cover_url: x.cover_url, why: 'ten sam album' }));
  else if (kind === 'lyrics') out.from = mine.filter(textOf).slice(0, 3).map((x) => ({ id: x.id, title: x.title, artist: x.artist, why: 'ten sam utwór w innym pliku' }));
  else {
    const values = [...new Set(mine.filter((x) => !lacks[kind](x)).map((x) => x[kind]))];
    out.hints = values.slice(0, 3).map((value, i) => ({ value, why: i ? 'z innych utworów wykonawcy' : 'z tego samego folderu' }));
    if (kind === 'album') out.known = values;
  }
  return json(out);
}
