// Atrapa „Podobnych nagrań” i „Fałszywej jakości” (docs/API.md, /api/settings/sound). Woła ją mock.js, a scala quality-mock.js.
const PER_SECOND = 9;
const on = { similar: true, fake: true }, skipped = { similar: new Set(), fake: new Set() };
const one = () => ({ start: 0, waiting: false, base: 0, total: 0, checked: 0, last: null });
const checks = { similar: one(), fake: one() }; // naraz pracuje jedno, drugie czeka
const key = (ids) => [...ids].map(Number).sort((a, b) => a - b).join('-');

function settle(total) {
  const now = Object.values(checks).find((c) => c.start && !c.waiting);
  if (now) tick(now, total);
  const next = !now?.start && Object.values(checks).find((c) => c.waiting);
  if (next) Object.assign(next, { waiting: false, start: Date.now() });
}
function tick(check, total) {
  const done = Math.min(check.total, Math.floor(((Date.now() - check.start) / 1000) * PER_SECOND));
  check.checked = Math.min(total, check.base + done);
  if (done >= check.total) finish(check, 'done', done);
}
function finish(check, reason, done) { check.last = { finished: new Date().toISOString(), reason, done, skipped: 0 }; check.start = 0; }

// [który utwór z kolei, ile sprawdzonych plików trzeba, ocena, zgodność, drugi plik: zmiany w opisie i długości, nazwa pliku]
const PAIRS = [
  [1, 6, 'same', 0.98, (t) => ({ title: t.title.toLowerCase().replace(/[^\p{L}\p{N} ]/gu, ''), artist: t.artist.replace(/(.)\1|e/i, 'ee'), duration: t.duration + 7 }), 'Pobrane/Track 07.mp3'],
  [3, 12, 'same', 0.94, (t) => ({ artist: 'Nieznany wykonawca', title: `${t.artist} ${t.title} tekst`, duration: t.duration - 4 }), 'Składanki/Wesele 2012/CD2/17 nagranie bez opisu z bardzo długą nazwą pliku.mp3'],
  [5, 18, 'version', 0.91, (t) => ({ title: `${t.title} (Radio Edit)`, duration: t.duration - 11 }), 'Single/radio edit.mp3'],
  [7, 24, 'part', 0.72, (t) => ({ title: `${t.title} 2`, duration: t.duration - 58 }), 'Pobrane/skrocone.mp3'],
];
function pairs(tracks, pub) {
  return PAIRS.filter(([i]) => tracks[i]).map(([i, after, match, share, changes, path]) => {
    const t = tracks[i], a = pub(t);
    const b = { ...a, format: 'mp3', bitrate: 192, size: Math.round(a.duration * 24000), ...changes(a), id: t.id + 500000 };
    return { after, match, share, files: [{ track: a, path: `/music/Muzyka/${t._file}` }, { track: b, path: `/music/${path}` }] };
  });
}
const FAKE = [[0, 4, 15100, 'MP3 96 kb/s'], [2, 15, 16300, 'MP3 128 kb/s'], [4, 30, 18900, 'MP3 192–256 kb/s']];
const fakes = (tracks, pub) => FAKE.filter(([i]) => tracks[i]).map(([i, after, hz, source]) => {
  const t = tracks[i], a = pub(t), flac = i !== 4;
  return { after, hz, source, path: `/music/FLAC/${t._file.replace(/\.\w+$/, '')}.${flac ? 'flac' : 'mp3'}`, track: { ...a, format: flac ? 'flac' : 'mp3', bitrate: flac ? 874 : 320, size: Math.round(a.duration * (flac ? 109000 : 40000)) } };
});

/** Para o tych numerach w kształcie grupy z „Powtórzonych”, do scalenia. */
export function pairOf(tracks, pub, ids) { return pairs(tracks, pub).find((g) => key(g.files.map((f) => f.track.id)) === key(ids)); }

export function soundFetch({ path, method, body, params, tracks, gone, pub, json, err }) {
  const total = tracks.length, sub = path.slice('/api/settings/sound'.length);
  settle(total);
  const lists = {
    similar: !on.similar ? [] : pairs(tracks, pub).filter((g) => g.after <= checks.similar.checked && !skipped.similar.has(key(g.files.map((f) => f.track.id))) && !g.files.some((f) => gone.has(f.track.id))),
    fake: !on.fake ? [] : fakes(tracks, pub).filter((x) => x.after <= checks.fake.checked && !skipped.fake.has(key([x.track.id]))),
  };
  const state = (check) => ({ running: !!check.start, waiting: check.waiting, done: check.start ? check.checked - check.base : 0, total: check.start ? check.total : 0, checked: check.checked, tracks: total, last: check.last });
  const none = () => new Response(null, { status: 204 });
  const part = (k) => ({ on: on[k], total: lists[k].length, skipped: skipped[k].size, check: state(checks[k]) });
  if (!sub) {
    if (method === 'PUT') { Object.assign(on, body); return soundFetch({ path, method: 'GET', params, tracks, gone, pub, json, err }); }
    return json({ similar: part('similar'), fake: part('fake') });
  }
  if (sub === '/check') {
    const check = checks[body?.kind || params.get('kind')];
    if (method === 'POST') {
      if (check.start) return err(409, 'To sprawdzanie już trwa');
      if (body?.full || check.checked >= total) check.checked = 0;
      Object.assign(check, { start: Date.now(), waiting: Object.values(checks).some((c) => c.start), base: check.checked, total: total - check.checked });
      return json(state(check), 202);
    }
    if (method === 'DELETE') { if (check.waiting) Object.assign(check, { waiting: false, start: 0 }); else if (check.start) finish(check, 'stopped', check.checked - check.base); return none(); }
    return json(state(check));
  }
  if (sub === '/skips') {
    if (method === 'POST') { skipped[body.kind].add(key(body.ids)); return none(); }
    const ids = params.getAll('ids'), set = skipped[params.get('kind')];
    if (ids.length) set.delete(key(ids)); else set.clear();
    return none();
  }
  const kind = sub === '/csv' ? params.get('kind') : sub.slice(1);
  if (!lists[kind]) return err(404, 'Not Found');
  if (sub === '/csv') {
    const rows = kind === 'similar' ? lists.similar.flatMap((g) => g.files) : lists.fake;
    const text = ['Wykonawca', 'Tytuł', 'Ścieżka'].join(';') + '\r\n' + rows.map((r) => [r.track.artist, r.track.title, r.path].map((v) => `"${v.replace(/"/g, '""')}"`).join(';')).join('\r\n');
    return new Response(`\ufeff${text}`, { headers: { 'Content-Type': 'text/csv; charset=utf-8', 'Content-Disposition': 'attachment; filename="melodex.csv"' } });
  }
  const from = Number(params.get('offset')) || 0;
  return json({ total: lists[kind].length, items: lists[kind].slice(from, from + (Number(params.get('limit')) || 20)).map(({ after, ...x }) => x) });
}
