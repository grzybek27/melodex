// Śpiew do mikrofonu: jaki to dźwięk i czy ktoś go trzyma. Nic się nie nagrywa ani nie wysyła, liczy sama przeglądarka.
// Wysokość daje metoda YIN, jak w backend/melodex/melody.py. Wyniki to numery MIDI z ułamkiem: 60 = C4.
const LOW_HZ = 52, HIGH_HZ = 2200;     // trochę szerzej niż skala do wyboru (A1–C7)
const CLEAR = 0.15, BEST = 0.05;       // powyżej progu nie słychać jednego wyraźnego dźwięku; o tyle gorszy może być wcześniejszy dołek
const SILENCE = 0.005;                 // głośność (RMS), od której to już śpiew, a nie szum
const FRAME = 4096, RATE = 48000;      // 85 ms przy zwykłym próbkowaniu
const NEAR = 0.7, HOLD_MS = 900, GAP_MS = 200; // jeden dźwięk: tyle półtonów wokół środka, tyle czasu i tak długie potknięcia

export const canSing = () => !!(window.isSecureContext && navigator.mediaDevices?.getUserMedia);

/** Wysokość dźwięku w próbkach `x` albo null, gdy cicho lub nie ma jednego wyraźnego dźwięku. */
export function pitchOf(x, rate) {
  const longest = Math.ceil(rate / LOW_HZ), shortest = Math.floor(rate / HIGH_HZ), size = x.length - longest - 1;
  let power = 0;
  for (let i = 0; i < size; i++) power += x[i] * x[i];
  if (Math.sqrt(power / size) < SILENCE) return null;
  const norm = new Float32Array(longest + 2).fill(1);
  let sum = 0, limit = 1;
  for (let lag = 1; lag <= longest + 1; lag++) {
    let diff = 0;
    for (let i = 0; i < size; i++) { const d = x[i] - x[i + lag]; diff += d * d; }
    sum += diff;
    if (sum) norm[lag] = (diff * lag) / sum;
    if (lag >= shortest && lag <= longest) limit = Math.min(limit, norm[lag]);
  }
  limit = Math.min(limit + BEST, CLEAR);
  for (let lag = shortest; lag <= longest; lag++) { // pierwszy dołek, bo kolejne to ten sam dźwięk oktawę niżej
    const a = norm[lag - 1], b = norm[lag], c = norm[lag + 1];
    if (b < limit && b <= a && b < c) return 69 + 12 * Math.log2(rate / (lag + (a - c) / (2 * (a - 2 * b + c))) / 440);
  }
  return null;
}

/** Czeka, aż ktoś utrzyma jeden dźwięk. Zwrócona funkcja bierze wysokość (albo null) i czas w ms, oddaje {note, held: 0–1}. */
export function holder() {
  let heard = [], octaves = 0, from = 0, last = -Infinity;
  const middle = () => [...heard].sort((a, b) => a - b)[heard.length >> 1];
  return (midi, now) => {
    const away = midi == null || !heard.length ? 0 : Math.abs(midi - middle());
    if (midi != null && away <= NEAR) {
      if (!heard.length) from = now;
      heard.push(midi);
      last = now;
    } else if (now - last > GAP_MS || (Math.abs(away - 12) <= NEAR && ++octaves > heard.length)) {
      // Cisza, inny dźwięk albo głos chrypi i częściej słychać go o oktawę obok niż na początku. Krótkie potknięcie nie przerywa.
      heard = midi == null ? [] : [midi];
      octaves = 0;
      from = last = now;
    }
    return heard.length ? { note: Math.round(middle()), held: Math.min(1, (last - from) / HOLD_MS) } : { note: null, held: 0 };
  };
}

/** Otwiera mikrofon: {hear() -> wysokość albo null, close()}. Wołaj wprost z kliknięcia, inaczej Safari nie włączy dźwięku. */
export async function openMic() {
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  let stream = null;
  const wake = () => ctx.resume().catch(() => {});
  const close = () => { stream?.getTracks().forEach((track) => track.stop()); ctx.close().catch(() => {}); };
  wake();
  try {
    // Poprawianie rozmowy (echo, szum, głośność) psuje długie śpiewane dźwięki.
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
    wake(); // włączenie mikrofonu potrafi zatrzymać dźwięk strony w iPhonie
    // Karty dźwiękowe od 96 kHz: bierzemy co którąś próbkę. Okno musi być potęgą dwójki i mieć najwyżej 32768 próbek.
    const step = 2 ** Math.min(3, Math.max(0, Math.round(Math.log2(ctx.sampleRate / RATE))));
    const meter = ctx.createAnalyser(), raw = new Float32Array(FRAME * step), x = step > 1 ? new Float32Array(FRAME) : raw;
    meter.fftSize = FRAME * step;
    ctx.createMediaStreamSource(stream).connect(meter);
    return {
      hear() {
        meter.getFloatTimeDomainData(raw);
        if (step > 1) for (let i = 0; i < FRAME; i++) x[i] = raw[i * step];
        return pitchOf(x, ctx.sampleRate / step);
      },
      close,
    };
  } catch (e) { close(); throw e; }
}
