// Atrapa porządków w opisach (docs/API.md, /api/settings/tidy). Utwory atrapy mają już dobre nazwy, więc zmyślony jest opis „teraz”, a poprawka to ten prawdziwy.
let items = null; // [{ id, kind, sure, old, new, done, skipped }]
let batches = []; // [{ id, at, items }]

const seed = (tracks) => tracks.filter((t) => t.artist !== 'Nieznany wykonawca').slice(0, 60).map((t, i) => {
  const kind = i % 8 === 1 ? 'swapped' : i % 8 === 2 ? 'leftover' : 'unknown';
  const old = { swapped: { artist: t.title, title: t.artist }, leftover: { artist: t.artist, title: `${t.title} Official MV` }, unknown: { artist: 'Nieznany wykonawca', title: `${t.artist} ${t.title}` } }[kind];
  return { id: t.id, kind, sure: i % 9 !== 4, old, new: { artist: t.artist, title: t.title } };
}).sort((a, b) => b.sure - a.sure);

export function tidyFetch({ path, method, body, params, tracks, json, err }) {
  items ||= seed(tracks);
  const wanted = () => items.filter((i) => body.items.some((x) => x.id === i.id && x.old.title === i.old.title) && !i.done);
  if (path.endsWith('/undo')) {
    const b = batches.find((x) => x.id === body.id);
    if (!b) return err(409, 'Tej zmiany nie da się już cofnąć');
    batches = batches.filter((x) => x !== b);
    b.items.forEach((i) => { i.done = false; });
    return json({ restored: b.items.length, skipped: 0 });
  }
  if (path.endsWith('/skips')) {
    if (method === 'DELETE') items.forEach((i) => { i.skipped = false; }); else wanted().forEach((i) => { i.skipped = true; });
    return new Response(null, { status: 204 });
  }
  if (method === 'POST') {
    const found = wanted();
    found.forEach((i) => { i.done = true; });
    if (found.length) batches.push({ id: `p${batches.length}-${Date.now()}`, at: new Date().toISOString(), items: found });
    return json({ changed: found.length, stale: body.items.length - found.length, undo: found.length ? batches.at(-1).id : null });
  }
  const open = items.filter((i) => !i.done && !i.skipped), of = (k) => open.filter((i) => i.kind === k);
  const kind = params.get('kind'), shown = kind ? of(kind) : open, from = Number(params.get('offset')) || 0, b = batches.at(-1);
  return json({ counts: Object.fromEntries(['unknown', 'swapped', 'leftover'].map((k) => [k, { total: of(k).length, sure: of(k).filter((i) => i.sure).length }])),
    total: shown.length, skipped: items.filter((i) => i.skipped && !i.done).length, last: b ? { id: b.id, at: b.at, tracks: b.items.length } : null,
    items: shown.slice(from, from + (Number(params.get('limit')) || 50)).map(({ done, skipped, ...i }) => i) });
}
