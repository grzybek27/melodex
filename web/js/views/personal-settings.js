// Ustawienia → Wygląd sklepu → „Personalizacja”: co klienci mogą zmieniać u siebie (docs/API.md, /api/settings/personal).
import { api } from '../api.js';
import { h } from '../util.js';
import { toast, toastError } from '../components/toast.js';
import { session } from '../session.js';
import { loadHome } from '../home.js';

const ROWS = [
  ['on', 'Pozwól klientom dopasować sklep do siebie', 'Każdy zmienia tylko swój widok. Po wyłączeniu wszyscy widzą układ sklepu, a ich wybory czekają.'],
  ['layout', 'Własny układ strony głównej', 'Kolejność i ukrywanie sekcji, które pokazujesz w sklepie.'],
  ['genres', 'Ulubione gatunki', 'Półka „Twoje gatunki” i trafniejsze „Dla Ciebie”, także na nowym koncie.'],
  ['followed', 'Półka „Nowe u obserwowanych”', 'Do włączenia we własnym układzie strony głównej.'],
  ['tiles', 'Wielkość kafli', 'Małe, zwykłe albo duże kafle z utworami.'],
  ['start', 'Strona startowa', 'Co otwiera się po wejściu do sklepu, na przykład ulubione.'],
  ['hint', 'Zachęta na stronie głównej', 'Mały pasek dla zalogowanych, którzy nic jeszcze nie wybrali. Można go zamknąć na stałe.'],
];

export function personalSettings(signal, onUnauthorized) {
  const boxes = {};
  const sync = () => {
    for (const [id, box] of Object.entries(boxes)) box.disabled = id !== 'on' && (!boxes.on.checked || (id === 'followed' && !boxes.layout.checked));
  };
  const failed = (e, msg) => { if (e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  const change = async (id) => {
    const box = boxes[id];
    for (const b of Object.values(boxes)) b.disabled = true;
    try {
      const s = await api.savePersonal({ [id]: box.checked });
      for (const [k, b] of Object.entries(boxes)) b.checked = s[k];
      toast('Zapisano', { type: 'ok' });
      loadHome(true).catch(() => {});
      session.load().catch(() => {}); // administrator też jest klientem: jego kafle i menu od razu się zgadzają
    } catch (e) { box.checked = !box.checked; failed(e, 'Nie udało się zapisać'); } finally { sync(); box.focus({ preventScroll: true }); }
  };
  const rows = ROWS.map(([id, name, text]) => {
    boxes[id] = h('input', { type: 'checkbox', testid: `personal-${id}`, disabled: true, on: { change: () => change(id) } });
    return h('label.check-row', { class: id === 'on' ? '' : 'sub' }, boxes[id], h('span', h('b', { text: name }), h('span.muted', { text })));
  });
  api.personal(signal).then((s) => { for (const [k, b] of Object.entries(boxes)) b.checked = s[k]; sync(); }).catch((e) => failed(e, 'Nie udało się wczytać personalizacji'));
  return h('section.card-panel', { testid: 'settings-personal' }, h('h2', { text: 'Personalizacja' }),
    h('p.muted', { text: 'Co zalogowani mogą zmienić u siebie. Nie widzisz wyborów poszczególnych osób.' }), rows);
}
