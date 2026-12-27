// Dane listy na występ: wczytane raz w całości i trzymane w pamięci strony, żeby na scenie internet nie był potrzebny.
import { accounts } from './accounts-api.js';
import { session } from './session.js';
import { keyName } from './views/pitch.js';
import { semitoneLabel } from './components/product.js';

const KEY_POLL_MS = 8000;
const cache = new Map(); // „konto:lista” -> odpowiedź GET /api/lists/{id}/stage
const at = (id) => `${session.user?.id}:${id}`;
let saving = Promise.resolve(); // zapisy idą po kolei, więc starszy nie nadpisze nowszego

export const cachedStage = (id) => cache.get(at(id)) || null;
export const forgetStage = (id) => cache.delete(at(id));

export async function fetchStage(id, signal) {
  await saving; // odpowiedź musi już zawierać to, co właśnie wpisano
  const data = await accounts.stage(id, {}, signal);
  cache.set(at(id), data);
  return data;
}

/** `patch`: {note} lub {semitones}. Rzuca błąd zapytania; pozycja w pamięci ma nową wartość od razu, także bez internetu. */
export function saveStageItem(id, item, patch) {
  Object.assign(item, patch);
  const sent = saving.then(() => accounts.saveStageItem(id, item.item_id, patch));
  saving = sent.catch(() => {});
  return sent;
}

/** Dopytuje o tonacje, które serwer dopiero rozpoznaje. Błędy pomija: na scenie nic nie może przeszkadzać. Zwraca funkcję kończącą. */
export function watchKeys(id, data, onChange) {
  let timer = 0, ctrl = null, stopped = false;
  const next = () => { if (!stopped && data.items.some((i) => i.key_status === 'processing')) timer = setTimeout(ask, KEY_POLL_MS); };
  async function ask() {
    ctrl = new AbortController();
    try {
      const fresh = new Map((await accounts.stage(id, { text: false }, ctrl.signal)).items.map((i) => [i.item_id, i]));
      if (stopped) return;
      for (const i of data.items) {
        const f = fresh.get(i.item_id);
        if (f) Object.assign(i, { key: f.key, key_sure: f.key_sure, key_status: f.key_status });
      }
      onChange();
    } catch (e) { if (e.status === 401 || e.status === 403 || e.status === 404) return; }
    next();
  }
  next();
  return () => { stopped = true; clearTimeout(timer); ctrl?.abort(); };
}

export const shiftOf = (i) => i.semitones ?? i.my_semitones;

/** Tonacja na występ: {name, about}. `about` mówi, skąd się wzięła i czy można jej ufać. */
export function stageKey(i) {
  const n = shiftOf(i);
  const from = !n ? 'oryginał' : i.semitones === null ? 'Moja tonacja' : 'na ten występ';
  if (i.key) return { name: keyName(i.key, n), about: [from, n ? semitoneLabel(n) : '', i.key_sure ? '' : 'niepewna, sprawdź na ucho'].filter(Boolean).join(' · ') };
  const unknown = i.key_status === 'processing' ? 'rozpoznaję tonację…' : 'tonacja utworu nieznana';
  return n ? { name: semitoneLabel(n), about: `${from} · ${unknown}` } : { name: '', about: unknown };
}

/** Notatki i tonacje do przeniesienia na inną listę albo do przywrócenia po usunięciu. */
export const stageOf = (items) => items.filter((i) => i.track && (i.note || (i.semitones ?? null) !== null)).map((i) => ({ track_id: i.track.id, note: i.note, semitones: i.semitones }));
