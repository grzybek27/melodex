// Atrapa tempa utworów (tylko ?mock=1). Wartości są zmyślone i zależą od numeru utworu; co dziesiąty „rozpoznaje się” od drugiego zapytania.
const manual = new Map(), asked = new Map();
export const BPM_HINT = 'tempo podaj jako 120, 120-130 albo >=140; możliwe są też „pewne”, „niepewne” i „brak”';

const auto = (t) => (t.id % 10 === 9 && (asked.get(t.id) || 0) < 2) || t.id % 10 === 7 ? null
  : { value: 68 + ((t.id * 37) % 110) + (t.id % 3) / 10, sure: t.id % 5 !== 0, source: 'auto' };
export const bpmOf = (t) => (manual.has(t.id) ? { value: manual.get(t.id), sure: true, source: 'manual' } : auto(t));
export const bpmWhere = (v) => ({ pewne: (t) => !!bpmOf(t)?.sure, niepewne: (t) => bpmOf(t)?.sure === false, brak: (t) => !bpmOf(t) })[v];

/** Uderzenia dla metronomu: co drugie zapytanie dopiero liczy, co siódmy utwór nie ma równego rytmu. */
const counted = new Set();
export function beatsOf(t) {
  if (!counted.has(t.id)) { counted.add(t.id); return { status: 'processing', beats: null }; }
  if (t.id % 10 === 7) return { status: 'ready', beats: null };
  const gap = 60 / (bpmOf(t)?.value || 120), meter = t.id % 4 === 2 ? 3 : 4;
  return { status: 'ready', beats: Array.from({ length: Math.floor((t.duration - 0.4) / gap) }, (_, i) => [Math.round((0.4 + i * gap) * 1000) / 1000, i % meter + 1]) };
}

export function bpmFetch({ path, method, body, tracks, admin, json, err }) {
  const m = /^\/api\/tracks\/(\d+)\/bpm$/.exec(path);
  if (!m) {
    if (!admin) return err(401, 'Zaloguj się jako administrator');
    const all = tracks.map(bpmOf), known = all.filter(Boolean);
    return json({ tracks: all.length, known: known.length, unsure: known.filter((b) => !b.sure).length, manual: manual.size, waiting: tracks.filter((t) => t.id % 10 === 9 && !bpmOf(t)).length, failed: 0 });
  }
  const t = tracks.find((x) => x.id === Number(m[1]));
  if (!t) return err(404, 'Nie znaleziono utworu');
  if (method === 'PUT') {
    if (!admin) return err(401, 'Zaloguj się jako administrator');
    if (body.value !== null && !(body.value >= 20 && body.value <= 400)) return err(422, 'Tempo musi być w zakresie 20–400');
    if (body.value === null) manual.delete(t.id); else manual.set(t.id, Math.round(body.value * 10) / 10);
  }
  asked.set(t.id, (asked.get(t.id) || 0) + 1);
  const bpm = bpmOf(t);
  return json({ status: !bpm && t.id % 10 === 9 ? 'processing' : 'ready', bpm });
}
