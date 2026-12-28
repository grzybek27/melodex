// Akord tonacji (porównanie na ucho, czy pasuje do utworu) i pojedynczy dźwięk. Powstają w przeglądarce.
import { h, clamp } from '../util.js';
import { icon } from './icons.js';
import { player } from '../player.js';
import { toast } from './toast.js';

const SECONDS = 2.4;
let ctx = null, stopLast = () => {};

/** Trójdźwięk w dwóch oktawach z basem: dur i moll różnią się tercją. */
export function chordNotes({ tonic, mode }) {
  const root = 48 + tonic - (tonic > 7 ? 12 : 0); // MIDI: E2–G3, żeby wszystkie tonacje brzmiały w podobnym rejestrze
  const third = mode === 'minor' ? 3 : 4;
  return [root, root + 12, root + 12 + third, root + 19, root + 24];
}

/** `type`: barwa oscylatora; „sawtooth” ma dużo składowych, więc niski dźwięk słychać też z telefonu. */
function play(notes, type, loud) {
  stopLast();
  ctx ||= new (window.AudioContext || window.webkitAudioContext)();
  ctx.resume().catch(() => {});
  const at = ctx.currentTime + 0.03;
  const out = ctx.createGain(), soft = ctx.createBiquadFilter();
  soft.type = 'lowpass';
  soft.frequency.value = 2200;
  const volume = loud * clamp(player.audio.volume, 0.25, 1);
  out.gain.setValueAtTime(0, at);
  out.gain.linearRampToValueAtTime(volume, at + 0.02);
  out.gain.exponentialRampToValueAtTime(volume * 0.35, at + 1);
  out.gain.linearRampToValueAtTime(0, at + SECONDS);
  soft.connect(out).connect(ctx.destination);
  const voices = notes.map((note) => {
    const o = ctx.createOscillator();
    o.type = type;
    o.frequency.value = 440 * 2 ** ((note - 69) / 12);
    o.connect(soft);
    o.start(at);
    o.stop(at + SECONDS);
    return o;
  });
  voices[0].onended = () => out.disconnect();
  stopLast = () => {
    out.gain.cancelScheduledValues(ctx.currentTime);
    out.gain.setTargetAtTime(0, ctx.currentTime, 0.02);
    voices.forEach((o) => o.stop(ctx.currentTime + 0.1));
  };
}

/** Gra albo mówi, że się nie da. */
function sound(...args) {
  try { play(...args); } catch { toast('Ta przeglądarka nie potrafi zagrać dźwięku', { type: 'error' }); }
}

/** Jeden dźwięk o numerze MIDI `midi`. */
export const playNote = (midi) => sound([midi], 'sawtooth', 0.2);
export const silence = () => stopLast();

/** `getKey()` zwraca {tonic, mode}; `name()` nazwę dla czytnika ekranu. */
export function chordButton(getKey, name, { testid = 'chord', label = 'Akord' } = {}) {
  const b = h('button.btn.sm.chord-btn', { type: 'button', testid, title: 'Zagraj akord tej tonacji i porównaj z utworem' }, icon('note'), label);
  b.addEventListener('mouseenter', () => b.setAttribute('aria-label', `Zagraj akord: ${name()}`));
  b.addEventListener('focus', () => b.setAttribute('aria-label', `Zagraj akord: ${name()}`));
  b.addEventListener('click', () => sound(chordNotes(getKey()), 'triangle', 0.16));
  return b;
}
