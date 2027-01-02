// Ustawienia → Biblioteka: czego brakuje w opisach i uzupełnianie po kolei (docs/API.md, /api/settings/gaps).
import { api } from '../api.js';
import { h, fmtNum, nTracks } from '../util.js';
import { toast, toastError } from '../components/toast.js';
import { GAPS, openFiller } from '../components/gap-filler.js';

export function gapsSettings(signal, onUnauthorized) {
  let busy = false, state = null;
  const on = h('input', { type: 'checkbox', testid: 'gaps-on', disabled: true });
  const note = h('p.muted', { testid: 'gaps-note', role: 'status', text: 'Wczytywanie…' });
  const rows = Object.entries(GAPS).map(([kind, k]) => {
    const count = h('b.gaps-n'), skipped = h('span.muted');
    const back = h('button.btn.ghost', { type: 'button', testid: `gaps-unskip-${kind}`, 'aria-label': `${k.name}: pokaż znowu pominięte`, text: 'Pokaż je znowu' });
    const open = h('button.btn', { type: 'button', testid: `gaps-open-${kind}`, 'aria-haspopup': 'dialog', 'aria-label': `${k.name}: uzupełnij po kolei`, text: 'Uzupełnij' });
    open.addEventListener('click', () => guard(async () => {
      const { ids } = await api.gaps(kind);
      if (signal.aborted) return;
      if (!ids.length) { await load(); return; }
      setTimeout(() => { open.focus({ preventScroll: true }); openFiller(kind, ids, { expired: onUnauthorized, after: () => { if (!signal.aborted) load().then(() => (open.disabled ? note : open).focus()).catch((e) => failed(e)); } }); });
    }));
    back.addEventListener('click', () => guard(async () => { await api.unskipGaps(kind); await load(); setTimeout(() => open.focus()); }, 'Nie udało się przywrócić utworów'));
    const left = h('div.gaps-skipped', { testid: `gaps-skipped-${kind}` }, skipped, back);
    return { kind, count, open, back, left, skipped, el: h('li', { testid: `gaps-row-${kind}` }, h('div.t-text', h('span', { text: k.name }), count, left), open) };
  });
  note.tabIndex = -1;
  const list = h('ul.edit-list.gaps-list', { testid: 'gaps-list', hidden: true }, rows.map((r) => r.el));

  const failed = (e, msg = 'Nie udało się wczytać listy braków') => { if (signal.aborted || e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  function lock() {
    on.disabled = busy || !state;
    rows.forEach((r) => { r.open.disabled = busy || !state?.counts?.[r.kind]; r.back.disabled = busy; });
  }
  async function guard(run, msg) {
    if (busy) return;
    busy = true; lock();
    try { await run(); } catch (e) { failed(e, msg); } finally { busy = false; lock(); }
  }
  function draw(s) {
    state = s;
    on.checked = s.enabled;
    list.hidden = !s.enabled;
    note.hidden = !s.enabled;
    if (s.enabled) {
      const any = Object.values(s.counts).some(Boolean);
      note.textContent = any ? `Sprawdzone: ${nTracks(s.tracks)}.` : 'Niczego nie brakuje.';
      rows.forEach((r) => {
        r.count.textContent = s.counts[r.kind] ? nTracks(s.counts[r.kind]) : 'komplet';
        r.left.hidden = !s.skipped[r.kind];
        r.skipped.textContent = `Zostawione bez uzupełniania: ${fmtNum(s.skipped[r.kind])}`;
      });
    }
    lock();
  }
  const load = async () => { const s = await api.gapCounts(signal); if (!signal.aborted) draw(s); };

  on.addEventListener('change', () => guard(async () => {
    try { draw(await api.switchGaps(on.checked)); } catch (e) { on.checked = !!state?.enabled; throw e; }
    toast('Zapisano', { type: 'ok' });
    setTimeout(() => on.focus({ preventScroll: true }));
  }, 'Nie udało się zapisać'));
  load().catch((e) => failed(e));
  return h('section.card-panel', { testid: 'settings-gaps' }, h('h2', { text: 'Lista braków' }),
    h('p.muted', { text: 'Ile utworów nie ma okładki, albumu, roku, gatunku albo tekstu. „Uzupełnij” pokazuje je po kolei, z podpowiedziami z Twojej biblioteki.' }),
    h('label.check-row', on, h('span', h('b', { text: 'Pokazuj listę braków' }), h('span.muted', { text: 'Widzisz ją tylko Ty. Po wyłączeniu to, co już uzupełnione, zostaje.' }))), note, list);
}
