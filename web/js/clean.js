// „Bez wulgaryzmów”: czy włączone, i która wersja utworu ma wtedy grać (docs/API.md, „Bez wybranych treści”).
// Gdy takiej wersji nie ma, utwór nie gra po cichu w oryginale: Refused niesie powód, a przycisk „Odtwórz mimo to” pokazuje main.js.
import { api } from './api.js';
import { session } from './session.js';
import { plural, store } from './util.js';

const POLL_MS = 800;
const GIVE_UP_MS = 180_000;

export class Refused extends Error {
  constructor(message) { super(message || 'Wersja bez wulgaryzmów nie jest jeszcze przygotowana.'); }
}

/** Wybór na stronie utworu: {id, on}. Znika po wyjściu z niej; na stałe zapisuje ustawienie konta. */
let picked = null;
export function pickClean(id, on) { picked = id == null ? null : { id, on }; }

/** Ustawienie konta; bez konta pamięta je przeglądarka. */
export const cleanDefault = () => (session.user ? !!session.user.clean : store.get('clean', false) === true);
export const cleanOn = (id) => session.features.has('clean') && (picked?.id === id ? picked.on : cleanDefault());

const muted = (n) => `Wyciszono ${plural(n, 'miejsce', 'miejsca', 'miejsc')}.`;
/** Zawsze z zastrzeżeniem: automat mógł coś przeoczyć, a część słów bywa nie do umiejscowienia. */
export function cleanSummary({ status, muted: n, unplaced, message }) {
  const lost = unplaced ? ` ${plural(unplaced, 'miejsca', 'miejsc', 'miejsc')} nie udało się znaleźć w nagraniu, więc możesz je usłyszeć.` : '';
  if (status === 'ready') return `${muted(n)}${lost} Automat mógł coś przeoczyć.`;
  if (status === 'clean') return 'Automat nic nie znalazł, więc gra oryginał. Mógł coś przeoczyć.';
  return message || '';
}

const STEP = { words: 'Rozpoznaję czasy słów', stems: 'Rozdzielam wokal i podkład', mix: 'Przygotowuję plik' };
export const cleanStep = (s) => `${STEP[s.step] || 'Przygotowuję'}: ${s.status === 'queued' ? (s.queue_position ? `w kolejce (pozycja ${s.queue_position})` : 'w kolejce') : `${Math.round((s.progress || 0) * 100)}%`}`;

/** Która wersja: „12”, „12@-3”, „12#mix2”, „12#mix2w” (wyrównany podkład). Podkład nie ma słów (undefined); sam wokal i wersje nieznane tutaj nie mają odmiany (null), więc nie zagrają po cichu. */
function versionOf(t) {
  const m = /^\d+(?:@(-?\d+)|#mix(-?\d+)?(w)?|(#\w+))?$/.exec(t._key || String(t.id));
  if (!m || m[4]) return m?.[4].startsWith('#instrumental') ? undefined : null;
  return { semitones: Number(m[1] || m[2] || 0), mixer: !!t.mix, levelled: !!m[3] };
}

/** Adres do odtworzenia: {src}, a src undefined = gra oryginał, bo nie ma czego wyciszać. null, gdy przestało być potrzebne. Czeka tylko na sam miks. */
export async function prepareClean(t, cancelled) {
  const want = versionOf(t);
  if (want === null) throw new Refused('Ta wersja utworu nie ma odmiany bez wulgaryzmów.');
  if (!want) return {};
  const until = Date.now() + GIVE_UP_MS;
  let ordered = false;
  while (Date.now() < until) {
    let s = await api.clean(t.id, want);
    if (cancelled()) return null;
    if (s.status === 'none' && s.can_order && !s.missing.length && !ordered) { ordered = true; s = await api.orderClean(t.id, want); }
    if (cancelled()) return null;
    if (s.status === 'clean') return {};
    if (s.status === 'ready') return { src: api.streamSrc({ ...t, stream_url: s.url }) };
    if (s.status !== 'queued' && s.status !== 'processing') throw new Refused(s.message);
    if (s.step !== 'mix') throw new Refused('Wersja bez wulgaryzmów jest w przygotowaniu. Spróbuj ponownie za kilka minut.');
    await new Promise((r) => { setTimeout(r, POLL_MS); });
    if (cancelled()) return null;
  }
  throw new Refused('Przygotowanie wersji bez wulgaryzmów trwa zbyt długo. Spróbuj później.');
}
