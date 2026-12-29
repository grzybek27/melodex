// Czytanie plików CSV w przeglądarce: kodowanie, separator i cudzysłowy. Zapis komórek: csvCell w components/list-files.js.
import { fold } from './util.js';

/** UTF-8, a starsze pliki z Windows w windows-1250. */
export function decode(buf) {
  let text;
  try { text = new TextDecoder('utf-8', { fatal: true }).decode(buf); } catch { text = new TextDecoder('windows-1250').decode(buf); }
  return text.replace(/^\ufeff/, '');
}

function rowsOf(text, sep) {
  const rows = [];
  let row = [], cur = '', quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c !== '"') cur += c;
      else if (text[i + 1] === '"') { cur += '"'; i++; } else quoted = false;
    } else if (c === '"' && !cur) quoted = true;
    else if (c === sep) { row.push(cur); cur = ''; }
    else if (c === '\n') { row.push(cur.replace(/\r$/, '')); rows.push(row); row = []; cur = ''; }
    else cur += c;
  }
  if (cur || row.length) { row.push(cur.replace(/\r$/, '')); rows.push(row); }
  return rows;
}

/**
 * heads: {pole: ['nagłówek', …]} małymi literami bez polskich znaków → {has: pole => czy jest taka kolumna, rows: [{pole: tekst, line}]}.
 * `line`: numer wiersza jak w arkuszu; puste wiersze są pominięte.
 */
export function readCsv(text, heads) {
  const first = text.split('\n', 1)[0];
  const sep = [';', ',', '\t'].reduce((a, b) => (first.split(b).length > first.split(a).length ? b : a));
  const [head = [], ...rows] = rowsOf(text, sep);
  const names = head.map((x) => fold(x.trim()));
  const at = Object.fromEntries(Object.entries(heads).map(([k, list]) => [k, names.findIndex((n) => list.includes(n))]));
  const get = (r, k) => (at[k] < 0 ? '' : (r[at[k]] || '').trim().replace(/^'(?=[=+\-@])/, '')); // apostrof chroni w arkuszu przed formułą
  return { has: (k) => at[k] >= 0, rows: rows.map((r, i) => ({ r, line: i + 2 })).filter(({ r }) => r.some((x) => x.trim())).map(({ r, line }) => ({ ...Object.fromEntries(Object.keys(heads).map((k) => [k, get(r, k)])), line })) };
}
