// Import i eksport list. Pliki czyta i zapisuje przeglądarka; serwer tylko dopasowuje pozycje do biblioteki.
import { accounts } from '../accounts-api.js';
import { h, fmtTime, nTracks, fold } from '../util.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { spinner } from './ui.js';
import { field, bindForm, required } from './form.js';
import { session } from '../session.js';
import { stageOf } from '../stage-data.js';

const CHUNK = 500; // tyle pozycji przyjmuje jedno zapytanie
const MAX_ITEMS = 5000;
const MAX_BYTES = 5 * 1024 * 1024;

// ---------- eksport ----------
/** Komórka zaczynająca się od =, +, -, @ byłaby w arkuszu formułą, stąd apostrof; import go zdejmuje. */
export const csvCell = (v) => { const s = String(v ?? ''); return `"${(/^[=+\-@\t\r]/.test(s) ? `'${s}` : s).replace(/"/g, '""')}"`; };

const FORMATS = {
  csv: (items) => {
    const stage = stageOf(items).length > 0; // notatki i tonacje na występ wracają przy imporcie tego pliku
    return [`\ufeffWykonawca;Tytuł;Album;Czas${stage ? ';Notatka;Półtony' : ''}`, ...items.map(({ track: t, artist, title, note, semitones }) => [t?.artist ?? artist, t?.title ?? title, t?.album, t ? fmtTime(t.duration) : '', ...(stage ? [note, semitones] : [])].map(csvCell).join(';'))].join('\r\n');
  },
  m3u8: (items) => ['#EXTM3U', ...items.flatMap(({ track: t, artist, title }) => {
    const label = `${t?.artist ?? artist} - ${t?.title ?? title}`.replace(/[\r\n]+/g, ' ');
    return [`#EXTINF:${Math.round(t?.duration || -1)},${label}`, `${label.replace(/[\\/:*?"<>|]/g, '_')}.${t?.format || 'mp3'}`];
  })].join('\n'),
};

export function exportList(name, items, format) {
  const url = URL.createObjectURL(new Blob([FORMATS[format](items), '\n'], { type: format === 'csv' ? 'text/csv;charset=utf-8' : 'audio/x-mpegurl' }));
  const a = h('a', { href: url, download: `${name.replace(/[\\/:*?"<>|]/g, '_')}.${format}` });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export function exportDialog(name, items) {
  const choice = (format, title, text) => {
    const b = h('button.list-pick', { type: 'button', testid: `export-${format}` }, icon('download'), h('span.t-text', h('span.t-title', { text: title }), h('span.t-sub', { text })));
    b.addEventListener('click', () => { exportList(name, items, format); m.close(); });
    return h('li', b);
  };
  const m = openModal({ title: 'Eksportuj listę', testid: 'export-dialog', body: [
    h('p.muted.dialog-what', { text: `Plik zawiera nazwy utworów, bez muzyki.${stageOf(items).length ? ' W arkuszu są też notatki i tonacje na występ.' : ''}` }),
    h('ul.list-picks.dialog-end', choice('csv', 'Arkusz (CSV)', 'Do Excela, LibreOffice i Google Sheets'), choice('m3u8', 'Playlista (M3U8)', 'Do odtwarzaczy muzyki')),
  ] });
}

// ---------- import ----------
function decode(buf) {
  try { return new TextDecoder('utf-8', { fatal: true }).decode(buf); } catch { return new TextDecoder('windows-1250').decode(buf); } // starsze pliki z Windows
}

function parseM3u(text) {
  const out = [];
  let label = null;
  for (const line of text.split(/\r?\n/).map((x) => x.trim())) {
    if (/^#EXTINF:/i.test(line)) label = line.slice(line.indexOf(',') + 1).trim();
    else if (line && !line.startsWith('#')) {
      const name = label || line.split(/[\\/]/).pop().replace(/\.\w{2,5}$/, '');
      const i = name.indexOf(' - ');
      out.push({ path: line, artist: i > 0 ? name.slice(0, i).trim() : '', title: i > 0 ? name.slice(i + 3).trim() : name });
      label = null;
    }
  }
  return out;
}

function csvRows(text, sep) {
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

const HEADS = { artist: ['wykonawca', 'artysta', 'artist', 'artist name', 'artist name(s)', 'artists'], title: ['tytul', 'utwor', 'title', 'track name', 'track', 'name', 'song'], path: ['sciezka', 'plik', 'path', 'file', 'location'], note: ['notatka'], semitones: ['poltony'] };

function parseCsv(text) {
  const first = text.split('\n', 1)[0];
  const sep = [';', ',', '\t'].reduce((a, b) => (first.split(b).length > first.split(a).length ? b : a));
  const [head = [], ...rows] = csvRows(text, sep);
  const names = head.map((x) => fold(x.trim()));
  const at = Object.fromEntries(Object.entries(HEADS).map(([k, list]) => [k, names.findIndex((n) => list.includes(n))]));
  if (at.title < 0 && at.path < 0) throw new Error('Nie rozpoznano kolumn. Pierwszy wiersz musi zawierać nagłówki, np. „Wykonawca” i „Tytuł”.');
  const get = (r, k) => (at[k] < 0 ? '' : (r[at[k]] || '').trim().replace(/^'(?=[=+\-@])/, ''));
  const shift = (v) => (/^[+-]?\d{1,2}$/.test(v) && Math.abs(v) <= 12 ? Number(v) : null);
  const note = (v) => [...v.replace(/\p{C}/gu, ' ').trim().replace(/\s+/g, ' ')].slice(0, 200).join('').trim() || null;
  return rows.map((r) => ({ path: get(r, 'path'), artist: get(r, 'artist'), title: get(r, 'title'), note: note(get(r, 'note')), semitones: shift(get(r, 'semitones')) })).filter((e) => e.title || e.path);
}

/** Treść pliku → [{path, artist, title}]; rzuca Error z opisem dla użytkownika. */
export function parseListFile(name, buf) {
  const text = decode(buf).replace(/^\ufeff/, '');
  const list = /\.m3u8?$/i.test(name) || text.startsWith('#EXTM3U') ? parseM3u(text) : parseCsv(text);
  if (!list.length) throw new Error('W tym pliku nie ma żadnych utworów.');
  if (list.length > MAX_ITEMS) throw new Error(`Lista może mieć najwyżej ${MAX_ITEMS} utworów, a w pliku jest ${list.length}.`);
  return list;
}

const chunks = (a) => Array.from({ length: Math.ceil(a.length / CHUNK) }, (_, i) => a.slice(i * CHUNK, (i + 1) * CHUNK));

/** Tworzy listę z utworami; `stage`: notatki i tonacje jak w accounts.addToList. `made` pamięta listę z nieudanej próby, żeby ponowienie nie utworzyło drugiej. */
export async function createWithTracks(d, trackIds, made = {}, stage = []) {
  made.list ||= await accounts.createList(d);
  if (made.list.name !== d.name) made.list = await accounts.updateList(made.list.id, d);
  for (const ids of chunks(trackIds)) await accounts.addToList(made.list.id, ids, stage.filter((s) => ids.includes(s.track_id))); // powtórzone utwory serwer pomija
  await session.refreshLibrary();
  return made.list;
}

export function importDialog(onDone) {
  const file = h('input.field.file-field', { type: 'file', id: 'import-file', testid: 'import-file', accept: '.m3u,.m3u8,.csv,.txt', autofocus: true, 'aria-describedby': 'import-hint import-error' });
  const err = h('p.field-error', { id: 'import-error', role: 'alert', testid: 'import-error' });
  const out = h('div', { 'aria-live': 'polite', testid: 'import-result' });
  let turn = 0;

  file.addEventListener('change', async () => {
    const f = file.files[0], mine = ++turn;
    err.textContent = '';
    out.replaceChildren();
    if (!f) return;
    if (f.size > MAX_BYTES) { err.textContent = 'Ten plik jest za duży jak na listę utworów.'; return; }
    out.replaceChildren(spinner('Szukam utworów w bibliotece…'));
    try {
      const entries = parseListFile(f.name, await f.arrayBuffer());
      const ids = [];
      for (const part of chunks(entries)) {
        ids.push(...(await accounts.matchTracks(part.map(({ path, artist, title }) => ({ path, artist, title })))).track_ids);
        if (mine !== turn) return;
      }
      if (mine === turn) result(f.name.replace(/\.\w+$/, ''), entries, ids);
    } catch (e) { if (mine === turn) { out.replaceChildren(); err.textContent = e.message; } }
  });

  function result(name, entries, ids) {
    const found = [...new Set(ids.filter(Boolean))], missing = entries.filter((_, i) => !ids[i]);
    // Utwór powtórzony w pliku trafia na listę raz, z notatką z pierwszego wystąpienia.
    const stage = stageOf(entries.map((e, i) => ({ track: ids[i] && ids.indexOf(ids[i]) === i ? { id: ids[i] } : null, note: e.note, semitones: e.semitones })));
    const kids = [h('p', { testid: 'import-count' }, h('b', { text: `Znaleziono ${entries.length - missing.length} z ${entries.length}.` }), found.length ? '' : ' Żadnego z tych utworów nie ma w bibliotece.')];
    if (missing.length) {
      kids.push(h('details.missing', { testid: 'import-missing' }, h('summary', { text: `Nieznalezione: ${nTracks(missing.length)}` }),
        h('ul', missing.map((e) => h('li', { text: [e.artist, e.title || e.path].filter(Boolean).join(' – ') })))));
    }
    if (found.length) {
      const title = field('import-name', 'Nazwa listy', { maxlength: 80, autocomplete: 'off', value: name.slice(0, 80) });
      const save = h('button.btn.primary', { type: 'submit', testid: 'import-save' }, icon('check'), `Utwórz listę (${nTracks(found.length)})`);
      const form = h('form.dialog-form', { testid: 'import-form', novalidate: true }, title.el, save);
      const made = {};
      bindForm(form, save, {
        check: () => [required(title, 'Wpisz nazwę listy.')],
        send: async () => { const l = await createWithTracks({ name: title.value.trim(), description: '' }, found, made, stage); m.close(); onDone(l); },
      });
      kids.push(form);
    }
    out.replaceChildren(...kids);
  }

  const m = openModal({ title: 'Importuj listę', testid: 'import-dialog', onClose: () => { turn++; }, body: [
    h('div.import-pick', h('label.label', { for: 'import-file', text: 'Plik z listą' }), file,
      h('p.hint', { id: 'import-hint', text: 'M3U, M3U8 lub CSV z kolumnami „Wykonawca” i „Tytuł”. Utwory, których nie ma w bibliotece, zostaną pominięte.' }), err), out,
  ] });
}
