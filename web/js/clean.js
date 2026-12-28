// Odsłuch bez niepożądanych treści: czy włączony, których rodzajów dotyczy i która wersja utworu ma wtedy grać (docs/API.md, „Bez niepożądanych treści”).
// Gdy takiej wersji nie ma, utwór nie gra po cichu w oryginale: Refused niesie powód, a przycisk „Odtwórz mimo to” pokazuje main.js.
import { api } from './api.js';
import { session } from './session.js';
import { plural, store } from './util.js';
import { KINDS } from './components/content-mark.js';

const POLL_MS = 800;
const GIVE_UP_MS = 180_000;

export class Refused extends Error {
  constructor(message) { super(message || 'Wersja bez niepożądanych treści nie jest jeszcze przygotowana.'); }
}

/** Wybór na otwartej stronie utworu: {id, on, kinds}, z przynajmniej jednym rodzajem. Znika po wyjściu z niej. */
let picked = null;
export const pickClean = (choice) => { picked = choice; };
export const dropClean = (choice) => { if (picked === choice) picked = null; };

/** Dla wszystkich utworów: gość nie ma ustawień konta, więc pamięta to przeglądarka. */
export function rememberClean(on, kinds) {
  store.set('clean', on);
  if (kinds.length) store.set('cleanKinds', kinds);
}

/** Ustawienie konta; bez konta pamięta je przeglądarka. */
export const cleanDefault = () => (session.user ? !!session.user.clean : store.get('clean', false) === true);
const savedKinds = () => (session.user ? session.user.clean_kinds : store.get('cleanKinds', null)) || Object.keys(KINDS); // bez własnego wyboru: wszystkie rodzaje
/** Co wyciszać w tym utworze: rodzaje treści z content-mark.js. */
export const cleanKinds = (id) => (picked?.id === id ? picked.kinds : savedKinds());
export const cleanOn = (id) => session.features.has('clean') && (picked?.id === id ? picked.on : cleanDefault());

const muted = (n) => `Wyciszono ${plural(n, 'miejsce', 'miejsca', 'miejsc')}.`;
/** Zawsze z zastrzeżeniem: automat mógł coś przeoczyć, a część słów bywa nie do umiejscowienia. */
export function cleanSummary({ status, muted: n, unplaced, message }) {
  const lost = unplaced ? ` ${plural(unplaced, 'miejsca', 'miejsc', 'miejsc')} nie udało się znaleźć w nagraniu, więc możesz je usłyszeć.` : '';
  if (status === 'ready') return `${muted(n)}${lost} Automat mógł coś przeoczyć.`;
  if (status === 'clean') return 'Automat nie znalazł niepożądanych treści, więc nie ma czego wyciszać. Mógł coś przeoczyć.';
  return message || '';
}

const STEP = { words: 'Rozpoznaję czasy słów', stems: 'Rozdzielam wokal i podkład', mix: 'Przygotowuję plik' };
export const cleanStep = (s) => `${STEP[s.step] || 'Przygotowuję'}: ${s.status === 'queued' ? (s.queue_position ? `w kolejce (pozycja ${s.queue_position})` : 'w kolejce') : `${Math.round((s.progress || 0) * 100)}%`}`;

/** Sam wokal albo sam podkład („12#vocals”, „12@-3~instrumental”), a nie cały utwór. */
export const isPart = (t) => /[#~](?!mix|demo)/.test(t._key || '');
/** Podkład nie ma słów, więc zawsze gra tak samo. */
const wordless = (t) => /[#~]instrumental/.test(t._key || '');
/** Które rodzaje mają być wyciszone w tej wersji utworu; [] = gra oryginał. */
export const mutedIn = (t) => (cleanOn(t.id) && !wordless(t) ? [...cleanKinds(t.id)].sort() : []);
/** Czego dotyczy zgoda „Odtwórz mimo to”: całego utworu, a przy samym wokalu tylko wokalu. */
export const consentOf = (t) => (isPart(t) ? t._key : t.id);

/** Która wersja: „12”, „12@-3”, „12#mix2”, „12#mix2w” (wyrównany podkład). Sam wokal i wersje nieznane tutaj nie mają odmiany (null), więc nie zagrają po cichu. */
function versionOf(t) {
  const m = /^\d+(?:@(-?\d+)|#mix(-?\d+)?(w)?)?$/.exec(t._key || String(t.id));
  return m && { semitones: Number(m[1] || m[2] || 0), mixer: !!t.mix, levelled: !!m[3] };
}

/** Adres do odtworzenia: {src}, a src undefined = gra oryginał, bo nie ma czego wyciszać. null, gdy przestało być potrzebne. Czeka tylko na sam miks. */
export async function prepareClean(t, cancelled, kinds = cleanKinds(t.id)) {
  if (wordless(t)) return {};
  const version = versionOf(t), want = { ...version, kinds }, until = Date.now() + GIVE_UP_MS;
  if (!version) throw new Refused('Ta wersja utworu nie ma odmiany bez niepożądanych treści.');
  let ordered = false;
  while (Date.now() < until) {
    let s = await api.clean(t.id, want);
    if (cancelled()) return null;
    // Brakuje najwyżej samego pliku; po dawnym błędzie próbujemy raz jeszcze.
    if (['none', 'error'].includes(s.status) && s.can_order && !s.missing.length && !ordered) { ordered = true; s = await api.orderClean(t.id, want); }
    if (cancelled()) return null;
    if (s.status === 'clean') return {};
    if (s.status === 'ready' && s.url) return { src: api.streamSrc({ ...t, stream_url: s.url }) }; // bez adresu, gdy dostęp właśnie się skończył
    if (s.status !== 'queued' && s.status !== 'processing') throw new Refused(s.message);
    if (s.message) throw new Refused(`Wersja bez niepożądanych treści jeszcze czeka. ${s.message}`);
    if (s.step !== 'mix') throw new Refused('Wersja bez niepożądanych treści jest w przygotowaniu. Spróbuj ponownie za kilka minut.');
    await new Promise((r) => { setTimeout(r, POLL_MS); });
    if (cancelled()) return null;
  }
  throw new Refused('Przygotowanie wersji bez niepożądanych treści trwa zbyt długo. Spróbuj później.');
}
