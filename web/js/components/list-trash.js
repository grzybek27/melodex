// Usuwanie listy i cofanie tego (docs/KONTA.md). Zawartość kosza: views/me-trash.js.
import { accounts } from '../accounts-api.js';
import { plural } from '../util.js';
import { toast } from './toast.js';
import { confirmDialog, listHref } from './lists.js';
import { actionFailed } from './track-actions.js';
import { UNDO_MS } from './list-tools.js';
import { navigate, parseHash, render } from '../router.js';
import { session } from '../session.js';

const LISTS = '#/me/listy';
const NAMED = 3;
const people = (names) => names.slice(0, NAMED).join(', ') + (names.length > NAMED ? ` i ${plural(names.length - NAMED, 'inna osoba', 'inne osoby', 'innych osób')}` : '');

let shown = null;
/** Jeden komunikat o koszu naraz: starszy mówiłby już nieprawdę, a na telefonie zasłaniałby listy. Bez tekstu tylko zamyka poprzedni. */
export function tell(text, opts) {
  shown?.close();
  shown = text ? toast(text, { type: 'ok', ...opts }) : null;
}

/** Pytanie mówi, co się naprawdę stanie, także ze współtwórcami, więc najpierw ich wczytuje. `opener`: przycisk, do którego wraca fokus. */
export async function deleteListDialog(list, opener) {
  let members;
  opener.disabled = true;
  try { ({ members } = await accounts.listShare(list.id)); } catch (e) { actionFailed(e, 'Nie udało się usunąć'); return; } finally {
    opener.disabled = false;
    opener.focus({ preventScroll: true }); // wyłączony przycisk stracił fokus
  }
  const kept = session.features.has('list_trash'), who = people(members.map((m) => m.name));
  confirmDialog({
    title: 'Usunąć listę?', label: 'Usuń listę',
    text: kept ? `Lista „${list.name}” trafi do kosza${who && ` i zniknie też u współtwórców: ${who}`}. Przez 30 dni można ją przywrócić, potem zniknie na stałe. Utwory zostaną w bibliotece.`
      : `Lista „${list.name}” zniknie na stałe${who && `, także u współtwórców: ${who}`}. Nie da się jej przywrócić. Utwory zostaną w bibliotece.`,
    run: async () => {
      const done = await accounts.deleteList(list.id, kept).catch(async (e) => {
        if (e.status === 409) await session.load().catch(() => {}); // administrator właśnie wyłączył kosz: następne pytanie będzie już inne
        throw e;
      });
      navigate(LISTS, { replace: true });
      if (done?.trash_id) tell(`Lista „${list.name}” jest w koszu`, { timeout: UNDO_MS, action: { label: 'Cofnij', run: () => undo(done.trash_id) } });
      else tell(`Usunięto listę „${list.name}”`);
    },
  });
}

async function undo(id) {
  let list;
  try { list = await accounts.restoreList(id); } catch (e) { actionFailed(e, 'Nie udało się przywrócić'); return; }
  await listRestored(list);
  if (`#${parseHash().path}` !== LISTS) return;
  await render();
  document.querySelector(`#view [href="${listHref(list)}"]`)?.focus();
}

/** Menu z listami jest od razu aktualne, a komunikat prowadzi do listy, bo mogła dostać nowy adres. */
export async function listRestored(list) {
  tell(`Przywrócono listę „${list.name}”`, { timeout: 6000, action: { label: 'Otwórz', run: () => navigate(listHref(list)) } });
  await session.refreshLibrary().catch(() => {});
}
