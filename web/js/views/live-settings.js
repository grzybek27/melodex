// Ustawienia → Wygląd sklepu → „Listy, które same się uzupełniają” (docs/API.md, /api/settings/live-lists).
import { accounts } from '../accounts-api.js';
import { h } from '../util.js';
import { toast, toastError } from '../components/toast.js';
import { field } from '../components/form.js';
import { session } from '../session.js';

const MAX = 200;

export function liveSettings(signal, onUnauthorized) {
  let saved = null;
  const on = h('input', { type: 'checkbox', testid: 'live-on', disabled: true, on: { change: () => save({ on: on.checked }, on) } });
  const limit = field('live-per-user', 'Najwięcej takich list na jedno konto', { type: 'number', min: 1, max: MAX, inputmode: 'numeric', disabled: true,
    hint: `Od 1 do ${MAX}. Po zmniejszeniu nikt nic nie traci, tylko nie utworzy następnych.` });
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
      show(await accounts.saveLiveSettings(changes));
      toast('Zapisano', { type: 'ok' });
      session.load().catch(() => {}); // administrator też jest klientem: jego przyciski od razu się zgadzają
    } catch (e) { show(saved); failed(e, 'Nie udało się zapisać'); } finally { from.focus({ preventScroll: true }); }
  }
  accounts.liveSettings(signal).then(show).catch((e) => failed(e, 'Nie udało się wczytać ustawień list'));
  return h('section.card-panel', { testid: 'settings-live-lists' }, h('h2', { text: 'Listy, które same się uzupełniają' }),
    h('p.muted', { text: 'Klient zapisuje warunki, na przykład gatunek i lata, a utwory dobierają się same z katalogu.' }),
    h('label.check-row', on, h('span', h('b', { text: 'Pozwól tworzyć takie listy' }), h('span.muted', { text: 'Po wyłączeniu nie da się ich tworzyć ani zmieniać warunków. Istniejące działają dalej i nic nie ginie.' }))),
    h('div.live-per-user', limit.el));
}
