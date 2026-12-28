// Ustawienia → Biblioteka: ukryte utwory, zaplanowane premiery i to, czy nowe pliki czekają na decyzję administratora.
import { api } from '../api.js';
import { h, fmtNum, nTracks, trackLabel } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { trackCover } from '../components/cover.js';
import { productHref } from '../components/product.js';
import { selectable, selectButton } from '../components/select.js';
import { hiddenBadge, visibilityDialog } from '../components/visibility.js';
import { UNDO_MS } from '../components/list-tools.js';
import { session } from '../session.js';

const PAGE = 20, MOST = 100; // MOST: tyle najwyżej oddaje serwer za jednym razem

export function visibilitySettings(signal, onUnauthorized) {
  const auto = h('input', { type: 'checkbox', testid: 'visibility-new', disabled: true });
  const count = h('p.muted', { testid: 'visibility-count', role: 'status', tabindex: '-1', text: 'Wczytywanie…' });
  const list = h('ul.edit-list', { testid: 'visibility-list' });
  const more = h('button.btn', { type: 'button', testid: 'visibility-more', text: 'Pokaż więcej', hidden: true });
  const pick = selectButton(all, { redraw: reload });
  const shown = new Set();
  let total = 0;
  const failed = (e, msg) => { if (signal.aborted) return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };

  /** Wszystkie ukryte, także te jeszcze niewczytane. */
  async function all(max) {
    const out = [];
    for (let left = 1; left && out.length < max;) {
      const r = await api.hiddenTracks({ limit: MOST, offset: out.length }, signal);
      out.push(...r.items);
      left = r.items.length && r.total - out.length;
    }
    return out.slice(0, max);
  }

  function row(t) {
    const { premiere, waiting } = t.hidden;
    const change = h('button.btn', { type: 'button', testid: 'visibility-change', 'aria-label': `Zmień widoczność: ${trackLabel(t)}`, text: 'Zmień', on: { click: () => visibilityDialog([t], { redraw: reload }) } });
    const show = h('button.btn', { type: 'button', testid: 'visibility-show', 'aria-label': `Pokaż teraz: ${trackLabel(t)}` }, icon('eye'), 'Pokaż teraz');
    const li = h('li.track-row', { testid: 'track-row', dataset: { trackId: String(t.id) } }, h('span.row-cover', trackCover(t, 64)),
      h('div.t-text', h('a.t-title', { href: productHref(t), text: t.title }), h('div.t-sub', hiddenBadge(t), `${t.artist}${waiting ? ' · nowy plik, czeka na Twoją decyzję' : ''}`)),
      h('div.actions-inline', change, show));
    show.addEventListener('click', async () => {
      show.disabled = true;
      const place = [...list.children].indexOf(li);
      try { await api.setVisibility({ ids: [t.id], state: 'visible' }); } catch (e) { show.disabled = false; failed(e, 'Nie udało się pokazać utworu'); return; }
      const back = async () => {
        try { await api.setVisibility({ ids: [t.id], ...(premiere ? { state: 'premiere', at: premiere } : { state: 'hidden' }) }); await reload(); } catch (e) { failed(e, 'Nie udało się ukryć utworu'); }
      };
      toast(`Widoczny dla wszystkich: ${trackLabel(t)}`, { type: 'ok', timeout: UNDO_MS, action: { label: 'Cofnij', run: back } });
      await reload();
      (list.children[Math.min(place, list.children.length - 1)]?.querySelector('[data-testid="visibility-show"]') || count).focus();
    });
    return selectable(li, t);
  }

  async function load(offset, limit = PAGE) {
    const r = await api.hiddenTracks({ limit, offset }, signal);
    if (signal.aborted) return;
    if (!offset) { shown.clear(); list.replaceChildren(); auto.checked = r.hide_new; auto.disabled = false; }
    total = r.total;
    const fresh = r.items.filter((t) => !shown.has(t.id));
    fresh.forEach((t) => shown.add(t.id));
    list.append(...fresh.map(row));
    count.textContent = total ? `Ukryte: ${nTracks(total)}${r.planned ? `, w tym z datą premiery: ${fmtNum(r.planned)}` : ''}.` : 'Żaden utwór nie jest ukryty.';
    more.hidden = !r.items.length || shown.size >= total;
    if (pick) pick.hidden = total < 2;
  }
  /** Po zmianie: tyle wierszy, ile było widać, w nowej kolejności. */
  async function reload() {
    api.invalidate();
    session.refreshLibrary().catch(() => {});
    try { await load(0, Math.min(MOST, Math.max(PAGE, shown.size))); } catch (e) { failed(e, 'Nie udało się wczytać ukrytych utworów'); }
  }

  more.addEventListener('click', async () => {
    more.disabled = true;
    try { await load(shown.size); } catch (e) { failed(e, 'Nie udało się wczytać utworów'); } finally { more.disabled = false; }
  });
  auto.addEventListener('change', async () => {
    auto.disabled = true;
    try { await api.saveVisibility({ hide_new: auto.checked }); toast(auto.checked ? 'Nowe pliki będą czekać ukryte' : 'Nowe pliki będą widoczne od razu', { type: 'ok' }); } catch (e) { auto.checked = !auto.checked; failed(e, 'Nie udało się zapisać'); } finally { auto.disabled = false; }
  });
  load(0).catch((e) => {
    if (signal.aborted) return;
    if (e.status === 401) onUnauthorized(); else count.replaceWith(h('p.field-error', { role: 'alert', text: e.message }));
  });

  return h('section.card-panel', { testid: 'settings-visibility' }, h('h2', { text: 'Ukryte i premiery' }),
    h('p.muted', { text: 'Ukryty utwór widzi tylko administrator. Premiera sama pojawia się w katalogu o wybranej porze. Utwór albo album ukryjesz przyciskiem „Widoczność” na jego stronie, a wiele naraz po kliknięciu „Zaznacz” na liście.' }),
    h('label.check-row', auto, h('span', h('b', { text: 'Nowe pliki dodawaj jako ukryte' }), h('span.muted', { text: 'Po skanowaniu nowe utwory zobaczysz tylko Ty. Na Pulpicie pojawi się przypomnienie, że czekają na Twoją decyzję.' }))),
    h('div.hidden-head', count, pick), list, more);
}
