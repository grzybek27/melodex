// Paczki utworów: okładka i kafel oraz okna administratora (nowa paczka, edycja, dodawanie utworów).
import { api } from '../api.js';
import { accounts } from '../accounts-api.js';
import { h, nTracks, trackLabel, debounce } from '../util.js';
import { icon } from './icons.js';
import { cover, trackCover } from './cover.js';
import { openModal } from './modal.js';
import { toast } from './toast.js';
import { field, bindForm, required } from './form.js';
import { listCover } from './lists.js';
import { actionFailed } from './track-actions.js';
import { fitCover, IMAGE_TYPES } from './edit-track.js';
import { hiddenBadge } from './visibility.js';
import { session } from '../session.js';

export const PACK_MAX = 200; // tyle mieści jedno archiwum ZIP
export const packHref = (p) => `#/pack/${p.id}`;

/** Własny obraz albo mozaika z okładek utworów. */
export const packCover = (p, size = 300) => (p.cover_url ? cover({ url: p.cover_url, size, seed: p.name, label: p.name }) : listCover(p, size));

export const packCard = (p) => h('a.card', { href: packHref(p), testid: 'pack-card' }, packCover(p), h('div.card-title', { text: p.name }), h('div.card-sub', { text: nTracks(p.track_count) }));

/** Id utworów z listy, które są jeszcze w bibliotece. */
const listTracks = async (id) => (await accounts.list(id)).items.filter((i) => i.track).map((i) => i.track.id);
const listOptions = (none) => [h('option', { value: '', text: none }), ...session.lists.filter((l) => l.track_count).map((l) => h('option', { value: String(l.id), text: `${l.name} (${nTracks(l.track_count)})` }))];

/** Nowa paczka (z `tracks` albo z wybranej listy) lub edycja `pack`. onSaved(paczka). */
export function packDialog({ pack = null, tracks = null, onSaved }) {
  let made = pack, picked = null; // picked: {blob, url} | 'none' = wróć do mozaiki
  const name = field('pack-name', 'Nazwa paczki', { maxlength: 80, autocomplete: 'off', value: pack?.name });
  name.input.autofocus = true;
  const desc = field('pack-description', 'Opis (opcjonalnie)', { multiline: true, maxlength: 500, value: pack?.description || '' });
  const from = !pack && !tracks && session.lists.some((l) => l.track_count) && h('select.field', { id: 'pack-from', testid: 'pack-from' }, listOptions('Dodam je później'));

  // ---------- okładka ----------
  const pic = h('div.edit-pic', { testid: 'pack-pic' }), err = h('p.field-error', { role: 'alert', testid: 'pack-cover-error' }), note = h('p.hint', { role: 'status' });
  const file = h('input', { type: 'file', accept: IMAGE_TYPES.join(','), hidden: true, tabindex: '-1', testid: 'pack-cover-file' });
  const pick = h('button.btn', { type: 'button', testid: 'pack-cover-pick', text: 'Wybierz obraz', on: { click: () => file.click() } });
  const back = h('button.btn', { type: 'button', testid: 'pack-cover-drop', text: 'Usuń obraz' });
  const forget = () => { const old = picked?.url; if (old) setTimeout(() => URL.revokeObjectURL(old), 10000); picked = null; }; // obrazek może się jeszcze wczytywać
  const draw = () => {
    const own = picked?.url || (picked !== 'none' && pack?.cover_url) || null;
    pic.replaceChildren(own ? cover({ url: own, size: 300, seed: name.value, label: name.value }) : packCover({ name: name.value || 'Paczka', cover_track_ids: pack?.cover_track_ids || (tracks || []).filter((t) => t.cover_url).slice(0, 4).map((t) => t.id) }));
    back.hidden = !own;
    note.textContent = own ? 'Własny obraz.' : 'Bez własnego obrazu okładkę tworzą utwory z paczki. JPG, PNG albo WebP.';
  };
  file.addEventListener('change', async () => {
    const f = file.files[0];
    file.value = ''; // ten sam plik można wybrać jeszcze raz
    if (!f) return;
    err.textContent = '';
    pick.disabled = true;
    try {
      const blob = await fitCover(f);
      forget();
      picked = { blob, url: URL.createObjectURL(blob) };
      draw();
    } catch (e) { err.textContent = e.message; } finally { pick.disabled = false; pick.focus(); }
  });
  back.addEventListener('click', () => { forget(); if (pack?.cover_url) picked = 'none'; draw(); pick.focus(); });
  draw();

  const save = h('button.btn.primary', { type: 'submit', testid: 'pack-save' }, icon('check'), pack ? 'Zapisz' : 'Utwórz szkic');
  const form = h('form.dialog-form', { testid: 'pack-form', novalidate: true }, tracks && h('p.muted.dialog-what', { text: nTracks(tracks.length) }), name.el, desc.el,
    from && h('div.form-field', h('label.label', { for: 'pack-from', text: 'Utwory z Twojej listy' }), from),
    h('div.edit-cover', pic, h('div', h('div.label', { text: 'Okładka' }), note, h('div.actions-inline', pick, back, file), err)),
    pack ? null : h('p.hint', { text: 'Szkic widzisz tylko Ty. Pokażesz go w sklepie, gdy będzie gotowy.' }), save);
  bindForm(form, save, {
    check: () => [required(name, 'Wpisz nazwę paczki.')],
    send: async () => {
      const d = { name: name.value.trim(), description: desc.value.trim() };
      // Gdy paczka powstała, a obraz się nie zapisał, ponowienie nie tworzy drugiej.
      if (made) made = await api.updatePack(made.id, d);
      else made = await api.createPack({ ...d, track_ids: tracks ? tracks.map((t) => t.id) : from?.value ? await listTracks(from.value) : [] });
      if (picked?.blob) made = await api.savePackCover(made.id, picked.blob);
      else if (picked === 'none') made = await api.dropPackCover(made.id);
      m.close();
      onSaved(made);
    },
    onError: (e) => { if (e.status === 401) { m.close(); actionFailed(e); } return null; },
  });
  const m = openModal({ title: pack ? 'Edytuj paczkę' : 'Nowa paczka', body: form, testid: 'pack-dialog', onClose: forget });
}

const added = (n, all, name) => toast(n ? `Dodano ${all > 1 ? `${nTracks(n)} ` : ''}do paczki „${name}”${n < all ? ' (reszta już w niej jest)' : ''}` : `Paczka „${name}” ma już ${all > 1 ? 'wszystkie te utwory' : 'ten utwór'}`, { type: n ? 'ok' : 'info' });

/** Zaznaczone utwory do istniejącej paczki albo do nowej. */
export async function addToPackDialog(tracks, { onAdded = null } = {}) {
  let items;
  try { ({ items } = await api.packSettings()); } catch (e) { actionFailed(e, 'Nie udało się wczytać paczek'); return; }
  const create = () => packDialog({ tracks, onSaved: (p) => { onAdded?.(); location.hash = packHref(p); } });
  if (!items.length) { create(); return; }
  const rows = items.map((p) => {
    const b = h('button.list-pick', { type: 'button', testid: 'pack-pick' }, h('span.list-pick-cover', packCover(p, 64)),
      h('span.t-text', h('span.t-title', { text: p.name }), h('span.t-sub', { text: `${nTracks(p.track_count)}${p.visible ? '' : ' · szkic'}` })), icon('plus'));
    b.addEventListener('click', async () => {
      b.disabled = true;
      try { const r = await api.addToPack(p.id, tracks.map((t) => t.id)); m.close(); added(r.added, tracks.length, p.name); onAdded?.(); } catch (e) { b.disabled = false; if (e.status === 401) m.close(); actionFailed(e, 'Nie udało się dodać'); }
    });
    return h('li', b);
  });
  const fresh = h('button.btn', { type: 'button', testid: 'pack-pick-new', on: { click: () => { m.close(); create(); } } }, icon('plus'), 'Nowa paczka z tych utworów');
  const m = openModal({ title: 'Dodaj do paczki', body: [h('p.muted.dialog-what', { text: tracks.length === 1 ? trackLabel(tracks[0]) : nTracks(tracks.length) }), h('ul.list-picks', rows)], footer: fresh, testid: 'pack-add-dialog' });
}

/** Na stronie paczki: szukanie utworów albo cała lista naraz. onChange(paczka) po każdym dodaniu; okno zostaje otwarte. */
export function packTracksDialog(pack, { onChange }) {
  const has = new Set(pack.items.map((i) => i.track?.id));
  const box = h('input.field', { type: 'search', testid: 'pack-search', placeholder: 'Tytuł albo wykonawca', 'aria-label': 'Szukaj utworu', autocomplete: 'off', autofocus: true });
  const found = h('ul.list-picks', { testid: 'pack-found' }), say = h('p.muted', { role: 'status', testid: 'pack-search-status', text: 'Wpisz tytuł albo wykonawcę.' });
  const err = h('p.field-error', { role: 'alert', testid: 'pack-tracks-error' });
  async function put(ids) {
    err.textContent = '';
    const r = await api.addToPack(pack.id, ids);
    r.pack.items.forEach((i) => has.add(i.track?.id));
    onChange(r.pack);
    return r.added;
  }
  let turn = 0;
  async function search() {
    const q = box.value.trim(), my = ++turn;
    if (!q) { found.replaceChildren(); say.textContent = 'Wpisz tytuł albo wykonawcę.'; return; }
    try {
      const { items, total } = await api.tracks({ q, limit: 30 });
      if (my !== turn) return;
      say.textContent = !total ? 'Nic nie znaleziono.' : total > items.length ? `Pierwsze ${items.length} z ${nTracks(total)}. Dopisz coś, żeby zawęzić.` : nTracks(total);
      found.replaceChildren(...items.map((t) => {
        const b = h('button.list-pick', { type: 'button', testid: 'pack-found-track' }, h('span.list-pick-cover', trackCover(t, 64)), h('span.t-text', h('span.t-title', { text: t.title }), h('span.t-sub', hiddenBadge(t), t.artist)));
        const paint = () => { const on = has.has(t.id); b.lastElementChild.classList.contains('ico') && b.lastElementChild.remove(); b.append(icon(on ? 'check' : 'plus')); b.setAttribute('aria-disabled', String(on)); b.setAttribute('aria-label', `${on ? 'Już w paczce' : 'Dodaj'}: ${trackLabel(t)}`); };
        b.addEventListener('click', async () => {
          if (has.has(t.id) || b.getAttribute('aria-busy')) return;
          b.setAttribute('aria-busy', 'true');
          try { await put([t.id]); paint(); say.textContent = `Dodano: ${trackLabel(t)}`; } catch (e) { err.textContent = e.message; } finally { b.removeAttribute('aria-busy'); }
        });
        paint();
        return h('li', b);
      }));
    } catch (e) { if (my === turn) { found.replaceChildren(); say.textContent = e.message; } }
  }
  const redraw = async () => { const text = say.textContent; await search(); say.textContent = text; }; // znaczniki przy znalezionych, bez zmiany komunikatu
  const later = debounce(search, 250);
  box.addEventListener('input', later);

  const lists = session.lists.some((l) => l.track_count) && h('select.field', { id: 'pack-list', testid: 'pack-list' }, listOptions('Wybierz listę'));
  const all = h('button.btn', { type: 'button', testid: 'pack-list-add' }, icon('listAdd'), 'Dodaj całą listę');
  all.addEventListener('click', async () => {
    if (!lists.value) { err.textContent = 'Wybierz listę.'; lists.focus(); return; }
    all.disabled = true;
    try { const n = await put(await listTracks(lists.value)); say.textContent = n ? `Dodano z listy: ${nTracks(n)}` : 'Wszystkie utwory z tej listy są już w paczce.'; if (n) redraw(); } catch (e) { err.textContent = e.message; } finally { all.disabled = false; all.focus(); }
  });
  openModal({ title: 'Dodaj utwory', body: [box, say, err, found, lists && h('div.pack-from', h('label.label', { for: 'pack-list', text: 'Albo cała Twoja lista' }), h('div.actions-inline', lists, all))], testid: 'pack-tracks-dialog' });
}
