// Ustawienia → „Pliki zmienionych tonacji”: limit miejsca i folder zapisu (docs/API.md, /api/settings/pitch).
import { api } from '../api.js';
import { h, fmtNum, fmtSize } from '../util.js';
import { icon } from '../components/icons.js';
import { toast } from '../components/toast.js';
import { spinner } from '../components/ui.js';

const POLL_MS = 1500;
const toGb = (mb) => Math.round((mb / 1024) * 10) / 10;

/** `pickFolder(onPick)` otwiera przeglądarkę folderów kontenera. */
export function pitchSettings(signal, onUnauthorized, pickFolder) {
  const body = h('div', spinner('Wczytywanie…'));
  const root = h('section.card-panel', { testid: 'settings-pitch' },
    h('h2', { text: 'Pliki zmienionych tonacji' }),
    h('p.muted', { text: 'Gotowe tonacje i wersje bez niepożądanych treści czekają na dysku, żeby kolejne odtworzenie i pobranie było natychmiastowe.' }),
    body);
  let timer = 0;
  signal.addEventListener('abort', () => clearTimeout(timer));

  const status = h('div.scan-summary', { testid: 'pitch-cache-status', 'aria-live': 'polite' });
  const warning = h('p.field-error', { role: 'alert', testid: 'pitch-cache-warning' });

  /** Same liczby: odświeżane w czasie przenoszenia, bez ruszania tego, co ktoś właśnie wpisuje. */
  function drawStatus(s) {
    clearTimeout(timer);
    status.replaceChildren(
      tile('Pliki tonacji', fmtNum(s.files)),
      tile('Tonacje zajmują', `${fmtSize(s.used_bytes)} z ${fmtNum(toGb(s.limit_mb))} GB`),
      tile('Wersje bez niepożądanych treści', fmtNum(s.kept_files)),
      tile('Te wersje zajmują', `${fmtSize(s.kept_bytes)} z ${fmtNum(toGb(s.kept_limit_mb))} GB`),
      tile('Wolne na dysku', s.free_bytes == null ? '—' : fmtSize(s.free_bytes)),
      ...(s.moving ? [tile('Stan', 'Przenoszenie plików…')] : []));
    const room = s.free_bytes == null ? Infinity : s.free_bytes + s.used_bytes + s.kept_bytes;
    warning.textContent = s.warning
      || ((s.limit_mb + s.kept_limit_mb) * 1024 * 1024 > room ? 'Oba limity razem są większe niż miejsce na dysku. Dysk może się zapełnić, zanim zadziała zastępowanie.' : '');
    if (s.moving) timer = setTimeout(async () => {
      try { const next = await api.pitchSettings(); if (!signal.aborted) drawStatus(next); } catch (e) { if (e.status === 401 && !signal.aborted) onUnauthorized(); }
    }, POLL_MS);
  }

  function draw(s) {
    let location = s.location;
    let picked = false; // ponowny wybór tego samego folderu też zapisujemy (np. po powrocie odłączonego dysku)
    const size = (id, mb) => h('input.field', { type: 'number', id, testid: id, value: String(toGb(mb)), min: '0.1', max: String(s.max_limit_mb / 1024), step: '0.1', required: true, 'aria-describedby': `${id}-hint` });
    const limit = size('pitch-limit', s.limit_mb), kept = size('pitch-kept-limit', s.kept_limit_mb);
    const toMb = (el) => Math.max(s.min_limit_mb, Math.round(Number(el.value) * 1024));
    const err = h('p.field-error', { role: 'alert', testid: 'pitch-settings-error' });
    const where = h('code', { testid: 'pitch-location' });
    const choose = h('button.btn.sm', { type: 'button', testid: 'pitch-choose' }, icon('folder'), 'Zmień folder');
    const reset = h('button.btn.sm.ghost', { type: 'button', testid: 'pitch-default', text: 'Przywróć domyślny' });
    const drawLocation = () => { where.textContent = location || s.default_path; reset.hidden = !location; };
    choose.addEventListener('click', () => pickFolder((p) => { location = p; picked = true; err.textContent = ''; drawLocation(); }));
    reset.addEventListener('click', () => { location = null; picked = true; err.textContent = ''; drawLocation(); choose.focus(); });
    drawLocation();

    const save = h('button.btn.primary', { type: 'submit', testid: 'pitch-save' }, icon('check'), 'Zapisz');
    const form = h('form', { novalidate: true },
      h('div.set-grid', h('div.set-field',
        h('label.label', { for: 'pitch-limit', text: 'Limit na tonacje (GB)' }), limit,
        h('p.muted', { id: 'pitch-limit-hint', text: 'Po przekroczeniu nowe pliki zastępują te najdawniej używane, a pliki z innymi wyciszeniami znikają na końcu, dopóki zajmują najwyżej połowę limitu.' })),
      h('div.set-field',
        h('label.label', { for: 'pitch-kept-limit', text: 'Limit na wersje bez niepożądanych treści (GB)' }), kept,
        h('p.muted', { id: 'pitch-kept-limit-hint', text: 'Osobne miejsce, więc tonacje ich nie wypychają. Gdy się skończy, przygotowywanie na zapas przestaje robić nowe.' }))),
      h('h3.set-h3', { text: 'Folder zapisu' }),
      h('div.dir-item.pitch-dir', icon('folder'), where, choose, reset),
      h('p.note', icon('info'), h('span', { text: 'W wybranym miejscu powstanie podfolder melodex-tonacje, a gotowe pliki zostaną do niego przeniesione. Folder z dysku hosta dodasz skryptem melodex.sh (»Dodaj folder na pliki tonacji«).' })),
      err, h('div.set-actions', save));
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const bad = [limit, kept].find((el) => !el.checkValidity());
      if (bad) { err.textContent = `Podaj limit od 0,1 do ${fmtNum(s.max_limit_mb / 1024)} GB.`; bad.focus(); return; }
      err.textContent = '';
      const payload = { limit_mb: toMb(limit), kept_limit_mb: toMb(kept) };
      if (picked) payload.location = location;
      save.disabled = true;
      try {
        draw(await api.savePitchSettings(payload));
        document.dispatchEvent(new CustomEvent('melodex:room')); // karta „Przygotowywanie na zapas” liczy z tego limitu
        toast('Zapisano ustawienia plików tonacji', { type: 'ok' });
      } catch (ex) {
        if (ex.status === 401) onUnauthorized(); else err.textContent = ex.message;
      } finally { save.disabled = false; }
    });
    drawStatus(s);
    body.replaceChildren(status, warning, form);
  }

  api.pitchSettings().then((s) => { if (!signal.aborted) draw(s); }, (e) => {
    if (signal.aborted) return;
    if (e.status === 401) onUnauthorized(); else body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
  });
  return root;
}

const tile = (label, value) => h('div.scan-stat', h('b', { text: value }), h('span', { text: label }));
