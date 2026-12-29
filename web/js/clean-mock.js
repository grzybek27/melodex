// Atrapa wersji z wyciszonymi słowami (tylko ?mock=1). Miejsca i zdania są zmyślone. Czasy słów 2 s, rozdzielenie 12 s (jak panel separacji), miks 1,5 s.
import { contentOf } from './content-mock.js';

const TEXT = { vulgar: 'k***a', sex: 'seks', violence: 'wyciągam broń', drugs: 'piguły', alcohol: 'wódki', hate: 'biała siła', selfharm: 'podetnę żyły' };
const NAMES = { vulgar: 'wulgaryzmy', sex: 'seks', violence: 'przemoc', drugs: 'narkotyki', alcohol: 'alkohol', hate: 'nienawiść', selfharm: 'samobójstwo' };
const maskOf = (kinds) => Object.keys(NAMES).reduce((sum, k, i) => sum + (kinds.includes(k) ? 1 << i : 0), 0);
export const cleanLabel = (mask) => `wyciszone: ${Object.values(NAMES).filter((_, i) => mask & (1 << i)).join(', ')}`;
/** Jak na serwerze: w nazwie i etykiecie są tylko rodzaje, które mają swoje miejsce. */
const placedMask = (a, kinds) => maskOf(kinds.filter((k) => a.places.some((p) => p.kind === k))) || maskOf(kinds);
const presentIn = (a) => Object.keys(NAMES).filter((k) => [...a.places, ...a.unplaced].some((p) => p.kind === k));
const WORDS_MS = 2000, STEMS_MS = 12000, MIX_MS = 1500;
const words = new Map(), mixes = new Map(), orders = new Map(), own = new Map();
const none = () => ({ add: [], skip: [], done: [] });
const past = (map, id, ms) => map.has(id) && Date.now() - map.get(id) >= ms;
const over = (a, b) => a.kind === b.kind && Math.min(a.end, b.end) > Math.max(a.start, b.start);

function placesOf(t) {
  const c = contentOf(t), e = own.get(t.id) || none();
  const auto = (c.kinds || []).flatMap((kind, i) => (kind === 'vulgar' ? [[3, 3.4], [8.2, 8.6]] : [[12 + i * 3, 14.5 + i * 3]]).map(([start, end]) => ({ start, end, kind, text: TEXT[kind], source: 'word' })));
  const lost = c.kinds?.includes('vulgar') ? [{ kind: 'vulgar', text: 'zmyślona linijka, której k***a nie słychać' }] : [];
  const skipped = auto.filter((p) => e.skip.some((x) => over(x, p)));
  return { checked: c.checked, timed: past(words, t.id, WORDS_MS), length: t.duration, skipped, places: [...auto.filter((p) => !skipped.includes(p)), ...e.add.map((p) => ({ ...p, text: '', source: 'manual' }))].sort((a, b) => a.start - b.start),
    unplaced: lost.filter((x) => !e.done.some((d) => d.text === x.text)), edits: e };
}
/** Ścieżki do wzięcia: nowe albo poprzednie, które działają do końca rozdzielania od nowa. */
const stemsIn = (t, { stemJobs, stemKept }) => past(stemJobs, t.id, STEMS_MS) || stemKept.has(t.id);
/** Plik z poprzednich ścieżek znika, gdy są już nowe. */
function dropOld(t, { stemJobs }) {
  const swapped = (stemJobs.get(t.id) || 0) + STEMS_MS;
  if (Date.now() >= swapped) for (const [id, at] of mixes) if (id.startsWith(`${t.id}|`) && at < swapped) mixes.delete(id);
}

function stateOf(t, kinds, tail, { stemJobs, stemKept, may }) {
  const a = placesOf(t), places = a.places.filter((p) => kinds.includes(p.kind)), unplaced = a.unplaced.filter((x) => kinds.includes(x.kind)).length;
  const id = `${t.id}|${tail}|${JSON.stringify(places)}`, key = `${t.id}|${tail}|${kinds.join()}`; // plik zależy od miejsc, a nie od tego, o ile rodzajów ktoś pyta
  const stuck = a.timed && !places.length; // rozpoznanie już było, a miejsca dalej nie ma
  const missing = stuck ? [] : [!a.timed && 'words', !stemsIn(t, { stemJobs, stemKept }) && 'stems'].filter(Boolean);
  const out = { status: 'none', step: null, progress: 0, queue_position: 0, found: [...new Set(places.map((p) => p.kind))], present: presentIn(a), muted: places.length, unplaced, missing, can_order: !stuck && (may || !missing.length), message: null,
    version: places.map((p) => Math.round(p.start * 100 + p.end)).join('-'), mask: placedMask(a, kinds), label: cleanLabel(placedMask(a, kinds)) };
  const going = (step, start, ms) => { const p = Math.min(1, (Date.now() - start) / ms); return { ...out, status: p < 0.1 ? 'queued' : 'processing', step, progress: p }; };
  if (a.checked && !places.length && !unplaced) return { ...out, status: 'clean' };
  dropOld(t, { stemJobs });
  if (past(mixes, id, MIX_MS)) return { ...out, status: 'ready', progress: 1 };
  if (mixes.has(id)) return going('mix', mixes.get(id), MIX_MS);
  if (stuck) orders.delete(key);
  if (orders.has(key) || (missing.length && [...orders.keys()].some((k) => k.startsWith(`${t.id}|`)))) { // kolejne kroki zlecenia, wspólne dla wszystkich wyborów
    if (!words.has(t.id)) words.set(t.id, Date.now());
    if (missing.includes('words')) return going('words', words.get(t.id), WORDS_MS);
    if (!stemJobs.has(t.id)) stemJobs.set(t.id, Date.now());
    if (missing.includes('stems')) return going('stems', stemJobs.get(t.id), STEMS_MS);
    orders.delete(key);
    mixes.set(id, Date.now());
    return going('mix', Date.now(), MIX_MS);
  }
  const wait = 'Wersja z wyciszonymi słowami nie jest jeszcze przygotowana.', where = 'W tekście są takie treści, ale nie wiadomo, w którym miejscu nagrania.';
  return { ...out, status: a.checked ? 'none' : 'unchecked', message: !a.checked ? 'Nie wiemy, co jest w tekście: nie mamy tekstu tego utworu.' : stuck ? where : wait + (out.can_order ? '' : ' Może ją przygotować administrator.') };
}

/** `marks`: ta osoba widzi oznaczenia treści, więc odpowiedź ma `present`. */
export function cleanFetch({ t, places, method, body, params, offered, marks, admin, full, everyone, stemJobs, stemKept, json, err }) {
  if (places) {
    if (method === 'PUT') own.set(t.id, body);
    return json(placesOf(t));
  }
  const asked = body ? body.kinds || ['vulgar'] : params.getAll('kinds'), kinds = Object.keys(NAMES).filter((k) => asked.includes(k)), semitones = Number(body ? body.semitones || 0 : params.get('semitones') || 0), mixer = body ? !!body.mixer : params.get('mixer') === 'true', levelled = body ? !!body.levelled : params.get('levelled') === 'true';
  if (!offered('cleanmix') && !offered('clean')) return err(403, 'Wersje z wyciszonymi słowami są wyłączone');
  const may = admin || (full && everyone), tail = `${semitones}|${mixer}|${levelled}`, look = () => stateOf(t, kinds, tail, { stemJobs, stemKept, may });
  let s = look();
  if (method === 'POST' && ['none', 'unchecked', 'error'].includes(s.status)) {
    if (!full || !s.can_order) return err(403, s.message);
    orders.set(`${t.id}|${tail}|${kinds.join()}`, Date.now());
    s = look();
  }
  const { mask, present, version, ...rest } = s, name = `${semitones}${mixer ? '' : 'v100i100'}${levelled ? 'w' : ''}c${mask}`;
  const base = `/api/tracks/${t.id}/mixes/${name}`, done = s.status === 'ready' && full;
  return json({ ...rest, ...(marks ? { present } : {}), name, url: done ? `${base}/stream?v=${version}` : null, download_url: done && !mixer && offered('cleanmix') ? `${base}/file` : null }, method === 'POST' && s.status !== 'ready' ? 202 : 200);
}

const fine = []; // [id, miejsce] ocenione „Wyciszaj”
/** Przegląd wyciszeń: po dwa utwory na stronę, a druga strona jest pusta, jak na serwerze, który nie zdążył. */
export function reviewFetch({ method, body, params, tracks, pub, json }) {
  if (method === 'POST') {
    const { track_id: id, place, verdict } = body, e = own.get(id) || none();
    const rest = (list) => list.filter((x) => !over(x, place));
    for (let i = fine.length - 1; i >= 0; i--) if (fine[i][0] === id && over(fine[i][1], place)) fine.splice(i, 1);
    own.set(id, { ...e, skip: [...rest(e.skip), ...(verdict === 'remove' ? [place] : [])] });
    if (verdict === 'keep') fine.push([id, place]);
    return new Response(null, { status: 204 });
  }
  const kind = params.get('kind'), page = Number((params.get('after') || '0-0').split('-')[1]);
  const all = tracks.map((t) => ({ t, places: placesOf(t).places.filter((p) => p.source !== 'manual' && (!kind || p.kind === kind) && !fine.some(([id, x]) => id === t.id && over(x, p))) })).filter((x) => x.places.length);
  const from = page > 1 ? (page - 1) * 2 : page * 2, items = page === 1 ? [] : all.slice(from, from + 2);
  return json({ items: items.map(({ t, places }) => ({ track: pub(t), places })), next: all.length > from + (page === 1 ? 0 : 2) ? `1-${page + 1}` : null, untimed: 3 });
}

/** Dopisek do informacji o demie bez niepożądanych treści; `status` tylko przy odmowie. `muted` liczy miejsca w samym fragmencie. */
export function cleanDemo(t, stems, kinds, marks, { start, duration }) {
  const a = placesOf(t), mine = (x) => (kinds.length ? kinds : ['vulgar']).includes(x.kind);
  const inside = start == null ? [] : a.places.filter((p) => mine(p) && p.end > start && p.start < start + duration);
  const out = { muted: inside.length, ...(inside.length ? { version: inside.map((p) => Math.round(p.start * 100 + p.end)).join('-') } : {}), unplaced: a.unplaced.filter(mine).length, message: null, ...(marks ? { present: presentIn(a) } : {}) };
  if (!a.checked) return { ...out, status: 'refused', message: 'Nie wiemy, co jest w tekście: nie mamy tekstu tego utworu.' };
  return a.places.some(mine) && !(a.timed && stemsIn(t, stems)) ? { ...out, status: 'refused', message: 'Wersja bez niepożądanych treści nie jest jeszcze przygotowana.' } : out;
}
/** Własny miks bez niepożądanych treści: {mask, unplaced}; mask 0 = nie ma czego wyciszać, więc zwykły miks. null = trzeba go najpierw przygotować. */
export function cleanMix(t, kinds) {
  const a = placesOf(t), found = presentIn(a).filter((k) => kinds.includes(k));
  if (!past(words, t.id, WORDS_MS)) return null;
  return { mask: found.length && placedMask(a, found), unplaced: a.unplaced.filter((x) => kinds.includes(x.kind)).length };
}
