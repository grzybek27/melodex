// Tempo utworu (BPM) na stronie utworu: wynik automatu, oznaczenie niepewnego i poprawka administratora z „×2” i „÷2”.
import { api } from '../api.js';
import { h, fmtNum } from '../util.js';
import { icon } from './icons.js';
import { session } from '../session.js';

const POLL_MS = 5000, LOW = 20, HIGH = 400;

/** „124 BPM”; `rate` to szybkość odtwarzania. */
export const bpmText = (bpm, rate = 1) => `${bpm.sure ? '' : 'ok. '}${fmtNum(Math.round(bpm.value * rate))} BPM`;

/** Wiersz pod opisem utworu; null, gdy funkcja jest wyłączona albo serwer jej nie zna. O zmianie mówi zdarzenie „melodex:bpm”. */
export function bpmLine(t, signal, cleanups) {
  if (!session.features.has('bpm')) return null;
  let status = t.bpm ? 'ready' : 'processing', timer = 0, gone = false;
  cleanups.push(() => { gone = true; clearTimeout(timer); });

  const value = h('b', { testid: 'bpm-value' }), note = h('span.bpm-note', { testid: 'bpm-note' });
  const edit = h('button.btn.sm', { type: 'button', testid: 'bpm-edit', 'aria-expanded': 'false', 'aria-controls': 'bpm-form', text: 'Popraw tempo', hidden: !session.isAdmin });
  const input = h('input.field', { id: 'bpm-input', type: 'number', testid: 'bpm-input', min: String(LOW), max: String(HIGH), step: 'any', inputmode: 'decimal', required: true });
  const button = (testid, text, label, click) => h('button.btn.sm', { type: 'button', testid, text, 'aria-label': label, title: label, on: { click } });
  const half = button('bpm-half', '÷2', 'Zapisz dwa razy wolniejsze tempo', () => store(t.bpm.value / 2));
  const twice = button('bpm-double', '×2', 'Zapisz dwa razy szybsze tempo', () => store(t.bpm.value * 2));
  const save = h('button.btn.sm.primary', { type: 'submit', testid: 'bpm-save' }, icon('check'), 'Zapisz');
  const reset = h('button.btn.sm', { type: 'button', testid: 'bpm-reset', text: 'Przywróć automatyczne', on: { click: () => store(null) } });
  const err = h('p.field-error', { role: 'alert', testid: 'bpm-error' });
  const form = h('form.bpm-form', { id: 'bpm-form', testid: 'bpm-form', hidden: true, 'aria-label': 'Popraw tempo utworu' },
    h('label.label', { for: 'bpm-input', text: 'Uderzenia na minutę' }), h('div.bpm-actions', input, save, half, twice, reset), err);
  const el = h('div.bpm-box', { testid: 'bpm-box' }, h('div.bpm-row', icon('metronome'), h('span', { role: 'status' }, 'Tempo: ', value, note), edit), form);

  function draw() {
    const b = t.bpm;
    value.textContent = b ? bpmText(b) : status === 'processing' ? 'czeka na rozpoznanie' : status === 'error' ? 'nie udało się rozpoznać' : 'brak wyraźnego rytmu';
    note.textContent = !b || b.sure ? '' : session.isAdmin ? ' · niepewne, sprawdź na ucho' : ' · niepewne';
    half.disabled = !b || b.value / 2 < LOW;
    twice.disabled = !b || b.value * 2 > HIGH;
    reset.hidden = b?.source !== 'manual';
    el.hidden = !b && status !== 'processing' && !session.isAdmin; // słuchaczowi brak wyniku nic nie mówi
  }
  function show(s) {
    status = s.status;
    if (s.bpm || status !== 'processing') t.bpm = s.bpm;
    draw();
    document.dispatchEvent(new CustomEvent('melodex:bpm', { detail: t.id }));
    clearTimeout(timer);
    if (status === 'processing') timer = setTimeout(load, POLL_MS);
  }
  async function load() {
    try { const s = await api.trackBpm(t.id, signal); if (!gone) show(s); } catch (e) {
      if (gone || e.name === 'AbortError') return;
      if (e.status === 0) timer = setTimeout(load, POLL_MS * 4); else { status = 'error'; draw(); }
    }
  }
  function open(on) {
    form.hidden = !on;
    edit.setAttribute('aria-expanded', String(on));
    err.textContent = '';
    if (on) { input.value = t.bpm ? String(t.bpm.value) : ''; input.focus(); input.select(); } else edit.focus();
  }
  /** Zapis dla wszystkich; null = wynik automatyczny. */
  async function store(next) {
    const buttons = [save, half, twice, reset];
    buttons.forEach((b) => { b.disabled = true; });
    err.textContent = '';
    try {
      const s = await api.saveTrackBpm(t.id, next);
      api.invalidate(); // `Track.bpm` w zapamiętanych listach
      if (gone) return;
      if (next === null) t.bpm = null;
      show(s);
      open(false);
    } catch (e) { if (!gone) err.textContent = e.message; } finally { save.disabled = reset.disabled = false; draw(); }
  }

  edit.addEventListener('click', () => open(form.hidden));
  form.addEventListener('submit', (e) => { e.preventDefault(); store(input.valueAsNumber); });
  form.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.stopPropagation(); open(false); } });
  draw();
  load(); // także przy znanym wyniku: plik mógł się zmienić
  return el;
}
