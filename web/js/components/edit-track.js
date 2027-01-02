// „Popraw opis” na stronie utworu (tylko administrator). Poprawki zostają w bazie Melodexa, plik na dysku się nie zmienia.
import { api } from '../api.js';
import { h, trackLabel } from '../util.js';
import { icon } from './icons.js';
import { cover, trackCover } from './cover.js';
import { openModal } from './modal.js';
import { toast } from './toast.js';
import { field, bindForm } from './form.js';
import { actionFailed } from './track-actions.js';
import { render } from '../router.js';
import { session } from '../session.js';

/** Kolejność i nazwy pól; korzysta z nich też lista w Ustawieniach. */
export const FIELD_NAMES = { title: 'Tytuł', artist: 'Wykonawca', album: 'Album', year: 'Rok', genre: 'Gatunek', track_no: 'Numer w albumie', cover: 'Okładka' };
const ATTRS = { title: { maxlength: 300 }, artist: { maxlength: 300 }, album: { maxlength: 300 }, year: { maxlength: 4, inputmode: 'numeric' }, genre: { maxlength: 100, list: 'edit-genres' }, track_no: { maxlength: 4, inputmode: 'numeric' } };
const NUMBERS = ['year', 'track_no'];
const COVER_PX = 1400, SEND_AS_IS = 2 * 1024 * 1024;
export const IMAGE_TYPES = ['image/jpeg', 'image/png', 'image/webp'];
const text = (v) => String(v ?? '').trim().replace(/\s+/g, ' ');

/** `after(id)`: co odświeżyć po zapisie; bez niego cała strona. */
export function editTrackButton(t, after = refresh) {
  const b = h('button.btn.edit-open', { type: 'button', testid: 'edit-open', 'aria-haspopup': 'dialog', 'aria-label': `Popraw opis: ${trackLabel(t)}` }, icon('edit'), 'Popraw opis');
  b.addEventListener('click', async () => {
    if (b.disabled) return;
    b.disabled = true;
    try {
      const info = await api.trackEdits(t.id);
      b.disabled = false;
      if (!b.isConnected) return;
      b.focus({ preventScroll: true }); // wyłączony przycisk stracił fokus, a po zamknięciu okna ma tu wrócić
      editDialog(t, info, after);
    } catch (e) { b.disabled = false; actionFailed(e, 'Nie udało się wczytać opisu'); }
  });
  return b;
}

function editDialog(t, first, after) {
  let info = first, saved = false, closed = false;

  // ---------- pola ----------
  const fromFile = (name) => text(info.fields[name].file);
  const rows = Object.keys(ATTRS).map((name) => {
    const where = name === 'genre' && info.genre_source === 'navidrome' ? 'W Navidrome' : 'W pliku';
    const f = field(`edit-${name}`, FIELD_NAMES[name], { value: info.fields[name].value ?? '', autocomplete: 'off', hint: `${where}: ${fromFile(name) || 'brak'}`, ...ATTRS[name] });
    const back = h('button.btn.sm.edit-back', { type: 'button', testid: `edit-${name}-back`, 'aria-label': `${FIELD_NAMES[name]}: wróć do wartości ${where === 'W pliku' ? 'z pliku' : 'z Navidrome'}` }, icon('refresh'), 'Przywróć');
    const sync = () => { back.hidden = text(f.value) === fromFile(name); };
    f.input.addEventListener('input', sync);
    back.addEventListener('click', () => { f.input.value = fromFile(name); f.setError(''); f.input.focus(); sync(); });
    sync();
    return { name, f, el: h('div.edit-row', f.el, back) };
  });
  rows[0].f.input.autofocus = true;
  const year = rows.find((r) => r.name === 'year').f, no = rows.find((r) => r.name === 'track_no').f;
  const genres = h('datalist', { id: 'edit-genres' });
  api.genres().then(({ items }) => genres.append(...items.map((g) => h('option', { value: g.name })))).catch(() => { /* zostaje zwykłe pole */ });

  // ---------- okładka ----------
  let picked = null; // {blob, url, sent} | 'file' = wróć do tej z pliku
  const pic = h('div.edit-pic', { testid: 'edit-cover' });
  const note = h('p.hint', { role: 'status', testid: 'edit-cover-note' });
  const err = h('p.field-error', { role: 'alert', testid: 'edit-cover-error' });
  const file = h('input', { type: 'file', accept: IMAGE_TYPES.join(','), hidden: true, tabindex: '-1', testid: 'edit-cover-file' });
  const pick = h('button.btn', { type: 'button', testid: 'edit-cover-pick', text: 'Wybierz obraz', on: { click: () => file.click() } });
  const back = h('button.btn', { type: 'button', testid: 'edit-cover-back' }, icon('refresh'), 'Przywróć z pliku');
  const forget = () => { const old = picked?.url; if (old) setTimeout(() => URL.revokeObjectURL(old), 10000); picked = null; }; // obrazek może się jeszcze wczytywać
  function drawCover() {
    const { edited, file: inFile, file_url: url } = info.cover;
    const plain = { size: 300, seed: t.artist, label: t.artist };
    pic.replaceChildren(picked?.url ? cover({ ...plain, url: picked.url }) : picked === 'file' ? cover({ ...plain, url }) : trackCover(t, 300));
    back.hidden = !(picked?.url || (edited && picked !== 'file'));
    back.lastChild.textContent = picked?.url && !edited ? 'Cofnij wybór' : 'Przywróć z pliku';
    const state = picked?.url ? (picked.sent ? 'Nowa okładka jest już zapisana.' : 'Nowa okładka, jeszcze niezapisana.') : picked === 'file' ? 'Po zapisaniu wróci okładka z pliku.' : edited ? 'Okładka przesłana przez administratora.' : 'Okładka z pliku.';
    note.textContent = inFile || edited || picked ? `${state}${inFile || (!edited && !picked) ? '' : ' W pliku nie ma okładki.'}` : 'Ten utwór nie ma okładki. JPG, PNG albo WebP.';
  }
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
      drawCover();
    } catch (e) { err.textContent = e.message; } finally { pick.disabled = false; pick.focus(); }
  });
  back.addEventListener('click', () => {
    forget();
    err.textContent = '';
    if (info.cover.edited) picked = 'file';
    drawCover();
    pick.focus(); // ten przycisk właśnie zniknął
  });
  drawCover();

  // ---------- zapis ----------
  const save = h('button.btn.primary', { type: 'submit', testid: 'edit-save' }, icon('check'), 'Zapisz');
  const cancel = h('button.btn.ghost', { type: 'button', testid: 'edit-cancel', text: 'Anuluj', on: { click: () => m.close() } });
  const form = h('form.edit-form', { testid: 'edit-form', novalidate: true },
    h('p.muted', { text: 'Zmiany widać w Melodexie i w pobranych plikach. Oryginał na dysku zostaje taki, jaki jest, a ponowne skanowanie nie cofa poprawek.' }),
    h('div.edit-cover', pic, h('div', h('div.label', { text: 'Okładka' }), note, h('div.actions-inline', pick, back, file), err)),
    rows.map((r) => r.el), genres, h('div.edit-foot', cancel, save));
  bindForm(form, save, {
    check: () => [
      ...rows.filter((r) => ['title', 'artist'].includes(r.name)).map(({ name, f }) => [f, !text(f.value) && (name === 'title' ? 'Wpisz tytuł.' : 'Wpisz wykonawcę.')]),
      [year, text(year.value) && !/^[12]\d{3}$/.test(text(year.value)) && 'Wpisz rok czterema cyframi, np. 1998.'],
      [no, text(no.value) && !/^[1-9]\d{0,3}$/.test(text(no.value)) && 'Wpisz liczbę od 1 do 9999.'],
    ],
    send: async () => {
      if (picked?.blob && !picked.sent) { // osobno od pól; gdy dalej coś się nie uda, ponowienie nie wyśle jej drugi raz
        info = await api.saveTrackCover(t.id, picked.blob);
        saved = true;
        picked.sent = true;
        drawCover();
      }
      const body = { reset: picked === 'file' ? ['cover'] : [] };
      for (const { name, f } of rows) {
        const now = text(f.value), was = info.fields[name];
        if (now === text(was.file)) { if (was.edited) body.reset.push(name); } else if (now !== text(was.value)) body[name] = NUMBERS.includes(name) ? (now ? Number(now) : null) : now;
      }
      if (body.reset.length || Object.keys(body).length > 1) {
        await api.saveTrackEdits(t.id, body);
        saved = true;
      }
      if (closed) await after(t.id); else m.close(); // okno zamknięte w trakcie zapisu: strona i tak musi się odświeżyć
      toast(saved ? 'Opis zapisany' : 'Nic się nie zmieniło', { type: saved ? 'ok' : 'info' });
    },
    onError: (e) => { if (e.status === 401) { m.close(); actionFailed(e); } return null; },
  });
  const m = openModal({ title: 'Popraw opis', body: form, testid: 'edit-dialog', wide: true, onClose: () => { closed = true; forget(); if (saved) after(t.id); } });
}

/** Strona od nowa, z zapisanym opisem; fokus wraca na przycisk, który okno otworzył. */
async function refresh(id) {
  await editsChanged(id);
  await render();
  document.querySelector('[data-testid="edit-open"]')?.focus({ preventScroll: true });
}

/** Po każdej zmianie opisu: zapamiętane odpowiedzi serwera i okładki są nieaktualne. */
export async function editsChanged(id) {
  api.invalidate();
  await Promise.allSettled([session.refreshLibrary(), api.refreshCover(id)]);
}

/** Duże zdjęcie zmniejszone jeszcze w przeglądarce. Mały obraz idzie bez zmian; serwer i tak zapisuje go od nowa. */
export async function fitCover(file) {
  let img;
  try { img = await createImageBitmap(file); } catch { throw new Error('Nie można odczytać tego pliku. Wybierz obraz JPG, PNG albo WebP.'); }
  const scale = Math.min(1, COVER_PX / Math.max(img.width, img.height));
  if (scale === 1 && file.size <= SEND_AS_IS && IMAGE_TYPES.includes(file.type)) { img.close(); return file; }
  const canvas = Object.assign(document.createElement('canvas'), { width: Math.max(1, Math.round(img.width * scale)), height: Math.max(1, Math.round(img.height * scale)) });
  const g = canvas.getContext('2d');
  g.fillStyle = '#fff'; // JPEG nie ma przezroczystości
  g.fillRect(0, 0, canvas.width, canvas.height);
  g.imageSmoothingQuality = 'high';
  g.drawImage(img, 0, 0, canvas.width, canvas.height);
  img.close();
  const blob = await new Promise((r) => { canvas.toBlob(r, 'image/jpeg', 0.92); });
  if (!blob) throw new Error('Nie udało się przygotować obrazu.');
  return blob;
}
