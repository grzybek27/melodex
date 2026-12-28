// Atrapa „Tonacji do mojego głosu” (tylko ?mock=1): skala melodii utworu i głos na koncie. Wołają ją mock.js i accounts-mock.js.
// Skalę od razu mają utwory 1, 5, 9, 13… i 11 (rap, bez melodii); pozostałe dopiero po rozdzieleniu. Utwór 7 kończy się błędem.
const MEASURE_MS = 2500;
const SCALES = { 1: [54, 73], 5: [57, 76], 9: [47, 62], 13: [48, 74] }; // przy głosie A2–E4: +3 i oktawę niżej, sama oktawa, bez zmian, za szeroka
const asked = new Map(); // utwór -> od kiedy liczy się skala

const scaleOf = ({ id }) => {
  if (id === 11) return null;
  const [low, high] = SCALES[id] || [48 + ((id * 5) % 12), 60 + ((id * 5) % 12) + ((id * 7) % 9)];
  return { low, high };
};
const answer = (status, scale = null) => ({ status, scale });

/** `job`: zadanie separacji tego utworu z mock.js. */
export function trackVoice(t, job) {
  if (t.id % 4 === 1 || t.id === 11) return answer('ready', scaleOf(t));
  if (!job.stems.length) return answer(['queued', 'processing'].includes(job.status) ? 'splitting' : 'no_stems');
  if (!asked.has(t.id)) asked.set(t.id, Date.now());
  if (Date.now() - asked.get(t.id) < MEASURE_MS) return answer('processing');
  return t.id === 7 ? answer('error') : answer('ready', scaleOf(t));
}

/** /api/me/voice; `voices`: id konta -> {low, high}. */
export function myVoice({ method, body, voices, user, allowed, json, err, empty }) {
  if (method === 'DELETE') { delete voices[user]; return empty(204); }
  if (method === 'PUT') {
    if (!allowed) return err(404, 'Dopasowanie tonacji do głosu jest wyłączone');
    const { low, high } = body;
    if (![low, high].every((n) => Number.isInteger(n) && n >= 33 && n <= 96)) return err(422, 'Dźwięk musi być w zakresie A1–C7');
    if (high - low < 5) return err(422, 'Najwyższy dźwięk musi być co najmniej o 5 półtonów wyższy od najniższego');
    voices[user] = { low, high };
  }
  return json({ voice: voices[user] || null });
}
