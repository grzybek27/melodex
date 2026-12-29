// „Własny układ” na stronie utworu: podział na części, wycinanie, powtarzanie i przestawianie, a potem gotowa wersja do posłuchania i pobrania (docs/API.md).
import { api } from '../api.js';
import { accounts } from '../accounts-api.js';
import { holds, player } from '../player.js';
import { session } from '../session.js';
import { h, clamp } from '../util.js';
import { icon } from './icons.js';
import { ctaButton, isCurrent, keyOf, playButton, semitoneLabel, syncPlayState } from './product.js';
import { toast, toastError } from './toast.js';

const POLL_MS = 1000, BEATS_MS = 3000, UNDO_MS = 15000, NAME_MAX = 60, MAX_PARTS = 60, SHORTEST = 0.5, MAX_SOURCE = 20 * 60;
const BARS = 8, MANY = 24; // „Podziel co 8 taktów”; w długim utworze co 16
const LISTEN_BEFORE = 4;   // s przed cięciem

/** 83.4 → „1:23,4” i z powrotem; null = to nie jest czas. */
export const stamp = (s) => { const x = Math.round(s * 10); return `${Math.floor(x / 600)}:${String(Math.floor((x % 600) / 10)).padStart(2, '0')},${x % 10}`; };
export function readStamp(text) {
  const m = /^(?:(\d{1,3}):)?(\d{1,4})(?:[.,](\d{1,3}))?$/.exec(text.trim());
  return m && !(m[1] && m[2] > 59) ? Number(m[1] || 0) * 60 + Number(m[2]) + Number(`0.${m[3] || 0}`) : null;
}

export function arrangePanel(t, signal, cleanups) {
  const whole = () => [{ start: 0, end: t.duration }];
  let parts = whole(), bars = null, rhythm = 'none', saved = [], active = null, result = null, busy = false, timer = 0, waitBeats = 0, seq = 0;
  cleanups.push(() => { seq++; clearTimeout(timer); clearTimeout(waitBeats); player.removeEventListener('time', onTime); player.removeEventListener('state', onTime); });
  const button = (label, testid, run, ic, cls = 'btn.sm') => h(`button.${cls}`, { type: 'button', testid, on: { click: run } }, ic ? icon(ic) : null, label);
  const small = (label, testid, run, ic) => h('button.icon-btn', { type: 'button', testid, title: label, 'aria-label': label, on: { click: run } }, icon(ic));

  const open = button('Zacznij układać', 'arrange-open', () => { show(true); list.querySelector('button')?.focus(); }, 'edit', 'btn');
  const chips = h('div.loop-chips', { testid: 'arrange-saved' });
  const list = h('ol.arrange-parts', { testid: 'arrange-parts' });
  const split = button('Podziel tutaj', 'arrange-split', splitHere, 'plus', 'btn');
  const auto = button(`Podziel co ${BARS} taktów`, 'arrange-auto', splitBars, null, 'btn');
  const reset = button('Od nowa', 'arrange-reset', () => { active = null; set(whole()); }, 'refresh', 'btn.ghost');
  const snap = h('input', { type: 'checkbox', testid: 'arrange-snap', checked: true });
  const snapText = h('span'), snapRow = h('label.check-line', snap, snapText);
  const ending = h('input', { type: 'checkbox', testid: 'arrange-ending' });
  const tune = h('select.field', { id: 'arrange-pitch', testid: 'arrange-pitch' }, Array.from({ length: 13 }, (_, i) => 6 - i).map((n) => h('option', { value: n, text: n ? semitoneLabel(n) : 'Oryginalna' })));
  tune.value = String(clamp(session.keys.get(t.id) || 0, -6, 6));
  const length = h('p.muted', { role: 'status', testid: 'arrange-length' });
  const make = button('Przygotuj wersję', 'arrange-make', order, 'check', 'btn.primary');
  const out = h('div.arrange-result', { testid: 'arrange-result', 'aria-live': 'polite' });
  const name = h('input.field', { type: 'text', maxlength: String(NAME_MAX), autocomplete: 'off', testid: 'arrange-name', 'aria-label': 'Nazwa układu', placeholder: 'np. Wersja na wesele' });
  const save = h('button.btn', { type: 'submit', testid: 'arrange-save', text: 'Zapisz układ' });
  const asNew = button('Zapisz jako nowy', 'arrange-copy', () => store(true), null, 'btn');
  const drop = button('Usuń układ', 'arrange-delete', remove, 'trash', 'btn.ghost');
  const form = h('form.loop-form', { testid: 'arrange-form' }, name, save, asNew, drop);
  form.addEventListener('submit', (e) => { e.preventDefault(); store(false); });

  const editor = h('div.arrange-editor', { testid: 'arrange-editor', hidden: true },
    h('p.muted', { text: 'Włącz utwór i w wybranym miejscu naciśnij „Podziel tutaj”. Części możesz usuwać, powtarzać i przestawiać, a czasy wpisać też ręcznie.' }),
    h('div.arrange-tools', split, auto, reset), snapRow, list, length,
    h('div.arrange-options', h('label.check-line', ending, h('span', { text: 'Łagodnie wycisz na końcu' })),
      session.offers('pitch') ? h('div.arrange-pitch', h('label.label', { for: 'arrange-pitch', text: 'Tonacja' }), tune) : null, make),
    out, h('div.arrange-save', h('h3', { text: 'Zapisz na później' }), form));
  ending.addEventListener('change', touched);
  tune.addEventListener('change', touched);
  snap.addEventListener('change', draw);

  const body = () => ({ parts: parts.map((p) => [p.start, p.end]), ending: ending.checked, semitones: session.offers('pitch') ? Number(tune.value) : 0 });
  const total = () => parts.reduce((s, p) => s + p.end - p.start, 0);
  const near = (at) => (snap.checked && bars?.length ? bars.reduce((a, b) => (Math.abs(b - at) < Math.abs(a - at) ? b : a)) : at);
  const plain = () => !ending.checked && parts.every((p, i) => Math.abs(p.start - (i ? parts[i - 1].end : 0)) < 0.05) && Math.abs(parts.at(-1).end - t.duration) < 0.05;

  function show(on) {
    editor.hidden = !on;
    open.hidden = on;
    if (on && rhythm === 'none') { rhythm = 'wait'; loadBeats(); }
    draw();
  }
  function set(next) { parts = next; touched(); }
  /** Zmiana układu unieważnia przygotowaną wersję, bo to już nie jest to samo. */
  function touched() {
    seq++;
    clearTimeout(timer);
    busy = false;
    result = null;
    out.replaceChildren();
    if (/#arr/.test(player.current?._key || '') && player.current.id === t.id) player.stop();
    draw();
  }

  async function loadBeats() {
    try {
      const r = await api.trackBeats(t.id, signal);
      if (signal.aborted) return;
      if (r.status === 'processing') { waitBeats = setTimeout(loadBeats, BEATS_MS); return; }
      bars = r.beats?.filter(([, p]) => p === 1).map(([at]) => at) || null;
      rhythm = bars?.length > 4 ? 'ready' : 'missing';
    } catch (e) {
      if (signal.aborted || e.name === 'AbortError') return;
      if (e.status === 0) { waitBeats = setTimeout(loadBeats, BEATS_MS * 3); return; }
      rhythm = 'missing';
    }
    draw();
  }

  // ---------- części ----------
  const hereAt = () => (holds(t) && !player.demo && !player.preparing ? player.time : null);
  function cutAt(all, at) {
    const i = all.findIndex((p) => at > p.start + SHORTEST && at < p.end - SHORTEST);
    if (i < 0) return null;
    const p = all[i];
    return [...all.slice(0, i), { start: p.start, end: at }, { start: at, end: p.end }, ...all.slice(i + 1)];
  }
  function splitHere() {
    const at = hereAt();
    if (at == null) { toast('Najpierw włącz cały utwór i zatrzymaj się w miejscu cięcia.'); return; }
    if (parts.length >= MAX_PARTS) { toast(`Układ może mieć najwyżej ${MAX_PARTS} części.`); return; }
    const next = cutAt(parts, near(at));
    if (next) set(next); else toast('Tu nie da się podzielić: to miejsce jest już wycięte albo leży na granicy części.');
  }
  function splitBars() {
    const step = bars.length / BARS > MANY ? BARS * 2 : BARS;
    let next = whole();
    bars.forEach((at, i) => { if (i && i % step === 0) next = cutAt(next, at) || next; });
    active = null;
    set(next.slice(0, MAX_PARTS - 1).concat(next.length >= MAX_PARTS ? [{ start: next[MAX_PARTS - 1].start, end: t.duration }] : []));
  }
  function move(i, by) {
    const next = [...parts];
    [next[i], next[i + by]] = [next[i + by], next[i]];
    set(next);
    focusRow(i + by, by < 0 ? 'arrange-up' : 'arrange-down');
  }
  function focusRow(i, testid) {
    const row = list.children[clamp(i, 0, parts.length - 1)];
    const b = row?.querySelector(`[data-testid="${testid}"]:not(:disabled)`) || row?.querySelector('button:not(:disabled)');
    b?.focus();
  }

  function timeField(p, which, i) {
    const input = h('input.field.arrange-time', { type: 'text', inputmode: 'decimal', autocomplete: 'off', value: stamp(p[which]), testid: `arrange-${which}`, 'aria-label': `Część ${i + 1}: ${which === 'start' ? 'początek' : 'koniec'}` });
    input.addEventListener('change', () => {
      const v = readStamp(input.value);
      if (v == null) { input.setAttribute('aria-invalid', 'true'); toast('Wpisz czas jako minuty i sekundy, np. 1:23,5.'); return; }
      const edge = v <= 0.05 ? 0 : v >= t.duration - 0.05 ? t.duration : near(v), next = { ...p, [which]: edge };
      if (next.end - next.start < SHORTEST) { input.value = stamp(p[which]); toast('Koniec części musi być po jej początku.'); return; }
      set(parts.map((x) => (x === p ? next : x)));
      focusRow(i, 'arrange-hear');
    });
    return input;
  }
  function row(p, i) {
    const joined = i > 0 && Math.abs(parts[i - 1].end - p.start) < 0.05;
    return h('li.arrange-part', { testid: 'arrange-part', dataset: { cut: i > 0 && !joined ? 'yes' : '' } },
      small(`Posłuchaj części ${i + 1}`, 'arrange-hear', () => { if (holds(t) && !player.demo && player.playing) player.seek(p.start); else player.playTrack(t, p.start, { whole: true }); }, 'play'),
      h('b.arrange-no', { text: String(i + 1) }),
      h('span.arrange-times', timeField(p, 'start', i), '–', timeField(p, 'end', i), h('span.muted', { text: stamp(p.end - p.start) })),
      h('span.arrange-acts',
        Object.assign(small(`Przesuń część ${i + 1} wyżej`, 'arrange-up', () => move(i, -1), 'arrowUp'), { disabled: !i }),
        Object.assign(small(`Przesuń część ${i + 1} niżej`, 'arrange-down', () => move(i, 1), 'arrowDown'), { disabled: i === parts.length - 1 }),
        Object.assign(small(`Powtórz część ${i + 1}`, 'arrange-repeat', () => { set([...parts.slice(0, i + 1), { ...p }, ...parts.slice(i + 1)]); focusRow(i + 1, 'arrange-repeat'); }, 'repeat'), { disabled: parts.length >= MAX_PARTS }),
        Object.assign(small(`Usuń część ${i + 1}`, 'arrange-remove', () => { set(parts.filter((x) => x !== p)); focusRow(i, 'arrange-remove'); }, 'trash'), { disabled: parts.length === 1 })));
  }
  function onTime() {
    const at = player.playing ? hereAt() : null;
    [...list.children].forEach((li, i) => li.classList.toggle('is-current', at != null && !!parts[i] && at >= parts[i].start && at < parts[i].end));
  }

  function draw() {
    if (editor.hidden) return;
    list.replaceChildren(...parts.map(row));
    snapRow.hidden = rhythm === 'none';
    snap.disabled = rhythm !== 'ready';
    snapText.textContent = rhythm === 'ready' ? 'Tnij na początku taktu, żeby nie było słychać cięcia'
      : rhythm === 'wait' ? 'Szukam rytmu, żeby ciąć na początku taktu. Za pierwszym razem trwa to około minuty.' : 'W tym utworze nie słychać równego rytmu, więc miejsca cięcia dobierz na słuch.';
    auto.hidden = rhythm !== 'ready';
    const same = plain();
    length.textContent = same ? `Cały utwór: ${stamp(t.duration)}` : `Nowa długość: ${stamp(total())} (oryginał: ${stamp(t.duration)})`;
    make.disabled = same || busy || !!result;
    save.disabled = same;
    save.textContent = active ? 'Zapisz zmiany' : 'Zapisz układ';
    asNew.hidden = drop.hidden = !active;
    asNew.disabled = same;
    onTime();
  }

  // ---------- gotowa wersja ----------
  const failed = (message) => { busy = false; out.replaceChildren(h('p.field-error', { role: 'alert', testid: 'arrange-error', text: message })); draw(); };
  async function order() {
    const my = ++seq;
    busy = true;
    draw();
    progress({ status: 'queued', progress: 0 });
    try { handle(await api.arrange(t.id, body()), my); } catch (e) { if (my === seq) failed(e.status === 429 ? 'Serwer jest zajęty innymi utworami. Spróbuj za chwilę.' : e.message); }
  }
  function handle(job, my, fails = 0) {
    if (my !== seq) return;
    if (job.status === 'ready') { busy = false; result = job; ready(job); draw(); return; }
    if (job.status === 'error') { failed(job.error || 'Nie udało się przygotować tej wersji.'); return; }
    progress(job);
    timer = setTimeout(async () => {
      try { handle(await api.arranged(t.id, job.name, signal), my); } catch (e) {
        if (my !== seq || e.name === 'AbortError') return;
        if (e.status === 0 && fails < 5) handle(job, my, fails + 1); else failed(e.message);
      }
    }, POLL_MS);
  }
  function progress(job) {
    const pct = Math.round((job.progress || 0) * 100), queued = job.status === 'queued';
    out.replaceChildren(h('div.pitch-progress', { testid: 'arrange-progress' }, h('div.pp-text', { text: queued ? 'W kolejce…' : `Składam utwór… ${pct}%` }),
      h('div.progress', { class: queued ? 'indeterminate' : '', role: 'progressbar', 'aria-label': 'Przygotowanie wersji', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(pct) }, h('i', { style: `width: ${queued ? 100 : pct}%` }))));
  }
  function ready(job) {
    const v = { ...t, _key: `${t.id}#arr-${job.name}`, title: `${t.title} (${job.label})`, duration: total(), stream_url: job.stream_url, download_url: job.download_url };
    let at = 0;
    const cuts = [];
    parts.forEach((p, i) => { if (i && Math.abs(parts[i - 1].end - p.start) >= 0.05) cuts.push(at); at += p.end - p.start; });
    const hear = (sec) => { const from = Math.max(0, sec - LISTEN_BEFORE); if (isCurrent(v) && player.active) player.seek(from); else player.playTrack(v, from); };
    out.replaceChildren(h('div.pitch-row', { testid: 'arrange-ready', dataset: { cardKey: keyOf(v) } }, playButton(v, { testid: 'arrange-play' }), h('b.pitch-name', { text: `Gotowe: ${stamp(total())}` }), ctaButton(v, { size: 'md', testid: 'arrange-download' })),
      cuts.length ? h('div.arrange-cuts', h('span.muted', { text: 'Posłuchaj cięć:' }), cuts.slice(0, 20).map((c, i) => button(stamp(c), 'arrange-cut', () => hear(c), 'play')).map((b, i) => { b.setAttribute('aria-label', `Posłuchaj cięcia ${i + 1}, ${b.textContent}`); return b; })) : '');
    syncPlayState();
  }

  // ---------- zapisane ----------
  function drawSaved() {
    chips.hidden = !saved.length;
    chips.replaceChildren(...saved.map((x) => h('button.chip', { type: 'button', testid: 'arrange-item', 'aria-pressed': String(x.id === active?.id), title: x.name, on: { click: () => use(x) } }, h('span', { text: x.name }))));
  }
  function use(x) {
    active = x;
    name.value = x.name;
    ending.checked = x.ending;
    tune.value = String(x.semitones);
    if (tune.selectedIndex < 0) tune.value = '0';
    show(true);
    set(x.parts.map(([start, end]) => ({ start, end })));
    drawSaved();
  }
  async function store(copy) {
    if (!name.value.trim()) { name.focus(); toast('Wpisz nazwę układu.'); return; }
    const d = { name: name.value.trim(), ...body() }, old = copy ? null : active;
    save.disabled = asNew.disabled = true;
    try {
      const x = await (old ? accounts.changeArrangement(t.id, old.id, d) : accounts.addArrangement(t.id, d));
      saved = old ? saved.map((y) => (y.id === x.id ? x : y)) : [...saved, x];
      active = x;
      toast(`Zapisano układ „${x.name}”`, { type: 'ok' });
    } catch (e) { if (!signal.aborted) toastError(e, 'Nie udało się zapisać'); }
    drawSaved();
    draw();
  }
  async function remove() {
    const x = active;
    drop.disabled = true;
    try { await accounts.removeArrangement(t.id, x.id); } catch (e) { toastError(e); return; } finally { drop.disabled = false; }
    saved = saved.filter((y) => y !== x);
    active = null;
    drawSaved();
    draw();
    name.focus();
    const { id, ...d } = x;
    toast(`Usunięto układ „${x.name}”`, { type: 'ok', timeout: UNDO_MS, action: { label: 'Cofnij', run: async () => { try { saved = [...saved, await accounts.addArrangement(t.id, d)]; drawSaved(); } catch (e) { toastError(e); } } } });
  }

  const long = !t.duration || t.duration > MAX_SOURCE;
  if (!long) {
    player.addEventListener('time', onTime);
    player.addEventListener('state', onTime);
    if (session.user) accounts.arrangements(t.id, signal).then((r) => { saved = r.items; drawSaved(); }).catch((e) => { if (e.name !== 'AbortError') console.warn(e); });
  }
  drawSaved();
  return h('section.card-panel.arrange', { testid: 'arrange' }, h('h2', { text: 'Własny układ' }),
    h('p.muted', { text: long ? `Układ można zmienić w utworach do ${MAX_SOURCE / 60} minut.` : 'Wytnij zwrotkę, skróć wstęp albo powtórz refren. Oryginał się nie zmienia.' }),
    long ? null : [chips, open, editor]);
}
