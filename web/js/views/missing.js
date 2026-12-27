// Ustawienia → Statystyki → „Czego szukają klienci”: wyszukiwania, które nic nie znalazły (docs/API.md, /api/settings/missing).
import { api } from '../api.js';
import { h, fmtNum, nTracks, plural, store } from '../util.js';
import { spinner } from '../components/ui.js';
import { confirmDialog } from '../components/lists.js';
import { dayName } from '../components/access-fields.js';
import { requestDialog, splitPhrase } from '../components/request-track.js';
import { toast, toastError } from '../components/toast.js';
import { session } from '../session.js';
import { segmented } from './me-history.js';

const PERIODS = [['7', '7 dni'], ['30', '30 dni'], ['90', '90 dni'], ['365', 'Rok']], PAGE = 25;

/** Karta; dane pobiera dopiero, gdy ktoś do niej dojdzie, bo serwer sprawdza każdą frazę w wyszukiwarce. */
export function missingCard(signal, onUnauthorized) {
  let period = store.get('missing.period', '30'), items = [], seq = 0;
  if (!PERIODS.some(([p]) => p === period)) period = '30';
  const failed = (e, prefix) => { if (e.name === 'AbortError' || signal.aborted) return; if (e.status === 401) onUnauthorized(); else toastError(e, prefix); };

  const enabled = h('input', { type: 'checkbox', testid: 'missing-enabled', disabled: true });
  enabled.addEventListener('change', async () => {
    enabled.disabled = true;
    try { await api.saveMissing(enabled.checked); toast(enabled.checked ? 'Zbieranie włączone' : 'Zbieranie wyłączone', { type: 'ok' }); } catch (e) { enabled.checked = !enabled.checked; failed(e, 'Nie udało się zapisać'); } finally { enabled.disabled = false; }
  });
  const list = h('ul.groups-list.missing-list', { testid: 'missing-list', tabindex: '-1', 'aria-label': 'Wyszukiwania bez wyników' });
  const info = h('p.muted', { role: 'status', testid: 'missing-count' }), wait = spinner('Wczytywanie…');
  const more = h('button.btn', { type: 'button', testid: 'missing-more', text: 'Pokaż więcej', hidden: true, on: { click: () => load(true) } });
  const clear = h('button.btn', { type: 'button', testid: 'missing-clear', text: 'Usuń wszystkie', hidden: true });
  clear.addEventListener('click', () => confirmDialog({ title: 'Usunąć wszystkie wyszukiwania?', text: 'Znikną frazy z całego czasu, nie tylko z wybranego okresu. Tego nie da się cofnąć.', label: 'Usuń wszystkie',
    run: async () => { await api.deleteAllMissing(); toast('Usunięto wszystkie wyszukiwania', { type: 'ok' }); await load(); } }));

  function row(x) {
    const remove = h('button.btn.sm.ghost', { type: 'button', testid: 'missing-delete', text: 'Usuń', 'aria-label': `Usuń: ${x.phrase}` });
    remove.addEventListener('click', async () => {
      remove.disabled = true;
      const at = items.indexOf(x);
      try { await api.deleteMissing(x.phrase); await load(); (list.children[Math.min(at, list.children.length - 1)]?.querySelector('[data-testid="missing-delete"]') || list).focus(); } catch (e) { remove.disabled = false; failed(e, 'Nie udało się usunąć'); }
    });
    return h('li', { testid: 'missing-row' },
      h('div.t-text', h('span.t-title', { text: x.phrase }), h('div.t-sub', { text: `${plural(x.count, 'raz', 'razy', 'razy')}, ostatnio ${dayName(x.last)}` }),
        x.found ? h('div.t-sub.missing-now', { testid: 'missing-found', text: `Teraz ta fraza znajduje ${nTracks(x.found)}` }) : null),
      h('div.actions-inline',
        x.found ? h('a.btn.sm', { href: `#/?${new URLSearchParams({ q: x.phrase })}`, testid: 'missing-open', text: 'Zobacz wyniki', 'aria-label': `Zobacz wyniki: ${x.phrase}` })
          : session.features.has('requests') ? h('button.btn.sm', { type: 'button', testid: 'missing-request', text: 'Dodaj do zgłoszeń', 'aria-label': `Dodaj do zgłoszeń: ${x.phrase}`, on: { click: () => requestDialog(splitPhrase(x.phrase), { onSent: () => {} }) } }) : null,
        remove));
  }
  async function load(older = false) {
    const my = ++seq;
    try {
      const r = await api.missing({ period, limit: older ? PAGE : Math.min(100, Math.max(PAGE, items.length)), offset: older ? items.length : 0 }, signal);
      if (my !== seq || signal.aborted) return;
      const first = items.length;
      items = older ? [...items, ...r.items.filter((x) => !items.some((y) => y.phrase === x.phrase))] : r.items;
      enabled.checked = r.enabled; enabled.disabled = false;
      wait.remove();
      info.textContent = r.total ? `Różnych fraz: ${fmtNum(r.total)}` : 'W tym okresie każde wyszukiwanie coś znalazło albo nikt nie szukał.';
      list.replaceChildren(...items.map(row));
      more.hidden = items.length >= r.total;
      clear.hidden = !r.total;
      if (older) list.children[first]?.querySelector('a, button')?.focus();
    } catch (e) {
      if (my !== seq || signal.aborted || e.name === 'AbortError') return;
      wait.remove();
      if (e.status === 401) onUnauthorized(); else info.textContent = e.message;
    }
  }

  const el = h('section.card-panel', { testid: 'settings-missing' },
    h('div.trends-head', h('h2', { text: 'Czego szukają klienci' }), segmented('Okres', PERIODS, period, (p) => { period = p; store.set('missing.period', p); items = []; load(); }, 'missing-period')),
    h('p.muted', { text: 'Wyszukiwania, które nic nie znalazły, czyli utwory, których może brakować w sklepie.' }),
    h('label.check-row', enabled, h('span', h('b', { text: 'Zbieraj wyszukiwania bez wyników' }),
      h('span.muted', { text: 'Zapisuje się tylko fraza, dzień i liczba. Nigdy nie wiadomo, kto szukał: nie ma tu konta, adresu ani urządzenia. Twoje wyszukiwania się nie liczą, a adresy e-mail i numery telefonów są pomijane. Wpisy znikają po roku.' }))),
    wait, info, list, h('div.set-actions', more, clear));
  const seen = new IntersectionObserver((entries) => { if (entries.some((e) => e.isIntersecting)) { seen.disconnect(); load(); } }, { rootMargin: '300px' });
  seen.observe(el);
  signal.addEventListener('abort', () => seen.disconnect(), { once: true });
  return el;
}
