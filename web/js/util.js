// Narzędzia wspólne: budowanie DOM bez innerHTML (dane z plików są niezaufane), formaty, odmiana.

/**
 * h('div.klasa#id', {atrybuty, on:{click}, text, dataset}, ...dzieci)
 * Tekst trafia do DOM wyłącznie przez textContent / węzły tekstowe.
 */
export function h(sel, props, ...kids) {
  if (props != null && (props instanceof Node || typeof props !== 'object' || Array.isArray(props))) {
    kids.unshift(props);
    props = null;
  }
  const m = /^([a-z0-9-]+)?((?:[.#][\w-]+)*)$/i.exec(sel);
  const el = document.createElement((m && m[1]) || 'div');
  for (const t of (m && m[2] && m[2].match(/[.#][\w-]+/g)) || []) {
    if (t[0] === '.') el.classList.add(t.slice(1)); else el.id = t.slice(1);
  }
  if (props) {
    for (const [k, v] of Object.entries(props)) {
      if (v == null || v === false) continue;
      if (k === 'on') for (const [ev, fn] of Object.entries(v)) el.addEventListener(ev, fn);
      else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
      else if (k === 'dataset') Object.assign(el.dataset, v);
      else if (k === 'text') el.textContent = v;
      else if (k === 'testid') el.dataset.testid = v;
      else if (k === 'class') el.className += ' ' + v;
      else if (typeof v === 'boolean') { if (k in el) el[k] = v; else el.setAttribute(k, ''); }
      else if (typeof v === 'function' || (typeof v === 'object' && k in el)) el[k] = v;
      else el.setAttribute(k, String(v));
    }
  }
  appendKids(el, kids);
  return el;
}

function appendKids(el, kids) {
  for (const k of kids) {
    if (k == null || k === false) continue;
    if (Array.isArray(k)) appendKids(el, k);
    else el.append(k instanceof Node ? k : String(k));
  }
}

// ---------- Liczby i czas ----------
const nf = new Intl.NumberFormat('pl-PL');
export const fmtNum = (n) => nf.format(n ?? 0);

export function fmtTime(s) {
  if (!Number.isFinite(s) || s < 0) s = 0;
  s = Math.floor(s);
  const hh = Math.floor(s / 3600), mm = Math.floor((s % 3600) / 60), ss = s % 60;
  const p = (x) => String(x).padStart(2, '0');
  return hh ? `${hh}:${p(mm)}:${p(ss)}` : `${mm}:${p(ss)}`;
}

/** 142000 s -> „1 d 15 godz.”, 4980 s -> „1 godz. 23 min” */
export function fmtLong(s) {
  s = Math.round(s || 0);
  const d = Math.floor(s / 86400), hh = Math.floor((s % 86400) / 3600), mm = Math.floor((s % 3600) / 60);
  if (d) return `${d} d ${hh} godz.`;
  if (hh) return `${hh} godz. ${mm} min`;
  if (mm) return `${mm} min`;
  return `${s} s`;
}

export function fmtSize(b) {
  if (!b) return '0 B';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  const i = Math.min(u.length - 1, Math.floor(Math.log(b) / Math.log(1024)));
  const v = b / 1024 ** i;
  return `${v.toLocaleString('pl-PL', { maximumFractionDigits: i >= 2 && v < 100 ? 1 : 0 })} ${u[i]}`;
}

export const fmtBitrate = (t) => (t.bitrate ? `${t.bitrate} kb/s` : '—');

const rtf = new Intl.RelativeTimeFormat('pl', { numeric: 'auto' });
const UNITS = [['year', 31557600], ['month', 2629800], ['week', 604800], ['day', 86400], ['hour', 3600], ['minute', 60]];
export function fmtAgo(iso) {
  const t = Date.parse(iso);
  if (!t) return '';
  const diff = (t - Date.now()) / 1000;
  for (const [unit, sec] of UNITS) if (Math.abs(diff) >= sec) return rtf.format(Math.round(diff / sec), unit);
  return 'przed chwilą';
}
export function fmtDate(iso, withTime = false) {
  const t = Date.parse(iso);
  if (!t) return '';
  return new Date(t).toLocaleString('pl-PL', withTime
    ? { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }
    : { day: 'numeric', month: 'short', year: 'numeric' });
}

/** Odmiana polska: plural(5, 'utwór', 'utwory', 'utworów') -> „5 utworów” */
export function plural(n, one, few, many) {
  const a = Math.abs(n), d = a % 10, dd = a % 100;
  const w = a === 1 ? one : d >= 2 && d <= 4 && !(dd >= 12 && dd <= 14) ? few : many;
  return `${fmtNum(n)} ${w}`;
}
export const nTracks = (n) => plural(n, 'utwór', 'utwory', 'utworów');
export const nArtists = (n) => plural(n, 'wykonawca', 'wykonawców', 'wykonawców');

// ---------- Różne ----------
export function hash(str = '') {
  let x = 2166136261;
  for (let i = 0; i < str.length; i++) x = Math.imul(x ^ str.charCodeAt(i), 16777619) >>> 0;
  return x;
}

export function initials(str = '') {
  const w = str.replace(/[^\p{L}\p{N} ]/gu, ' ').trim().split(/\s+/).filter(Boolean);
  if (!w.length) return '♪';
  return (w.length === 1 ? w[0].slice(0, 2) : w[0][0] + w[1][0]).toUpperCase();
}

export function debounce(fn, ms) {
  let t;
  const d = (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
  d.cancel = () => clearTimeout(t);
  return d;
}

export function shuffled(a) {
  a = a.slice();
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}

export const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
/** Link do wykonawcy: z nazwy albo z utworu (main_artist — bez ft./feat.; fallback na artist). */
export const artistHref = (x) => `#/artist/${encodeURIComponent(typeof x === 'string' ? x : x.main_artist || x.artist)}`;
/** Bez polskich znaków i wielkości liter, do porównań. */
export const fold = (s) => String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/ł/g, 'l').replace(/Ł/g, 'L').toLowerCase();
export const trackLabel = (t) => `${t.artist} – ${t.title}`;
export const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
export const isTyping = (el) => !!el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));

/** Bezpieczny odczyt/zapis localStorage (tryb prywatny, pełna pamięć). */
export const store = {
  get(key, def) {
    try { const v = localStorage.getItem('melodex.' + key); return v == null ? def : JSON.parse(v); } catch { return def; }
  },
  set(key, val) {
    try { localStorage.setItem('melodex.' + key, JSON.stringify(val)); } catch { /* brak miejsca — pomijamy */ }
  },
};
