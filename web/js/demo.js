// Kiedy gra demo zamiast całego utworu i przygotowanie dema na serwerze (docs/API.md, „Demo z refrenem”).
import { api, ApiError } from './api.js';
import { session } from './session.js';

const POLL_MS = 700;
const GIVE_UP_MS = 90_000;

let preferred = null; // id utworu, dla którego osoba z pełnym dostępem wybrała „Demo” na jego stronie
export function preferDemo(id) { preferred = id; }

/** Tonacja z klucza odtwarzania („12@-3” → -3). Ścieżki separacji („12#vocals”) nie mają dema: null. */
function semitonesOf(t) {
  const key = t._key || '';
  return key.includes('#') ? null : Number(key.split('@')[1] || 0);
}
export const playsDemo = (t) => semitonesOf(t) !== null && (!session.canDownload || preferred === t.id);

/** Czeka, aż serwer przygotuje demo, i zwraca {info, src}; null, gdy w międzyczasie przestało być potrzebne. */
export async function prepareDemo(t, cancelled) {
  const n = semitonesOf(t);
  const until = Date.now() + GIVE_UP_MS;
  let ordered = false;
  while (Date.now() < until) {
    const info = await api.demoInfo(t.id, n);
    if (cancelled()) return null;
    if (info.status === 'ready') return { info, src: api.demoSrc(t, n, info) };
    if (info.status === 'error' && ordered) break;
    if (info.status !== 'processing') { await api.orderDemo(t.id, n); ordered = true; }
    await new Promise((r) => setTimeout(r, POLL_MS));
    if (cancelled()) return null;
  }
  throw new ApiError(422, 'Nie udało się przygotować dema tego utworu');
}
