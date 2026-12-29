// Ustawienia → Biblioteka: własne etykiety sklepu, ich nazwy i kolejność kafelków.
import { api } from '../api.js';
import { h, nTracks } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { confirmDialog } from '../components/lists.js';
import { reorderable } from '../components/reorder.js';
import { categoryHref } from '../components/product.js';
import { field } from '../components/form.js';
import { LABEL_MAX } from '../components/labels.js';

export function labelsSettings(signal, onUnauthorized) {
  const failed = (e, msg) => { if (signal.aborted || e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  const input = h('input.field', { id: 'label-name', testid: 'label-name', maxlength: String(LABEL_MAX), autocomplete: 'off', 'aria-describedby': 'label-error' });
  const error = h('p.field-error', { id: 'label-error', role: 'alert', testid: 'label-error' });
  const save = h('button.btn', { type: 'submit', testid: 'label-add' }, icon('plus'), 'Dodaj');
  const form = h('form.artist-merge-form', { testid: 'label-form', novalidate: true }, h('div.form-field', h('label.label', { for: 'label-name', text: 'Nowa etykieta' }), input), save);
  const count = h('p.muted', { role: 'status', testid: 'label-count', tabindex: '-1', text: 'Wczytywanie…' });
  const list = h('ul.edit-list.label-list', { testid: 'label-list' });
  let turn = 0;
  const order = reorderable(list, { onChange: async () => {
    const my = ++turn, ids = [...list.children].map((li) => Number(li.dataset.id));
    try { await api.orderLabels(ids); api.invalidate(); } catch (e) { failed(e, 'Nie udało się zapisać kolejności'); if (my === turn) load(); }
  } });
  signal.addEventListener('abort', order.destroy);

  function draw(items) {
    count.textContent = items.length ? 'Kafelek na stronie głównej ma każda etykieta, która jest nadana choć jednemu utworowi. Kolejność zmienisz uchwytem po lewej.' : 'Nie ma jeszcze żadnej etykiety.';
    list.replaceChildren(...items.map((x) => {
      const rename = h('button.btn', { type: 'button', testid: 'label-rename', 'aria-label': `Zmień nazwę: ${x.name}` }, icon('edit'), 'Zmień nazwę');
      const remove = h('button.btn', { type: 'button', testid: 'label-remove', 'aria-label': `Usuń etykietę: ${x.name}` }, icon('trash'), 'Usuń');
      rename.addEventListener('click', () => {
        const f = field('label-new-name', 'Nazwa', { value: x.name, maxlength: LABEL_MAX, autocomplete: 'off' });
        f.input.autofocus = true;
        confirmDialog({ title: 'Zmienić nazwę etykiety?', text: 'Nowa nazwa pokaże się wszędzie. Zapisane linki dalej działają.', label: 'Zapisz', fields: [f.el], run: async () => {
          try { changed(await api.renameLabel(x.id, f.value)); } catch (e) { if (e.status !== 401) throw e; onUnauthorized(); return; }
          focusOn(x.id, 'label-rename');
        } });
      });
      remove.addEventListener('click', () => confirmDialog({ title: 'Usunąć etykietę?', label: 'Usuń',
        text: x.track_count ? `„${x.name}” zniknie ze sklepu i z utworów (${nTracks(x.track_count)}). Same utwory zostaną.` : `„${x.name}” nie jest nadana żadnemu utworowi.`,
        run: async () => {
          try { await api.removeLabel(x.id); } catch (e) { if (e.status === 401) { onUnauthorized(); return; } if (e.status !== 404) throw e; }
          api.invalidate();
          await load();
          toast(`Usunięto etykietę „${x.name}”`, { type: 'ok' });
          setTimeout(() => count.focus());
        } }));
      const li = h('li', { testid: 'label-row', dataset: { id: String(x.id) } });
      li.append(order.handle(li, x.name), h('div.t-text', x.track_count ? h('a.t-title', { href: categoryHref(`label:${x.id}`), text: x.name }) : h('div.t-title', { text: x.name }), h('div.t-sub', { text: nTracks(x.track_count) })), rename, remove);
      return li;
    }));
  }
  const focusOn = (id, what) => setTimeout(() => list.querySelector(`[data-id="${id}"] [data-testid="${what}"]`)?.focus());
  function changed(r) { api.invalidate(); if (!signal.aborted) draw(r.items); }
  async function load() {
    try { const r = await api.labels(signal); if (!signal.aborted) draw(r.items); } catch (e) { if (!signal.aborted) count.textContent = 'Nie udało się wczytać etykiet.'; failed(e, 'Nie udało się wczytać etykiet'); }
  }

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    error.textContent = input.value.trim() ? '' : 'Wpisz nazwę etykiety.';
    if (error.textContent) { input.focus(); return; }
    save.disabled = true;
    try {
      changed(await api.addLabel(input.value));
      input.value = '';
    } catch (x) { if (x.status === 422) error.textContent = x.message; else failed(x, 'Nie udało się dodać etykiety'); } finally { save.disabled = false; input.focus(); }
  });

  load();
  return h('section.card-panel', { testid: 'settings-labels' }, h('h2', { text: 'Etykiety' }),
    h('p.muted', { text: 'Własne oznaczenia, np. „wesele” albo „kolęda”: kafelek na stronie głównej, filtr w wyszukiwarce i znaczek na stronie utworu. Nadasz je przyciskiem „Etykiety” na stronie utworu, a wielu utworom naraz po kliknięciu „Zaznacz” na liście. Klientom możesz je wyłączyć w Funkcjach.' }),
    form, error, count, list, order.live);
}
