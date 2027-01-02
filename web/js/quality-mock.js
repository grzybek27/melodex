// Atrapa „Duplikaty i jakość” (docs/API.md, /api/settings/quality). Woła ją mock.js.
import { dropCopies, filesOn } from './files-mock.js';

import { pairOf } from './sound-mock.js';

const PER_SECOND = 9; // tyle plików na sekundę „sprawdza” atrapa
const check = { start: 0, base: 0, total: 0, checked: 0, last: null };
const FOUND = [ // [ile sprawdzonych plików trzeba, żeby wyszło na jaw, id utworu, problem, opis]
  [0, 47, 'header', 'Nie da się odczytać długości ani bitrate. Sprawdź plik, żeby wiedzieć, czy się odtwarza.'],
  [9, 6, 'truncated', 'Nagranie jest ucięte: brakuje 74 z 214 s.'],
  [20, 14, 'errors', 'Błędy przy dekodowaniu: 12. W nagraniu mogą być trzaski albo przeskoki.'],
];

function settle(total) {
  if (!check.start) return;
  const done = Math.min(check.total, Math.floor(((Date.now() - check.start) / 1000) * PER_SECOND));
  check.checked = Math.min(total, check.base + done);
  if (done >= check.total) finish('done', done);
}
function finish(reason, done) {
  check.last = { finished: new Date().toISOString(), reason, done, skipped: 0 };
  check.start = 0;
}

const keptAll = []; // grupy, w których zostało kilka plików
const dropped = new Set();
const merged = new Map(); // główny utwór -> { track, path, copies: [{ track, path }] }
const copies = () => new Set([...merged.values()].flatMap((g) => g.copies.map((c) => c.track.id)));
export const mergedCopies = () => new Set([...copies(), ...dropped]);

function groupsOf(tracks, pub) {
  // Co drugi utwór ma słabszą kopię, żeby lista miała więcej niż jedną stronę; pierwszy ma trzy pliki, drugi identyczną kopię.
  const copy = (t, dir, changes) => ({ track: { ...pub(t), ...changes }, path: `/music/${dir}/${t._file.replace(/\.\w+$/, '')}.${changes.format || t.format}`, best: false });
  return tracks.filter((t) => t.id % 2 === 1).slice(0, 26).map((t, i) => {
    const flac = copy(t, 'FLAC/Bardzo długa nazwa folderu z albumami i składankami 2004-2026', { format: 'flac', bitrate: 936, size: Math.round(t.duration * 117000) });
    const mp3 = copy(t, 'Pobrane', { format: 'mp3', bitrate: 128, size: Math.round(t.duration * 16000), duration: t.duration + 1.2 });
    const files = i === 1 ? [copy(t, 'Muzyka', {}), copy(t, 'Kopia zapasowa', {})]
      : [{ ...flac, best: true }, ...(i === 0 ? [copy(t, 'Muzyka', { format: 'mp3', bitrate: 320, size: Math.round(t.duration * 40000) })] : []), mp3];
    files.forEach((f, n) => { if (n) f.track.id = t.id + n * 100000; }); // atrapa ma tylko jeden prawdziwy utwór na nagranie
    const left = files.filter((f) => !dropped.has(f.track.id));
    return { match: i === 1 ? 'content' : 'tags', files: left };
  }).filter((g) => g.files.length > 1);
}

/** /api/settings/merges */
export function mergesFetch({ path, method, body, params, tracks, pub, json, err }) {
  if (method === 'DELETE') {
    const id = Number(path.split('/').pop());
    if (dropped.delete(id)) return new Response(null, { status: 204 });
    for (const [keep, g] of merged) {
      const left = g.copies.filter((c) => c.track.id !== id);
      if (left.length === g.copies.length) continue;
      if (left.length) g.copies = left; else merged.delete(keep);
      return new Response(null, { status: 204 });
    }
    return err(404, 'Ten utwór nie jest już scalony');
  }
  const join = (g, keep) => { merged.set(keep, { ...g.files.find((f) => f.track.id === keep), at: Date.now(), copies: g.files.filter((f) => f.track.id !== keep) }); return g.files.length - 1; };
  if (path.endsWith('/decide')) {
    const ids = [...body.keep, ...body.drop];
    const all = pairOf(tracks, pub, ids) || groupsOf(tracks, pub).find((g) => g.files.some((f) => f.track.id === body.keep[0])), keep = all.files.find((f) => f.track.id === body.keep[0]);
    if (body.keep.length > 1) keptAll.push(new Set(body.keep));
    body.drop.forEach((id) => dropped.add(id));
    return json({ job: body.drop.length ? dropCopies(all.files.filter((f) => body.drop.includes(f.track.id)).map((f) => ({ ...f, kept: { ...keep.track, path: keep.path } }))) : null });
  }
  if (method === 'POST') {
    const gone = copies(), open = groupsOf(tracks, pub).filter((g) => !g.files.some((f) => gone.has(f.track.id)));
    if (path.endsWith('/identical')) return json({ merged: open.filter((g) => g.match === 'content').reduce((n, g) => n + join(g, g.files[0].track.id), 0) });
    const g = open.find((x) => x.files.some((f) => f.track.id === body.keep)) || pairOf(tracks, pub, [body.keep, ...body.copies]);
    return g ? json({ merged: join(g, body.keep) }) : err(404, 'Części tych utworów nie ma już w bibliotece. Odśwież stronę i spróbuj ponownie');
  }
  const items = [...merged.values()].sort((a, b) => b.at - a.at).map((g) => ({ track: g.track, path: g.path, copies: g.copies.map((c) => ({ ...c.track, path: c.path, merged_at: new Date(g.at).toISOString() })) }));
  const from = Number(params.get('offset')) || 0;
  return json({ total: items.length, items: items.slice(from, from + (Number(params.get('limit')) || 20)) });
}

export function qualityFetch({ path, method, body, params, tracks, pub, json, err }) {
  const total = tracks.length, sub = path.slice('/api/settings/quality'.length);
  settle(total);
  const at = (t, dir = 'Muzyka') => `/music/${dir}/${t._file}`;
  const found = FOUND.filter(([n, id]) => check.checked >= n && tracks.some((t) => t.id === id))
    .map(([, id, problem, detail]) => { const t = tracks.find((x) => x.id === id); return { track: pub(t), path: at(t), problem, detail }; });
  const state = () => ({ running: !!check.start, done: check.start ? check.checked - check.base : 0, total: check.start ? check.total : 0, checked: check.checked, tracks: total, damaged: found.length, last: check.last });
  if (sub === '/check') {
    if (method === 'POST') {
      if (check.start) return err(409, 'Sprawdzanie plików już trwa');
      if (body?.full || check.checked >= total) check.checked = 0;
      Object.assign(check, { start: Date.now(), base: check.checked, total: total - check.checked });
      return json(state(), 202);
    }
    if (method === 'DELETE') { if (check.start) finish('stopped', check.checked - check.base); return new Response(null, { status: 204 }); }
    return json(state());
  }

  if (sub === '/kept') { keptAll.length = 0; return new Response(null, { status: 204 }); }
  const gone = copies(), stays = (g) => keptAll.some((k) => g.files.every((f) => k.has(f.track.id))), found_ = groupsOf(tracks, pub).filter((g) => !g.files.some((f) => gone.has(f.track.id)));
  const groups = found_.filter((g) => !stays(g)).map((g) => ({ ...g, bytes: g.files.slice(1).reduce((n, f) => n + f.track.size, 0) }));
  const below = Number(params.get('below')) || 192;
  const low = tracks.filter((t) => t.bitrate && t.bitrate < below && !['flac', 'wav'].includes(t.format)).sort((a, b) => a.bitrate - b.bitrate).map((t) => ({ track: pub(t), path: at(t) }));
  if (!sub) return json({ writes: filesOn(), duplicates: { kept: found_.length - groups.length, groups: groups.length, files: groups.reduce((n, g) => n + g.files.length, 0), bytes: groups.reduce((n, g) => n + g.bytes, 0), identical: groups.filter((g) => g.match === 'content').length }, merged: merged.size, low: low.length, check: state() });
  const lists = { duplicates: groups, damaged: found, low };
  if (sub === '/csv') {
    const rows = params.get('kind') === 'duplicates' ? groups.flatMap((g) => g.files) : lists[params.get('kind')];
    const text = ['Wykonawca', 'Tytuł', 'Ścieżka'].join(';') + '\r\n' + rows.map((r) => [r.track.artist, r.track.title, r.path].map((v) => `"${v.replace(/"/g, '""')}"`).join(';')).join('\r\n');
    return new Response(`\ufeff${text}`, { headers: { 'Content-Type': 'text/csv; charset=utf-8', 'Content-Disposition': 'attachment; filename="melodex-duplikaty.csv"' } });
  }
  const items = lists[sub.slice(1)];
  if (!items) return err(404, 'Not Found');
  const from = Number(params.get('offset')) || 0;
  return json({ total: items.length, items: items.slice(from, from + (Number(params.get('limit')) || 20)) });
}
