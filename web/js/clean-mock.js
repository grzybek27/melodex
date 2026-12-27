// Atrapa wersji z wyciszonymi słowami (tylko ?mock=1). Miejsca i zdania są zmyślone. Czasy słów 2 s, rozdzielenie 12 s (jak panel separacji), miks 1,5 s.
import { contentOf } from './content-mock.js';

const TEXT = { vulgar: 'k***a', sex: 'całą noc seks i nic więcej', violence: 'wyciągam broń i strzelam w głowę', drugs: 'kreska na stole, w kieszeni piguły', alcohol: 'polej wódki, noc jest młoda', hate: 'biała siła, wynocha stąd', selfharm: 'podetnę żyły dzisiaj w nocy' };
const NAMES = { vulgar: 'wulgaryzmy', sex: 'seks', violence: 'przemoc', drugs: 'narkotyki', alcohol: 'alkohol', hate: 'nienawiść', selfharm: 'samobójstwo' };
const WORDS_MS = 2000, STEMS_MS = 12000, MIX_MS = 1500;
const words = new Map(), mixes = new Map(), orders = new Map(), own = new Map();
const none = () => ({ add: [], skip: [], done: [] });
const past = (map, id, ms) => map.has(id) && Date.now() - map.get(id) >= ms;
const over = (a, b) => a.kind === b.kind && Math.min(a.end, b.end) > Math.max(a.start, b.start);

function placesOf(t) {
  const c = contentOf(t), e = own.get(t.id) || none();
  const auto = (c.kinds || []).flatMap((kind, i) => (kind === 'vulgar' ? [[3, 3.4], [8.2, 8.6]] : [[12 + i * 3, 14.5 + i * 3]]).map(([start, end]) => ({ start, end, kind, text: TEXT[kind], source: kind === 'vulgar' ? 'word' : 'line' })));
  const lost = c.kinds?.includes('vulgar') ? [{ kind: 'vulgar', text: 'zmyślona linijka, której k***a nie słychać' }] : [];
  const skipped = auto.filter((p) => e.skip.some((x) => over(x, p)));
  return { checked: c.checked, timed: past(words, t.id, WORDS_MS), skipped, places: [...auto.filter((p) => !skipped.includes(p)), ...e.add.map((p) => ({ ...p, text: '', source: 'manual' }))].sort((a, b) => a.start - b.start),
    unplaced: lost.filter((x) => !e.done.some((d) => d.text === x.text)), edits: e };
}
const ready = (t, stemJobs) => past(words, t.id, WORDS_MS) && past(stemJobs, t.id, STEMS_MS);

function stateOf(t, kinds, tail, { stemJobs, may }) {
  const a = placesOf(t), places = a.places.filter((p) => kinds.includes(p.kind)), unplaced = a.unplaced.filter((x) => kinds.includes(x.kind)).length;
  const id = `${t.id}|${tail}|${JSON.stringify(places)}`, key = `${t.id}|${tail}`;
  const missing = [!past(words, t.id, WORDS_MS) && 'words', !past(stemJobs, t.id, STEMS_MS) && 'stems'].filter(Boolean);
  const out = { status: 'none', step: null, progress: 0, queue_position: 0, found: [...new Set(places.map((p) => p.kind))], present: [...new Set([...a.places, ...a.unplaced].map((p) => p.kind))], muted: places.length, unplaced, missing, can_order: may || !missing.length, message: null,
    label: `wyciszone: ${kinds.map((k) => NAMES[k]).join(', ')}` };
  const going = (step, start, ms) => { const p = Math.min(1, (Date.now() - start) / ms); return { ...out, status: p < 0.1 ? 'queued' : 'processing', step, progress: p }; };
  if (a.checked && !places.length && !unplaced) return { ...out, status: 'clean' };
  if (past(mixes, id, MIX_MS)) return { ...out, status: 'ready', progress: 1 };
  if (mixes.has(id)) return going('mix', mixes.get(id), MIX_MS);
  if (orders.has(key)) { // kolejne kroki jednego zlecenia
    if (!words.has(t.id)) words.set(t.id, Date.now());
    if (missing.includes('words')) return going('words', words.get(t.id), WORDS_MS);
    if (!a.checked) { orders.delete(key); return { ...out, status: 'error', message: 'Nie wiemy, co jest w tekście: nie mamy tekstu tego utworu.' }; }
    if (!stemJobs.has(t.id)) stemJobs.set(t.id, Date.now());
    if (missing.includes('stems')) return going('stems', stemJobs.get(t.id), STEMS_MS);
    orders.delete(key);
    mixes.set(id, Date.now());
    return going('mix', Date.now(), MIX_MS);
  }
  const wait = 'Wersja z wyciszonymi słowami nie jest jeszcze przygotowana.';
  return { ...out, status: a.checked ? 'none' : 'unchecked', message: a.checked ? wait + (out.can_order ? '' : ' Może ją przygotować administrator.') : 'Nie wiemy, co jest w tekście: nie mamy tekstu tego utworu.' };
}

export function cleanFetch({ t, places, method, body, params, offered, admin, full, everyone, stemJobs, json, err }) {
  if (places) {
    if (method === 'PUT') own.set(t.id, body);
    return json(placesOf(t));
  }
  const kinds = body ? body.kinds || ['vulgar'] : params.getAll('kinds'), semitones = Number(body ? body.semitones || 0 : params.get('semitones') || 0), mixer = body ? !!body.mixer : params.get('mixer') === 'true', levelled = body ? !!body.levelled : params.get('levelled') === 'true';
  if (!offered('cleanmix') && !offered('clean')) return err(403, 'Wersje z wyciszonymi słowami są wyłączone');
  const may = admin || (full && everyone), tail = `${semitones}|${mixer}|${levelled}|${kinds.join()}`, look = () => stateOf(t, kinds, tail, { stemJobs, may });
  let s = look();
  if (method === 'POST' && ['none', 'unchecked', 'error'].includes(s.status)) {
    if (!full || !s.can_order) return err(403, s.message);
    orders.set(`${t.id}|${tail}`, Date.now());
    s = look();
  }
  const base = `/api/tracks/${t.id}/mixes/${semitones}${mixer ? '' : 'v100i100'}${levelled ? 'w' : ''}c1`, done = s.status === 'ready' && full;
  return json({ ...s, name: 'c1', url: done ? `${base}/stream` : null, download_url: done && !mixer && offered('cleanmix') ? `${base}/file` : null }, method === 'POST' && s.status !== 'ready' ? 202 : 200);
}

/** Demo bez wybranych treści: powód odmowy albo null, gdy można grać. */
export function cleanDemo(t, stemJobs, kinds) {
  if (!kinds.length) kinds = ['vulgar'];
  const a = placesOf(t), muted = a.places.filter((p) => kinds.includes(p.kind)).length;
  if (!a.checked) return { muted: 0, unplaced: 0, message: 'Nie wiemy, co jest w tekście: nie mamy tekstu tego utworu.' };
  return muted && !ready(t, stemJobs) ? { muted, unplaced: 0, message: 'Wersja bez wybranych treści nie jest jeszcze przygotowana.' } : null;
}
export function cleanMix(id, kinds) { return kinds.length > 0 && past(words, Number(id), WORDS_MS); }
