// Ustawienia → Użytkownicy → „Pomocnicy”: czym się zajmują i kto nimi jest (tylko administrator). docs/KONTA.md, „Pomocnik”.
import { accounts } from '../accounts-api.js';
import { h, fmtAgo } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { pickDialog } from '../components/pick-dialog.js';
import { toast } from '../components/toast.js';

const MAX = 100;
const AREAS = [
  ['support', 'Wiadomości od klientów', 'Czytają rozmowy, odpisują i je zamykają. Usunąć rozmowę może tylko administrator.'],
  ['requests', 'Zgłoszenia utworów', 'Zmieniają status, odpowiadają, łączą i usuwają zgłoszenia.'],
  ['access', 'Prośby o dostęp', 'Dają pełny dostęp albo odmawiają, ale nie sobie.'],
  ['comments', 'Komentarze', 'Rozpatrują zgłoszone komentarze i mogą usunąć każdy inny.'],
];

/** `onManage(konto)` otwiera okno konta, `onNew()` zakładanie konta pomocnika, `onChange()` odświeża resztę kart. */
export function helpersCard(signal, failed, { onManage, onNew, onChange }) {
  const boxes = {};
  const row = (name, title, text) => {
    const box = boxes[name] = h('input', { type: 'checkbox', testid: `helpers-${name}`, disabled: true });
    box.addEventListener('change', async () => {
      box.disabled = true;
      try { show(await accounts.saveHelpers({ [name]: box.checked })); toast('Zapisano', { type: 'ok' }); } catch (e) { box.checked = !box.checked; box.disabled = false; failed(e, 'Nie udało się zapisać'); }
      box.focus({ preventScroll: true });
    });
    return h('label.check-row', box, h('span', h('b', { text: title }), h('span.muted', { text })));
  };
  const show = (s) => {
    for (const [name, box] of Object.entries(boxes)) { box.checked = s[name]; box.disabled = false; }
    more.hidden = !s.on;
  };
  const on = row('on', 'Pomocnicy mogą pracować', 'Po wyłączeniu ich konta działają jak zwykłe, a rola zostaje.');
  const more = h('fieldset.helpers-areas', { hidden: true }, h('legend', { text: 'Czym się zajmują' }), AREAS.map((a) => row(...a)),
    row('emails', 'Widzą adresy e-mail klientów', 'Bez tego przy klientach widzą tylko nazwy kont.'));

  const list = h('div', { testid: 'helpers-list' }, spinner('Wczytywanie…'));
  const load = async () => {
    try {
      const { items } = await accounts.users({ role: 'helper', sort: 'name', limit: MAX }, signal);
      list.replaceChildren(items.length ? h('ul.groups-list', items.map((u) => h('li', { testid: 'helper-row', dataset: { id: u.id } },
        h('div.t-text', h('span.t-title', { text: u.name, title: u.name }), h('div.t-sub', { text: `${u.email}, ${u.last_active ? `ostatnio ${fmtAgo(u.last_active)}` : 'nikt się jeszcze nie zalogował'}` })),
        u.blocked ? h('span.badge.warn', { text: 'Zablokowane' }) : null,
        h('div.actions-inline', h('button.btn.sm', { type: 'button', testid: 'helper-manage', text: 'Zarządzaj', 'aria-label': `Zarządzaj kontem: ${u.name}`, on: { click: () => onManage(u, () => list.querySelector(`[data-id="${u.id}"] button`) || add) } })))))
        : h('p.muted', { testid: 'helpers-empty', text: 'Nie masz jeszcze pomocnika.' }));
    } catch (e) {
      if (signal.aborted) return;
      failed(e, 'Nie udało się wczytać pomocników');
      list.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
    }
  };
  const add = h('button.btn', { type: 'button', testid: 'helper-add' }, icon('plus'), 'Dodaj pomocnika');
  add.addEventListener('click', () => {
    const fresh = h('button.btn', { type: 'button', testid: 'helper-new', text: 'Załóż nowe konto', on: { click: () => { m.close(); onNew(); } } });
    const m = pickDialog({ title: 'Dodaj pomocnika', text: 'Wybierz konto osoby, która będzie odpowiadać klientom. Rolę odbierzesz jej w każdej chwili.', footer: fresh,
      load: async (q) => (await accounts.users({ q, role: 'user', blocked: 'false', sort: 'active', limit: 8 }, signal)).items.map((u) => ({ name: u.name, sub: u.email, value: u })),
      run: async (u) => {
        await accounts.updateUser(u.id, { helper: true });
        toast(`${u.name}: rola pomocnika`, { type: 'ok' });
        await Promise.all([load(), onChange()]);
      } });
  });

  accounts.helpers(signal).then(show).catch((e) => failed(e, 'Nie udało się wczytać ustawień pomocników'));
  load();
  return { load, el: h('section.card-panel', { testid: 'settings-helpers' }, h('div.panel-head', h('h2', { text: 'Pomocnicy' }), add),
    h('p.muted', { text: 'Pomocnik odpowiada klientom za Ciebie, na stronie „Obsługa”. Nie ma dostępu do ustawień, kont, kopii zapasowych ani haseł.' }), list, on, more) };
}
