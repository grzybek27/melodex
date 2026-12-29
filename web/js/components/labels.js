// Etykiety utworów: znaczki na stronie utworu i okno, w którym administrator je nadaje jednemu albo wielu naraz.
import { api } from '../api.js';
import { h, nTracks, trackLabel, plural } from '../util.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { toast, toastError } from './toast.js';
import { actionFailed } from './track-actions.js';
import { categoryHref } from './product.js';
import { render } from '../router.js';

export const LABEL_MAX = 40;
export const nLabels = (n) => plural(n, 'etykieta', 'etykiety', 'etykiet');
let offer = null; // powiadomienie z „Cofnij”; po następnej zmianie jest nieaktualne

/** Znaczki z linkami do wszystkich utworów z daną etykietą; null, gdy utwór żadnej nie ma. */
export const labelLinks = (t) => (t.labels?.length ? h('ul.ph-labels', { 'aria-label': 'Etykiety', testid: 'track-labels' },
  t.labels.map((l) => h('li', h('a.chip', { href: categoryHref(`label:${l.id}`), testid: 'track-label' }, icon('tag'), h('span', { text: l.name }))))) : null);

export function labelsButton(t) {
  const b = h('button.btn.edit-open', { type: 'button', testid: 'labels-open', 'aria-haspopup': 'dialog', 'aria-label': `Etykiety: ${trackLabel(t)}` }, icon('tag'), 'Etykiety');
  b.addEventListener('click', async () => {
    b.disabled = true;
    await labelsDialog([t], { opener: b, onSaved: () => {}, redraw: async () => { await render(); document.querySelector('[data-testid="labels-open"]')?.focus({ preventScroll: true }); } });
    b.disabled = false;
  });
  return b;
}

/** onSaved() po udanym zapisie, a potem redraw(), które odświeża to, na co patrzy administrator. */
export async function labelsDialog(tracks, { opener, onSaved, redraw }) {
  const ids = [...new Set(tracks.map((t) => t.id))], many = ids.length > 1;
  let info;
  try { info = await api.labelsOf(ids); } catch (e) { actionFailed(e, 'Nie udało się wczytać etykiet'); return; }
  opener.disabled = false;
  opener.focus({ preventScroll: true }); // wyłączony przycisk stracił fokus, a po zamknięciu okna ma tu wrócić

  const rows = [];
  const list = h('div.label-picks', { testid: 'labels-picks' });
  const empty = h('p.muted', { testid: 'labels-none', text: 'Nie ma jeszcze żadnej etykiety. Dodaj pierwszą poniżej.' });
  /** Kreska („część”) zostaje, dopóki nikt jej nie kliknie: takiej etykiety zapis nie rusza. */
  function add({ id, name, used }, on = used === info.total) {
    const box = h('input', { type: 'checkbox', testid: 'labels-pick', checked: on });
    const some = used > 0 && used < info.total && !on;
    box.indeterminate = some;
    const note = many && some ? h('span.muted', { text: ` ma ${used} z ${info.total}` }) : null;
    if (note) box.addEventListener('change', () => note.remove(), { once: true });
    rows.push({ id, name, box, used });
    list.append(h('label.check-line', box, h('span', h('span', { text: name }), note)));
    empty.hidden = true;
    return box;
  }
  info.items.forEach((x) => add(x));

  const input = h('input.field', { id: 'labels-new', testid: 'labels-new', maxlength: String(LABEL_MAX), autocomplete: 'off', 'aria-describedby': 'labels-error' });
  const err = h('p.field-error', { id: 'labels-error', role: 'alert', testid: 'labels-error' });
  const make = h('button.btn', { type: 'button', testid: 'labels-make' }, icon('plus'), 'Dodaj');
  /** Zwraca, czy można iść dalej. Etykieta o tej nazwie, która już jest, zostaje zaznaczona. */
  async function create() {
    const name = input.value.trim();
    err.textContent = '';
    if (!name) { err.textContent = 'Wpisz nazwę etykiety.'; input.focus(); return false; }
    const same = rows.find((r) => r.name.localeCompare(name, 'pl', { sensitivity: 'base' }) === 0);
    if (same) { same.box.checked = true; same.box.indeterminate = false; same.box.dispatchEvent(new Event('change')); input.value = ''; same.box.focus(); return true; }
    make.disabled = true;
    try {
      const { id, items } = await api.addLabel(name);
      api.invalidate();
      add({ id, name: items.find((x) => x.id === id).name, used: 0 }, true).scrollIntoView({ block: 'nearest' });
      input.value = '';
      input.focus();
      return true;
    } catch (e) { if (e.status === 401) { m.close(); actionFailed(e); } else err.textContent = e.message; return false; } finally { make.disabled = false; }
  }
  make.addEventListener('click', create);
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); create(); } });

  const save = h('button.btn.primary', { type: 'button', testid: 'labels-save' }, icon('check'), 'Zapisz');
  save.addEventListener('click', async () => {
    if (input.value.trim() && !await create()) return; // wpisana, ale jeszcze niedodana nazwa też ma się zapisać
    const changes = rows.filter((r) => !r.box.indeterminate && (r.box.checked ? r.used < info.total : r.used > 0)).map((r) => ({ label_id: r.id, add: r.box.checked ? ids : [], remove: r.box.checked ? [] : ids }));
    if (!changes.length) { m.close(); toast('Nic się nie zmieniło'); return; }
    save.disabled = true;
    try {
      const done = await api.setLabels(changes);
      m.close();
      onSaved();
      await changed(redraw);
      told(done.changes, redraw);
    } catch (e) { if (e.status === 401) { m.close(); actionFailed(e); } else err.textContent = e.message; } finally { save.disabled = false; }
  });

  const m = openModal({ title: 'Etykiety', testid: 'labels-dialog', body: [
    h('p.muted', { text: `${many ? `Zaznaczone: ${nTracks(ids.length)}.` : `${trackLabel(tracks[0])}.`} Zaznacz etykiety, które ${many ? 'mają mieć te utwory' : 'ma mieć ten utwór'}.` }),
    empty, list, h('div.label-new', h('div.form-field', h('label.label', { for: 'labels-new', text: 'Nowa etykieta' }), input), make), err],
  footer: [h('button.btn.ghost', { type: 'button', testid: 'labels-cancel', text: 'Anuluj', on: { click: () => m.close() } }), save] });
  (rows[0]?.box || input).focus();
}

async function changed(redraw) {
  api.invalidate();
  try { await redraw(); } catch (e) { toastError(e); }
}
function told(changes, redraw) {
  offer?.close();
  offer = null;
  if (!changes.length) { toast('Nic się nie zmieniło'); return; }
  const n = new Set(changes.flatMap((c) => [...c.add, ...c.remove])).size;
  const back = changes.map((c) => ({ label_id: c.label_id, add: c.remove, remove: c.add }));
  offer = toast(`Zapisano etykiety: ${nTracks(n)}`, { type: 'ok', timeout: 10000, action: { label: 'Cofnij', run: async () => {
    try { await api.setLabels(back); } catch (e) { actionFailed(e, 'Nie udało się cofnąć'); return; }
    await changed(redraw);
    toast('Przywrócono poprzednie etykiety', { type: 'ok' });
  } } });
}
