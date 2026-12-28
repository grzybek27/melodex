// Kiedy gra demo zamiast całego utworu i przygotowanie dema na serwerze (docs/API.md, „Demo z refrenem”).
import { api, ApiError } from './api.js';
import { Refused } from './clean.js';
import { session } from './session.js';

const POLL_MS = 700;
const GIVE_UP_MS = 90_000;

let preferred = null; // id utworu, dla którego osoba z pełnym dostępem wybrała „Demo” na jego stronie
export function preferDemo(id) { preferred = id; }

const previewKey = (t) => `${t.id}~demo`;
/** Odsłuch z kafelka: zawsze demo, także z pełnym dostępem; cały utwór gra dopiero na swojej stronie. Własny klucz, bo to dwa różne odsłuchy. */
export const previewOf = (t) => (session.canDownload && session.offers('demo') ? { ...t, _key: previewKey(t), demoOnly: true } : t);
export const isPreview = (t) => t?._key === previewKey(t);

/** Wersja z klucza odtwarzania („12@-3~instrumental” → {n: -3, variant: 'instrumental'}). Ścieżki separacji („12#vocals”) nie mają dema: null. */
function versionOf(t) {
  const m = /^\d+(?:@(-?\d+))?(?:~(\w+))?$/.exec(t._key || String(t.id));
  return m && { n: Number(m[1] || 0), variant: m[2] && m[2] !== 'demo' ? m[2] : '' };
}
export function playsDemo(t) {
  if (t.demoOnly) return true; // z kafelka albo z panelu „Inne wersje dema”
  const v = versionOf(t);
  if (!v || !session.canDownload) return !!v;
  return preferred === t.id && (!v.n || !session.user || session.features.has('demo-keys')); // bez zgody na demo w tonacji gra cały plik
}

/** Czeka, aż serwer przygotuje demo, i zwraca {info, src}; null, gdy w międzyczasie przestało być potrzebne. `clean`: rodzaje treści do wyciszenia albo null. */
export async function prepareDemo(t, cancelled, clean = null) {
  const { n, variant } = versionOf(t);
  const until = Date.now() + GIVE_UP_MS;
  let ordered = false;
  while (Date.now() < until) {
    const info = await api.demoInfo(t.id, n, variant, clean);
    if (cancelled()) return null;
    if (info.status === 'refused') throw new Refused(info.message);
    if (info.status === 'ready') return { info, src: api.demoSrc(t, n, info, variant, clean) };
    if (variant) throw new ApiError(409, 'tę wersję trzeba przygotować ponownie'); // separacji nie zleca samo kliknięcie ▶
    if (info.status === 'error' && ordered) break;
    if (info.status !== 'processing') { await api.orderDemo(t.id, n, clean); ordered = true; }
    await new Promise((r) => setTimeout(r, POLL_MS));
    if (cancelled()) return null;
  }
  throw new ApiError(422, 'Nie udało się przygotować dema tego utworu');
}
