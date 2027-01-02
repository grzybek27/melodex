// Ramka długiego sprawdzania w tle: postęp, czas do końca, start, zatrzymanie i wznowienie. Używają jej zakładki karty „Duplikaty i jakość”.
import { h, fmtNum, fmtDate } from '../util.js';
import { icon } from '../components/icons.js';
import { createEta, withEta } from '../eta.js';

const POLL_MS = 2000;
const REASON = { done: 'zakończone', stopped: 'zatrzymane', error: 'przerwane przez błąd serwera' };

/**
 * `id`: początek testid (…-check, …-status, …-start, …-again, …-stop); `calls`: {get, start(full), stop}; `words`: {note, bar, start, again, last, done}.
 * `onChange(było, jest)` dostaje każdy odczyt, także po starcie i zatrzymaniu.
 */
export function checkBox({ id, calls, words, onChange, signal, failed, onUnauthorized }) {
  let state = null, timer = 0, eta = createEta();
  signal.addEventListener('abort', () => clearTimeout(timer));
  const text = h('div.scan-text', { testid: `${id}-status` });
  const bar = h('div.progress', { role: 'progressbar', 'aria-label': words.bar, 'aria-valuemin': '0', 'aria-valuemax': '100' }, h('i'));
  const start = h('button.btn', { type: 'button', testid: `${id}-start`, on: { click: () => run(false) } });
  const again = h('button.btn.ghost', { type: 'button', testid: `${id}-again`, text: words.again, on: { click: () => run(true) } });
  const stop = h('button.btn', { type: 'button', testid: `${id}-stop`, on: { click: halt } }, icon('close'), 'Zatrzymaj');
  const el = h('div.scan-box', { testid: `${id}-check` }, h('p.muted', { text: words.note }), text, bar, h('div.set-actions', start, again, stop));

  function draw(c) {
    state = c;
    const left = c.tracks - c.checked, pct = c.total ? Math.floor((c.done / c.total) * 100) : 0;
    const time = eta(c.running && c.total ? c.done / c.total : 0);
    text.textContent = c.waiting ? `Czeka, aż skończy się inne sprawdzanie plików, i ruszy samo. Do sprawdzenia: ${fmtNum(c.total)}.` : c.running ? withEta(`Sprawdzono ${fmtNum(c.done)} z ${fmtNum(c.total)} plików (${pct}%)`, time)
      : `Sprawdzone: ${fmtNum(c.checked)} z ${fmtNum(c.tracks)}.${c.last ? ` ${words.last} ${REASON[c.last.reason] || c.last.reason}: ${fmtDate(c.last.finished, true)}.` : ''}${
        c.last?.skipped ? ` Pominięte, bo niedostępne lub zmienione: ${fmtNum(c.last.skipped)}.` : ''}`;
    stop.hidden = !c.running;
    bar.hidden = !c.running || c.waiting;
    stop.lastChild.textContent = c.waiting ? 'Zrezygnuj' : 'Zatrzymaj';
    bar.firstChild.style.width = `${pct}%`;
    bar.setAttribute('aria-valuenow', String(pct));
    start.hidden = c.running || !left;
    start.replaceChildren(icon('refresh'), c.checked ? `Sprawdź pozostałe (${fmtNum(left)})` : words.start);
    again.hidden = c.running || !c.checked;
    clearTimeout(timer);
    if (c.running) timer = setTimeout(poll, POLL_MS);
  }
  async function take(c) { const was = state; draw(c); await onChange(was, c); }
  async function poll() {
    try {
      const c = await calls.get(signal);
      if (!signal.aborted) await take(c);
    } catch (e) {
      if (signal.aborted) return;
      if (e.status === 401) onUnauthorized(); else { clearTimeout(timer); timer = setTimeout(poll, POLL_MS * 3); }
    }
  }
  /** Znikający przycisk oddaje fokus temu, który go zastąpił. */
  async function act(b, call, next, msg) {
    b.disabled = true;
    try {
      const c = await call();
      if (signal.aborted) return;
      if (c) await take(c); else await poll();
      next().focus();
    } catch (e) { failed(e, msg); if (e.status === 409) poll(); } finally { b.disabled = false; }
  }
  function run(full) { eta = createEta(); return act(full ? again : start, () => calls.start(full), () => (stop.hidden ? again : stop), 'Nie udało się zacząć sprawdzania'); }
  function halt() { return act(stop, () => calls.stop(), () => (start.hidden ? again : start), 'Nie udało się zatrzymać'); }
  return { el, draw };
}
