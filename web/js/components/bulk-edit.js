// „Popraw opisy”: wspólny wykonawca, album, rok, gatunek albo okładka dla zaznaczonych utworów (tylko administrator).
import { api } from '../api.js';
import { h, nTracks } from '../util.js';
import { icon } from './icons.js';
import { cover } from './cover.js';
import { openModal } from './modal.js';
import { toast, toastError } from './toast.js';
import { field, bindForm } from './form.js';
import { actionFailed } from './track-actions.js';
import { FIELD_NAMES, IMAGE_TYPES, fitCover } from './edit-track.js';
import { render } from '../router.js';
import { session } from '../session.js';

const ATTRS = { artist: { maxlength: 300 }, album: { maxlength: 300 }, year: { maxlength: 4, inputmode: 'numeric' }, genre: { maxlength: 100, list: 'bulk-genres' } };
const EMPTY = { album: 'Puste pole usunie album.', year: 'Puste pole usunie rok.', genre: 'Puste pole usunie gatunek.' };
const REFRESH = 24; // tyle okładek odświeżamy od razu; miniatury bez wersji w adresie same odświeżają się po 5 minutach
const text = (v) => String(v ?? '').trim().replace(/\s+/g, ' ');

let offer = null; // powiadomienie z „Cofnij”; po cofnięciu albo następnej zmianie jest nieaktualne

/** „Teraz: Album” albo „Teraz różne: A, B i jeszcze 3”. */
function current(f) {
  if (!f.mixed) return `Teraz: ${f.value ?? 'brak'}`;
  const more = f.distinct - f.examples.length;
  return `Teraz różne: ${f.examples.map((v) => v ?? 'brak').join(', ')}${more > 0 ? ` i jeszcze ${more}` : ''}`;
}

/** Zwraca, czy okno się otworzyło. onSaved() po udanym zapisie, zanim strona się odświeży. */
export async function bulkEditDialog(tracks, { opener, onSaved }) {
  const ids = [...new Set(tracks.map((t) => t.id))];
  let info;
  try { info = await api.previewEdits({ ids }); } catch (e) { actionFailed(e, 'Nie udało się wczytać opisów'); return false; }
  opener.disabled = false;
  opener.focus({ preventScroll: true }); // wyłączony przycisk stracił fokus, a po zamknięciu okna ma tu wrócić

  // ---------- pola ----------
  /** Pole włączane polem wyboru; bez włączenia nic się w nim nie zmieni. */
  function row(name, body, now) {
    const on = h('input', { type: 'checkbox', testid: `bulk-${name}-on`, 'aria-describedby': `bulk-${name}-now` });
    const part = h('div.bulk-value', { hidden: true }, body);
    on.addEventListener('change', () => { part.hidden = !on.checked; none.textContent = ''; if (on.checked) part.querySelector('input:not([hidden]), button').focus(); });
    return { on, el: h('div.bulk-row', { testid: `bulk-${name}` }, h('label.check-line', on, h('span', h('b', { text: FIELD_NAMES[name] }), h('span.muted', { id: `bulk-${name}-now`, testid: `bulk-${name}-now`, text: now }))), part) };
  }
  const none = h('p.field-error', { role: 'alert', testid: 'bulk-none' });
  const fields = Object.keys(ATTRS).map((name) => {
    const now = info.fields[name];
    const f = field(`bulk-${name}-value`, `Nowa wartość: ${FIELD_NAMES[name].toLowerCase()}`, { value: now.mixed ? '' : now.value ?? '', autocomplete: 'off', hint: EMPTY[name], ...ATTRS[name] });
    return { name, f, ...row(name, f.el, current(now)) };
  });
  const genres = h('datalist', { id: 'bulk-genres' });
  api.genres().then(({ items }) => genres.append(...items.map((g) => h('option', { value: g.name })))).catch(() => { /* zostaje zwykłe pole */ });

  // ---------- okładka ----------
  let picked = null; // {blob, url, name}: name po wysłaniu, więc ponowienie nie wyśle jej drugi raz
  const pic = h('div.edit-pic', { testid: 'bulk-cover-pic', hidden: true });
  const err = h('p.field-error', { role: 'alert', testid: 'bulk-cover-error' });
  const file = h('input', { type: 'file', accept: IMAGE_TYPES.join(','), hidden: true, tabindex: '-1', testid: 'bulk-cover-file' });
  const pick = h('button.btn', { type: 'button', testid: 'bulk-cover-pick', text: 'Wybierz obraz', on: { click: () => file.click() } });
  const forget = () => { const old = picked?.url; if (old) setTimeout(() => URL.revokeObjectURL(old), 10000); picked = null; };
  file.addEventListener('change', async () => {
    const f = file.files[0];
    file.value = '';
    if (!f) return;
    err.textContent = '';
    pick.disabled = true;
    try {
      const blob = await fitCover(f);
      forget();
      picked = { blob, url: URL.createObjectURL(blob) };
      pic.replaceChildren(cover({ url: picked.url, size: 300, label: 'Nowa okładka' }));
      pic.hidden = false;
    } catch (e) { err.textContent = e.message; } finally { pick.disabled = false; pick.focus(); }
  });
  const { mixed, track_id: same } = info.cover;
  const art = row('cover', h('div.edit-cover', pic, h('div', h('p.hint', { text: 'JPG, PNG albo WebP. Jedna dla wszystkich zaznaczonych.' }), h('div.actions-inline', pick, file), err)),
    mixed ? 'Teraz różne' : same ? (ids.length === 1 ? 'Teraz: jest' : 'Teraz: jedna wspólna') : 'Teraz: brak');

  // ---------- krok 1: wybór ----------
  const next = h('button.btn.primary', { type: 'submit', testid: 'bulk-next', text: 'Dalej' });
  const form = h('form.edit-form.bulk-form', { testid: 'bulk-form', novalidate: true },
    h('p.muted', { text: `Zaznaczone: ${nTracks(info.total)}. Włącz tylko to, co ma być wspólne. Reszta opisu i tytuły zostają bez zmian.` }),
    h('div', fields.map((r) => r.el), art.el), genres, none,
    h('div.edit-foot', h('button.btn.ghost', { type: 'button', testid: 'bulk-cancel', text: 'Anuluj', on: { click: () => m.close() } }), next));
  const chosen = () => fields.filter((r) => r.on.checked);
  let body = null, step = 0;
  bindForm(form, next, {
    check: () => chosen().map(({ name, f }) => [f, name === 'artist' ? !text(f.value) && 'Wpisz wykonawcę.'
      : name === 'year' && text(f.value) && !/^[12]\d{3}$/.test(text(f.value)) && 'Wpisz rok czterema cyframi, np. 1998.']),
    send: async () => {
      if (!chosen().length && !art.on.checked) { none.textContent = 'Włącz przynajmniej jedno pole.'; fields[0].on.focus(); return; }
      if (art.on.checked && !picked) { err.textContent = 'Wybierz obraz.'; pick.focus(); return; }
      body = { ids };
      for (const { name, f } of chosen()) body[name] = name === 'year' ? Number(text(f.value)) || null : text(f.value) || null;
      const turn = ++step;
      const plan = await api.previewEdits({ ...body, cover: art.on.checked });
      if (turn === step && form.isConnected) summary(plan);
    },
    onError: expired,
  });

  // ---------- krok 2: podsumowanie ----------
  const review = h('div.edit-form.bulk-review', { testid: 'bulk-review', hidden: true });
  function summary(plan) {
    const line = (name, value, n) => h('li', { testid: 'bulk-change' }, h('b', { text: FIELD_NAMES[name] }), h('span', { text: value }),
      h('span.muted', { text: n ? (n === plan.total ? 'zmieni się wszędzie' : `zmieni się w ${n} z ${plan.total}`) : 'już tak jest wszędzie' }));
    const lines = chosen().map(({ name }) => line(name, body[name] === null ? 'zostanie usunięte' : String(body[name]), plan.fields[name].changes));
    if (art.on.checked) lines.push(line('cover', 'nowa, wspólna', plan.cover.changes));
    const failed = h('p.field-error', { role: 'alert', testid: 'bulk-error' });
    const save = h('button.btn.primary', { type: 'button', testid: 'bulk-save', disabled: !plan.changed }, icon('check'), 'Zapisz');
    const back = h('button.btn.ghost', { type: 'button', testid: 'bulk-back', text: 'Wróć', on: { click: () => { form.hidden = false; review.hidden = true; next.focus(); } } });
    const head = h('p.bulk-count', { tabindex: '-1', testid: 'bulk-summary', text: plan.changed ? `Zmieni się opis ${plan.changed === 1 ? 'jednego utworu' : `${plan.changed} utworów`}${plan.changed < plan.total ? ` z ${plan.total} zaznaczonych` : ''}.` : 'Nic się nie zmieni: zaznaczone utwory mają już taki opis.' });
    save.addEventListener('click', async () => {
      save.disabled = back.disabled = true;
      failed.textContent = '';
      try {
        if (art.on.checked) {
          picked.name ||= (await api.sharedCover(picked.blob)).cover;
          body.cover = picked.name;
        }
        const done = await api.saveManyEdits(body);
        const covers = art.on.checked;
        m.close();
        onSaved();
        saved(done, ids, covers);
      } catch (e) {
        if (e.status === 409 && picked) picked.name = null; // okładka mogła zniknąć z serwera: następna próba wyśle ją od nowa
        if (!expired(e)) failed.textContent = e.message;
        save.disabled = back.disabled = false;
      }
    });
    review.replaceChildren(head, h('ul.bulk-changes', lines), h('p.muted', { text: 'Pliki na dysku zostają bez zmian. Po zapisie można to cofnąć.' }), h('div.edit-foot', failed, back, save));
    form.hidden = true;
    review.hidden = false;
    head.focus();
  }
  function expired(e) { if (e.status !== 401) return null; m.close(); actionFailed(e); return null; }

  const m = openModal({ title: 'Popraw opisy', body: [form, review], testid: 'bulk-dialog', wide: true, onClose: () => { step++; forget(); } });
  fields[0].on.focus();
  return true;
}

async function saved({ changed, undo }, ids, covers) {
  await manyChanged(covers ? ids : []);
  if (!undo) { toast('Nic się nie zmieniło'); return; }
  offer?.close();
  offer = toast(`Poprawiono opis: ${nTracks(changed)}`, { type: 'ok', timeout: 15000, action: { label: 'Cofnij', run: () => undoMany(undo, covers ? ids : []).then(() => manyChanged([])).catch((e) => actionFailed(e, 'Nie udało się cofnąć')) } });
}

/** Cofa wspólną zmianę i mówi, co się stało. Stronę odświeża wołający. */
export async function undoMany(id, covers = []) {
  const { restored, skipped } = await api.undoManyEdits(id);
  offer?.close();
  offer = null;
  api.invalidate();
  await refreshCovers(covers);
  toast(skipped ? `Cofnięto: ${nTracks(restored)}. Pominięto poprawione później: ${skipped}.` : 'Przywrócono poprzednie opisy', { type: 'ok', timeout: skipped ? 7000 : 3500 });
}

const refreshCovers = (ids) => Promise.allSettled(ids.slice(0, REFRESH).map((id) => api.refreshCover(id)));

async function manyChanged(covers) {
  api.invalidate();
  await Promise.allSettled([session.refreshLibrary(), refreshCovers(covers)]);
  try { await render(); } catch (e) { toastError(e); }
  document.querySelector('[data-testid="select-start"]')?.focus({ preventScroll: true });
}
