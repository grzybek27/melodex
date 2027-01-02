// Atrapa porządku w albumach (docs/API.md, /api/settings/albums). Albumy są zmyślone, a zatwierdzenie tylko zdejmuje je z listy.
const KINDS = ['spelling', 'covers', 'numbers'];
let items = null, batches = [], enabled = true, run = null, compared = false; // run: od kiedy trwa porównywanie
const COVERS = 148, PER_MS = 40;

function seed(tracks, pub) {
  const real = tracks.filter((t) => t.artist !== 'Nieznany wykonawca').map(pub), pictured = real.filter((t) => t.cover_url?.startsWith('data:'));
  const take = (from, n, pool = real) => Array.from({ length: n }, (_, i) => pool[(from + i) % pool.length]);
  const base = (kind, sure, album, list, artists = [list[0].artist]) => ({ kind, sure, album, artists: artists.slice(0, 3), artist_count: artists.length, total: list.length });
  const spelled = (album, other, from, sure = true) => {
    const list = take(from, 5).map((t, i) => ({ ...t, artist: real[from].artist, album: i < 3 ? album : other }));
    return { ...base('spelling', sure, album, list), tracks: list, names: [{ name: album, count: 3 }, { name: other, count: 2 }] };
  };
  const out = [
    spelled('Życie po zachodzie', 'ZYCIE PO ZACHODZIE', 0), spelled('Nocne granie', 'nocne-granie', 6), spelled('Hands Up Session', 'HandsUp Session', 12),
    ...Array.from({ length: 12 }, (_, i) => spelled(`Przeboje z lata ${2001 + i}`, `przeboje z lata ${2001 + i}`, 15 + i)),
    spelled('Ostatni pociąg', 'Ostatni pocąg', 30, false),
  ];
  const mix = take(3, 4, pictured);
  out.push({ ...base('covers', true, 'Wieczór w mieście', [mix[0], mix[0], mix[0], mix[1], real[8]]), tracks: [mix[0], { ...mix[2], cover_url: mix[0].cover_url }, { ...mix[3], cover_url: mix[0].cover_url }, mix[1], { ...real[8], cover_url: null }],
    covers: [{ track_id: mix[0].id, count: 3 }, { track_id: mix[1].id, count: 1 }], bare: 1 });
  out.push({ ...base('covers', false, 'Składanka weselna', mix, [...new Set(mix.map((t) => t.artist))]), tracks: mix, covers: mix.map((t) => ({ track_id: t.id, count: 1 })), bare: 0 });
  const numbered = (album, from, nos, more) => { const list = take(from, nos.length).map((t, i) => ({ ...t, artist: real[from].artist, album, track_no: nos[i] })); return { ...base('numbers', false, album, list), tracks: list, repeated: [], missing: [], suggested: {}, ...more(list) }; };
  out.push({ ...numbered('Trzy poranki', 2, [1, null, null], (l) => ({ suggested: { [l[1].id]: 2, [l[2].id]: 3 } })), sure: true });
  out.push(numbered('Na żywo w klubie', 9, [1, 2, 2, 4], () => ({ repeated: [2], missing: [3] })));
  out.push(numbered('Cztery strony', 20, [1, 2, 5], () => ({ missing: [3, 4] })));
  return out.map((x, i) => ({ id: i.toString(16).padStart(40, '0'), ...x }));
}

function compare() {
  const done = run ? Math.min(COVERS, Math.floor((Date.now() - run) / PER_MS)) : 0;
  if (run && done >= COVERS) { run = null; compared = true; }
  return { running: !!run, done: run ? done : 0, total: run ? COVERS : 0, waiting: compared ? 0 : run ? COVERS - done : COVERS, failed: 0 };
}

export function albumsFetch({ path, method, body, params, tracks, pub, json, err }) {
  items ||= seed(tracks, pub);
  const empty = () => new Response(null, { status: 204 });
  if (path.endsWith('/compare')) { if (method === 'POST') run = Date.now(); if (method === 'DELETE') run = null; return json(compare(), method === 'POST' ? 202 : 200); }
  if (path.endsWith('/undo')) {
    const b = batches.find((x) => x.id === body.id);
    if (!b) return err(409, 'Tej zmiany nie da się już cofnąć');
    batches = batches.filter((x) => x !== b);
    b.items.forEach((i) => { i.done = false; });
    return json({ restored: b.tracks, skipped: 0 });
  }
  if (path.endsWith('/skips')) { if (method === 'DELETE') items.forEach((i) => { i.skipped = false; }); else items.forEach((i) => { if (body.ids.includes(i.id)) i.skipped = true; }); return empty(); }
  if (method === 'PUT') { enabled = body.enabled; return json({ enabled }); }
  if (method === 'POST') {
    const found = items.filter((i) => !i.done && body.items.some((x) => x.id === i.id));
    found.forEach((i) => { i.done = true; });
    const changed = found.reduce((n, i) => n + (i.kind === 'numbers' ? Object.keys(body.items.find((x) => x.id === i.id).numbers).length : 2), 0);
    if (found.length) batches.push({ id: `a${batches.length}-${Date.now()}`, at: new Date().toISOString(), items: found, tracks: changed });
    return json({ changed, stale: body.items.length - found.length, undo: found.length ? batches.at(-1).id : null });
  }
  if (!enabled) return json({ enabled });
  const state = compare(), open = items.filter((i) => !i.done && !i.skipped && (i.kind !== 'covers' || compared)), of = (k) => open.filter((i) => i.kind === k);
  const kind = params.get('kind'), shown = kind ? of(kind) : open, from = Number(params.get('offset')) || 0, b = batches.at(-1);
  return json({ enabled, counts: Object.fromEntries(KINDS.map((k) => [k, { total: of(k).length, sure: of(k).filter((i) => i.sure).length }])), total: shown.length, skipped: items.filter((i) => i.skipped && !i.done).length,
    last: b ? { id: b.id, at: b.at, tracks: b.tracks } : null, compare: state, items: shown.slice(from, from + (Number(params.get('limit')) || 20)).map(({ done, skipped, ...i }) => i) });
}
