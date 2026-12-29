// Atrapa oznaczania treści (tylko ?mock=1). Trafienia są zmyślone i zależą od numeru utworu albo jego tekstu.
import { fold } from './util.js';

const KINDS = ['vulgar', 'sex', 'violence', 'drugs', 'alcohol', 'hate', 'selfharm'];
const WORDS = { wulgaryzmy: 'vulgar', seks: 'sex', przemoc: 'violence', narkotyki: 'drugs', alkohol: 'alcohol', nienawisc: 'hate', samobojstwo: 'selfharm' };
const LINES = { vulgar: 'to jest zmyślona linijka i k***a tyle', sex: 'całą noc seks i nic więcej', violence: 'wyciągam broń i strzelam w głowę', drugs: 'kreska na stole, w kieszeni piguły', alcohol: 'polej wódki, noc jest młoda', hate: 'biała siła na murze', selfharm: 'myślę o śmierci każdej nocy' };
const MARKS = { vulgar: [[27, 32]], sex: [[10, 14]], violence: [[0, 13], [16, 33]], drugs: [[0, 15], [29, 35]], alcohol: [[6, 11]], hate: [[0, 10]], selfharm: [[0, 15]] };
export const CONTENT_HINT = 'możliwe wartości to „bez-wulgaryzmów”, „sprawdzona”, „niesprawdzona”, „czysta” albo rodzaj, np. „przemoc”';

const SHORT = 'Przed gwiazdką muszą być co najmniej 3 litery';
const own = { mute: [{ text: 'bimb*', kind: 'alcohol' }], skip: ['sztuka'] };
const manual = new Map(); // id -> {kinds, at}
let started = 0; // od kiedy trwa ponowne sprawdzanie
const AT = '2026-12-24T09:30:00Z';

const found = (t) => [['vulgar', 'violence'], [], null, ['alcohol'], ['sex', 'drugs'], [], 'language', ['vulgar'], [], ['hate', 'selfharm']][t.id % 10];
const auto = (t) => { const f = t._lyrics ? [] : found(t); return Array.isArray(f) ? f : null; };

export function contentOf(t) {
  const own = manual.get(t.id), kinds = auto(t);
  if (own) return { checked: true, kinds: own.kinds, source: 'manual' };
  return kinds ? { checked: true, kinds, source: 'auto' } : { checked: false, reason: found(t) === 'language' ? 'language' : 'no_text' };
}

export function contentWhere(v) {
  const free = /^bez-(.+)$/.exec(v), kind = WORDS[v] || WORDS[free?.[1] === 'wulgaryzmow' ? 'wulgaryzmy' : free?.[1]];
  if (kind) return (t) => { const c = contentOf(t); return c.checked && c.kinds.includes(kind) !== !!free; };
  return { sprawdzona: (t) => contentOf(t).checked, niesprawdzona: (t) => !contentOf(t).checked, czysta: (t) => contentOf(t).checked && !contentOf(t).kinds.length }[fold(v)];
}

function describe(t) {
  const kinds = auto(t);
  return { ...contentOf(t), automatic: kinds && { kinds, language: true, at: AT }, manual: manual.get(t.id) || null,
    hits: (kinds || []).map((kind) => ({ kind, enough: true, lines: [{ line: 3, text: LINES[kind], marks: MARKS[kind] }], more: kind === 'vulgar' ? 2 : 0 })) };
}

export function contentFetch({ path, method, body, query, tracks, json, err }) {
  const m = /^\/api\/tracks\/(\d+)\/content$/.exec(path);
  if (m) {
    const t = tracks.find((x) => x.id === Number(m[1]));
    if (!t) return err(404, 'Nie znaleziono utworu');
    if (method === 'PUT') {
      if (body.kinds) manual.set(t.id, { kinds: KINDS.filter((k) => body.kinds.includes(k)), at: new Date().toISOString() }); else manual.delete(t.id);
    }
    return json(describe(t));
  }
  if (path.endsWith('/words')) {
    if (method === 'PUT') {
      const both = body.mute.find((w) => body.skip.some((x) => fold(x) === fold(w.text)));
      if ([...body.mute.map((w) => w.text), ...body.skip].some((x) => x.includes('*') && x.length < 4)) return err(422, SHORT);
      if (both) return err(422, `„${both.text}” jest na obu listach`);
      own.mute = [...new Map(body.mute.map((w) => [fold(w.text), w])).values()];
      own.skip = [...new Map(body.skip.map((w) => [fold(w), w])).values()];
      started = Date.now();
    }
    return json(structuredClone(own));
  }
  if (path.endsWith('/where')) {
    const text = query.get('text');
    if (text.includes('*') && text.replace('*', '').length < 3) return err(422, SHORT);
    const t = tracks[0], none = text.length > 12;
    return json(none ? { tracks: 0, samples: [] } : { tracks: 4, samples: [{ track_id: t.id, title: t.title, artist: t.artist, line: `zmyślona linijka, a w niej ${text}` }] });
  }
  if (method === 'POST') started = Date.now();
  const all = tracks.map(contentOf), done = all.filter((c) => c.checked);
  const share = started ? Math.min(1, (Date.now() - started) / 6000) : 1;
  const count = (fn) => done.filter(fn).length;
  return json({ tracks: all.length, checked: done.length, clean: count((c) => !c.kinds.length), manual: manual.size, found: Object.fromEntries(KINDS.map((k) => [k, count((c) => c.kinds.includes(k))])),
    waiting: Math.ceil(done.length * (1 - share)), no_text: all.filter((c) => c.reason === 'no_text').length, language: all.filter((c) => c.reason === 'language').length }, method === 'POST' ? 202 : 200);
}
