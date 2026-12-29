// Metronom i odliczanie: stuknięcia równo z uderzeniami utworu (docs/API.md, „Metronom”). Stuka tym samym wyjściem Web Audio, przez które gra odtwarzacz.
import { holds, player, isArranged } from './player.js';
import { reducedMotion } from './util.js';

const TICK_MS = 25, AHEAD = 0.12, HIDDEN_AHEAD = 1.6;  // s; w ukrytej karcie przeglądarka budzi nas najwyżej raz na sekundę
const JUMP = 0.06;                                     // s: większa zmiana to przewinięcie albo pętla, a nie drżenie zegara
/** Chromium przy zwolnionym tempie oddaje dźwięk wcześniej, niż mówi jego zegar: zmierzone 67 ms przy 50%, 40 ms przy 75%, 0 od 100%. */
const early = (rate) => (rate < 1 && /Chrom(e|ium)\//.test(navigator.userAgent) ? 0.13 * (1 - rate) : 0);

/** Co wystukać przed startem od sekundy `at`: takt przed najbliższym początkiem taktu. `lead`: o ile sekund utworu wcześniej zacząć liczyć. */
export function countPlan(beats, at) {
  const meter = Math.max(...beats.map(([, p]) => p));
  const i = beats.findIndex(([t, p]) => p === 1 && t >= at - 0.05);
  if (i < 0 || beats.length < 3) return null;
  const near = beats.slice(Math.max(0, i - 2), i + 6), gaps = near.slice(1).map(([t], k) => t - near[k][0]).sort((a, b) => a - b), gap = gaps[gaps.length >> 1];
  const first = beats[i][0], clicks = Array.from({ length: meter }, (_, k) => [first - (meter - k) * gap, k + 1]);
  return { at, first, clicks, lead: Math.max(0, at - clicks[0][0] + 0.05) };
}

class Metronome extends EventTarget {
  constructor() {
    super();
    this.id = null; this.beats = null; // [[sekunda, miejsce w takcie]]
    this.on = this.count = false;
    this._plan = null; this._nodes = []; this._marks = [];
    player.countIn = (t, at) => (this.count && this.beats && t.id === this.id && !isArranged(t) ? countPlan(this.beats, at) : null);
    player.addEventListener('counting', (e) => { this._plan = e.detail; this._reset(); this._run(); });
    player.addEventListener('state', () => this._run());
    player.addEventListener('track', () => { this._reset(); this._run(); });
  }

  /** Utwór na stronie i jego uderzenia; null = brak. */
  use(id, beats) { this.id = id; this.beats = beats; this._reset(); this._run(); }
  set(change) { Object.assign(this, change); this._reset(); this._run(); }
  clear() { this.on = this.count = false; this.use(null, null); }

  get _active() { return !!this.beats && holds(this) && !player.demo && (player.playing || player.counting); }

  _run() {
    if (this._active) { this._timer ||= setInterval(() => this._tick(), TICK_MS); this._tick(); return; }
    clearInterval(this._timer); this._timer = 0;
    this._plan = null;
    this._reset();
    this._show(0);
  }
  _reset() {
    for (const n of this._nodes) { try { n.stop(); } catch { /* już zagrał */ } }
    this._nodes = []; this._marks = []; this._until = null;
  }

  _tick() {
    if (!this._active) { this._run(); return; }
    const ctx = player.ctx, now = player.clock, rate = player.audio.playbackRate; // sekunda utworu; przed jego początkiem ujemna
    if (!ctx || player.audio.seeking || (player.counting?.zero == null && player.audio.readyState < 3)) return;
    const mark = ctx.currentTime - now / rate, sorted = [...this._marks].sort((a, b) => a - b), middle = sorted[sorted.length >> 1];
    if (rate !== this._rate || (sorted.length && Math.abs(mark - middle) > JUMP)) { this._reset(); this._rate = rate; }
    this._marks = [...this._marks.slice(-14), mark];
    const steady = [...this._marks].sort((a, b) => a - b)[this._marks.length >> 1], plan = this._plan;
    if (plan && now > plan.first + 0.5) this._plan = null;
    const from = Math.max(now - 0.01, this._until ?? -Infinity), to = Math.min(now + (document.hidden ? HIDDEN_AHEAD : AHEAD) * rate, player.loop?.end ?? Infinity);
    if (to <= from) return;
    this._until = to;
    const song = this.on ? this.beats.filter(([t]) => t >= (plan ? plan.first - 0.05 : 0)) : [];
    for (const [t, p] of [...(plan?.clicks || []), ...song]) {
      if (t < from || t >= to) continue;
      const at = Math.max(ctx.currentTime, steady + t / rate - early(rate));
      this._click(ctx, at, p === 1);
      setTimeout(() => { if (this._active) this._show(p); }, (at - ctx.currentTime) * 1000);
    }
  }

  _click(ctx, at, accent) {
    if (player.audio.muted) return;
    const tone = ctx.createOscillator(), gain = ctx.createGain();
    tone.frequency.value = accent ? 1760 : 1175;
    gain.gain.setValueAtTime(0.0001, at);
    gain.gain.exponentialRampToValueAtTime(Math.max(0.001, player.audio.volume * (accent ? 0.9 : 0.6)), at + 0.002);
    gain.gain.exponentialRampToValueAtTime(0.0001, at + 0.06);
    tone.connect(gain).connect(ctx.destination);
    tone.start(at); tone.stop(at + 0.07);
    this._nodes = [...this._nodes.slice(-16), tone];
  }
  _show(place) { this.dispatchEvent(new CustomEvent('beat', { detail: place })); }
}
export const metronome = new Metronome();
export const flashes = () => !reducedMotion();
