// Ustawienia → „Statystyki”: ruch w czasie (trends.js), przegląd biblioteki (stats.js) oraz sumy odsłuchów i pobrań, czyszczenie z hasłem i cofnięcie (docs/API.md, /api/settings/stats).
import { api } from '../api.js';
import { h, fmtNum, fmtDate } from '../util.js';
import { icon } from '../components/icons.js';
import { toast } from '../components/toast.js';
import { openModal } from '../components/modal.js';
import { spinner } from '../components/ui.js';
import { currentPassword } from '../components/form.js';
import { session } from '../session.js';
import { statsOverview } from './stats.js';
import { trendsSettings } from './trends.js';
import { missingCard } from './missing.js';

/** Karty kategorii: przegląd i liczniki. */
export function statsSettings(signal, onUnauthorized) {
  const overview = statsOverview(signal, onUnauthorized), trends = trendsSettings(signal, onUnauthorized, overview.reload);
  const body = h('div', spinner('Wczytywanie…'));
  const root = h('section.card-panel', { testid: 'settings-stats' },
    h('div.panel-head', h('div', h('h2', { text: 'Liczniki' }), h('p.muted', { text: 'Suma odsłuchów i pobrań. Z nich powstają rankingi utworów.' }))),
    body);

  function draw(s) {
    const err = h('p.field-error', { role: 'alert', testid: 'stats-error' });
    const clear = h('button.btn', { type: 'button', testid: 'stats-clear', disabled: !s.plays && !s.downloads }, icon('trash'), 'Wyczyść statystyki');
    clear.addEventListener('click', () => resetDialog(s, signal, onUnauthorized, (next) => {
      draw(next);
      overview.reload(); trends.reload();
      body.querySelector('[data-testid="stats-undo"]')?.focus();
    }));
    body.replaceChildren(...[
      h('div.scan-summary', { testid: 'stats-totals' }, tile('Odsłuchy', s.plays), tile('Pobrania', s.downloads)),
      s.undo && undoRow(s.undo, err),
      err, h('div.set-actions', clear)].filter(Boolean));
  }

  function undoRow(u, err) {
    const btn = h('button.btn.sm', { type: 'button', testid: 'stats-undo' }, icon('refresh'), 'Cofnij czyszczenie');
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      err.textContent = '';
      try {
        const next = await api.undoStatsReset();
        api.invalidate();
        toast('Przywrócono wyczyszczone statystyki', { type: 'ok' });
        if (signal.aborted) return;
        draw(next);
        overview.reload(); trends.reload();
        body.querySelector('[data-testid="stats-clear"]').focus();
      } catch (e) {
        if (signal.aborted) return;
        if (e.status === 401) onUnauthorized(); else err.textContent = e.message;
        btn.disabled = false;
      }
    });
    return h('div.stats-undo', { testid: 'stats-cleared' },
      h('p.muted', { text: `Wyczyszczono ${fmtDate(u.at, true)} (${counts(u)}). Cofnięcie doda te liczby do obecnych.` }), btn);
  }

  api.statsSettings().then((s) => { if (!signal.aborted) draw(s); }, (e) => {
    if (signal.aborted) return;
    if (e.status === 401) onUnauthorized(); else body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
  });
  return [trends.el, overview.el, root, trends.options, missingCard(signal, onUnauthorized)];
}

function resetDialog(s, signal, onUnauthorized, onDone) {
  const box = (name, n) => h('input', { type: 'checkbox', name, testid: `stats-reset-${name}`, checked: n > 0, disabled: !n });
  const plays = box('plays', s.plays);
  const downloads = box('downloads', s.downloads);
  const pass = currentPassword('stats-password', 'Twoje hasło');
  const err = h('p.field-error', { role: 'alert', testid: 'stats-reset-error' });
  const cancel = h('button.btn.ghost', { type: 'button', text: 'Anuluj' });
  const submit = h('button.btn.danger', { type: 'submit', testid: 'stats-reset-submit' }, icon('trash'), 'Wyczyść');
  submit.setAttribute('form', 'stats-form'); // przycisk leży w stopce okna, poza formularzem
  let busy = false;
  const sync = () => { submit.disabled = busy || !pass.input.value || !(plays.checked || downloads.checked); };
  const form = h('form.stats-form', { id: 'stats-form', novalidate: true, on: { input: sync } },
    h('p', { text: 'Co wyczyścić?' }),
    h('label.check-line', plays, h('span', { text: `Odsłuchy (${fmtNum(s.plays)})` })),
    h('label.check-line', downloads, h('span', { text: `Pobrania (${fmtNum(s.downloads)})` })),
    h('p.muted', { text: 'Rankingi „Najczęściej pobierane” i „Najczęściej odtwarzane” zaczną od zera, a wykresy w czasie stracą te liczby. Pliki, tonacje i ustawienia zostają.' }),
    s.undo
      ? h('p.note.warn', { testid: 'stats-reset-replaces' }, icon('info'), h('span', { text: `Cofnąć można tylko ostatnie czyszczenie. To z ${fmtDate(s.undo.at, true)} (${counts(s.undo)}) przepadnie na stałe.` }))
      : h('p.muted', { text: 'Czyszczenie będzie można cofnąć w tym samym miejscu.' }),
    h('input', { type: 'text', name: 'username', autocomplete: 'username', value: session.user.email, hidden: true }), pass.el, err);
  sync();
  const m = openModal({ title: 'Wyczyść statystyki', body: form, footer: [cancel, submit], testid: 'stats-reset' });
  cancel.addEventListener('click', () => m.close());
  signal.addEventListener('abort', () => m.close(), { once: true });

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (submit.disabled) return;
    busy = true; sync();
    err.textContent = '';
    try {
      const next = await api.resetStats(pass.input.value, plays.checked, downloads.checked);
      api.invalidate();
      m.close();
      toast('Wyczyszczono statystyki', { type: 'ok' });
      if (!signal.aborted) onDone(next);
    } catch (ex) {
      if (signal.aborted) return;
      if (ex.status === 401) { m.close(); onUnauthorized(); }
      else if (!m.el.isConnected) toast(ex.message, { type: 'error', timeout: 6000 }); // okno zamknięte w trakcie
      else if (ex.status === 403) { pass.setError(ex.message); pass.input.select(); }
      else err.textContent = ex.message;
    } finally { busy = false; sync(); }
  });
}

const counts = (c) => [c.plays && `odsłuchy: ${fmtNum(c.plays)}`, c.downloads && `pobrania: ${fmtNum(c.downloads)}`].filter(Boolean).join(', ');
const tile = (label, n) => h('div.scan-stat', h('b', { text: fmtNum(n) }), h('span', { text: label }));
