// „Lista na występ”: notatki i tonacje przy utworach, wydruk i wejście w widok na scenę.
import { h, debounce, fmtNum } from '../util.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { spinner } from './ui.js';
import { bpmText } from './bpm.js';
import { toastError } from './toast.js';
import { semitoneLabel } from './product.js';
import { keyName } from '../views/pitch.js';
import { cachedStage, fetchStage, saveStageItem, stageKey, watchKeys } from '../stage-data.js';

const STEP = 100; // tyle wierszy naraz; reszta długiej listy po przycisku
const NOTE_MAX = 200;

/** list: {id, name}; onSaved(pozycja) po zapisie, onStart() po „Rozpocznij występ”. */
export function stageDialog(list, { onSaved, onStart }) {
  const ctrl = new AbortController();
  const body = h('div', spinner('Wczytywanie…'));
  const state = h('p.stage-saved', { role: 'status', testid: 'stage-saved' });
  const print = h('button.btn', { type: 'button', testid: 'stage-print', disabled: true }, icon('print'), 'Drukuj');
  const start = h('button.btn.primary', { type: 'button', testid: 'stage-start', disabled: true }, icon('mic'), 'Rozpocznij występ');
  const paper = h('section.print-sheet', { testid: 'print-sheet' });
  const waiting = new Map(); // pozycja -> niezapisane jeszcze zmiany
  let data = null, stopKeys = () => {}, closed = false;

  // ---------- zapis ----------
  async function flush() {
    later.cancel();
    const all = [...waiting];
    waiting.clear();
    if (!all.length) return;
    state.replaceChildren('Zapisywanie…');
    let failed = null;
    await Promise.all(all.map(async ([item, patch]) => {
      try { await saveStageItem(data.id, item, patch); onSaved(item); } catch (e) {
        failed = e;
        if (e.status !== 404) waiting.set(item, { ...patch, ...waiting.get(item) }); // 404: ktoś zdjął utwór z listy
      }
    }));
    if (failed && closed) toastError(failed, 'Nie zapisano wszystkich notatek');
    else if (failed) {
      state.replaceChildren(h('span.field-error', { text: `Nie zapisano: ${failed.message}` }), waiting.size ? h('button.btn.sm', { type: 'button', testid: 'stage-retry', text: 'Spróbuj ponownie', on: { click: flush } }) : '');
    } else if (!waiting.size) state.replaceChildren('Zapisano');
  }
  const later = debounce(flush, 700);
  const change = (item, patch) => { waiting.set(item, { ...waiting.get(item), ...patch }); later(); };

  // ---------- wiersze ----------
  function row(i, n) {
    const label = `${i.artist} – ${i.title}`;
    const select = h('select.field', { testid: 'stage-key', 'aria-label': `Tonacja: ${label}` });
    const note = h('input.field', { type: 'text', testid: 'stage-note', maxlength: NOTE_MAX, value: i.note || '', placeholder: 'Notatka, np. wejście po 4 taktach', 'aria-label': `Notatka: ${label}`, autocomplete: 'off' });
    const steps = Array.from({ length: 13 }, (_, k) => 6 - k);
    if (i.semitones !== null && Math.abs(i.semitones) > 6) steps.push(i.semitones);
    const byDefault = h('option', { value: '' }), options = steps.map((s) => h('option', { value: String(s) }));
    select.append(byDefault, ...options);
    select.value = i.semitones === null ? '' : String(i.semitones);
    const names = () => {
      const own = stageKey({ ...i, semitones: null });
      byDefault.textContent = `Domyślnie: ${own.name || 'oryginał'}${i.my_semitones ? ' (Moja tonacja)' : ''}`;
      options.forEach((o) => { const s = Number(o.value); o.textContent = i.key ? `${keyName(i.key, s)} · ${s ? semitoneLabel(s) : 'oryginał'}` : semitoneLabel(s); });
    };
    names();
    select.addEventListener('change', () => change(i, { semitones: select.value === '' ? null : Number(select.value) }));
    note.addEventListener('input', () => change(i, { note: note.value.trim().replace(/\s+/g, ' ') || null }));
    const li = h('li.stage-row', { testid: 'stage-row' }, h('span.stage-n', { text: `${n}.` }),
      h('div.t-text', h('span.t-title', { text: i.title }), h('div.t-sub', { text: i.artist })), select, note);
    li.names = names;
    return li;
  }

  function draw() {
    const rows = h('ol.stage-rows');
    const more = h('button.btn', { type: 'button', testid: 'stage-more' });
    const grow = () => {
      const from = rows.children.length;
      rows.append(...data.items.slice(from, from + STEP).map((i, k) => row(i, from + k + 1)));
      const left = data.items.length - rows.children.length;
      more.hidden = !left;
      more.textContent = `Pokaż kolejne (zostało ${fmtNum(left)})`;
      rows.children[from]?.querySelector('select').focus({ preventScroll: true });
    };
    more.addEventListener('click', grow);
    body.replaceChildren(h('p.muted.dialog-what', { text: 'Notatki i tonacje widzą właściciel listy i współtwórcy, a w publicznym linku ich nie ma. Domyślna jest Twoja zapamiętana tonacja, a bez niej oryginał.' }), rows, more);
    grow();
    stopKeys = watchKeys(data.id, data, () => { for (const li of rows.children) li.names(); });
    print.disabled = start.disabled = !data.items.length;
  }

  // ---------- wydruk ----------
  function fillPaper() {
    if (!data) return;
    const tempo = data.items.some((i) => i.bpm);
    paper.replaceChildren(h('h1', { text: list.name }), h('table',
      h('thead', h('tr', ['Nr', 'Tytuł', 'Tonacja', ...(tempo ? ['Tempo'] : []), 'Notatka'].map((text) => h('th', { scope: 'col', text })))),
      h('tbody', data.items.map((i, n) => h('tr', h('td', { text: String(n + 1) }), h('td', h('b', { text: i.title }), h('span', { text: i.artist })),
        h('td', { text: stageKey(i).name + (i.key && !i.key_sure ? ' (niepewna)' : '') }), tempo ? h('td', { text: i.bpm ? bpmText(i.bpm) : '' }) : null, h('td', { text: i.note || '' })))))
    );
  }
  addEventListener('beforeprint', fillPaper, { signal: ctrl.signal }); // także Ctrl+P przy otwartym oknie
  print.addEventListener('click', () => { flush(); fillPaper(); window.print(); });
  start.addEventListener('click', () => { flush(); modal.close(); onStart(); });

  const modal = openModal({
    title: 'Lista na występ', testid: 'stage-prep', wide: true, body: [body, state], footer: [print, start],
    onClose() { closed = true; stopKeys(); ctrl.abort(); paper.remove(); flush(); },
  });
  modal.el.classList.add('stage-prep');
  document.body.append(paper);

  (async () => {
    try { data = await fetchStage(list.id, ctrl.signal); } catch (e) {
      if (closed) return;
      data = e.status === 0 ? cachedStage(list.id) : null;
      if (!data) { body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message })); return; }
    }
    if (!closed) draw();
  })();
  return modal;
}
