// Atrapa wersji bez perkusji i bez basu (tylko ?mock=1). Dodatek jest domyślnie wyłączony; ?instr=on włącza go od razu, ?instr=model także bez pobranego modelu.
// Utwór 2 kończy się błędem.
import { STEMS_MODE, STEMS_WORKER, stemsStatus } from './stems-mock.js';

const WORK_MS = 6000, jobs = new Map();

export function instrumentsFetch({ t, method, can, minutes, json, err }) {
  const { worker } = stemsStatus();
  const model = worker?.models?.find((m) => m.id === 'scformer');
  const state = !worker ? { state: 'offline' } : STEMS_MODE === 'old' ? { state: 'outdated' } : model.ready ? { state: 'ready' }
    : model.download ? { state: 'downloading', download: model.download.progress } : { state: 'model', error: null };
  if (method === 'POST') {
    if (!can) return err(403, 'Wersję bez perkusji i bez basu może zlecić tylko administrator');
    if (state.state !== 'ready') return err(503, 'Model do usuwania perkusji i basu nie jest pobrany');
    if (!jobs.has(t.id) || t.id === 2) jobs.set(t.id, Date.now());
  }
  const p = jobs.has(t.id) ? Math.min(1, (Date.now() - jobs.get(t.id)) / WORK_MS) : 0;
  const status = !jobs.has(t.id) ? 'none' : t.id === 2 && p > 0.4 ? 'error' : p >= 1 ? 'ready' : 'processing';
  const base = `/api/tracks/${t.id}/instruments`, format = STEMS_WORKER.config.output === 'flac' ? 'flac' : 'mp3';
  return json({ status, progress: p, error: status === 'error' ? 'Nie udało się usunąć instrumentów' : null, queue_position: 0, can_order: can, max_minutes: minutes, worker: state,
    versions: status !== 'ready' ? [] : [['no_drums', 'Bez perkusji'], ['no_bass', 'Bez basu']].map(([id, label]) => ({ id, label, size: 24e6, format, stream_url: `${base}/${id}/stream`, download_url: `${base}/${id}/download` })) }, method === 'POST' && status !== 'ready' ? 202 : 200);
}
