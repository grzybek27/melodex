// Szacowany czas do końca długich zadań, liczony z tempa postępu widzianego na stronie. Widzi go tylko administrator.
import { fmtLong } from './util.js';
import { session } from './session.js';

const MIN_TIME = 3000; // ms; krótszy pomiar daje przypadkowe wyniki
const WINDOW = 180_000; // starsze tempo przestaje się liczyć, np. po starcie wolniejszego etapu

/** Sekundy do końca → „zostało około 5 min”. */
export const leftText = (sec) => (sec < 60 ? 'zostało mniej niż minuta' : `zostało około ${fmtLong(Math.ceil(sec / 60) * 60)}`);

/**
 * createEta() -> f(postęp 0–1) -> „zostało około 5 min” albo '' (nie wiadomo, albo ogląda to zwykły użytkownik).
 * minStep: o ile postęp musi urosnąć, zanim pojawi się wynik; mniejszy dla zadań liczonych w godzinach.
 */
export function createEta({ minStep = 0.02 } = {}) {
  let samples = [];
  return (p) => {
    if (!session.isAdmin || !(p > 0 && p < 1)) { samples = []; return ''; }
    const now = Date.now(), last = samples.at(-1);
    if (last && p < last.p) samples = []; // zadanie ruszyło od nowa
    if (!samples.length || p > samples.at(-1).p) samples.push({ t: now, p });
    while (samples.length > 2 && now - samples[1].t > WINDOW) samples.shift();
    const { t, p: from } = samples[0], time = now - t, step = p - from;
    if (time < MIN_TIME || step < minStep) return '';
    const left = ((1 - p) * time) / step / 1000;
    return leftText(left);
  };
}
/** „42%” + „zostało…” → „42% · zostało…”. */
export const withEta = (text, eta) => (eta ? `${text} · ${eta}` : text);
