// Atrapa „Co pasuje do tego utworu” (tylko ?mock=1): zasady jak w backend/melodex/pairing.py, a tonacje i tempa te same, które atrapa pokazuje na stronach utworów.
const PACES = { same: 1, half: 0.5, double: 2 }, SPREAD = 0.06, STEP = 0.02, PER_ARTIST = 2;

const code = (tonic, mode) => `${tonic % 12} ${mode}`;
const compatible = ({ tonic, mode }) => ({
  [code(tonic, mode)]: 'same', [mode === 'minor' ? code(tonic + 3, 'major') : code(tonic + 9, 'minor')]: 'relative',
  [code(tonic + 7, mode)]: 'near', [code(tonic + 5, mode)]: 'near',
});
const apart = (value, beats) => Math.abs(value / beats - 1);
const state = (found) => (!found ? 'unknown' : found.sure ? 'used' : 'unsure');
const compare = (a, b) => a.reduce((sum, x, i) => sum || x - b[i], 0);

/** `keyOf` i `bpmOf` oddają {…, sure} albo null; null zamiast funkcji = wyłączone przez administratora. */
export function matchesOf(t, { tracks, keyOf, bpmOf, songOf, artistOf, pub, limit }) {
  const ownKey = keyOf?.(t), ownBpm = bpmOf?.(t);
  const out = { key: keyOf ? state(ownKey) : 'off', tempo: bpmOf ? state(ownBpm) : 'off', items: [] };
  const fits = out.key === 'used' && compatible(ownKey), tempo = out.tempo === 'used' && ownBpm.value;
  if (!fits && !tempo) return out;
  const found = tracks.filter((x) => x.id !== t.id).map((x) => {
    const key = fits && keyOf(x), bpm = tempo && bpmOf(x);
    const relation = (key?.sure && fits[code(key.tonic, key.mode)]) || null;
    const pace = (bpm?.sure && Object.keys(PACES).find((p) => apart(bpm.value, tempo * PACES[p]) <= SPREAD)) || null;
    if ((fits && !relation) || (tempo && !pace)) return null;
    const far = pace ? Math.floor(apart(bpm.value, tempo * PACES[pace]) / STEP) : 0;
    return { x, rank: [fits && relation !== 'same', tempo && pace !== 'same', far, !t.genre || x.genre !== t.genre, -(x.plays + 2 * x.downloads), x.id],
      fit: { key: relation && { tonic: key.tonic, mode: key.mode, name: key.name }, relation, bpm: pace && bpm.value, pace } };
  }).filter(Boolean).sort((a, b) => compare(a.rank, b.rank));
  const song = (x) => songOf(x) || `${artistOf(x)} ${x.title}`, songs = new Set([song(t)]), many = {};
  for (const { x, fit } of found) {
    const who = artistOf(x);
    if (out.items.length === limit || songs.has(song(x)) || many[who] === PER_ARTIST) continue;
    songs.add(song(x));
    if (who !== 'Nieznany wykonawca') many[who] = (many[who] || 0) + 1;
    out.items.push({ ...pub(x), fit });
  }
  return out;
}
