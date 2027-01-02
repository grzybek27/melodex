// Ustawienia → Biblioteka: utwory z opisem poprawionym przez administratora i powrót do wartości z pliku.
import { api } from '../api.js';
import { h, fmtDate, nTracks, trackLabel } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { trackCover } from '../components/cover.js';
import { productHref } from '../components/product.js';
import { confirmDialog } from '../components/lists.js';
import { FIELD_NAMES, editsChanged } from '../components/edit-track.js';
import { undoMany } from '../components/bulk-edit.js';
import { session } from '../session.js';

const PAGE = 20;
const change = ({ field, value, file }) => (field === 'cover' ? `Okładka: przesłana (w pliku: ${file ? 'inna' : 'brak'})`
  : `${FIELD_NAMES[field]}: ${value ?? 'puste'} (w pliku: ${file ?? 'brak'})`);

export function editsSettings(signal, onUnauthorized) {
  const count = h('p.muted', { testid: 'edits-count', role: 'status', tabindex: '-1', text: 'Wczytywanie…' });
  const list = h('ul.edit-list', { testid: 'edits-list' });
  const more = h('button.btn', { type: 'button', testid: 'edits-more', text: 'Pokaż więcej', hidden: true });
  const last = h('div.edit-last', { testid: 'edits-last', hidden: true });
  const shown = new Set();
  let total = 0;

  function draw() {
    count.textContent = total ? `Poprawiony opis ${total === 1 ? 'ma' : 'mają'} ${nTracks(total)}.` : 'Żaden utwór nie ma poprawionego opisu.';
    more.hidden = shown.size >= total;
  }

  function row({ track: t, at, fields }) {
    const undo = h('button.btn', { type: 'button', testid: 'edits-undo', 'aria-label': `Przywróć opis z pliku: ${trackLabel(t)}` }, icon('refresh'), 'Przywróć z pliku');
    const li = h('li', { testid: 'edits-row' }, h('span.row-cover', trackCover(t, 64)),
      h('div.t-text', h('a.t-title', { href: productHref(t), text: t.title }), h('div.t-sub', { text: `${t.artist} · ${fmtDate(at)}` }),
        h('ul.edit-changes', fields.map((f) => h('li', { text: change(f) })))), undo);
    undo.addEventListener('click', () => confirmDialog({
      title: 'Wrócić do opisu z pliku?', text: `Znikną poprawki utworu „${trackLabel(t)}”: ${fields.map((f) => FIELD_NAMES[f.field].toLowerCase()).join(', ')}.`, label: 'Przywróć z pliku',
      run: async () => {
        try { await api.resetTrackEdits(t.id); } catch (e) {
          if (e.status === 401) { onUnauthorized(); return; }
          if (e.status !== 404) throw e; // 404: utworu już nie ma, więc wiersz też znika
        }
        await editsChanged(t.id);
        if (signal.aborted) return;
        const next = li.nextElementSibling || li.previousElementSibling;
        li.remove();
        shown.delete(t.id);
        total--;
        draw();
        toast('Przywrócono opis z pliku', { type: 'ok' });
        setTimeout(() => (next?.querySelector('[data-testid="edits-undo"]') || count).focus()); // po zamknięciu okna, którego przycisk zniknął
      },
    }));
    return li;
  }

  /** Ostatnia zmiana wielu utworów naraz; serwer podaje ją, dopóki da się ją cofnąć. */
  function drawLast(b) {
    last.hidden = !b;
    if (!b) return;
    const undo = h('button.btn', { type: 'button', testid: 'edits-last-undo' }, icon('refresh'), 'Cofnij');
    undo.addEventListener('click', () => confirmDialog({
      title: 'Cofnąć wspólną zmianę?', text: `Wrócą poprzednie opisy: ${nTracks(b.tracks)}. Utwory poprawione później zostaną bez zmian.`, label: 'Cofnij zmianę',
      run: async () => {
        try { await undoMany(b.id); } catch (e) { if (e.status !== 401) throw e; onUnauthorized(); return; }
        await session.refreshLibrary().catch(() => {});
        if (signal.aborted) return;
        shown.clear();
        list.replaceChildren();
        await load();
        setTimeout(() => count.focus());
      },
    }));
    last.replaceChildren(h('div.t-text', h('b', { text: 'Ostatnia zmiana wielu naraz' }), h('div.muted', { text: `${nTracks(b.tracks)} · ${b.fields.map((f) => FIELD_NAMES[f].toLowerCase()).join(', ')} · ${fmtDate(b.at)}` })), undo);
  }

  async function load() {
    const r = await api.editedTracks({ limit: PAGE, offset: shown.size }, signal);
    if (signal.aborted) return;
    total = r.total;
    drawLast(r.last_bulk);
    const fresh = r.items.filter((i) => !shown.has(i.track.id));
    fresh.forEach((i) => shown.add(i.track.id));
    list.append(...fresh.map(row));
    draw();
    if (!r.items.length) more.hidden = true;
  }
  more.addEventListener('click', async () => {
    more.disabled = true;
    try { await load(); } catch (e) { if (!signal.aborted) { if (e.status === 401) onUnauthorized(); else toastError(e, 'Nie udało się wczytać utworów'); } } finally { more.disabled = false; }
  });

  // Porządki w opisach na tej samej stronie właśnie coś poprawiły albo cofnęły.
  window.addEventListener('melodex:edits', () => { shown.clear(); list.replaceChildren(); load().catch(() => {}); }, { signal });
  load().catch((e) => {
    if (signal.aborted) return;
    if (e.status === 401) onUnauthorized(); else count.replaceWith(h('p.field-error', { role: 'alert', text: e.message }));
  });
  return h('section.card-panel', { testid: 'settings-edits' }, h('h2', { text: 'Poprawione opisy' }),
    h('p.muted', { text: 'Tytuł, wykonawcę, album, rok, gatunek i okładkę poprawisz przyciskiem „Popraw opis” na stronie utworu, a wiele utworów naraz po kliknięciu „Zaznacz” na liście. Pobrane pliki mają poprawiony opis. Pliki na dysku zmieni dopiero „Zapisywanie w plikach”.' }), last, count, list, more);
}
