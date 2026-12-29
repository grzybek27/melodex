// Atrapa podpowiedzi gatunku (docs/API.md, /api/settings/genres). Pobieranie i liczenie idą same, po kroku na każde zapytanie o stan.
const GENRES = ['Hip-hop', 'Pop', 'Rock i metal', 'Disco polo', 'Trance', 'Eurodance', 'Hardstyle i hardcore', 'House', 'Techno'];
const BYTES = 257_736_508, STEP = 90_000_000;
let items = null; // [{ t, genres, heard, done, skipped }]
let batches = [], enabled = false, now = false, loaded = null, ready = false, broken = false, chosen = 0;
/** Do testów: brak internetu przy pobieraniu. */
window.__genresOffline = (v) => { broken = v; };

export function genresFetch({ path, method, body, params, tracks, pub, json, err }) {
  items ||= tracks.slice(0, 58).map((t, i) => ({ t, genres: [GENRES[i % 9], GENRES[(i + 4) % 9]] })).sort((a, b) => a.t.artist.localeCompare(b.t.artist, 'pl'));
  const open = () => items.filter((i) => !i.done), waiting = () => open().filter((i) => !i.heard && !i.skipped);
  const state = () => ({ enabled, now, night: false, from: 1, until: 6, waiting: waiting().length, failed: 0, without: open().length, taught: chosen, skipped: open().filter((i) => i.skipped).length,
    model: { ready, bytes: BYTES, loaded: ready || broken ? null : loaded, error: enabled && broken && !ready ? 'Nie udało się pobrać modelu. Sprawdź, czy serwer ma dostęp do internetu' : null } });
  if (path.endsWith('/state')) {
    if (enabled && !ready && !broken) { loaded = Math.min(BYTES, (loaded ?? 0) + STEP); if (loaded === BYTES) { ready = true; loaded = null; } }
    else if (enabled && now) { waiting().slice(0, 30).forEach((i) => { i.heard = true; }); if (!waiting().length) now = false; }
    return json(state());
  }
  if (path.endsWith('/run')) {
    if (!enabled) return err(409, 'Najpierw włącz podpowiedzi gatunku');
    now = method === 'POST';
    return json(state());
  }
  if (path.endsWith('/undo')) {
    const b = batches.find((x) => x.id === body.id);
    if (!b) return err(409, 'Tej zmiany nie da się już cofnąć');
    batches = batches.filter((x) => x !== b);
    b.items.forEach((i) => { i.done = false; chosen -= 1; });
    return json({ restored: b.items.length, skipped: 0 });
  }
  if (path.endsWith('/skips')) {
    open().forEach((i) => { if (method === 'DELETE') i.skipped = false; else if (body.ids.includes(i.t.id)) i.skipped = true; });
    return new Response(null, { status: 204 });
  }
  if (method === 'PUT') {
    ({ enabled } = body);
    if (!enabled) { now = ready = false; loaded = null; }
    return json(state());
  }
  if (method === 'POST') {
    const found = open().filter((i) => body.items.some((x) => x.id === i.t.id));
    found.forEach((i) => { i.done = true; chosen += 1; });
    if (found.length) batches.push({ id: `g${batches.length}-${Date.now()}`, at: new Date().toISOString(), items: found });
    return json({ changed: found.length, stale: body.items.length - found.length, undo: found.length ? batches.at(-1).id : null });
  }
  const shown = open().filter((i) => i.heard && !i.skipped), from = Number(params.get('offset')) || 0, b = batches.at(-1);
  return json({ ...state(), total: shown.length, last: b ? { id: b.id, at: b.at, tracks: b.items.length } : null,
    items: shown.slice(from, from + (Number(params.get('limit')) || 50)).map((i) => ({ ...pub(i.t), genre: null, genres: i.genres })) });
}
