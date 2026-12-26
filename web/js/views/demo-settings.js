// Ustawienia → „Dema utworów”: długość i przygotowywanie w tle (docs/API.md, /api/settings/demo).
import { api } from '../api.js';
import { h, fmtNum, fmtSize } from '../util.js';
import { icon } from '../components/icons.js';
import { toast } from '../components/toast.js';
import { spinner } from '../components/ui.js';
import { field, bindForm } from '../components/form.js';
import { createEta } from '../eta.js';

const POLL_MS = 4000;
const tile = (label, value, warn = false) => h('div.scan-stat', { class: warn ? 'warn' : '' }, h('b', { text: value }), h('span', { text: label }));

export function demoSettings(signal, onUnauthorized) {
  const body = h('div', spinner('Wczytywanie…'));
  const status = h('div.scan-summary', { testid: 'demo-status' });
  const eta = createEta({ minStep: 0.002 }); // cała biblioteka trwa godzinami, a szacunek ma się pojawić szybko
  let timer = 0;
  signal.addEventListener('abort', () => clearTimeout(timer));

  /** Same liczby: odświeżane w trakcie pracy, bez ruszania tego, co ktoś właśnie wpisuje. */
  function drawStatus(s) {
    clearTimeout(timer);
    const left = s.state.to_analyze + s.state.to_render;
    // Utwór przechodzi dwa etapy, analizę i zapis dema; ten po analizie ma za sobą połowę pracy.
    const done = s.state.running && s.state.total ? 1 - (s.state.to_analyze + s.state.to_render / 2) / s.state.total : 0;
    const remaining = eta(done);
    status.replaceChildren(
      tile('Gotowe', `${fmtNum(s.state.ready)} z ${fmtNum(s.state.total)}`),
      tile('Czeka', fmtNum(left)),
      tile('Zajęte miejsce', `${fmtSize(s.used_bytes)} z ${fmtSize(s.limit_mb * 1048576)}`),
      ...(s.state.failed ? [tile('Nieudane', fmtNum(s.state.failed), true)] : []),
      ...(s.state.running ? [tile(remaining ? 'do końca' : 'Stan', remaining.replace('zostało ', '') || 'Przygotowuję…')] : []));
    if (s.state.running) timer = setTimeout(refresh, POLL_MS);
  }
  async function refresh() {
    try { const s = await api.demoSettings(signal); if (!signal.aborted) drawStatus(s); } catch (e) { if (e.status === 401 && !signal.aborted) onUnauthorized(); }
  }

  function draw(s) {
    const length = field('demo-length', 'Długość dema (s)', { type: 'number', min: String(s.min_duration), max: String(s.max_duration), step: '1', value: String(s.duration),
      hint: `Od ${s.min_duration} do ${s.max_duration} sekund. Konkretne demo bywa o kilka sekund inne, żeby nie ucinać linijki tekstu.` });
    const fill = h('input', { type: 'checkbox', id: 'demo-fill', testid: 'demo-fill', checked: s.fill });
    const save = h('button.btn.primary', { type: 'submit', testid: 'demo-settings-save' }, icon('check'), 'Zapisz');
    const form = h('form.stack-form', { testid: 'demo-settings-form', novalidate: true }, length.el,
      h('label.check-row', fill, h('span', h('b', { text: 'Przygotowuj dema całej biblioteki w tle' }), h('span.muted', { text: 'Bez tego demo powstaje przy pierwszym odsłuchu i trzeba na nie chwilę poczekać.' }))), save);
    bindForm(form, save, {
      check: () => [[length, !length.input.checkValidity() || !length.value ? `Wpisz liczbę od ${s.min_duration} do ${s.max_duration}.` : '']],
      send: async () => {
        const next = await api.saveDemoSettings({ duration: Number(length.value), fill: fill.checked });
        drawStatus(next);
        toast('Zapisano ustawienia dem', { type: 'ok' });
      },
      onError: (e) => { if (e.status === 401) onUnauthorized(); return e.status === 422 ? [length, e.message] : null; },
    });
    drawStatus(s);
    body.replaceChildren(status, form);
  }

  (async () => {
    try { const s = await api.demoSettings(signal); if (!signal.aborted) draw(s); } catch (e) {
      if (signal.aborted) return;
      if (e.status === 401) { onUnauthorized(); return; }
      body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
    }
  })();
  return h('section.card-panel', { testid: 'settings-demo' }, h('h2', { text: 'Dema utworów' }),
    h('p.muted', { text: 'Demo to krótki fragment z refrenem. Słyszą go goście i konta bez dostępu do pełnych utworów.' }), body);
}
