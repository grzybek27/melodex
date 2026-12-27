// Ustawienia → Użytkownicy → „Kończące się dostępy”: komu niedługo minie pełny dostęp i przedłużanie wielu osób naraz (docs/API.md, /api/settings/ending).
import { accounts } from '../accounts-api.js';
import { h, debounce, fmtNum, plural, store } from '../util.js';
import { spinner } from '../components/ui.js';
import { openModal } from '../components/modal.js';
import { field } from '../components/form.js';
import { dayName } from '../components/access-fields.js';
import { toast } from '../components/toast.js';
import { segmented } from './me-history.js';

const PERIODS = [[7, '7 dni'], [14, '14 dni'], [30, '30 dni']], PAGE = 10;
const BY = [['30d', 'o 30 dni'], ['3m', 'o 3 miesiące'], ['1y', 'o rok'], ['date', 'do wybranego dnia'], ['forever', 'bez końca']];
const nPeople = (n) => plural(n, 'osoba', 'osoby', 'osób');
const nDays = (n) => plural(n, 'dzień', 'dni', 'dni');
const left = (n) => (n === 0 ? 'dzisiaj ostatni dzień' : n === 1 ? 'jeszcze 1 dzień' : n > 0 ? `jeszcze ${nDays(n)}` : n === -1 ? 'minął wczoraj' : `minął ${nDays(-n)} temu`);
const until = (day) => (day ? `do ${dayName(day)}` : 'bez końca');

/** {el, load()}; `onChange` po przedłużeniu odświeża resztę kart. */
export function endingCard(signal, failed, onChange) {
  let days = store.get('ending.days', 14), data = null, seq = 0;
  if (!PERIODS.some(([d]) => d === days)) days = 14;
  const picked = new Map(), shown = { soon: PAGE, ended: PAGE }; // id -> osoba z listy, na którą patrzy administrator

  const remind = h('input', { type: 'checkbox', testid: 'ending-reminder', disabled: true });
  remind.addEventListener('change', async () => {
    remind.disabled = true;
    try { await accounts.saveEnding(remind.checked); toast(remind.checked ? 'Przypomnienie włączone' : 'Przypomnienie wyłączone', { type: 'ok' }); } catch (e) { remind.checked = !remind.checked; failed(e, 'Nie udało się zapisać'); } finally { remind.disabled = false; }
  });
  const list = h('div', { testid: 'ending-list', tabindex: '-1', role: 'group', 'aria-label': 'Osoby z kończącym się dostępem' }, spinner('Wczytywanie…'));
  const total = h('b', { role: 'status', testid: 'ending-picked' });
  const bar = h('div.users-bulk', { testid: 'ending-bulk', hidden: true }, total, h('div.users-bulk-actions',
    h('button.btn.sm.primary', { type: 'button', testid: 'ending-extend', on: { click: () => extendDialog([...picked.values()]) } }, 'Przedłuż dostęp'),
    h('button.btn.sm.ghost', { type: 'button', testid: 'ending-clear', text: 'Odznacz', on: { click: () => { picked.clear(); draw(); list.focus({ preventScroll: true }); } } })));

  const sync = () => {
    bar.hidden = !picked.size;
    total.textContent = picked.size ? `Zaznaczono: ${nPeople(picked.size)}` : '';
    for (const box of list.querySelectorAll('input[data-id]')) box.checked = picked.has(Number(box.dataset.id));
    for (const all of list.querySelectorAll('input[data-all]')) {
      const items = data[all.dataset.all].items, n = items.filter((p) => picked.has(p.id)).length;
      all.checked = n === items.length; all.indeterminate = n > 0 && n < items.length;
    }
  };
  const pick = (people, on) => { for (const p of people) if (on) picked.set(p.id, p); else picked.delete(p.id); sync(); };

  function part(key, title, none) {
    const { items, total: count } = data[key];
    if (!items.length) return [h('h3', { text: title }), h('p.muted', { testid: `ending-${key}-empty`, text: none })];
    const all = h('input', { type: 'checkbox', testid: `ending-${key}-all`, dataset: { all: key }, on: { change: () => pick(items, all.checked) } });
    const more = h('button.btn.sm', { type: 'button', testid: `ending-${key}-more`, text: `Pokaż więcej (${fmtNum(items.length - shown[key])})`, hidden: items.length <= shown[key] });
    more.addEventListener('click', () => { const first = shown[key]; shown[key] += 50; draw(); list.querySelectorAll(`[data-part="${key}"] input[data-id]`)[first]?.focus(); });
    return [h('h3', { text: `${title}: ${fmtNum(count)}` }),
      count > items.length ? h('p.muted', { text: `Widać ${fmtNum(items.length)} osób z terminem najbliższym dzisiaj.` }) : null,
      items.length > 1 ? h('label.check-line.ending-all', all, h('span', { text: 'Zaznacz wszystkie' })) : null,
      h('ul.groups-list.ending-list', { dataset: { part: key } }, items.slice(0, shown[key]).map((p) => {
        const box = h('input', { type: 'checkbox', testid: 'ending-pick', dataset: { id: p.id }, on: { change: () => pick([p], box.checked) } });
        return h('li', { testid: 'ending-row', dataset: { id: p.id } }, h('label.ending-row', box,
          h('span.t-text', h('span.t-title', { text: p.name }), h('span.t-sub', { text: p.email }), p.group ? h('span.t-sub', { text: `Termin z grupy „${p.group}”` }) : null),
          h('span.ending-when', h('b', { text: until(p.access_until) }), h('span.muted', { text: left(p.days) }))));
      })), more];
  }
  function draw() {
    list.replaceChildren(...[...part('soon', 'Kończą się', `W ciągu ${days} dni nikomu nie kończy się dostęp.`), ...part('ended', 'Skończyły się', `W ostatnich ${days} dniach nikomu nie skończył się dostęp.`)].filter(Boolean));
    sync();
  }
  async function load() {
    const my = ++seq;
    try {
      const r = await accounts.ending(days, signal);
      if (my !== seq || signal.aborted) return;
      data = r;
      remind.checked = r.reminder; remind.disabled = false;
      const now = new Map([...r.soon.items, ...r.ended.items].map((p) => [p.id, p]));
      for (const id of picked.keys()) if (now.has(id)) picked.set(id, now.get(id)); else picked.delete(id);
      draw();
    } catch (e) {
      if (my !== seq || signal.aborted) return;
      failed(e, 'Nie udało się wczytać kończących się dostępów');
      if (!data) list.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
    }
  }

  // ---------- przedłużanie: najpierw widać, co się stanie, potem co się stało ----------
  function extendDialog(people) {
    const grouped = people.filter((p) => p.group), ids = people.map(({ id, access_until }) => ({ id, access_until }));
    const by = h('select.field', { id: 'ending-by', testid: 'ending-by', autofocus: true }, BY.map(([value, text]) => h('option', { value, text })));
    const day = field('ending-until', 'Ostatni dzień dostępu', { type: 'date', hint: 'Ten dzień liczy się cały. Dostępu, który trwa dłużej, to nie skróci.' });
    const leave = h('input', { type: 'checkbox', testid: 'ending-leave' });
    const plan = h('div', { testid: 'ending-plan' }), say = h('p.muted', { role: 'status', testid: 'ending-summary' }), err = h('p.field-error', { role: 'alert', testid: 'ending-error' });
    const yes = h('button.btn.primary', { type: 'button', testid: 'ending-yes', disabled: true, text: 'Przedłuż' });
    const no = h('button.btn.ghost', { type: 'button', testid: 'ending-no', text: 'Anuluj', on: { click: () => m.close() } });
    const choice = () => ({ people: ids, by: by.value, ...(by.value === 'date' ? { until: day.value } : {}), leave_group: leave.checked });
    const form = h('div.access-form', h('div.form-field', h('label.label', { for: 'ending-by', text: 'Przedłuż' }), by), day.el,
      grouped.length ? h('label.check-row', leave, h('span', h('b', { text: `Także osoby z grup (${fmtNum(grouped.length)})` }),
        h('span.muted', { text: 'Ich termin ustala grupa. Zostaną z niej wypisane, a limit pobrań się nie zmieni. Całą grupę przedłużysz w karcie „Grupy kont”.' }))) : null);
    const body = h('div.ending-dialog', form, say, plan, err);
    const rows = (r) => h('ul.ending-plan', r.people.map((p) => h('li', { testid: 'ending-plan-row', class: p.reason ? 'skip' : '' }, h('b', { text: p.name || 'Usunięte konto' }),
      p.reason ? h('span.muted', { text: `bez zmian: ${p.reason}` }) : h('span', `${until(p.from)} `, h('span', { 'aria-hidden': 'true', text: '→' }), h('span.sr-only', { text: ' zmieni się na ' }), ' ', h('b', { text: until(p.to) }), p.group ? h('span.muted', { text: `, poza grupą „${p.group}”` }) : null))));
    let turn = 0, ctrl = null;

    async function preview() {
      const my = ++turn;
      ctrl?.abort(); ctrl = new AbortController();
      yes.disabled = true; day.el.hidden = by.value !== 'date'; day.setError(''); err.textContent = '';
      if (by.value === 'date' && !day.value) { plan.replaceChildren(); say.textContent = 'Wybierz dzień.'; return; }
      try {
        const r = await accounts.extendAccess({ ...choice(), check: true }, ctrl.signal);
        if (my !== turn) return;
        plan.replaceChildren(rows(r));
        const skipped = r.people.length - r.changed;
        say.textContent = r.changed ? `Zmieni się: ${nPeople(r.changed)}${skipped ? `, bez zmian: ${fmtNum(skipped)}` : ''}. Dni dolicza się do obecnego terminu, a gdy już minął, od dzisiaj.` : 'Przy tym wyborze nikomu nic się nie zmieni.';
        yes.disabled = !r.changed;
        yes.textContent = r.changed ? `Przedłuż: ${nPeople(r.changed)}` : 'Przedłuż';
      } catch (e) {
        if (my !== turn || e.name === 'AbortError') return;
        plan.replaceChildren(); say.textContent = '';
        if (e.status === 401) { m.close(); failed(e); } else if (by.value === 'date' && e.status === 422) day.setError(e.message); else err.textContent = e.message;
      }
    }
    yes.addEventListener('click', async () => {
      turn++; ctrl?.abort();
      yes.disabled = by.disabled = day.input.disabled = leave.disabled = true; err.textContent = '';
      try {
        const r = await accounts.extendAccess({ ...choice(), check: false }), skipped = r.people.length - r.changed;
        form.remove();
        plan.replaceChildren(rows(r));
        say.className = ''; say.textContent = `Gotowe. Przedłużono dostęp: ${nPeople(r.changed)}${skipped ? `, bez zmian: ${fmtNum(skipped)}` : ''}.`;
        yes.remove(); no.textContent = 'Zamknij'; no.focus();
        picked.clear();
        await Promise.all([load(), onChange()]);
      } catch (e) {
        if (e.status === 401) { m.close(); failed(e); return; }
        err.textContent = e.message;
        yes.disabled = by.disabled = day.input.disabled = leave.disabled = false;
      }
    });
    by.addEventListener('change', preview);
    leave.addEventListener('change', preview);
    day.input.addEventListener('input', debounce(preview, 300));
    const m = openModal({ title: `Przedłuż dostęp: ${people.length === 1 ? people[0].name : nPeople(people.length)}`, testid: 'ending-dialog', body, footer: [no, yes],
      onClose: () => { turn++; ctrl?.abort(); queueMicrotask(() => { if (!document.activeElement || document.activeElement === document.body) list.focus({ preventScroll: true }); }); } });
    preview();
  }

  load();
  return { load, el: h('section.card-panel', { testid: 'settings-ending' },
    h('div.trends-head', h('h2', { text: 'Kończące się dostępy' }), segmented('Okres', PERIODS, days, (d) => { days = d; store.set('ending.days', d); Object.assign(shown, { soon: PAGE, ended: PAGE }); load(); }, 'ending-days')),
    h('p.muted', { text: 'Komu niedługo minie pełny dostęp i komu niedawno minął. Zaznacz osoby i przedłuż im dostęp jednym razem.' }),
    h('label.check-row', remind, h('span', h('b', { text: 'Przypominaj na Pulpicie' }), h('span.muted', { text: 'Pojawi się tam sprawa, gdy komuś dostęp skończy się w ciągu 7 dni.' }))), list, bar) };
}
