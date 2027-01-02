// Zadania na plikach z muzyką zlecane spoza karty „Zapisywanie w plikach”: strona utworu, zaznaczanie i porównywanie kopii (docs/API.md, /api/settings/files).
import { api } from './api.js';
import { session } from './session.js';
import { call } from './uploads.js';

const POLL_MS = 400, PART = 8 * 1024 * 1024, PART_MIN = 256 * 1024, TRIES = 5;
const sleep = (ms) => new Promise((ok) => { setTimeout(ok, ms); });

/** Zleca zadanie i czeka na jego koniec. Zwraca {done, failed, errors, halted, made}; `onProgress` dostaje stan w trakcie. */
export async function fileJob(start, onProgress) {
  let { job } = await start();
  for (let lost = 0; job && !job.finished_at;) {
    await sleep(POLL_MS);
    try { ({ job } = await api.filesJob()); lost = 0; } catch (e) { if (e.status || ++lost > 20) throw e; }
    if (job) onProgress?.(job);
  }
  if (job) api.filesStop().catch(() => {}); // skończone znika z karty w ustawieniach
  return job || { done: 0, failed: 0, errors: [], made: [] };
}

/** Po zmianie plików: liczby w menu, ulubione i listy czytają sklep od nowa. */
export async function filesChanged() {
  api.invalidate();
  window.dispatchEvent(new Event('melodex:catalogue'));
  await session.refreshLibrary().catch(() => {});
}

/** Zdanie o tym, co się nie udało; '' gdy wszystko poszło. */
export const jobTrouble = (job) => (job.failed || job.halted ? job.errors[0]?.message || job.halted : '');

/** Wysyła plik, który ma zastąpić plik utworu. Zwraca id przesyłania. */
export async function sendReplacement(trackId, file, { signal, onProgress }) {
  const BASE = '/api/settings/files/replace';
  let id = null, at = 0, size = PART, lost = 0;
  while (!id || at < file.size) {
    const blob = id && file.slice(at, at + size);
    const { status, body } = await (!id ? call('POST', BASE, { json: { track_id: trackId, name: file.name, size: file.size }, signal })
      : lost ? call('GET', `${BASE}/${id}`, { signal }) : call('PUT', `${BASE}/${id}?offset=${at}`, { blob, signal, onProgress: (n) => onProgress((at + Math.min(n, blob.size)) / file.size) }));
    if (status >= 200 && status < 300 && body) { id ||= body.id; at = body.received; lost = 0; onProgress(at / file.size); continue; }
    if (status === 409 && Number.isInteger(body?.received)) { at = body.received; continue; }
    if (status === 413 && size > PART_MIN) { size = Math.max(PART_MIN, size / 2); continue; }
    if (status === 401) { const e = new Error('Sesja wygasła'); e.status = 401; throw e; }
    if (status >= 300 && status < 500) throw new Error(body?.detail || 'Serwer odrzucił ten plik.');
    if (++lost > TRIES) throw new Error('Nie ma połączenia z serwerem. Spróbuj ponownie później.');
    await sleep(1000 * lost);
  }
  return id;
}
