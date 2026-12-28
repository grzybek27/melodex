// Ustawienia → Wygląd sklepu → „Kosz na usunięte listy” (docs/API.md, /api/settings/list-trash).
import { accounts } from '../accounts-api.js';
import { h } from '../util.js';
import { toast, toastError } from '../components/toast.js';
import { session } from '../session.js';

export function listTrashSettings(signal, onUnauthorized) {
  const on = h('input', { type: 'checkbox', testid: 'list-trash-on', disabled: true });
  const failed = (e, msg) => { if (e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  on.addEventListener('change', async () => {
    on.disabled = true;
    try {
      await accounts.saveListTrash(on.checked);
      toast('Zapisano', { type: 'ok' });
      session.load().catch(() => {}); // administrator też jest klientem: pytanie przed usunięciem listy od razu się zgadza
    } catch (e) { on.checked = !on.checked; failed(e, 'Nie udało się zapisać'); } finally { on.disabled = false; on.focus({ preventScroll: true }); }
  });
  accounts.listTrash(signal).then((s) => { on.checked = s.on; on.disabled = false; }).catch((e) => failed(e, 'Nie udało się wczytać ustawień kosza'));
  return h('section.card-panel', { testid: 'settings-list-trash' }, h('h2', { text: 'Kosz na usunięte listy' }),
    h('p.muted', { text: 'Klient może przez 30 dni przywrócić listę, którą usunął. Kosz widzi tylko on.' }),
    h('label.check-row', on, h('span', h('b', { text: 'Usunięte listy trafiają do kosza' }), h('span.muted', { text: 'Po wyłączeniu usunięte listy znikają od razu na stałe. Te, które już są w koszu, można dalej przywrócić do ich terminu.' }))));
}
