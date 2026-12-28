// Zakładka „Ulubione”: odtwarzanie, filtr, sortowanie i usuwanie wielu naraz.
import { accounts } from '../accounts-api.js';
import { h, nTracks } from '../util.js';
import { emptyState } from '../components/ui.js';
import { toast, toastError } from '../components/toast.js';
import { trackRows } from '../components/track-rows.js';
import { listActions, trackTools, reuse, UNDO_MS } from '../components/list-tools.js';
import { actionFailed } from '../components/track-actions.js';
import { render } from '../router.js';
import { session } from '../session.js';
import { unavailableNote, unavailableState } from '../components/visibility.js';

/** Serwer zmienia ulubione po jednym. Po pierwszym błędzie nie zaczynamy następnych, ale czekamy na te w drodze. */
async function each(items, run, width) {
  const rest = [...items];
  let failed = null;
  await Promise.all(Array.from({ length: width }, async () => {
    while (rest.length) try { await run(rest.shift()); } catch (e) { failed ||= e; rest.length = 0; }
  }));
  if (failed) throw failed;
}

export async function favorites(body, signal) {
  const { items, unavailable } = await accounts.favorites(signal);
  const here = location.hash;
  const meta = h('p.muted', { testid: 'favorites-count' });
  const box = h('div'), note = unavailableNote(unavailable);
  const rows = trackRows(items, { pick: (i) => !!i.track }); // bez pliku nie znamy id utworu, więc nie da się go zdjąć
  const { nodes, sync } = listActions(rows);
  const tools = trackTools(rows, { label: 'Szukaj w ulubionych', first: 'Ostatnio dodane', sorts: ['title', 'artist', 'longest', 'shortest'], onSync: sync, remove, removeLabel: 'Usuń z ulubionych' });

  function draw() {
    meta.textContent = rows.items.length ? nTracks(rows.items.length) : '';
    note.hidden = !unavailable || !rows.items.length;
    if (!rows.items.length) box.replaceChildren(unavailable ? unavailableState(unavailable) : emptyState('heart', 'Nie masz jeszcze ulubionych', 'Kliknij serduszko przy utworze, a pojawi się tutaj.', h('a.btn', { href: '#/', text: 'Przeglądaj utwory' })));
    else if (box.firstChild !== rows.el) box.replaceChildren(rows.el);
    tools.sync();
  }
  const refreshLibrary = () => session.refreshLibrary().catch(() => {}); // serduszka w całym serwisie

  async function remove(picked) {
    const liked = new Set(picked.filter((i) => session.favorites.has(i.track.id))); // zdjęte wcześniej serduszko nie wraca z „Cofnij”
    const gone = new Set();
    try { await each(picked, async (i) => { await accounts.setFavorite(i.track.id, false); gone.add(i); }, 6); } catch (e) { actionFailed(e, 'Nie udało się usunąć'); }
    if (!gone.size) return false;
    const back = rows.items.filter((i) => gone.has(i) && liked.has(i));
    rows.draw(rows.items.filter((i) => !gone.has(i)));
    draw();
    refreshLibrary();
    toast(`Usunięto z ulubionych: ${nTracks(gone.size)}`, { type: 'ok', timeout: UNDO_MS, action: back.length ? { label: 'Cofnij', run: () => restore(back) } : null });
    return true;
  }

  /** Serwer układa ulubione według daty dodania, więc przywrócone są na początku, w dotychczasowej kolejności między sobą. */
  async function restore(back) {
    const t = toast('Przywracam ulubione…', { spinner: true, timeout: 0 });
    try {
      await each([...back].reverse(), (i) => accounts.setFavorite(i.track.id, true), 1);
      t.update(`Przywrócono na początek ulubionych: ${nTracks(back.length)}`, { type: 'ok', timeout: 4000 });
    } catch (e) {
      t.close();
      if (e.status === 401) { actionFailed(e); return; }
      toastError(e, 'Nie udało się przywrócić wszystkich');
    }
    refreshLibrary();
    if (!body.isConnected) { if (location.hash === here) render(); return; }
    try { rows.draw(reuse(rows, (await accounts.favorites()).items)); draw(); } catch (e) { actionFailed(e, 'Nie udało się wczytać ulubionych'); }
  }

  // Zdjęte pojedynczo serduszko zostawia wiersz do odświeżenia widoku, żeby pomyłkę dało się cofnąć jednym kliknięciem.
  draw();
  body.append(h('div.actions', nodes, meta), tools.el, box, note);
  return () => { tools.destroy(); rows.destroy(); };
}
