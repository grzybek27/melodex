// Ustawienia → Wygląd sklepu → „Układ strony utworu”: kolejność sekcji dla wszystkich (docs/API.md, /api/settings/track-page).
import { api } from '../api.js';
import { h } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toast } from '../components/toast.js';
import { bindForm } from '../components/form.js';
import { reorderable } from '../components/reorder.js';
import { TRACK_SECTIONS, trackOrder } from '../track-page.js';

export function trackPageSettings(signal, onUnauthorized) {
  const body = h('div', spinner('Wczytywanie…'));
  const list = h('ul.home-order', { testid: 'track-order' });
  const unsaved = h('p.hint', { role: 'status', testid: 'track-order-unsaved' });
  let saved = [], standard = [];
  const now = () => [...list.children].map((li) => li.dataset.id);
  const show = () => {
    const ids = now().join();
    unsaved.textContent = ids === saved.join() ? '' : 'Masz niezapisane zmiany.';
    reset.disabled = ids === standard.join();
  };
  const order = reorderable(list, { onChange: show });
  signal.addEventListener('abort', () => order.destroy());
  const rows = Object.fromEntries(Object.entries(TRACK_SECTIONS).map(([id, [name, text]]) => {
    const li = h('li', { dataset: { id }, testid: `track-row-${id}` });
    li.append(order.handle(li, name), h('div.row-name', h('b', { text: name }), h('span.muted', { text })));
    return [id, li];
  }));
  const arrange = (ids) => { list.replaceChildren(...ids.map((id) => rows[id])); show(); };

  const save = h('button.btn.primary', { type: 'submit', testid: 'track-order-save' }, icon('check'), 'Zapisz kolejność');
  const reset = h('button.btn.ghost', { type: 'button', testid: 'track-order-reset', text: 'Domyślna kolejność', on: { click: () => { arrange(standard); save.focus({ preventScroll: true }); } } });
  const form = h('form', { testid: 'track-order-form', novalidate: true }, list, order.live, unsaved, h('div.actions-inline', save, reset));
  const accept = (s) => { saved = trackOrder(s.sections); standard = trackOrder(s.default); };
  bindForm(form, save, {
    send: async () => {
      accept(await api.saveTrackPage(now()));
      toast('Zapisano kolejność na stronie utworu', { type: 'ok' });
      if (signal.aborted) return;
      arrange(saved);
      save.disabled = false; // nieaktywny przycisk nie przyjmie fokusu
      save.focus({ preventScroll: true });
    },
    onError: (e) => { if (e.status === 401) onUnauthorized(); return null; },
  });
  api.trackPage(signal).then((s) => { accept(s); arrange(saved); body.replaceChildren(form); }).catch((e) => {
    if (signal.aborted) return;
    if (e.status === 401) onUnauthorized();
    body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
  });
  return h('section.card-panel', { testid: 'settings-track-page' }, h('h2', { text: 'Układ strony utworu' }),
    h('p.muted', { text: 'Przeciągnij sekcje w kolejności, w jakiej mają stać na stronie utworu. Okładka, tytuł i przyciski zawsze są na górze. Każdy widzi tylko te sekcje, do których ma dostęp.' }), body);
}
