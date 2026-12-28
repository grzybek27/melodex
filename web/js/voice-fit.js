// Tonacja do mojego głosu: nazwy dźwięków i dobór zmiany tonacji. Sama matematyka, bez DOM.
// Dźwięki to numery MIDI: 60 = C4, jeden to półton. Granice te same co w backend/melodex/voice.py.
export const LOWEST = 33, HIGHEST = 96, NARROWEST = 5;
const SHIFT = 6, OCTAVES = 2; // tyle półtonów w każdą stronę zmienia serwer; dalej niż dwie oktawy od nagrania nikt nie śpiewa
const OCTAVE_COST = 4; // śpiewanie oktawę niżej albo wyżej opłaca się dopiero, gdy oszczędza więcej niż tyle półtonów zmiany
// Samo „B” po polsku znaczy B♭, a w zapisie międzynarodowym H, więc nie używamy go wcale (nazwy tonacji: KEY_NAMES w views/pitch.js).
const NAMES = ['C', 'C♯', 'D', 'E♭', 'E', 'F', 'F♯', 'G', 'G♯', 'A', 'B♭', 'H'];

export const noteName = (midi) => `${NAMES[midi % 12]}${Math.floor(midi / 12) - 1}`;

/** Czy a jest przed b: rozstrzyga pierwsza różnica. */
function before(a, b) {
  const i = a.findIndex((v, k) => v !== b[k]);
  return i >= 0 && a[i] < b[i];
}

/**
 * Najmniejsza zmiana, przy której melodia mieści się w głosie, a gdy się nie da, taka, przy której wystaje najmniej.
 * octave: o ile oktaw wyżej (+) albo niżej (−) niż w nagraniu trzeba śpiewać; mężczyzna piosenkę kobiety śpiewa zwykle oktawę niżej.
 * low i high: skrajne dźwięki do zaśpiewania; below i above: o ile półtonów melodia wystaje poza głos z dołu i z góry.
 */
export function fit(melody, voice) {
  let best = null, rank = null;
  for (let octave = -OCTAVES; octave <= OCTAVES; octave++) {
    for (let shift = -SHIFT; shift <= SHIFT; shift++) {
      const move = shift + 12 * octave, low = melody.low + move, high = melody.high + move;
      const below = Math.max(0, voice.low - low), above = Math.max(0, high - voice.high);
      const r = [below + above, Math.max(below, above), Math.abs(shift) + OCTAVE_COST * Math.abs(octave), Math.abs(octave), shift, octave];
      if (!best || before(r, rank)) { best = { shift, octave, low, high, below, above }; rank = r; }
    }
  }
  return best;
}
