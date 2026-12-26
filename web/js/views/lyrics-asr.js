// Rozpoznawanie tekstu piosenek (tylko administrator): panel na stronie produktu i sekcja w Ustawieniach.
import { req } from '../api.js';
import { h, clamp, fmtNum, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { spinner } from '../components/ui.js';

const POLL_MS = 3000;
const send = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const trackUrl = (id) => `/api/tracks/${id}/lyrics`;
const SETTINGS_URL = '/api/settings/lyrics';
const stamp = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

// ---------- strona produktu ----------
/** Wypełnia `host` panelem tekstu; gdy rozpoznawanie jest niedostępne i nie ma tekstu, nie pokazuje nic. */
export async function loadLyricsPanel(host, t, signal, cleanups) {
  let cfg, job;
  try {
    [cfg, job] = await Promise.all([req(SETTINGS_URL, { signal }), req(trackUrl(t.id), { signal })]);
  } catch (e) {
    if (e.name !== 'AbortError') console.warn(e);
    return;
  }
  const canOrder = cfg.enabled && cfg.ready;
  if (signal.aborted || (!canOrder && !job.lyrics)) return;
  const tooLong = !t.duration || t.duration > cfg.max_minutes * 60;
  let timer = 0, alive = true, seq = 0; // seq: odpowiedź sprzed anulowania lub nowego zlecenia nie nadpisze stanu
  cleanups.push(() => { alive = false; clearTimeout(timer); });
  const out = h('div', { 'aria-live': 'polite', testid: 'lyrics-out' });

  const button = (label, ic, testid, onClick, cls = 'btn') => {
    const b = h(`button.${cls}`, { type: 'button', testid }, icon(ic), label);
    b.addEventListener('click', async () => { b.disabled = true; try { await onClick(); } finally { b.disabled = false; } });
    return b;
  };

  const stopPolling = () => { clearTimeout(timer); seq++; };
  async function order() {
    stopPolling();
    try { show(await req(trackUrl(t.id), { method: 'POST' })); } catch (e) { if (alive) toastError(e, 'Nie udało się zlecić rozpoznania'); }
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
  async function remove() {
    if (!window.confirm('Usunąć rozpoznany tekst? Utwór przestanie być znajdowany po słowach.')) return;
    stopPolling();
    try { await req(trackUrl(t.id), { method: 'DELETE' }); show(await fetchState()); } catch (e) { if (alive && e.name !== 'AbortError') toastError(e, 'Nie udało się usunąć tekstu'); }
  }
  async function poll(fails) {
    const mine = seq;
    try { const j = await fetchState(); if (mine === seq) show(j); } catch (e) {
      if (!alive || mine !== seq || e.name === 'AbortError') return;
      if (fails < 10) timer = setTimeout(() => poll(fails + 1), POLL_MS * 2);
      else toastError(e, 'Nie udało się sprawdzić postępu');
    }
  }

  const text = (l) => {
    if (!l.text) return h('p.muted', { testid: 'lyrics-empty', text: 'Nie rozpoznano śpiewu w tym utworze.' });
    const lines = l.lines.length ? l.lines.map((x) => h('p', h('span.muted', { text: stamp(x.start) }), ' ', x.text))
      : l.text.split('\n').map((x) => h('p', { text: x }));
    return h('details', { testid: 'lyrics-text' }, h('summary', { text: `Pokaż tekst (${plural(lines.length, 'linijka', 'linijki', 'linijek')})` }), h('div.asr-lines', lines));
  };

  function show(j) {
    if (!alive) return;
    const l = j.lyrics, busy = isBusy(j);
    const kids = [], open = out.querySelector('details')?.open;
    if (l) {
      kids.push(h('p.muted', { testid: 'lyrics-source', text: l.source === 'file' ? 'Tekst z pliku.'
        : `Rozpoznany automatycznie, może zawierać błędy.${l.model ? ` Model: ${l.model}.` : ''}` }), text(l));
    }
    if (j.status === 'error') kids.push(h('div.pitch-error', { role: 'alert', testid: 'lyrics-error' }, icon('error'), h('span', { text: 'Nie udało się rozpoznać tekstu.' })));
    if (busy) {
      const pct = Math.round(clamp(j.progress || 0, 0, 1) * 100);
      kids.push(h('div.pitch-progress', { testid: 'lyrics-progress' },
        h('div.pp-text', { text: j.status === 'queued' ? 'W kolejce' : pct ? `Rozpoznaję: ${pct}%. Możesz zamknąć stronę, zadanie działa dalej.` : 'Przygotowuję model…' }),
        h('div.progress', { class: pct ? '' : 'indeterminate', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(pct), 'aria-label': 'Postęp rozpoznawania' },
          h('i', { style: pct ? `width:${pct}%` : '' }))));
      timer = setTimeout(() => poll(0), POLL_MS);
    }
    const actions = [];
    if (!busy && canOrder && l?.source !== 'file') {
      if (tooLong) kids.push(h('p.muted', { text: `Rozpoznawanie działa dla utworów do ${cfg.max_minutes} min.` }));
      else actions.push(button(l ? 'Rozpoznaj ponownie' : j.status === 'error' ? 'Spróbuj ponownie' : 'Rozpoznaj tekst', l ? 'refresh' : 'mic', 'lyrics-order', order, l ? 'btn' : 'btn.primary'));
    }
    if (busy || l?.source === 'asr') actions.push(button(busy ? 'Anuluj' : 'Usuń tekst', busy ? 'close' : 'trash', 'lyrics-delete', busy ? cancel : remove));
    if (actions.length) kids.push(h('div.set-actions', actions));
    out.replaceChildren(...kids);
    if (open && out.querySelector('details')) out.querySelector('details').open = true;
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
    const onOff = (id, value) => {
      const el = h('select.field', { id, testid: id }, h('option', { value: 'true', text: 'Włączone' }), h('option', { value: 'false', text: 'Wyłączone' }));
      el.value = String(value);
      return el;
    };
    const enabled = onOff('lyrics-enabled', s.enabled), library = onOff('lyrics-library', s.library);
    const minutes = h('input.field', { type: 'number', id: 'lyrics-minutes', testid: 'lyrics-minutes', value: String(s.max_minutes), min: '1', max: '60', step: '1', required: true });
    const err = h('p.field-error', { role: 'alert', testid: 'lyrics-settings-error' });
    const save = h('button.btn.primary', { type: 'submit', testid: 'lyrics-save' }, icon('check'), 'Zapisz');
    const form = h('form', { novalidate: true }, h('div.set-grid',
      field('lyrics-enabled', 'Rozpoznawanie tekstu', enabled, 'Działa w całości lokalnie, w kontenerze separacji.'),
      field('lyrics-library', 'Cała biblioteka w tle', library, `Rozpoznaje po kolei utwory bez tekstu (zostało ${fmtNum(s.left)}, razem ${fmtNum(Math.round(s.left_seconds / 3600))} godz. nagrań). Ustępuje zleceniom ręcznym.`),
      field('lyrics-minutes', 'Najdłuższy utwór (minuty)', minutes)), err, h('div.set-actions', save));
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!minutes.checkValidity()) { err.textContent = 'Podaj liczbę całkowitą od 1 do 60.'; minutes.focus(); return; }
      err.textContent = '';
      save.disabled = true;
      try {
        draw(await req(SETTINGS_URL, send('PUT', { enabled: enabled.value === 'true', library: library.value === 'true', max_minutes: Number(minutes.value) })));
        toast('Zapisano ustawienia rozpoznawania', { type: 'ok' });
      } catch (ex) { if (ex.status === 401) onUnauthorized(); else err.textContent = ex.message; } finally { save.disabled = false; }
    });
    const tile = (label, value, warn) => h('div.scan-stat', { class: warn ? 'warn' : '' }, h('b', { text: value }), h('span', { text: label }));
    body.replaceChildren(h('div.scan-summary', { testid: 'lyrics-status' }, tile('Stan', s.ready ? 'Działa' : 'Niedostępne', !s.ready),
      tile('Rozpoznane', fmtNum(s.recognized)), tile('W kolejce', fmtNum(s.waiting)), tile('Błędy', fmtNum(s.errors), s.errors > 0)),
    s.ready ? '' : h('p.note', icon('info'), h('span', { text: 'Rozpoznawanie wymaga działającego i zaktualizowanego kontenera separacji.' })),
    form, h('p.muted', { text: 'Teksty są rozpoznawane automatycznie i mogą zawierać błędy. Tekst z pliku ma zawsze pierwszeństwo.' }));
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
