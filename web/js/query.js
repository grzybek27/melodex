// Składnia wyszukiwarki po stronie UI: podział wpisu na człony, etykiety filtrów i zapis/odczyt panelu „Filtry”.
// Ten sam podział robi backend/melodex/search.py; znaczenie członów zna tylko serwer (i atrapa w mock.js).
import { fold } from './util.js';

export const FIELDS = {
  title: { label: 'Tytuł', names: ['tytuł', 'title'] },
  artist: { label: 'Wykonawca', names: ['wykonawca', 'artist'] },
  album: { label: 'Album', names: ['album'] },
  genre: { label: 'Gatunek', names: ['gatunek', 'genre'] },
  lyrics: { label: 'Tekst', names: ['tekst', 'lyrics'] },
  filename: { label: 'Plik', names: ['plik', 'file'] },
  year: { label: 'Rok', names: ['rok', 'year'] },
  duration: { label: 'Czas', names: ['czas', 'time'], unit: ' min' },
  bitrate: { label: 'Bitrate', names: ['bitrate'], unit: ' kb/s' },
  format: { label: 'Format', names: ['format'] },
  has: { label: 'Ma', names: ['ma', 'has'] },
  content: { label: 'Treść', names: ['treść', 'content'] },
  bpm: { label: 'Tempo', names: ['bpm', 'tempo'], unit: ' BPM' },
  label: { label: 'Etykieta', names: ['etykieta', 'label'] },
};
const ALIASES = new Map(Object.entries(FIELDS).flatMap(([key, f]) => f.names.map((n) => [fold(n), key])));
const isOp = (t) => (t.value === 'LUB' || t.value === 'OR') && !t.field && !t.neg && !t.quoted;

/** „abba -remix rok:1999” → [{raw, value, field, neg, quoted, op}] */
export function tokenize(q) {
  const s = q.replace(/[„”“«»‟]/g, '"');
  const space = (i) => /\s/.test(s[i]);
  const fieldAt = (i) => {
    const re = /([\p{L}\p{M}]{2,20}):/yu;
    re.lastIndex = i;
    const m = re.exec(s);
    return m && ALIASES.has(fold(m[1])) ? { key: ALIASES.get(fold(m[1])), end: re.lastIndex } : null;
  };
  const out = [];
  const add = (start, end, value, field, neg, quoted) => {
    const t = { raw: q.slice(start, end), value, field, neg, quoted };
    t.op = isOp(t);
    out.push(t);
  };
  for (let i = 0; ;) {
    while (i < s.length && space(i)) i++;
    if (i >= s.length) return out;
    const start = i;
    const neg = s[i] === '-' && i + 1 < s.length && !space(i + 1);
    if (neg) i++;
    const f = fieldAt(i);
    if (f) {
      i = f.end;
      let j = i;
      while (j < s.length && space(j)) j++;
      if (j > i && j < s.length && !fieldAt(j + (s[j] === '-' ? 1 : 0)) && !/^(LUB|OR)(\s|$)/.test(s.slice(j, j + 4))) i = j;
    }
    const end = s[i] === '"' ? s.indexOf('"', i + 1) : -1;
    if (end > 0) {
      add(start, end + 1, q.slice(i + 1, end), f?.key || null, neg, true);
      i = end + 1;
      continue;
    }
    if (s[i] === '"') i++;
    const from = i;
    while (i < s.length && !space(i) && s[i] !== '"') i++;
    add(start, i, q.slice(from, i), f?.key || null, neg, false);
  }
}

const join = (tokens) => tokens.map((t) => t.raw).join(' ');
/** Usuwa człon razem z „LUB”, które bez niego nic nie łączy. */
function without(tokens, gone) {
  const list = [...tokens];
  const i = list.indexOf(gone);
  if (list[i - 1]?.op) list.splice(i - 1, 2);
  else list.splice(i, list[i + 1]?.op ? 2 : 1);
  return list;
}

// ---------- etykiety aktywnych filtrów ----------
const HAS = { tekst: 'Ma tekst', lyrics: 'Ma tekst', okladka: 'Ma okładkę', cover: 'Ma okładkę' };
const CONTENT = { 'bez-wulgaryzmow': 'Bez wulgaryzmów', sprawdzona: 'Tylko sprawdzone', niesprawdzona: 'Niesprawdzone', czysta: 'Nic nie znaleziono' };
const BPM = { pewne: 'Pewne tempo', niepewne: 'Niepewne tempo', brak: 'Bez tempa' };
const WORDS = { '>=': 'od ', '<=': 'do ', '>': 'powyżej ', '<': 'poniżej ', '=': '' };

function describe(t) {
  const f = FIELDS[t.field];
  if (!f) return `Bez: ${t.value}`;
  let text = (t.field === 'has' && HAS[fold(t.value)]) || (t.field === 'content' && CONTENT[fold(t.value)]) || (t.field === 'bpm' && BPM[fold(t.value)]);
  if (!text) {
    const value = f.unit || t.field === 'year' ? t.value.replace(/^(>=|<=|[<>=])\s*/, (_, op) => WORDS[op]).replace(/(\d)-(\d)/, '$1–$2') : t.value;
    text = `${f.label}: ${value}${f.unit && /\d$/.test(value) ? f.unit : ''}`;
  }
  return t.neg ? `Bez: ${text}` : text;
}

/** Filtry (pola i wykluczenia) do pokazania pod polem; `rest` to zapytanie bez danego filtra. */
export function chips(q) {
  const tokens = tokenize(q);
  return tokens.filter((t) => (t.field || t.neg) && t.value.trim())
    .map((t) => ({ text: describe(t), raw: t.raw, rest: join(without(tokens, t)) }));
}
/** Warunki do przeczytania: człony złączone „LUB” w jednym, zwykłe słowa razem. */
export function conditions(q) {
  const groups = [], words = [];
  let either = false;
  for (const t of tokenize(q)) {
    if (t.op) { either = groups.length > 0; continue; }
    if (!t.value.trim()) continue;
    if (either) groups.at(-1).push(t); else groups.push([t]);
    either = false;
  }
  const say = (t) => (t.field || t.neg ? describe(t) : `„${t.value}”`);
  const out = groups.filter((g) => g.length > 1 || g[0].field || g[0].neg || g[0].quoted || !words.push(g[0].value)).map((g) => g.map(say).join(' lub '));
  return words.length ? [`„${words.join(' ')}”`, ...out] : out;
}
/** Zapytanie bez filtrów: same słowa i frazy. */
export const plainWords = (q) => tokenize(q).filter((t) => !t.field && !t.neg && !t.op).map((t) => t.value).join(' ');

/** To samo do pokazania: z cudzysłowami i LUB. */
export const plainText = (q) => tokenize(q).filter((t) => !t.field && !t.neg).map((t) => t.raw).join(' ');

// ---------- panel „Filtry” ----------
const quote = (v) => (/[\s"]/.test(v) ? `"${v.replace(/"/g, ' ').trim()}"` : v);
const field = (key, v) => `${FIELDS[key].names[0]}:${v}`;
const each = (v, wrap) => tokenize(v).filter((t) => !t.op && t.value.trim()).map((t) => wrap(t.quoted ? `"${t.value}"` : t.value));
const range = (key) => ({ from = '', to = '' }) => {
  from = from.trim(); to = to.trim();
  if (!from && !to) return [];
  return [field(key, !to ? `>=${from}` : !from ? `<=${to}` : from === to ? from : `${from}-${to}`)];
};
function readRange([t]) {
  if (!t) return { from: '', to: '' };
  const m = /^(>=|<=|[<>=])?\s*(.*)$/s.exec(t.value);
  const next = (v, by) => (['year', 'bpm'].includes(t.field) && /^\d+$/.test(v) ? String(Number(v) + by) : v);
  if (m[1] === '>=' || m[1] === '>') return { from: next(m[2], m[1] === '>' ? 1 : 0), to: '' };
  if (m[1] === '<=' || m[1] === '<') return { from: '', to: next(m[2], m[1] === '<' ? -1 : 0) };
  const r = /^(.*?)\s*(?:\.\.|[-–—])\s*(.*)$/s.exec(m[2]);
  return r ? { from: r[1], to: r[2] } : { from: m[2], to: m[2] };
}
const single = (key) => ({ mine: (t) => t.field === key && !t.neg, read: (ts) => ts[0]?.value || '', write: (v) => (v.trim() ? [field(key, quote(v.trim()))] : []) });
const ranged = (key) => ({ mine: (t) => t.field === key && !t.neg, read: readRange, write: range(key) });
const listed = (ts) => ts.map((t) => (t.quoted ? `"${t.value}"` : t.value)).join(' ');

/** Każde pole panelu: które człony do niego należą, jak je odczytać i zapisać. */
const PANEL = {
  artist: single('artist'), title: single('title'), album: single('album'), genre: single('genre'),
  bitrate: single('bitrate'), format: single('format'), content: single('content'), label: single('label'),
  year: ranged('year'), duration: ranged('duration'), bpm: ranged('bpm'),
  lyrics: { mine: (t) => t.field === 'lyrics' && !t.neg, read: listed, write: (v) => each(v, (x) => field('lyrics', x)) },
  exclude: { mine: (t) => t.neg && !t.field, read: listed, write: (v) => each(v, (x) => `-${x}`) },
  hasLyrics: { mine: (t) => t.field === 'has' && !t.neg && HAS[fold(t.value)] === 'Ma tekst', read: (ts) => ts.length > 0, write: (on) => (on ? [field('has', 'tekst')] : []) },
};
// Człony połączone „LUB” są poza panelem: zmiana jednego pola zepsułaby całą alternatywę.
const owned = (tokens, key) => tokens.filter((t, i) => PANEL[key].mine(t) && !tokens[i - 1]?.op && !tokens[i + 1]?.op);

export const readField = (q, key) => PANEL[key].read(owned(tokenize(q), key));

/** Zapisuje pole panelu w zapytaniu: w miejscu poprzedniej wartości albo na końcu. */
export function writeField(q, key, value) {
  const tokens = tokenize(q);
  const mine = owned(tokens, key);
  const fresh = PANEL[key].write(value).map((raw) => ({ raw }));
  const at = mine.length ? tokens.indexOf(mine[0]) : tokens.length;
  return join([...tokens.slice(0, at), ...fresh, ...tokens.slice(at)].filter((t) => !mine.includes(t)));
}

/** Dopisuje przykład ze ściągi; filtr tego samego pola zastępuje. */
export function addExample(q, example) {
  const [t] = tokenize(example);
  const key = t.field && Object.keys(PANEL).find((k) => PANEL[k].mine(t));
  const tokens = tokenize(q);
  const mine = key ? owned(tokens, key) : tokens.filter((x) => x.raw === example);
  return `${join(tokens.filter((x) => !mine.includes(x)))} ${example}`.trim();
}
