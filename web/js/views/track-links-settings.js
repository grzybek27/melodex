// Ustawienia → Dla klientów → „Linki do pełnych utworów” (docs/API.md, /api/settings/track-links).
import { api } from '../api.js';
import { h, fmtNum } from '../util.js';
import { spinner } from '../components/ui.js';
import { toast, toastError } from '../components/toast.js';
import { linkRow } from '../components/track-link.js';

const PAGE = 10;

export function trackLinksSettings(signal, onUnauthorized) {
  const failed = (e, msg) => { if (signal.aborted || e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  let items = [], shown = PAGE;
  const on = h('input', { type: 'checkbox', testid: 'track-links-on', disabled: true });
  const body = h('div', { testid: 'track-links-list', tabindex: '-1', role: 'group', 'aria-label': 'Linki do pełnych utworów' }, spinner('Wczytywanie…'));
  const show = (r) => { on.checked = r.on; on.disabled = false; items = r.items; draw(); };
  function draw() {
    const dead = items.filter((x) => x.state !== 'ok').length;
    const clear = h('button.btn.sm', { type: 'button', testid: 'track-links-clear', text: `Usuń niedziałające (${fmtNum(dead)})` });
    clear.addEventListener('click', async () => { clear.disabled = true; try { show(await api.clearTrackLinks()); body.focus({ preventScroll: true }); } catch (e) { clear.disabled = false; failed(e, 'Nie udało się usunąć linków'); } });
    const more = h('button.btn', { type: 'button', testid: 'track-links-more', text: `Pokaż więcej (${fmtNum(items.length - shown)})`, on: { click: () => { const first = shown; shown += 50; draw(); body.querySelectorAll('li')[first]?.querySelector('button').focus(); } } });
    body.replaceChildren(...(items.length ? [
      h('ul.groups-list', items.slice(0, shown).map((x) => linkRow(x, { name: true, failed, onRemoved: () => { items = items.filter((y) => y !== x); draw(); body.focus({ preventScroll: true }); } }))),
      h('div.actions-inline', items.length > shown ? more : null, dead ? clear : null)]
      : [h('p.muted', { testid: 'track-links-empty', text: 'Nie ma jeszcze żadnego linku. Utworzysz go na stronie utworu, przyciskiem „Pełny utwór z linku”.' })]));
  }
  on.addEventListener('change', async () => {
    on.disabled = true;
    try { show(await api.saveTrackLinks(on.checked)); toast('Zapisano', { type: 'ok' }); } catch (e) { on.checked = !on.checked; failed(e, 'Nie udało się zapisać'); } finally { on.disabled = false; on.focus({ preventScroll: true }); }
  });
  api.trackLinks(null, signal).then(show).catch((e) => { failed(e, 'Nie udało się wczytać linków'); if (!signal.aborted) body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message })); });
  return h('section.card-panel', { testid: 'settings-track-links' }, h('h2', { text: 'Linki do pełnych utworów' }),
    h('p.muted', { text: 'Wysyłasz wybranej osobie link, a ona słucha całego utworu bez konta. Każdy link ma termin i może mieć limit odsłuchów.' }),
    h('label.check-row', on, h('span', h('b', { text: 'Pozwól słuchać z linków' }), h('span.muted', { text: 'Po wyłączeniu wszystkie wysłane linki od razu milkną. Po włączeniu te z ważnym terminem działają znowu.' }))), body);
}
