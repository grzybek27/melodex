// Atrapa kontenera separacji w Ustawieniach: modele, gotowe ścieżki, dziennik, restart (docs/API.md). Woła ją mock.js.
// ?mock=1&stems=old|offline|not_installed; bez tego działa nowy kontener.
export const STEMS_MODE = new URLSearchParams(location.search).get('stems') || '';
const DOWNLOAD_MS = 4000, RESTART_MS = 3000;
const hf = 'https://huggingface.co/';
const model = (id, kind, name, author, license, repo, size, ready, required) => ({ id, kind, name, author, license, source_url: hf + repo, size, ready, required, download: null });

export const STEMS_WORKER = {
  version: '1.2.2', config: { threads: 0, output: 'flac', cache_mb: 8192, max_queue: 4, level: true, paused: false, separation_model: 'kim' },
  model: { name: 'Mel-Band RoFormer', author: 'Kimberley Jensen', license: 'MIT', source_url: `${hf}KimberleyJSN/melbandroformer`, ready: true },
  models: [model('kim', 'stems', 'Mel-Band RoFormer', 'Kimberley Jensen', 'MIT', 'KimberleyJSN/melbandroformer', 913106900, true, true),
    model('duality', 'stems', 'Mel-Band RoFormer Duality', 'Aname-Tommy', 'Apache-2.0', 'Aname-Tommy/Mel-Band-Roformer_Duality', 913043907, false, false),
    model('scformer', 'instruments', 'SC-Former Small', 'ZFTurbo', 'MIT', '', 40268927, new URLSearchParams(location.search).get('instr') !== 'model', false),
    model('cohere', 'lyrics', 'Cohere Transcribe 2.0', 'Cohere', 'Apache-2.0', 'CohereLabs/cohere-transcribe-2.0', 2352361856, true, true),
    model('whisper', 'lyrics', 'Whisper large-v3', 'OpenAI', 'MIT', 'openai/whisper-large-v3', 3090835702, true, false)],
  system: { cpus: 4, cpu: 0.42, memory: { total: 8589934592, available: 7900000000 }, disk: { total: 21474836480, free: 17000000000 } },
  jobs: { active: null, queued: 0, cache_bytes: 58000000, cache_items: 3 },
};
const byId = (id) => STEMS_WORKER.models.find((m) => m.id === id);
const starts = new Map();
let restartAt = 0, results = null;

function worker() {
  for (const [id, at] of starts) {
    const m = byId(id), p = (Date.now() - at) / DOWNLOAD_MS;
    if (p >= 1) { m.ready = true; m.download = null; starts.delete(id); } else m.download = { active: true, progress: p, error: null };
  }
  const w = { ...STEMS_WORKER };
  if (STEMS_MODE === 'old') { const { models: _m, ...old } = w; const { separation_model: _s, ...config } = w.config; return { ...old, config }; }
  return w;
}
export const stemsStatus = () => (['offline', 'not_installed'].includes(STEMS_MODE) ? { state: STEMS_MODE, worker: null } : Date.now() < restartAt ? { state: 'offline', worker: null } : { state: 'online', worker: worker() });
/** Wybór modelu na stronie utworu, tylko dla administratora. */
export const stemsChoices = () => (worker().models || []).filter((m) => m.kind === 'stems' && m.ready).map(({ id, name }) => ({ id, name }));
export const choiceName = (id) => byId(id || 'kim').name;

function build(tracks) {
  return Array.from({ length: 30 }, (_, i) => {
    const t = tracks[i % tracks.length], gone = i === 3;
    return { key: `${t.id}_${i + 1}`, track_id: gone ? null : t.id, title: gone ? 'Usunięty utwór' : t.title, artist: t.artist, cover_url: gone ? null : t.cover_url, part: i === 2, current: i !== 2 && !gone,
      duration: t.duration || 200, size: 48e6 + i * 1e6, model: choiceName('kim'), model_id: 'kim', level: i % 4 !== 1, instruments: i % 5 === 0, created: new Date(Date.now() - (i + 1) * 5 * 3600e3).toISOString(), used: new Date(Date.now() - i * 3600e3).toISOString() };
  });
}

/** Odpowiedź albo null, gdy to nie ten adres. */
export function stemsFetch({ path, method, body, url, tracks, json, err }) {
  const rest = path.slice('/api/settings/stems/'.length), known = /^(models|results|service|cache)/.test(rest);
  if (!known) return null;
  results ||= build(tracks);
  if (rest === 'cache') { const removed = results.length; results = []; STEMS_WORKER.jobs.cache_items = 0; STEMS_WORKER.jobs.cache_bytes = 0; return json({ removed }); }
  if (STEMS_MODE) {
    if (rest === 'results') return json({ state: STEMS_MODE === 'old' ? 'outdated' : STEMS_MODE, total: 0, matched: 0, size: 0, offset: 0, items: [] });
    return STEMS_MODE === 'old' ? err(409, 'Zaktualizuj kontener separacji, żeby korzystać z tej funkcji') : err(503, 'Kontener separacji jest niedostępny');
  }
  const m = /^models\/(\w+)$/.exec(rest);
  if (m) {
    const x = byId(m[1]);
    if (!x) return err(409, 'Nie ma takiego modelu');
    if (method === 'POST') starts.set(x.id, Date.now());
    else if (starts.delete(x.id)) x.download = null;
    else if (STEMS_WORKER.config.separation_model === x.id) return err(409, 'Ten model jest wybrany do rozdzielania. Najpierw wybierz inny');
    else x.ready = false;
    return json({ models: worker().models }, method === 'POST' ? 202 : 200);
  }
  if (rest === 'service/log') return json({ text: '2026-12-28 01:00:00 INFO Start usługi 1.2.2\n2026-12-28 01:14:20 INFO Separacja 5_123: 812 s\n2026-12-28 01:20:02 WARNING Zadanie 7_55 nieudane: zepsuty plik' });
  if (rest === 'service/restart') { restartAt = Date.now() + RESTART_MS; return json({ restarting: true }, 202); }
  if (rest === 'results') {
    const q = (url.searchParams.get('q') || '').toLowerCase(), offset = Number(url.searchParams.get('offset') || 0);
    const found = results.filter((x) => `${x.title} ${x.artist}`.toLowerCase().includes(q));
    return json({ state: 'online', total: results.length, matched: found.length, size: results.reduce((n, x) => n + x.size, 0), offset, items: found.slice(offset, offset + Number(url.searchParams.get('limit') || 25)) });
  }
  if (rest === 'results/batch') {
    let done = 0;
    for (const key of body.keys) {
      const x = results.find((r) => r.key === key);
      if (!x) continue;
      if (body.action === 'remove') results = results.filter((r) => r !== x);
      else if (!x.current || done >= 4) continue;
      done += 1;
    }
    return json({ done, skipped: body.keys.length - done, message: done < body.keys.length ? `Kolejka kontenera jest pełna. Zlecono ${done} z ${body.keys.length}, resztę zleć później.` : null });
  }
  return null;
}
