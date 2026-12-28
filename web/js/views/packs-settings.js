// Ustawienia → Wygląd sklepu → „Paczki”: lista paczek, ich kolejność i włącznik. Utwory układa się na stronie paczki.
import { api } from '../api.js';
import { h, nTracks } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toast, toastError } from '../components/toast.js';
import { reorderable } from '../components/reorder.js';
import { packCover, packDialog, packHref } from '../components/packs.js';
import { navigate } from '../router.js';
import { loadHome } from '../home.js';

export function packsSettings(signal, onUnauthorized) {
  const body = h('div', spinner('Wczytywanie…'));
  const on = h('input', { type: 'checkbox', testid: 'packs-on', disabled: true });
  let order = null, turn = 0;
  signal.addEventListener('abort', () => order?.destroy());
  const failed = (e, msg) => { if (e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  const refreshHome = () => loadHome(true).catch(() => {});

  on.addEventListener('change', async () => {
    on.disabled = true;
    try { await api.savePacks(on.checked); refreshHome(); toast(on.checked ? 'Paczki są włączone' : 'Paczki są wyłączone, ich zawartość czeka', { type: 'ok' }); } catch (e) { on.checked = !on.checked; failed(e, 'Nie udało się zapisać'); } finally { on.disabled = false; on.focus({ preventScroll: true }); }
  });

  function draw({ items }) {
    order?.destroy();
    const list = h('ul.home-order', { testid: 'packs-list' });
    order = reorderable(list, { onChange: async () => {
      const mine = ++turn;
      try { await api.orderPacks([...list.children].map((li) => Number(li.dataset.id))); refreshHome(); } catch (e) {
        failed(e, 'Nie udało się zapisać kolejności');
        if (mine === turn && !signal.aborted) load();
      }
    } });
    list.append(...items.map((p) => {
      const li = h('li', { dataset: { id: String(p.id) }, testid: 'pack-row' });
      const about = [nTracks(p.track_count), p.missing && `bez pliku: ${p.missing}`, p.hidden && `ukryte: ${p.hidden}`, p.visible && p.hidden === p.track_count && 'klienci jej teraz nie widzą'].filter(Boolean).join(' · ');
      li.append(order.handle(li, p.name), h('span.row-pic', packCover(p, 64)), h('div.row-name', h('a', { href: packHref(p), testid: 'pack-open', text: p.name }), h('span.muted', { text: about })),
        p.visible ? '' : h('span.badge.warn', { text: 'Szkic' }));
      return li;
    }));
    body.replaceChildren(...[items.length ? [list, order.live] : h('p.muted', { testid: 'packs-empty', text: 'Nie masz jeszcze żadnej paczki. Utworzysz ją tutaj albo z utworów zaznaczonych w sklepie.' }),
      h('div.actions-inline', h('button.btn', { type: 'button', testid: 'packs-new', on: { click: () => packDialog({ onSaved: (p) => navigate(packHref(p)) }) } }, icon('plus'), 'Nowa paczka'))].flat());
  }

  const load = () => api.packSettings(signal).then((s) => { if (signal.aborted) return; on.checked = s.on; on.disabled = false; draw(s); }).catch((e) => {
    if (signal.aborted) return;
    if (e.status === 401) onUnauthorized();
    body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
  });
  load();
  addEventListener('melodex:visibility', load, { signal });
  return h('section.card-panel', { testid: 'settings-packs' }, h('h2', { text: 'Paczki utworów' }), h('p.muted', { text: 'Gotowe zestawy na stronie głównej i pod własnym linkiem. Pobieranie działa jak zwykle: z pełnym dostępem i w ramach limitu.' }),
    h('label.check-row', on, h('span', h('b', { text: 'Paczki w sklepie' }), h('span.muted', { text: 'Po wyłączeniu znikają ze sklepu, a ich zawartość zostaje tutaj.' }))), body);
}
