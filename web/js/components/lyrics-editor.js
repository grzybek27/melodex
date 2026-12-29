// Dodawanie tekstu piosenki (wklejony albo z pliku) i ustawianie czasów wersów w trakcie słuchania. Używa go panel administratora w lyrics-asr.js.
import { h } from '../util.js';
import { player } from '../player.js';
import { icon } from './icons.js';

const MAX_FILE = 256 * 1024;
const REACTION = 0.2;    // tyle zwykle mija od usłyszenia wersu do naciśnięcia przycisku
const LAST = 5;          // najdłuższy wers przed przerwą i na końcu utworu
const NUDGE = 0.1, SHIFT = 0.5;
const round = (s) => Math.round(s * 1000) / 1000;
const stamp = (s) => `${Math.floor(s / 60)}:${(Math.floor(s * 10) % 600 / 10).toFixed(1).padStart(4, '0').replace('.', ',')}`;

const button = (label, ic, testid, onClick, cls = 'btn') => h(`button.${cls}`, { type: 'button', testid, on: { click: onClick } }, ic ? icon(ic) : null, label);

/** Pliki z tekstami bywają w UTF-16 albo w starym polskim kodowaniu Windows. */
function decode(buffer) {
  const [a, b] = new Uint8Array(buffer);
  if ((a === 0xff && b === 0xfe) || (a === 0xfe && b === 0xff)) return new TextDecoder(a === 0xff ? 'utf-16le' : 'utf-16be').decode(buffer);
  try { return new TextDecoder('utf-8', { fatal: true }).decode(buffer); } catch { return new TextDecoder('windows-1250').decode(buffer); }
}

/** Cały tekst w jednym polu. `save(text)` rzuca błąd z komunikatem dla administratora. */
export function pasteEditor({ text = '', save, back }) {
  const area = h('textarea.field.lyrics-paste', { id: 'lyrics-paste', testid: 'lyrics-paste', rows: '12', maxlength: '100000', spellcheck: 'false', 'aria-describedby': 'lyrics-paste-hint' });
  area.value = text;
  area.addEventListener('input', () => { err.textContent = ''; });
  const err = h('p.field-error', { role: 'alert', testid: 'lyrics-paste-error' });
  const file = h('input', { type: 'file', accept: '.lrc,.txt,text/plain', hidden: true, testid: 'lyrics-file' });
  file.addEventListener('change', async () => {
    const f = file.files[0];
    file.value = '';
    if (!f) return;
    if (f.size > MAX_FILE) { err.textContent = 'Ten plik jest za duży na tekst piosenki.'; return; }
    if (area.value.trim() && area.value !== text && !window.confirm('Zastąpić wpisany tekst zawartością pliku?')) return;
    area.value = decode(await f.arrayBuffer());
    err.textContent = '';
    area.focus();
  });
  const ok = button('Zapisz tekst', 'check', 'lyrics-paste-save', async () => {
    if (!area.value.trim()) { err.textContent = 'Wklej tekst albo wczytaj plik.'; area.focus(); return; }
    err.textContent = '';
    ok.disabled = true;
    try { await save(area.value); } catch (e) { err.textContent = e.message; } finally { ok.disabled = false; }
  }, 'btn.primary');
  return { focus: () => area.focus(), el: h('div', { testid: 'lyrics-paste-form' },
    h('label.label', { for: 'lyrics-paste', text: 'Tekst piosenki' }), area,
    h('p.muted', { id: 'lyrics-paste-hint', text: 'Każdy wers w osobnej linijce. Plik .lrc ma już czasy wersów, a do zwykłego tekstu dodasz je w następnym kroku. Pliki z muzyką się nie zmieniają.' }),
    err, h('div.set-actions', ok, button('Wczytaj plik', 'upload', 'lyrics-file-open', () => file.click()),
      button('Anuluj', 'close', 'lyrics-paste-cancel', () => { if (area.value === text || window.confirm('Odrzucić niezapisany tekst?')) back(); })), file) };
}

/** Wersy do ustawiania czasów; `pause`: po tym wersie jest przerwa (pusta linijka albo dłuższa cisza). */
export function toRows(lyrics) {
  if (lyrics.lines.length) return lyrics.lines.map((x) => ({ text: x.text, start: x.start, end: x.end }));
  const out = [];
  for (const line of lyrics.text.split('\n').map((x) => x.trim())) {
    if (line) out.push({ text: line, start: null, end: null });
    else if (out.length) out.at(-1).pause = true;
  }
  return out;
}

/** Koniec wersu: początek następnego, a przed przerwą najwyżej LAST sekund. Zapisany wcześniej koniec zostaje, gdy dalej pasuje. */
export function toLines(rows, duration) {
  return rows.map((r, i) => {
    const next = rows[i + 1]?.start ?? Math.max(duration || 0, r.start);
    const end = r.end != null && r.end > r.start ? Math.min(r.end, next) : r.pause || i === rows.length - 1 ? Math.min(next, r.start + LAST) : next;
    return { start: round(r.start), end: round(Math.max(end, r.start)), text: r.text };
  });
}

/** `rows` zmieniają się na miejscu, więc niedokończona praca przetrwa wyjście ze strony utworu. */
export function timesEditor({ t, rows, save, back, changed }) {
  const err = h('p.field-error', { role: 'alert', testid: 'lyrics-times-error' });
  const count = h('p.muted', { testid: 'lyrics-times-count', 'aria-live': 'polite' });
  const list = h('ol.asr-lines.times-list', { testid: 'lyrics-times' });
  let at = rows.findIndex((r) => r.start == null), history = [];
  if (at < 0) at = rows.length;
  const mine = () => player.current?.id === t.id && !player.demo && !player.preparing && !player.audio.error && !player.without.length;

  const views = rows.map((r, i) => {
    const time = h('button.asr-time', { type: 'button', testid: 'times-play', on: { click: () => listen(Math.max(0, r.start - 1)) } });
    const move = (by, sign, name) => h('button.icon-btn.sm', { type: 'button', testid: by < 0 ? 'times-earlier' : 'times-later', 'aria-label': `${name}: ${r.text}`, title: `${name} o 0,1 s`, text: sign, on: { click: () => { shift([r], by); } } });
    const nudge = h('span.times-nudge', move(-NUDGE, '−', 'Wcześniej'), move(NUDGE, '+', 'Później'));
    const pick = h('button.times-line', { type: 'button', testid: 'times-line', title: 'Ustaw czas tego wersu', on: { click: () => { at = i; draw(); } } }, r.text);
    return { el: h('li', time, pick, nudge), time, nudge, pick };
  });
  list.append(...views.map((v) => v.el));

  /** Bez wyciszeń i poza statystykami: administrator musi słyszeć każdy wers. */
  function listen(from) {
    if (mine()) { player.seek(from); player.resume(); } else player.playTrack(t, from, { whole: true, anyway: true, preview: true });
  }
  function shift(which, by) {
    const least = Math.min(...which.filter((r) => r.start != null).map((r) => r.start));
    const step = Math.max(by, -least);
    for (const r of which) if (r.start != null) { r.start = round(r.start + step); if (r.end != null) r.end = round(r.end + step); }
    edited();
  }
  function edited() { changed(); err.textContent = ''; draw(); }

  function mark() {
    if (!mine() || !player.playing) { listen(mine() ? player.position : Math.max(0, (rows.slice(0, at).findLast((r) => r.start != null)?.start ?? 1) - 1)); return; }
    if (at >= rows.length) return;
    const r = rows[at];
    history.push([at, r.start, r.end]);
    r.start = round(Math.max(0, player.time - REACTION * (player.audio.playbackRate || 1)));
    r.end = null;
    at++;
    edited();
    follow();
  }
  function undo() {
    const last = history.pop();
    if (!last) return;
    at = last[0];
    [, rows[at].start, rows[at].end] = last;
    edited();
    follow();
    if (mine() && player.playing) player.seek(Math.max(0, (rows[at - 1]?.start ?? 0) - 1));
  }
  /** Przewija samą listę, nie stronę: przycisk ma zostać pod palcem. */
  function follow() {
    const el = views[Math.min(at, rows.length - 1)].el;
    list.scrollTop = el.offsetTop - list.offsetTop - list.clientHeight / 3;
  }

  const tap = button('', null, 'times-mark', mark, 'btn.primary.times-mark');
  const back1 = button('Cofnij', 'refresh', 'times-undo', undo);
  const stop = button('Pauza', 'pause', 'times-pause', () => player.pause());
  const all = h('div.times-all', h('span.muted', { text: 'Wszystkie czasy:' }), button('0,5 s wcześniej', null, 'times-all-earlier', () => shift(rows, -SHIFT)), button('0,5 s później', null, 'times-all-later', () => shift(rows, SHIFT)));

  function draw() {
    const done = rows.filter((r) => r.start != null).length;
    count.textContent = `Ustawione czasy: ${done} z ${rows.length}`;
    views.forEach((v, i) => {
      const { start, text } = rows[i];
      v.time.disabled = start == null;
      v.time.replaceChildren(icon('play'), start == null ? '–:––' : stamp(start));
      v.time.setAttribute('aria-label', start == null ? `Bez czasu: ${text}` : `Odtwórz od ${stamp(start)}`);
      v.nudge.hidden = start == null;
      v.el.classList.toggle('next', i === at);
      if (i === at) v.pick.setAttribute('aria-current', 'step'); else v.pick.removeAttribute('aria-current');
    });
    back1.disabled = !history.length;
    all.hidden = !done;
    playing();
  }
  function playing() {
    const on = mine() && player.playing;
    tap.replaceChildren(icon(on ? 'check' : 'play'), on ? (at < rows.length ? 'Teraz zaczyna się ten wers' : 'Wszystkie wersy mają czas') : 'Odtwarzaj');
    tap.disabled = on && at >= rows.length;
    stop.disabled = !on;
    onTime();
  }
  function onTime() {
    const now = mine() ? player.time : -1;
    let current = -1;
    rows.forEach((r, i) => { if (r.start != null && r.start <= now && (current < 0 || r.start >= rows[current].start)) current = i; });
    views.forEach((v, i) => v.el.classList.toggle('now', i === current));
  }

  const ok = button('Zapisz czasy', 'check', 'times-save', async () => {
    const empty = rows.findIndex((r) => r.start == null);
    const wrong = empty >= 0 ? empty : rows.findIndex((r, i) => i && r.start < rows[i - 1].start);
    if (wrong >= 0) {
      err.textContent = empty >= 0 ? 'Nie wszystkie wersy mają czas. Pierwszy taki jest zaznaczony.' : 'Zaznaczony wers zaczyna się wcześniej niż poprzedni. Popraw jego czas.';
      at = wrong; draw(); follow();
      return;
    }
    err.textContent = '';
    ok.disabled = true;
    try { await save(toLines(rows, t.duration)); } catch (e) { err.textContent = e.message; } finally { ok.disabled = false; }
  });

  const events = [['time', onTime], ['track', playing], ['state', playing]];
  events.forEach(([name, fn]) => player.addEventListener(name, fn));
  draw();
  return { focus: () => { tap.focus({ preventScroll: true }); follow(); }, close: () => events.forEach(([name, fn]) => player.removeEventListener(name, fn)),
    el: h('div', { testid: 'lyrics-times-form' },
      h('p.muted', { text: 'Włącz utwór i naciśnij przycisk, gdy zaczyna się podświetlony wers. Działa też spacja. Kliknij inny wers, żeby ustawić jego czas, albo czas obok, żeby go posłuchać.' }),
      h('div.set-actions.times-actions', tap, stop, back1), count, list, all, err,
      h('div.set-actions', ok, button('Wróć', 'close', 'times-cancel', back))) };
}
