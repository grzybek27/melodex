// Listy utworów: okładka z miniatur, okna tworzenia, edycji, usuwania i dodawania utworów.
import { api } from '../api.js';
import { accounts } from '../accounts-api.js';
import { h, nTracks, trackLabel } from '../util.js';
import { icon } from './icons.js';
import { cover } from './cover.js';
import { openModal } from './modal.js';
import { toast } from './toast.js';
import { field, bindForm, required } from './form.js';
import { actionFailed } from './track-actions.js';
import { session } from '../session.js';
import { canMakeLive, liveDialog } from './live-list.js';

export const listHref = (l) => `#/list/${l.id}`;

/** Cztery okładki w mozaice, przy mniejszej liczbie jedna, a bez żadnej znak z nazwy listy. */
export function listCover(l, size = 300) {
  const one = (id, s) => cover({ url: id ? api.trackCoverUrl(id) : null, size: s, seed: l.name, label: l.name });
  const ids = l.cover_track_ids;
  return ids.length < 4 ? one(ids[0], size) : h('div.mosaic', ids.slice(0, 4).map((id) => one(id, size / 2)));
}

/** Kafel listy; przy cudzej podpisany właścicielem. */
export const listCard = (l, href = listHref(l)) => h('a.card', { href, testid: 'list-card' }, listCover(l), h('div.card-title', { text: l.name }),
  h('div.card-sub', { text: `${nTracks(l.track_count)}${l.role === 'owner' ? '' : ` · ${l.owner.name}`}` }), l.live ? h('div.card-sub', { text: 'Sama się uzupełnia' }) : null);

const nameInput = (value = '') => field('list-name', 'Nazwa listy', { maxlength: 80, autocomplete: 'off', value });

/** Tworzy listę albo, gdy podano `list`, zmienia jej nazwę i opis. */
export function listDialog({ list = null, onSaved }) {
  const name = nameInput(list?.name);
  name.input.autofocus = true;
  const desc = field('list-description', 'Opis (opcjonalnie)', { multiline: true, maxlength: 300 });
  desc.input.value = list?.description || '';
  const save = h('button.btn.primary', { type: 'submit', testid: 'list-save' }, icon('check'), list ? 'Zapisz' : 'Utwórz listę');
  const form = h('form.dialog-form', { testid: 'list-form', novalidate: true }, name.el, desc.el, save);
  if (!list && canMakeLive()) {
    form.append(h('p.muted.new-live-hint', { text: 'Zamiast dodawać utwory ręcznie, możesz podać warunki, a lista dobierze je sama.' }),
      h('button.btn.new-live', { type: 'button', testid: 'list-live', on: { click: () => { m.close(); liveDialog({ name: name.value.trim(), onSaved }); } } }, icon('refresh'), 'Lista, która sama się uzupełnia'));
  }
  bindForm(form, save, {
    check: () => [required(name, 'Wpisz nazwę listy.')],
    send: async () => {
      const d = { name: name.value.trim(), description: desc.value.trim() };
      const saved = await (list ? accounts.updateList(list.id, d) : accounts.createList(d));
      m.close();
      await session.refreshLibrary();
      onSaved(saved);
    },
  });
  const m = openModal({ title: list ? 'Edytuj listę' : 'Nowa lista', body: form, testid: 'list-dialog' });
}

/** Pytanie przed działaniem, którego nie da się cofnąć. `run` rzuca wyjątek przy niepowodzeniu; okno pokazuje go i zostaje otwarte. */
/** `fields`: pola formularza pod tekstem; wtedy to nie jest groźna zmiana i fokus zaczyna w pierwszym polu. run() zwraca false, gdy okno ma zostać. */
export function confirmDialog({ title, text, label, run, fields = null }) {
  const err = h('p.field-error', { role: 'alert', testid: 'confirm-error' });
  const no = h('button.btn.ghost', { type: 'button', text: 'Anuluj', autofocus: !fields, on: { click: () => m.close() } });
  const yes = h(`button.btn.${fields ? 'primary' : 'danger'}`, { type: 'button', testid: 'confirm-yes', text: label });
  yes.addEventListener('click', async () => {
    yes.disabled = true;
    err.textContent = '';
    try { if (await run() !== false) m.close(); } catch (e) { err.textContent = e.message; } finally { yes.disabled = false; }
  });
  const m = openModal({ title, body: [h('p', { text }), fields && h('div.access-form', fields), err], footer: [no, yes], testid: 'confirm-dialog' });
}

/** `skip`: id listy, z której pochodzą utwory; nie ma po co jej proponować. */
export function addToListDialog(tracks, { onAdded = null, skip = null } = {}) {
  const ids = tracks.map((t) => t.id);
  const what = tracks.length === 1 ? trackLabel(tracks[0]) : nTracks(tracks.length);

  async function add(l) {
    const { added } = await accounts.addToList(l.id, ids);
    if (added) await session.refreshLibrary().catch(() => {}); // przed zamknięciem: okno otwarte zaraz potem zna już nową listę
    m.close();
    const many = tracks.length > 1;
    toast(added ? `Dodano ${many ? `${nTracks(added)} ` : ''}do listy „${l.name}”${added < tracks.length ? ' (reszta już na niej jest)' : ''}`
      : `Lista „${l.name}” ma już ${many ? 'wszystkie te utwory' : 'ten utwór'}`, { type: added ? 'ok' : 'info' });
    onAdded?.();
  }

  const editable = session.lists.filter((l) => l.role !== 'viewer' && l.id !== skip && !l.live);
  const live = session.lists.some((l) => l.live && l.id !== skip) && h('p.muted', { testid: 'add-live-hint', text: 'Nie ma tu list, które same się uzupełniają: utwory dobierają się w nich według warunków.' });
  const rows = editable.map((l) => {
    const b = h('button.list-pick', { type: 'button', testid: 'list-pick' }, h('span.list-pick-cover', listCover(l, 64)),
      h('span.t-text', h('span.t-title', { text: l.name }), h('span.t-sub', { text: nTracks(l.track_count) })), icon('plus'));
    b.addEventListener('click', async () => {
      b.disabled = true;
      try { await add(l); } catch (e) { b.disabled = false; if (e.status === 401) m.close(); actionFailed(e, 'Nie udało się dodać'); }
    });
    return h('li', b);
  });

  const name = nameInput();
  const btn = h('button.btn', { type: 'submit', testid: 'list-create-add' }, icon('plus'), 'Utwórz i dodaj');
  const form = h('form.dialog-form.new-list', { testid: 'new-list-form', novalidate: true }, h('h3', { text: 'Nowa lista' }), name.el, btn);
  let created = null; // gdy lista powstała, a dodanie się nie udało, ponowienie nie tworzy drugiej
  bindForm(form, btn, {
    check: () => [required(name, 'Wpisz nazwę listy.')],
    send: async () => {
      if (created?.name !== name.value.trim()) created = await accounts.createList({ name: name.value.trim(), description: '' });
      await add(created);
    },
  });
  if (!editable.length) name.input.autofocus = true;
  const m = openModal({ title: 'Dodaj do listy', body: [h('p.muted.dialog-what', { text: what }), rows.length ? h('ul.list-picks', rows) : null, live || null, form], testid: 'add-dialog' });
}
