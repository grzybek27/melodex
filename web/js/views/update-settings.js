// Ustawienia → Aktualizacje: automatyczna aktualizacja Melodexa i kontenera separacji oraz „Aktualizuj teraz”.
import { api } from '../api.js';
import { h, fmtAgo } from '../util.js';
import { icon } from '../components/icons.js';
import { updateConsole } from '../components/update-console.js';
import { toast, toastError } from '../components/toast.js';

const POLL_MS = 3000;
const working = (p) => p.pending || ['running', 'waiting'].includes(p.last?.state);

export function updateSettings(signal, onUnauthorized) {
  const on = h('input', { type: 'checkbox', id: 'update-enabled', testid: 'update-enabled', disabled: true });
  const run = h('button.btn', { type: 'button', testid: 'update-run', disabled: true }, icon('refresh'), 'Aktualizuj teraz');
  const status = h('div.scan-box', { testid: 'update-status', 'aria-live': 'polite' });
  const reload = h('button.btn.primary', { type: 'button', testid: 'update-reload', hidden: true, text: 'Odśwież stronę', on: { click: () => location.reload() } });
  const log = updateConsole(signal);
  let timer = 0, first = null;
  signal.addEventListener('abort', () => clearTimeout(timer));
  const failed = (e, msg) => { if (signal.aborted) return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };

  function describe(p) {
    if (p.state === 'not_installed') return ['Nie jest podłączony.'];
    if (p.state === 'offline') return ['Kontener nie odpowiada.', true];
    if (!p.supported) return ['Wpisz raz „update” w konsoli tego kontenera. Potem będzie się aktualizował stąd.', true];
    if (p.pending) return ['Zaraz się zacznie…'];
    if (p.last?.state === 'waiting') return ['Czeka na koniec zleconych zadań, potem się zaktualizuje.'];
    if (p.last?.state === 'running') return ['Trwa aktualizacja…'];
    if (!p.last) return ['Nie był jeszcze aktualizowany z panelu.'];
    return [`${p.last.message} (${fmtAgo(p.last.at)})`, p.last.state === 'error'];
  }
  const row = (id, name, p) => {
    const [text, bad] = describe(p);
    return h('div.set-field', { testid: `update-${id}` }, h('b', { text: p.version ? `${name} ${p.version}${p.commit ? ` (${p.commit})` : ''}` : name }), h('p', { class: bad ? 'field-error' : 'muted', text }));
  };

  function draw(s) {
    clearTimeout(timer);
    const mark = `${s.melodex.version} ${s.melodex.commit}`;
    first ??= mark;
    reload.hidden = mark === first || working(s.melodex); // strona w tej karcie jest jeszcze ze starej wersji
    on.checked = s.enabled;
    on.disabled = !s.melodex.supported;
    const busy = working(s.melodex) || working(s.stems);
    run.disabled = busy || !s.melodex.supported;
    status.replaceChildren(row('melodex', 'Melodex', s.melodex), row('stems', 'Melodex Stems', s.stems));
    log.withStems(s.stems.state !== 'not_installed');
    if (busy) poll();
  }
  function poll() {
    timer = setTimeout(async () => {
      try { const s = await api.updates(signal); if (!signal.aborted) draw(s); } catch (e) {
        if (signal.aborted) return;
        if (e.status === 401) onUnauthorized(); else poll(); // w trakcie aktualizacji serwer przez chwilę nie odpowiada
      }
    }, POLL_MS);
  }

  on.addEventListener('change', async () => {
    const want = on.checked;
    on.disabled = true;
    try {
      const s = await api.saveUpdates(want);
      if (signal.aborted) return;
      draw(s);
      toast(want ? 'Automatyczne aktualizacje włączone' : 'Automatyczne aktualizacje wyłączone', { type: 'ok' });
    } catch (e) { on.checked = !want; on.disabled = false; failed(e, 'Nie udało się zapisać'); }
  });
  run.addEventListener('click', async () => {
    run.disabled = true;
    try { const s = await api.runUpdate(); if (!signal.aborted) { draw(s); clearTimeout(timer); poll(); log.open(); } } catch (e) { run.disabled = false; failed(e, 'Nie udało się uruchomić aktualizacji'); }
  });

  api.updates(signal).then((s) => { if (!signal.aborted) draw(s); }).catch((e) => failed(e, 'Nie udało się wczytać stanu aktualizacji'));
  return h('section.card-panel', { testid: 'settings-update' }, h('h2', { text: 'Aktualizacje' }),
    h('label.check-row', on, h('span', h('b', { text: 'Aktualizuj automatycznie' }),
      h('span.muted', { text: 'Codziennie około 4:00 w nocy Melodex i kontener separacji instalują nowe zmiany. Strona nie działa wtedy przez około minutę. Gdy coś pójdzie nie tak, wraca poprzednia wersja.' }))),
    status, h('div.set-actions', run, log.toggle, reload), log.el);
}
