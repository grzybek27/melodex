// Ustawienia → Wygląd sklepu → „Obserwowanie gatunków i wyszukiwań” (docs/API.md, /api/settings/watches).
import { accounts } from '../accounts-api.js';
import { h } from '../util.js';
import { toast, toastError } from '../components/toast.js';
import { field } from '../components/form.js';
import { session } from '../session.js';

const MAX = 50;

export function watchSettings(signal, onUnauthorized) {
  let saved = null;
  const on = h('input', { type: 'checkbox', testid: 'watches-on', disabled: true, on: { change: () => save({ on: on.checked }, on) } });
  const limit = field('watches-per-user', 'Najwięcej na jedno konto', { type: 'number', min: 1, max: MAX, inputmode: 'numeric', disabled: true,
    hint: `Od 1 do ${MAX}. Po zmniejszeniu nikt nic nie traci, tylko nie doda następnych.` });
  limit.input.addEventListener('change', () => {
    const n = Number(limit.value);
    if (!Number.isInteger(n) || n < 1 || n > MAX) { limit.setError(`Wpisz liczbę od 1 do ${MAX}.`); return; }
    save({ limit: n }, limit.input);
  });
  const show = (s) => { saved = s; on.checked = s.on; limit.input.value = s.limit; on.disabled = false; limit.input.disabled = !s.on; };
  const failed = (e, msg) => { if (e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  async function save(changes, from) {
    if (Object.entries(changes).every(([k, v]) => saved[k] === v)) return;
    on.disabled = limit.input.disabled = true;
    try {
      show(await accounts.saveWatchSettings(changes));
      toast('Zapisano', { type: 'ok' });
      session.load().catch(() => {}); // administrator też jest klientem: jego przyciski od razu się zgadzają
    } catch (e) { show(saved); failed(e, 'Nie udało się zapisać'); } finally { from.focus({ preventScroll: true }); }
  }
  accounts.watchSettings(signal).then(show).catch((e) => failed(e, 'Nie udało się wczytać ustawień obserwowania'));
  return h('section.card-panel', { testid: 'settings-watches' }, h('h2', { text: 'Obserwowanie gatunków i wyszukiwań' }),
    h('p.muted', { text: 'Klient zapisuje gatunek, kolekcję albo wyszukiwanie i dostaje znać pod dzwonkiem, gdy pojawi się coś nowego. Nie widzisz, kto co obserwuje.' }),
    h('label.check-row', on, h('span', h('b', { text: 'Pozwól obserwować gatunki i wyszukiwania' }), h('span.muted', { text: 'Po wyłączeniu znikają przyciski i powiadomienia. Zapisane czekają i wracają po włączeniu.' }))),
    h('div.live-per-user', limit.el));
}
