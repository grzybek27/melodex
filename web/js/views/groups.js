// Ustawienia → Użytkownicy: grupy kont. Grupa ustala dostęp, termin i limit pobrań wszystkich swoich członków (tylko administrator).
import { accounts } from '../accounts-api.js';
import { h, nTracks, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { openModal } from '../components/modal.js';
import { confirmDialog } from '../components/lists.js';
import { field, bindForm, required } from '../components/form.js';
import { dayName, daysField, limitField, limitName, untilField } from '../components/access-fields.js';
import { toast } from '../components/toast.js';

const nMembers = (n) => plural(n, 'konto', 'konta', 'kont');
/** „Pełne utwory, 30 dni od przypisania, 10 na dzień” */
export const groupRules = (g) => (g.can_download ? ['Pełne utwory', g.access_until && `do ${dayName(g.access_until)}`, g.days && `${plural(g.days, 'dzień', 'dni', 'dni')} od przypisania`, g.download_limit ? limitName(g.download_limit) : 'bez limitu pobrań'].filter(Boolean).join(', ') : 'Tylko demo');

/** Wybór grupy; `set(items, value)` podmienia listę. Wartość to id albo null. */
export function groupField(id, { label = 'Grupa', none = 'Bez grupy', hint = null } = {}) {
  const input = h('select.field', { id, testid: id, 'aria-describedby': `${id}-hint` });
  const rules = h('p.hint', { id: `${id}-hint`, testid: `${id}-hint` }), err = h('p.field-error', { role: 'alert', testid: `${id}-error` });
  let groups = [];
  const describe = () => { const g = groups.find((x) => x.id === Number(input.value)); rules.textContent = g ? groupRules(g) : hint || ''; };
  const read = () => Number(input.value) || null;
  const setError = (msg) => { err.textContent = msg || ''; };
  input.addEventListener('change', () => { setError(''); describe(); });
  return {
    el: h('div.form-field', h('label.label', { for: id, text: label }), input, rules, err), input, setError, read, check: () => [],
    set(items, value = read()) {
      groups = items;
      input.replaceChildren(h('option', { value: '', text: none }), ...items.map((g) => h('option', { value: String(g.id), text: g.name })));
      input.value = items.some((g) => g.id === value) ? String(value) : '';
      describe();
    },
  };
}

/** `onGroups(items)` po każdym wczytaniu, `onChange()` po zmianie, `onShow(id)` pokazuje członków na liście kont. */
export function groupsCard(signal, failed, { onGroups, onChange, onShow }) {
  const list = h('ul.groups-list', { testid: 'groups-list' }), body = h('div', spinner('Wczytywanie…'));
  const show = ({ items }) => {
    onGroups(items);
    document.dispatchEvent(new CustomEvent('melodex:groups', { detail: items })); // zakładki Ustawień powstają naraz, więc inne listy grup trzeba odświeżyć
    list.replaceChildren(...items.map((g) => h('li', { testid: 'group-row', dataset: { id: g.id } },
      h('div.t-text', h('span.t-title', { text: g.name, title: g.name }), h('div.t-sub', { text: groupRules(g) }), g.tracks ? h('div.t-sub', { testid: 'group-tracks', text: `Utwory tylko dla niej: ${nTracks(g.tracks)}` }) : null, g.note ? h('div.t-sub', { testid: 'group-note', text: g.note }) : null),
      h('div.actions-inline',
        h('button.btn.sm', { type: 'button', testid: 'group-members', disabled: !g.members, text: nMembers(g.members), 'aria-label': `${g.name}: pokaż na liście ${nMembers(g.members)}`, on: { click: () => onShow(g.id) } }),
        h('button.btn.sm', { type: 'button', testid: 'group-edit', text: 'Zmień', 'aria-label': `Zmień grupę: ${g.name}`, on: { click: () => dialog(g) } })))));
    body.replaceChildren(items.length ? list : h('p.muted', { testid: 'groups-empty', text: 'Nie masz jeszcze żadnej grupy.' }));
  };
  const load = async () => {
    try { show(await accounts.groups(signal)); } catch (e) {
      if (e.name === 'AbortError') return;
      failed(e, 'Nie udało się wczytać grup');
      body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
    }
  };
  const add = h('button.btn', { type: 'button', testid: 'group-add', on: { click: () => dialog(null) } }, icon('plus'), 'Dodaj grupę');
  const back = (g) => (g && list.querySelector(`[data-id="${g.id}"] [data-testid="group-edit"]`) || add).focus();

  function dialog(g) {
    const name = field('group-name', 'Nazwa', { value: g?.name, maxlength: 40, autocomplete: 'off', autofocus: true });
    const note = field('group-note-text', 'Notatka (opcjonalnie)', { value: g?.note, maxlength: 200, autocomplete: 'off', hint: 'Widzą ją tylko administratorzy.' });
    const full = h('input', { type: 'checkbox', testid: 'group-full', checked: g?.can_download });
    const visible = h('input', { type: 'checkbox', testid: 'group-visible', checked: g?.visible });
    const term = h('select.field', { id: 'group-term', testid: 'group-term' }, [['', 'Bez końca'], ['day', 'Do wybranego dnia'], ['days', 'Przez kilka dni od przypisania']].map(([value, text]) => h('option', { value, text })));
    term.value = g?.access_until ? 'day' : g?.days ? 'days' : '';
    const until = untilField('group-until', g?.access_until), days = daysField('group-days', g?.days, { empty: '', hint: 'Dzień przypisania jest dodatkowo. Ponowne przypisanie do tej samej grupy liczy dni od nowa.' }), limit = limitField('group-limit', g?.download_limit);
    const more = h('div.access-form', h('div.form-field', h('label.label', { for: 'group-term', text: 'Jak długo' }), term), until.el, days.el, limit.el);
    const sync = () => { more.hidden = !full.checked; until.el.hidden = term.value !== 'day'; days.el.hidden = term.value !== 'days'; };
    for (const el of [full, term]) el.addEventListener('change', sync);
    sync();
    const save = h('button.btn.primary', { type: 'submit', testid: 'group-save' }, icon('check'), g ? 'Zapisz zmiany' : 'Utwórz grupę');
    const drop = g && h('button.btn.ghost', { type: 'button', testid: 'group-delete', on: { click: () => { m.close(); confirmDialog({
      title: 'Usunąć grupę?', text: `Grupa „${g.name}” zniknie. ${g.members ? `Należące do niej konta (${g.members}) zachowają obecny dostęp i limit, a potem ustawisz je osobno.` : 'Nie należy do niej żadne konto.'}${g.tracks ? ` Utwory, które widziała tylko ta grupa, zostaną ukryte, a nie pokazane wszystkim. Znajdziesz je w Ustawienia → Biblioteka.` : ''}`, label: 'Usuń grupę',
      run: async () => { await accounts.deleteGroup(g.id); toast(`Usunięto grupę „${g.name}”`, { type: 'ok' }); await Promise.all([load(), onChange()]); back(null); },
    }); } } }, icon('trash'), 'Usuń');
    const form = h('form.dialog-form', { testid: 'group-form', novalidate: true }, name.el, note.el,
      h('label.check-row', full, h('span', h('b', { text: 'Pełny dostęp' }), h('span.muted', { text: 'Całe utwory i pobieranie. Bez tego członkowie słuchają fragmentów demo.' }))), more,
      h('label.check-row', visible, h('span', h('b', { text: 'Pokaż nazwę grupy jej członkom' }), h('span.muted', { text: 'Zobaczą ją w „Moje konto”. Listy członków nie widzi nikt poza administratorami.' }))),
      g?.members ? h('p.hint', { testid: 'group-warning', text: `Zmiana zasad od razu obejmie wszystkich w grupie: ${nMembers(g.members)}.` }) : null, h('div.actions-inline', save, drop));
    const m = openModal({ title: g ? 'Zmień grupę' : 'Nowa grupa', testid: 'group-dialog', body: form, onClose: () => back(g) });
    bindForm(form, save, {
      check: () => [required(name, 'Wpisz nazwę grupy.'), ...(full.checked ? [
        ...(term.value === 'day' ? [...until.check(), [until.field, !until.read() && 'Wybierz dzień.']] : []),
        ...(term.value === 'days' ? [...days.check(), [days.field, !days.read() && 'Wpisz liczbę dni.']] : []), ...limit.check()] : [])].filter(([f, msg], i, all) => msg || !all.some(([g2, m2]) => g2 === f && m2)),
      send: async () => {
        const rules = full.checked ? { can_download: true, access_until: term.value === 'day' ? until.read() : null, days: term.value === 'days' ? days.read() : null, download_limit: limit.read() } : { can_download: false };
        const r = await accounts.saveGroup(g?.id, { name: name.value.trim(), note: note.value.trim(), visible: visible.checked, ...rules });
        show(r);
        m.close();
        toast(g ? 'Zapisano grupę' : 'Utworzono grupę. Konta przypiszesz do niej na liście niżej.', { type: 'ok' });
        await onChange();
      },
      onError: (e) => { if (e.status === 401) { m.close(); failed(e); } return /nazw/i.test(e.message) ? [name, e.message] : /dzień/.test(e.message) ? [until.field, e.message] : null; },
    });
  }
  load();
  return { load, el: h('section.card-panel', { testid: 'settings-groups' }, h('div.panel-head', h('h2', { text: 'Grupy' }), add),
    h('p.muted', { text: 'Dostęp, termin i limit pobrań ustawiasz raz dla całej grupy, na przykład „DJ-e” albo „Stali klienci”.' }), body) };
}
