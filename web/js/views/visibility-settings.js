// Ustawienia → Biblioteka: ukryte utwory, zaplanowane premiery i to, czy nowe pliki czekają na decyzję administratora.
import { api } from '../api.js';
import { h, fmtNum, nTracks, trackLabel } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { trackCover } from '../components/cover.js';
import { productHref } from '../components/product.js';
import { onScanDone } from '../components/scan.js';
import { selectable, selectButton } from '../components/select.js';
import { hiddenBadge, visibilityDialog } from '../components/visibility.js';
import { UNDO_MS } from '../components/list-tools.js';
import { actionFailed } from '../components/track-actions.js';
import { render } from '../router.js';

const PAGE = 20, MOST = 100; // MOST: tyle najwyżej oddaje serwer za jednym razem

export function visibilitySettings(signal, onUnauthorized) {
  const auto = h('input', { type: 'checkbox', testid: 'visibility-new', disabled: true });
  const count = h('p.muted', { testid: 'visibility-count', role: 'status', tabindex: '-1', text: 'Wczytywanie…' });
  const list = h('ul.edit-list', { testid: 'visibility-list' });
  const more = h('button.btn', { type: 'button', testid: 'visibility-more', text: 'Pokaż więcej', hidden: true });
  const pick = selectButton(all, { redraw });
  const shown = new Set();
  let total = 0, saves = 0; // saves: odpowiedź na pytanie sprzed zapisu cofnęłaby włącznik
  const failed = (e, msg) => { if (e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };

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
    const change = h('button.btn', { type: 'button', testid: 'visibility-change', 'aria-label': `Zmień widoczność: ${trackLabel(t)}`, text: 'Zmień', on: { click: () => visibilityDialog([t], { redraw }) } });
    const show = h('button.btn', { type: 'button', testid: 'visibility-show', 'aria-label': `Pokaż teraz: ${trackLabel(t)}` }, icon('eye'), 'Pokaż teraz');
    const li = h('li.track-row', { testid: 'track-row', dataset: { trackId: String(t.id) } }, h('span.row-cover', trackCover(t, 64)),
      h('div.t-text', h('a.t-title', { href: productHref(t), text: t.title }), h('div.t-sub', hiddenBadge(t), `${t.artist}${waiting ? ' · nowy plik, czeka na decyzję' : ''}`)),
      h('div.actions-inline', change, show));
    show.addEventListener('click', async () => {
      show.disabled = true;
      const place = [...list.children].indexOf(li);
      try { await api.setVisibility({ ids: [t.id], state: 'visible' }); } catch (e) { show.disabled = false; failed(e, 'Nie udało się pokazać utworu'); return; }
      toast(`Widoczny dla wszystkich: ${trackLabel(t)}`, { type: 'ok', timeout: UNDO_MS, action: { label: 'Cofnij', run: back } });
      await redraw();
      (list.children[Math.min(place, list.children.length - 1)]?.querySelector('[data-testid="visibility-show"]') || count).focus();
    });
    async function back() {
      try { await api.setVisibility({ ids: [t.id], ...(premiere ? { state: 'premiere', at: premiere } : { state: 'hidden' }) }); } catch (e) { actionFailed(e, 'Nie udało się ukryć utworu'); return; }
      toast(`${premiere ? 'Premiera znów zaplanowana' : 'Znów ukryty'}: ${trackLabel(t)}`, { type: 'ok' });
      await redraw();
    }
    return selectable(li, t);
  }

  async function load(offset, limit = PAGE) {
    const before = saves, r = await api.hiddenTracks({ limit, offset }, signal);
    if (signal.aborted) return;
    if (!offset) { shown.clear(); list.replaceChildren(); }
    if (before === saves && !(saves % 2)) { auto.checked = r.hide_new; auto.disabled = false; } // nieparzysta: zapis w toku
    total = r.total;
    const fresh = r.items.filter((t) => !shown.has(t.id));
    fresh.forEach((t) => shown.add(t.id));
    list.append(...fresh.map(row));
    count.className = 'muted';
    count.textContent = total ? `Ukryte: ${nTracks(total)}${r.planned ? `, w tym z datą premiery: ${fmtNum(r.planned)}` : ''}.` : 'Żaden utwór nie jest ukryty.';
    more.hidden = !r.items.length || shown.size >= total;
    if (pick) pick.hidden = total < 2;
  }
  /** Tyle wierszy, ile było widać, w nowej kolejności. Fokus zostaje na tym samym przycisku, a gdy go już nie ma, przechodzi na liczbę ukrytych. */
  async function reload() {
    const at = document.activeElement, li = list.contains(at) && at.closest('li'), nth = li ? [...li.querySelectorAll('a, button')].indexOf(at) : -1;
    try { await load(0, Math.min(MOST, Math.max(PAGE, shown.size))); } catch (e) {
      if (e.name === 'AbortError' || e.status === 401 || !auto.disabled) { failed(e, 'Nie udało się wczytać ukrytych utworów'); return; }
      count.className = 'field-error'; // nic się jeszcze nie wczytało, więc powód zostaje na karcie
      count.textContent = e.message;
      return;
    }
    if (li && document.activeElement === document.body) (list.querySelector(`[data-track-id="${li.dataset.trackId}"]`)?.querySelectorAll('a, button')[nth] || count).focus({ preventScroll: true });
    if (at === pick && pick.hidden) count.focus({ preventScroll: true });
  }
  /** Po zmianie. Tylko ta karta, bo w Ustawieniach mogą czekać niezapisane pola, a po wyjściu z nich strona, na którą patrzy administrator. */
  async function redraw() {
    api.invalidate();
    window.dispatchEvent(new Event('melodex:visibility')); // znaki i liczby na innych kartach: wgrane, zgłoszenia, paczki
    if (card.isConnected) await reload(); else await render();
  }

  more.addEventListener('click', async () => {
    more.disabled = true;
    try { await load(shown.size); } catch (e) { failed(e, 'Nie udało się wczytać utworów'); } finally { more.disabled = false; }
  });
  auto.addEventListener('change', async () => {
    saves++;
    auto.disabled = true;
    try { await api.saveVisibility({ hide_new: auto.checked }); toast(auto.checked ? 'Nowe pliki będą czekać ukryte' : 'Nowe pliki będą widoczne od razu', { type: 'ok' }); } catch (e) { auto.checked = !auto.checked; failed(e, 'Nie udało się zapisać'); } finally { saves++; auto.disabled = false; auto.focus({ preventScroll: true }); }
  });

  const card = h('section.card-panel', { testid: 'settings-visibility' }, h('h2', { text: 'Ukryte i premiery' }),
    h('p.muted', { text: 'Ukryty utwór widzi tylko administrator. Premiera sama pojawia się w katalogu o wybranej porze. Utwór albo album ukryjesz przyciskiem „Widoczność” na jego stronie, a wiele naraz po kliknięciu „Zaznacz” na liście.' }),
    h('label.check-row', auto, h('span', h('b', { text: 'Nowe pliki dodawaj jako ukryte' }), h('span.muted', { text: 'Utwory znalezione przy skanowaniu i wgrane przez stronę zobaczy tylko administrator. Na Pulpicie pojawi się przypomnienie, że czekają na decyzję.' }))),
    h('div.hidden-head', count, pick), list, more);
  // Karta powstaje raz, a skanowanie i premiery dzieją się same, więc lista wczytuje się za każdym razem, gdy ktoś na nią wraca.
  let visible = false;
  const watch = new ResizeObserver(() => { if ((card.offsetParent !== null) !== visible) { visible = !visible; if (visible) reload(); } });
  watch.observe(card);
  const scanned = onScanDone(() => { if (visible) reload(); });
  addEventListener('melodex:catalogue', () => { if (visible) reload(); }, { signal }); // utwory wgrane albo usunięte przez stronę
  signal.addEventListener('abort', () => { watch.disconnect(); scanned(); });
  return card;
}
