// Rozpoznawanie tekstu piosenek (tylko administrator): panel na stronie produktu i sekcja w Ustawieniach.
import { req } from '../api.js';
import { h, clamp, fmtNum, plural } from '../util.js';
import { createEta, withEta } from '../eta.js';
import { player } from '../player.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { spinner } from '../components/ui.js';
import { pasteEditor, timesEditor, toRows } from '../components/lyrics-editor.js';

const POLL_MS = 3000;
const send = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const trackUrl = (id) => `/api/tracks/${id}/lyrics`;
const SETTINGS_URL = '/api/settings/lyrics';
const AUTO = [['off', 'Nigdy, tylko przyciskiem'], ['demo', 'Gdy ktoś słucha dema'], ['listen', 'Gdy ktoś słucha dema lub całego utworu']];
const stamp = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
// Kiedy wybrać dany model (pomiary na piosenkach); nieznany model dostaje samą nazwę.
const MODEL_HINT = {
  cohere: 'Zwykle najdokładniejszy, zna 14 języków, w tym polski i angielski.',
  whisper: 'Zna około 100 języków, np. szwedzki. Warto go spróbować, gdy pierwszy model się pomylił albo nic nie znalazł.',
};

// Niedokończone czasy wersów, do zamknięcia karty: id utworu -> { of: tekst, z którego powstały, rows }.
const drafts = new Map();
addEventListener('beforeunload', (e) => { if (drafts.size) e.preventDefault(); });

// ---------- strona produktu ----------
/** Wypełnia `host` panelem tekstu. Bez rozpoznawania zostaje dodawanie i poprawianie ręczne. */
export async function loadLyricsPanel(host, t, signal, cleanups) {
  let cfg, job;
  try {
    [cfg, job] = await Promise.all([req(SETTINGS_URL, { signal }), req(trackUrl(t.id), { signal })]);
  } catch (e) {
    if (e.name !== 'AbortError') console.warn(e);
    return;
  }
  const canOrder = cfg.enabled && cfg.ready;
  if (signal.aborted) return;
  const tooLong = !t.duration || t.duration > cfg.max_minutes * 60;
  let timer = 0, alive = true, seq = 0; // seq: odpowiedź sprzed anulowania lub nowego zlecenia nie nadpisze stanu
  let editor = null; // otwarte ustawianie czasów
  cleanups.push(() => { alive = false; clearTimeout(timer); editor?.close(); });
  const out = h('div', { 'aria-live': 'polite', testid: 'lyrics-out' });
  const eta = createEta();
  const models = (cfg.models || []).filter((m) => m.ready);
  let model = models[0]?.id; // wybór zostaje po odświeżeniu panelu
  let rows = []; // linijki na ekranie z czasami, do podświetlania tej, która gra
  const onTime = () => {
    const now = player.current?.id === t.id && !player.demo ? player.time : -1;
    for (const r of rows) r.el.classList.toggle('now', now >= r.start && now < r.end);
  };
  player.addEventListener('time', onTime);
  player.addEventListener('track', onTime);
  cleanups.push(() => { player.removeEventListener('time', onTime); player.removeEventListener('track', onTime); });

  const button = (label, ic, testid, onClick, cls = 'btn') => {
    const b = h(`button.${cls}`, { type: 'button', testid }, icon(ic), label);
    b.addEventListener('click', async () => { b.disabled = true; try { await onClick(); } finally { b.disabled = false; } });
    return b;
  };

  const stopPolling = () => { clearTimeout(timer); seq++; };
  /** Inny tekst albo inne czasy słów to inne wyciszane miejsca; słucha clean-panel.js. */
  const announce = () => { if (alive) document.dispatchEvent(new CustomEvent('melodex:content', { detail: t.id })); };
  async function order() {
    stopPolling();
    try { show(await req(`${trackUrl(t.id)}${model ? `?model=${encodeURIComponent(model)}` : ''}`, { method: 'POST' })); } catch (e) { if (alive) toastError(e, 'Nie udało się zlecić rozpoznania'); }
  }
  const isBusy = (j) => j.status === 'queued' || j.status === 'processing';
  const fetchState = () => req(trackUrl(t.id), { signal });
  /** only=job nigdy nie usuwa tekstu, także gdy zadanie właśnie się skończyło. */
  async function cancel() {
    stopPolling();
    try {
      await req(`${trackUrl(t.id)}?only=job`, { method: 'DELETE' });
      show(await fetchState());
    } catch (e) { if (alive && e.name !== 'AbortError') { toastError(e, 'Nie udało się anulować'); poll(0); } }
  }
  async function remove(manual) {
    if (!window.confirm(manual ? 'Usunąć ten tekst? Jeśli utwór ma tekst w pliku albo rozpoznany automatycznie, wróci tamten.' : 'Usunąć rozpoznany tekst? Utwór przestanie być znajdowany po słowach.')) return;
    stopPolling();
    try { await req(trackUrl(t.id), { method: 'DELETE' }); announce(); show(await fetchState()); } catch (e) { if (alive && e.name !== 'AbortError') toastError(e, 'Nie udało się usunąć tekstu'); }
  }
  async function poll(fails) {
    const mine = seq;
    try { const j = await fetchState(); if (mine === seq) show(j); } catch (e) {
      if (!alive || mine !== seq || e.name === 'AbortError') return;
      if (fails < 10) timer = setTimeout(() => poll(fails + 1), POLL_MS * 2);
      else toastError(e, 'Nie udało się sprawdzić postępu');
    }
  }

  /** Odtwarza pełny utwór tuż przed początkiem linijki. */
  const listen = (start) => {
    const at = Math.max(0, start - 0.3);
    if (player.current?.id !== t.id || player.demo || player.preparing || player.audio.error) player.playTrack(t, at, { whole: true, preview: true });
    else { player.seek(at); player.resume(); }
  };
  const timeButton = (start) => h('button.asr-time', { type: 'button', testid: 'lyrics-play', 'aria-label': `Odtwórz od ${stamp(start)}`, on: { click: () => listen(start) } }, icon('play'), stamp(start));
  const words = (x) => {
    if (!x.unsure?.length) return x.text;
    return x.text.split(' ').flatMap((w, i) => [i ? ' ' : '', x.unsure.includes(i) ? h('mark.unsure', { title: 'Niepewne słowo', text: w }) : w]);
  };
  const text = (l) => {
    if (!l.text) return h('p.muted', { testid: 'lyrics-empty', text: 'Nie rozpoznano tekstu. To utwór bez śpiewu albo w języku, którego ten model nie zna.' });
    const timed = l.lines.length > 0;
    const lines = timed ? l.lines.map((x) => h('p', { class: x.unsure?.length ? 'check' : '' }, timeButton(x.start), h('span', words(x))))
      : l.text.split('\n').map((x) => h('p', { text: x }));
    rows = timed ? l.lines.map((x, i) => ({ start: x.start, end: Math.max(x.end, x.start + 0.5), el: lines[i] })) : [];
    const unsure = l.lines.reduce((n, x) => n + (x.unsure?.length || 0), 0);
    return h('details', { testid: 'lyrics-text' }, h('summary', { text: `Pokaż tekst (${plural(lines.length, 'linijka', 'linijki', 'linijek')})` }),
      unsure ? h('p.muted', { testid: 'lyrics-unsure' }, h('mark.unsure', { text: 'Podkreślone' }), ` słowa są niepewne (${fmtNum(unsure)}). Kliknij czas linijki, żeby jej posłuchać.`) : null,
      h('div.asr-lines', lines));
  };

  // ---------- dodawanie i czasy ----------
  async function store(body, message) {
    const saved = await req(trackUrl(t.id), send('PUT', body));
    drafts.delete(t.id);
    show(saved);
    announce();
    if (alive) toast(message, { type: 'ok' });
  }
  function paste(j, text = '') {
    const p = pasteEditor({ text, back: () => show(j), save: (value) => store({ text: value }, 'Zapisano tekst') });
    rows = [];
    out.replaceChildren(p.el);
    p.focus();
  }
  function times(j) {
    const draft = draftOf(j.lyrics) || { of: textKey(j.lyrics), rows: toRows(j.lyrics) };
    rows = [];
    editor = timesEditor({ t, rows: draft.rows, changed: () => drafts.set(t.id, draft), save: (lines) => store({ lines }, 'Zapisano czasy wersów'),
      back: () => { if (drafts.has(t.id) && !window.confirm('Odrzucić niezapisane czasy?')) return; drafts.delete(t.id); show(j); } });
    out.replaceChildren(editor.el);
    editor.focus();
  }
  const textKey = (l) => JSON.stringify([l.text, l.updated_at]);
  /** Tekst zmieniony w międzyczasie unieważnia niedokończone czasy. */
  const draftOf = (l) => {
    const d = drafts.get(t.id);
    if (d && l && d.of === textKey(l)) return d;
    drafts.delete(t.id);
    return null;
  };

  // ---------- poprawianie ----------
  function edit(j) {
    const list = h('div.asr-lines.asr-edit', { testid: 'lyrics-edit' });
    const err = h('p.field-error', { role: 'alert', testid: 'lyrics-edit-error' });
    let changed = false;
    rows = [];
    const add = (x, after) => {
      const input = h('input.field', { type: 'text', value: x.text, maxlength: '500', autocomplete: 'off', 'aria-label': `Linijka od ${stamp(x.start)}`, testid: 'lyrics-line' });
      const row = { ...x, input };
      const plus = h('button.icon-btn.sm', { type: 'button', title: 'Dodaj linijkę poniżej', 'aria-label': `Dodaj linijkę po ${stamp(x.start)}`, testid: 'lyrics-line-add', on: { click: () => insert(row) } }, icon('plus'));
      const hint = x.unsure?.length ? h('span.asr-hint', { text: `Sprawdź: ${x.unsure.map((i) => x.text.split(' ')[i]).filter(Boolean).join(', ')}` }) : null;
      row.el = h('div.asr-row', { class: hint ? 'check' : '' }, timeButton(x.start), h('div.asr-field', input, hint), plus);
      input.addEventListener('input', () => { changed = true; });
      input.addEventListener('keydown', (e) => {
        if (e.key !== 'Enter' || e.isComposing) return;
        e.preventDefault();
        const next = rows[rows.indexOf(row) + 1];
        if (next) next.input.focus();
      });
      const at = after ? rows.indexOf(after) + 1 : rows.length;
      rows.splice(at, 0, row);
      if (after) after.el.after(row.el); else list.append(row.el);
      return row;
    };
    /** Nowa linijka zajmuje przerwę do następnej; gdy utwór właśnie gra w tej przerwie, zaczyna się od bieżącej chwili. */
    const insert = (row) => {
      const next = rows[rows.indexOf(row) + 1], end = Math.max(row.end, next ? next.start : Math.min(row.end + 4, t.duration));
      const now = player.current?.id === t.id && !player.demo ? player.time : 0;
      changed = true;
      add({ start: now > row.end && now < end ? now : row.end, end, text: '' }, row).input.focus();
    };
    j.lyrics.lines.forEach((x) => add(x));

    const save = async () => {
      const lines = rows.map((r) => ({ start: r.start, end: r.end, text: r.input.value.trim() })).filter((x) => x.text);
      if (!lines.length) { err.textContent = 'Tekst jest pusty. Żeby go usunąć, wróć i użyj przycisku usuwania.'; return; }
      err.textContent = '';
      try {
        await store({ lines }, 'Zapisano poprawiony tekst');
      } catch (e) { if (alive) err.textContent = e.message; }
    };
    const back = () => { if (!changed || window.confirm('Odrzucić niezapisane poprawki?')) show(j); };
    out.replaceChildren(h('p.muted', { text: 'Kliknij czas, żeby posłuchać linijki. Pusta linijka zostanie usunięta. Poprawionego tekstu nie zmieni ani plik, ani ponowne rozpoznawanie.' }),
      list, err, h('div.set-actions', button('Zapisz tekst', 'check', 'lyrics-save-text', save, 'btn.primary'), button('Anuluj', 'close', 'lyrics-edit-cancel', back)));
    onTime();
    (rows.find((r) => r.unsure?.length) || rows[0]).input.focus();
  }

  /** Wybór modelu; przy jednym dostępnym nie ma czego wybierać. */
  const modelPicker = () => {
    if (models.length < 2) return null;
    const hint = h('p.muted', { id: 'lyrics-model-hint' });
    const select = h('select.field', { id: 'lyrics-model', testid: 'lyrics-model', 'aria-describedby': 'lyrics-model-hint' }, models.map((m) => h('option', { value: m.id, text: m.name })));
    const sync = () => { model = select.value; hint.textContent = MODEL_HINT[model] || ''; };
    select.value = model;
    select.addEventListener('change', sync);
    sync();
    return h('div.set-field.asr-model', h('label.label', { for: 'lyrics-model', text: 'Model rozpoznawania' }), select, hint);
  };

  let waited = false;
  function show(j) {
    if (!alive) return;
    editor?.close();
    editor = null;
    const l = j.lyrics, busy = isBusy(j);
    if (waited && !busy) announce(); // rozpoznanie właśnie się skończyło
    waited = busy;
    const kids = [], open = out.querySelector('details')?.open || !!out.querySelector('.asr-edit');
    rows = [];
    if (l) {
      kids.push(h('p.muted', { testid: 'lyrics-source', text: l.source === 'file' ? 'Tekst z pliku.' : l.source === 'manual' ? 'Tekst dodany albo poprawiony ręcznie.'
        : `Rozpoznany automatycznie, może zawierać błędy.${l.model ? ` Model: ${l.model}.` : ''}` }), text(l));
    } else if (!busy) kids.push(h('p.muted', { testid: 'lyrics-none', text: 'Ten utwór nie ma jeszcze tekstu.' }));
    if (l?.text && !l.lines.length && !busy) kids.push(h('p.muted', { testid: 'lyrics-untimed', text: 'Wersy nie mają czasów, więc tekst nie podąża za muzyką. Ustawisz je, słuchając utworu.' }));
    if (j.status === 'error') kids.push(h('div.pitch-error', { role: 'alert', testid: 'lyrics-error' }, icon('error'), h('span', { text: 'Nie udało się rozpoznać tekstu.' })));
    if (busy) {
      const pct = Math.round(clamp(j.progress || 0, 0, 1) * 100);
      const left = eta(j.status === 'queued' ? 0 : j.progress || 0);
      kids.push(h('div.pitch-progress', { testid: 'lyrics-progress' },
        h('div.pp-text', { text: j.status === 'queued' ? 'W kolejce' : pct ? `Rozpoznaję: ${withEta(`${pct}%`, left)}. Możesz zamknąć stronę, zadanie działa dalej.` : 'Przygotowuję model…' }),
        h('div.progress', { class: pct ? '' : 'indeterminate', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(pct), 'aria-label': 'Postęp rozpoznawania' },
          h('i', { style: pct ? `width:${pct}%` : '' }))));
      timer = setTimeout(() => poll(0), POLL_MS);
    }
    const actions = [];
    if (!busy && canOrder && (!l || l.source === 'asr')) {
      if (tooLong) kids.push(h('p.muted', { text: `Rozpoznawanie działa dla utworów do ${cfg.max_minutes} min.` }));
      else {
        kids.push(modelPicker());
        actions.push(button(l ? 'Rozpoznaj ponownie' : j.status === 'error' ? 'Spróbuj ponownie' : 'Rozpoznaj tekst', l ? 'refresh' : 'mic', 'lyrics-order', order, l ? 'btn' : 'btn.primary'));
      }
    }
    if (!busy) {
      const timed = l?.lines.length > 0;
      if (l?.text) {
        actions.push(button('Popraw tekst', 'edit', 'lyrics-edit-open', () => (timed ? edit(j) : paste(j, l.text))),
          button(draftOf(l) ? 'Dokończ ustawianie czasów' : timed ? 'Popraw czasy' : 'Ustaw czasy wersów', 'clock', 'lyrics-times-open', () => times(j)));
      }
      if (!l?.text || timed) actions.push(button(l?.text ? 'Wklej inny tekst' : 'Dodaj tekst', 'plus', 'lyrics-add', () => paste(j)));
    }
    if (busy) actions.push(button('Anuluj', 'close', 'lyrics-delete', cancel));
    else if (l && l.source !== 'file') actions.push(button(l.source === 'manual' ? 'Usuń swój tekst' : 'Usuń tekst', 'trash', 'lyrics-delete', () => remove(l.source === 'manual')));
    if (actions.length) kids.push(h('div.set-actions', actions));
    out.replaceChildren(...kids.filter(Boolean));
    if (open && out.querySelector('details')) out.querySelector('details').open = true;
    onTime();
  }

  host.append(h('section.card-panel.pitch', { testid: 'lyrics-panel' }, h('h2', { text: 'Tekst piosenki' }),
    h('p.muted', { text: 'Ten panel widzi tylko administrator. Tekst służy do wyszukiwania utworów po słowach.' }), out));
  show(job);
}

// ---------- Ustawienia ----------
export function lyricsSettings(signal, onUnauthorized) {
  const body = h('div', spinner('Sprawdzanie…'));
  const root = h('section.card-panel', { testid: 'settings-lyrics' }, h('h2', { text: 'Rozpoznawanie tekstu piosenek' }), body);

  function draw(s) {
    const field = (id, label, el, hint) => h('div.set-field', h('label.label', { for: id, text: label }), el, hint ? h('p.muted', { text: hint }) : null);
    const auto = h('select.field', { id: 'lyrics-auto', testid: 'lyrics-auto' }, AUTO.map(([v, l]) => h('option', { value: v, text: l })));
    auto.value = s.auto;
    const minutes = h('input.field', { type: 'number', id: 'lyrics-minutes', testid: 'lyrics-minutes', value: String(s.max_minutes), min: '1', max: '60', step: '1', required: true });
    const err = h('p.field-error', { role: 'alert', testid: 'lyrics-settings-error' });
    const save = h('button.btn.primary', { type: 'submit', testid: 'lyrics-save' }, icon('check'), 'Zapisz');
    const form = h('form', { novalidate: true }, h('div.set-grid',
      field('lyrics-auto', 'Kiedy rozpoznawać samemu', auto, `Tekst powstaje w tle, a demo potem samo przechodzi na refren z tekstu.${s.models?.length > 1 ? ` Używa modelu ${s.models[0].name}; inny wybierzesz na stronie utworu, w części „Tekst piosenki”.` : ''}`),
      field('lyrics-minutes', 'Najdłuższy utwór (minuty)', minutes)), err, h('div.set-actions', save));
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!minutes.checkValidity()) { err.textContent = 'Podaj liczbę całkowitą od 1 do 60.'; minutes.focus(); return; }
      err.textContent = '';
      save.disabled = true;
      try {
        draw(await req(SETTINGS_URL, send('PUT', { auto: auto.value, max_minutes: Number(minutes.value) })));
        toast('Zapisano ustawienia rozpoznawania', { type: 'ok' });
      } catch (ex) { if (ex.status === 401) onUnauthorized(); else err.textContent = ex.message; } finally { save.disabled = false; }
    });
    const tile = (label, value, warn) => h('div.scan-stat', { class: warn ? 'warn' : '' }, h('b', { text: value }), h('span', { text: label }));
    body.replaceChildren(h('div.scan-summary', { testid: 'lyrics-status' }, tile('Stan', s.ready ? 'Działa' : 'Niedostępne', !s.ready),
      tile('Rozpoznane', fmtNum(s.recognized)), tile('W kolejce', fmtNum(s.waiting)), tile('Błędy', fmtNum(s.errors), s.errors > 0)),
    s.ready ? '' : h('p.note', icon('info'), h('span', { text: 'Rozpoznawanie wymaga działającego i zaktualizowanego kontenera separacji.' })),
    form, h('p.muted', { text: 'Rozpoznawanie działa w całości lokalnie, w kontenerze separacji. Teksty są rozpoznawane automatycznie i mogą zawierać błędy. Tekst poprawiony ręcznie ma pierwszeństwo przed tekstem z pliku, a tekst z pliku przed rozpoznanym.' }));
  }

  (async () => {
    try { const s = await req(SETTINGS_URL, { signal }); if (!signal.aborted) draw(s); } catch (e) {
      if (signal.aborted) return;
      if (e.status === 401) { onUnauthorized(); return; }
      body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
    }
  })();
  return root;
}
