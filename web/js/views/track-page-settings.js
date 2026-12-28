// Ustawienia → Wygląd sklepu → „Układ strony utworu”: kolejność i ukrywanie sekcji dla wszystkich (docs/API.md, /api/settings/track-page).
import { api } from '../api.js';
import { h } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toast } from '../components/toast.js';
import { bindForm } from '../components/form.js';
import { reorderable } from '../components/reorder.js';
import { TRACK_SECTIONS } from '../track-page.js';

const known = (sections) => sections.filter((s) => TRACK_SECTIONS[s.id]);
const sign = (sections) => sections.map((s) => `${s.id}:${s.on}`).join();

export function trackPageSettings(signal, onUnauthorized) {
  const body = h('div', spinner('Wczytywanie…'));
  const list = h('ul.home-order', { testid: 'track-order' });
  const unsaved = h('p.hint', { role: 'status', testid: 'track-order-unsaved' });
  let saved = [], standard = [];
  const draft = () => [...list.children].map((li) => ({ id: li.dataset.id, on: rows[li.dataset.id].box.checked }));
  const show = () => {
    const now = draft();
    for (const s of now) rows[s.id].li.classList.toggle('off', !s.on);
    unsaved.textContent = sign(now) === sign(saved) ? '' : 'Masz niezapisane zmiany.';
    reset.disabled = sign(now) === sign(standard);
  };
  const order = reorderable(list, { onChange: show });
  signal.addEventListener('abort', () => order.destroy());
  const rows = Object.fromEntries(Object.entries(TRACK_SECTIONS).map(([id, [name, text]]) => {
    const li = h('li', { dataset: { id }, testid: `track-row-${id}` });
    const box = h('input', { type: 'checkbox', testid: `track-show-${id}`, on: { change: show } });
    li.append(order.handle(li, name), h('label.check-row', box, h('span', h('b', { text: name }), h('span.muted', { text }))));
    return [id, { li, box }];
  }));
  const arrange = (sections) => {
    for (const s of sections) rows[s.id].box.checked = s.on;
    list.replaceChildren(...sections.map((s) => rows[s.id].li));
    show();
  };

  const save = h('button.btn.primary', { type: 'submit', testid: 'track-order-save' }, icon('check'), 'Zapisz układ');
  const reset = h('button.btn.ghost', { type: 'button', testid: 'track-order-reset', text: 'Domyślny układ', on: { click: () => { arrange(standard); save.focus({ preventScroll: true }); } } });
  const form = h('form', { testid: 'track-order-form', novalidate: true }, list, order.live, unsaved, h('div.actions-inline', save, reset));
  const accept = (s) => { saved = known(s.sections); standard = known(s.default); };
  bindForm(form, save, {
    send: async () => {
      accept(await api.saveTrackPage(draft()));
      toast('Zapisano układ strony utworu', { type: 'ok' });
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
    h('p.muted', { text: 'Przeciągnij sekcje w dowolnej kolejności i odznacz te, których nie chcesz pokazywać. Odznaczonych nie zobaczy nikt, także Ty, ale same funkcje zostają włączone. Okładka, tytuł i przyciski zawsze są na górze.' }), body);
}
