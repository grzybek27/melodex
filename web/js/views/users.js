// Ustawienia → Użytkownicy: liczby, zakładanie kont, lista ze zmianami zbiorczymi i dziennik zmian (tylko administrator).
import { saveBlob } from '../api.js';
import { accounts } from '../accounts-api.js';
import { previewCard } from '../components/preview.js';
import { h, debounce, plural, fmtAgo, fmtDate, fmtNum } from '../util.js';
import { icon } from '../components/icons.js';
import { avatar } from '../components/avatar.js';
import { emptyState, spinner } from '../components/ui.js';
import { confirmDialog } from '../components/lists.js';
import { csvCell } from '../components/list-files.js';
import { toast, toastError } from '../components/toast.js';
import { session } from '../session.js';
import { accessName, accessNotes, daysField, limitField, limitName, untilField, valid } from '../components/access-fields.js';
import { bindForm } from '../components/form.js';
import { createDialog, manageDialog, roleName } from './user-dialog.js';
import { importUsersDialog } from './users-import.js';
import { groupField, groupsCard } from './groups.js';
import { helpersCard } from './helpers-settings.js';
import { joiningSettings } from './joining-settings.js';
import { endingCard } from './ending.js';
import { sharingCard } from './sharing-settings.js';

const PAGE = 25, LOG_PAGE = 10;
const BULK_MAX = 500, EXPORT_PAGE = 1000; // tyle przyjmuje serwer
const nAccounts = (n) => plural(n, 'konto', 'konta', 'kont');

export function usersSettings(signal, onExpired) {
  const failed = (e, prefix) => { if (e.name === 'AbortError') return; if (e.status === 401) onExpired(); else toastError(e, prefix); };
  const summary = summaryCard(signal, failed), log = logCard(signal, failed);
  const defaults = defaultsCard(signal, failed);
  const ending = endingCard(signal, failed, () => Promise.all([list.load(), summary.load(), log.load(), groups.load()]));
  const list = listCard(signal, failed, onExpired, () => Promise.all([summary.load(), log.load(), groups.load(), ending.load(), helpers.load()]));
  const helpers = helpersCard(signal, failed, {
    onManage: (u, back) => manageDialog(u, { onChange: list.refresh, onExpired, onClose: () => back().focus() }),
    onNew: () => createDialog({ onChange: list.refresh, onExpired, helper: true }),
    onChange: () => Promise.all([list.load(), log.load()]),
  });
  const groups = groupsCard(signal, failed, {
    onGroups: (items) => { defaults.setGroups(items); list.setGroups(items); },
    onChange: () => Promise.all([list.load(), summary.load(), log.load(), ending.load()]),
    onShow: list.showGroup,
  });
  const [asks, codes] = joiningSettings(signal, onExpired, () => Promise.all([list.load(), summary.load(), log.load(), groups.load(), ending.load()]));
  const sharing = sharingCard(signal, failed, (u, back) => manageDialog(u, { onChange: list.refresh, onExpired, onClose: () => { sharing.load(); back().focus(); } }));
  return [asks, previewCard(), ending.el, sharing.el, summary.el, defaults.el, groups.el, helpers.el, codes, list.el, log.el];
}

// ---------- liczby i rejestracja ----------
function summaryCard(signal, failed) {
  const values = {};
  const tile = (key, label, sub) => h('div.kpi', { testid: `users-kpi-${key}` }, h('div.kpi-label', { text: label }), values[key] = h('div.kpi-value', { text: '–' }), sub ? h('div.kpi-sub', { text: sub }) : null);
  const load = async () => {
    try {
      const r = await accounts.usersSummary(signal);
      for (const [key, el] of Object.entries(values)) el.textContent = fmtNum(r[key]);
    } catch (e) { failed(e, 'Nie udało się policzyć kont'); }
  };

  const reg = h('input', { type: 'checkbox', id: 'accounts-registration', testid: 'accounts-registration', disabled: true });
  accounts.settings().then((s) => { reg.checked = s.registration; reg.disabled = false; }).catch((e) => failed(e, 'Nie udało się wczytać ustawień kont'));
  reg.addEventListener('change', async () => {
    reg.disabled = true;
    try {
      session.registration = (await accounts.saveSettings({ registration: reg.checked })).registration;
      toast(session.registration ? 'Zakładanie kont włączone' : 'Zakładanie kont wyłączone', { type: 'ok' });
    } catch (e) { reg.checked = !reg.checked; failed(e, 'Nie udało się zapisać'); } finally { reg.disabled = false; }
  });

  const own = h('input', { type: 'checkbox', testid: 'accounts-data-export', disabled: true });
  accounts.settings().then((s) => { own.checked = s.data_export; own.disabled = false; }).catch(() => {}); // o błędzie mówi już przełącznik wyżej
  own.addEventListener('change', async () => {
    own.disabled = true;
    try {
      own.checked = (await accounts.saveSettings({ data_export: own.checked })).data_export;
      if (own.checked) session.features.add('my-data'); else session.features.delete('my-data');
      toast(own.checked ? 'Klienci mogą pobrać swoje dane' : 'Pobieranie danych wyłączone', { type: 'ok' });
    } catch (e) { own.checked = !own.checked; failed(e, 'Nie udało się zapisać'); } finally { own.disabled = false; }
  });

  load();
  return { load, el: h('section.card-panel', { testid: 'settings-users-summary' }, h('h2', { text: 'Podsumowanie' }),
    h('div.kpis.users-kpis', { testid: 'users-kpis' }, tile('total', 'Wszystkie konta'), tile('new', 'Nowe', 'ostatnie 30 dni'), tile('active', 'Aktywne', 'ostatnie 30 dni'),
      tile('full', 'Pełny dostęp', 'z administratorami'), tile('blocked', 'Zablokowane')),
    h('label.check-row', reg, h('span', h('b', { text: 'Każdy może założyć konto' }), h('span.muted', { text: 'Po wyłączeniu istniejące konta działają dalej, a nowe dodajesz tylko Ty.' }))),
    h('label.check-row', own, h('span', h('b', { text: 'Klient może pobrać swoje dane' }), h('span.muted', { text: 'Przycisk na jego koncie daje plik ze wszystkim, co sklep o nim ma. Ty tego pliku nie widzisz. Po wyłączeniu o takie dane klient musi poprosić Ciebie.' })))) };
}

// ---------- od czego zaczyna nowe konto ----------
function defaultsCard(signal, failed) {
  const body = h('div', spinner('Wczytywanie…'));
  const group = groupField('defaults-group', { label: 'Grupa nowych kont', hint: 'Możesz wybrać grupę albo ustawić dostęp tutaj.' });
  let groups = null, chosen = null, sync = () => {};
  const setGroups = (items) => { groups = items; group.set(items, chosen); sync(); };
  accounts.settings().then(({ new_access: a }) => {
    if (signal.aborted) return;
    const full = h('input', { type: 'checkbox', testid: 'defaults-full', checked: a.can_download });
    const days = daysField('defaults-days', a.days), limit = limitField('defaults-limit', a.download_limit);
    const more = h('div.access-form', { hidden: !a.can_download }, days.el, limit.el);
    const fullRow = h('label.check-row', full, h('span', h('b', { text: 'Pełny dostęp od razu' }), h('span.muted', { text: 'Każdy, kto założy konto, będzie słuchać całych utworów i je pobierać. Bez tego zaczyna od fragmentów demo.' })));
    chosen = a.group_id || null;
    sync = () => { group.el.hidden = !groups?.length; fullRow.hidden = !!group.read(); more.hidden = fullRow.hidden || !full.checked; };
    if (groups) group.set(groups, chosen);
    full.addEventListener('change', sync);
    group.input.addEventListener('change', () => { chosen = group.read(); sync(); });
    sync();
    const save = h('button.btn', { type: 'submit', testid: 'defaults-save' }, icon('check'), 'Zapisz');
    const form = h('form.access-form', { testid: 'defaults-form', novalidate: true }, group.el, fullRow, more, h('div.actions-inline', save));
    bindForm(form, save, {
      check: () => (full.checked && !group.read() ? [...days.check(), ...limit.check()] : []),
      send: async () => {
        await accounts.saveSettings({ new_access: group.read() ? { group_id: group.read() } : full.checked ? { can_download: true, days: days.read(), download_limit: limit.read() } : { can_download: false } });
        toast('Zapisano. Dotyczy tylko nowych kont.', { type: 'ok' });
      },
      onError: (e) => { if (e.status === 401) failed(e); return null; },
    });
    body.replaceChildren(form);
  }).catch((e) => { if (signal.aborted) return; failed(e, 'Nie udało się wczytać ustawień kont'); body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message })); });
  return { setGroups, el: h('section.card-panel', { testid: 'settings-users-defaults' }, h('h2', { text: 'Dostęp nowych kont' }),
    h('p.muted', { text: 'Istniejących kont to nie zmienia. Ich dostęp ustawisz przy koncie albo zbiorczo na liście niżej.' }), body) };
}

// ---------- lista kont ----------
function listCard(signal, failed, onExpired, refreshOthers) {
  const search = h('input.field', { type: 'search', id: 'users-search', testid: 'users-search', placeholder: 'Nazwa lub e-mail', autocomplete: 'off', maxlength: 200 });
  const choice = (testid, label, options) => h('select.field', { testid, 'aria-label': label }, options.map(([value, text]) => h('option', { value, text })));
  const filters = {
    role: choice('users-role', 'Rola', [['', 'Każda rola'], ['user', 'Użytkownicy'], ['helper', 'Pomocnicy'], ['admin', 'Administratorzy']]),
    access: choice('users-access', 'Dostęp do utworów', [['', 'Każdy dostęp'], ['full', 'Pełne utwory'], ['demo', 'Tylko demo']]),
    blocked: choice('users-blocked', 'Blokada', [['', 'Z blokadą i bez'], ['false', 'Niezablokowane'], ['true', 'Zablokowane']]),
    activity: choice('users-activity', 'Aktywność', [['', 'Każda aktywność'], ['active', 'Aktywne w ostatnich 30 dniach'], ['inactive', 'Nieaktywne ponad 30 dni'], ['never', 'Nikt się nie zalogował']]),
    group: choice('users-group', 'Grupa', [['', 'Każda grupa']]),
  };
  let groups = [];
  const setGroups = (items) => {
    const was = filters.group.value;
    groups = items;
    filters.group.replaceChildren(...[['', 'Każda grupa'], ['0', 'Bez grupy'], ...items.map((g) => [String(g.id), g.name])].map(([value, text]) => h('option', { value, text })));
    filters.group.value = was;
    if (filters.group.selectedIndex < 0) { filters.group.value = ''; restart(); } // wybraną grupę właśnie usunięto
    filters.group.hidden = groupBtn.hidden = !items.length;
  };
  const showGroup = (id) => {
    search.value = '';
    Object.values(filters).forEach((f) => { f.value = ''; });
    filters.group.value = String(id);
    restart();
    el.scrollIntoView({ block: 'start' });
    filters.group.focus({ preventScroll: true });
  };
  const sort = choice('users-sort', 'Kolejność', [['newest', 'Najnowsze'], ['name', 'Według nazwy'], ['active', 'Ostatnio aktywne']]);
  const count = h('p.muted', { testid: 'users-count', role: 'status' });
  const state = h('div', spinner('Wczytywanie kont…'));
  const rows = h('tbody', { role: 'rowgroup' });
  const table = h('table.users-table', { role: 'table', testid: 'users-list', 'aria-label': 'Konta', hidden: true },
    h('thead', { role: 'rowgroup' }, h('tr', { role: 'row' }, ['Zaznaczenie', 'Konto', 'Rola', 'Dostęp', 'Ostatnio aktywne', 'Utworzone', 'Działania']
      .map((text, i) => h('th', { role: 'columnheader', scope: 'col' }, i % 6 ? text : h('span.sr-only', { text }))))), rows);
  let items = [], offset = 0, seq = 0;
  const picked = new Set(); // tylko z bieżących filtrów, żeby nie zmieniać kont, których nie widać na liście

  const query = () => ({ q: search.value.trim(), ...Object.fromEntries(Object.entries(filters).map(([k, el]) => [k, el.value])) });
  const filtered = () => Object.values(query()).some(Boolean);

  async function load() {
    const my = ++seq;
    try {
      const r = await accounts.users({ ...query(), sort: sort.value, limit: PAGE, offset }, signal);
      if (my !== seq) return; // nowsze zapytanie jest już w drodze
      if (!r.items.length && offset) { offset = Math.max(0, Math.ceil(r.total / PAGE) - 1) * PAGE; await load(); return; } // ostatnia strona właśnie zniknęła
      items = r.items;
      draw(r.total);
    } catch (e) {
      if (my !== seq || e.name === 'AbortError') return;
      if (e.status === 401) { onExpired(); return; }
      table.hidden = pager.hidden = true;
      count.textContent = '';
      state.replaceChildren(emptyState('error', 'Nie udało się wczytać kont', e.message, h('button.btn', { type: 'button', testid: 'users-retry', text: 'Spróbuj ponownie', on: { click: load } })));
    }
  }
  const refresh = () => Promise.all([load(), refreshOthers()]);
  const restart = () => { offset = 0; picked.clear(); load(); };

  function draw(total) {
    const held = rows.contains(document.activeElement) && document.activeElement;
    const at = held && [held.closest('tr').dataset.id, held.dataset.testid];
    const pages = Math.ceil(total / PAGE);
    count.textContent = nAccounts(total) + (pages > 1 ? `, widoczne ${fmtNum(offset + 1)}–${fmtNum(offset + items.length)}` : '');
    state.replaceChildren(...(items.length ? [] : [emptyState('user', 'Brak kont', filtered() ? 'Nic nie pasuje do wyszukiwania i filtrów.' : 'Nikt nie ma jeszcze konta.')]));
    table.hidden = !items.length;
    rows.replaceChildren(...items.map(row));
    clear.hidden = !filtered();
    pager.hidden = pages < 2;
    prev.disabled = !offset;
    next.disabled = offset + PAGE >= total;
    where.textContent = `Strona ${fmtNum(offset / PAGE + 1)} z ${fmtNum(pages)}`;
    if (at) focusRow(...at);
    drawPicked();
  }
  const focusRow = (id, testid) => rows.querySelector(`tr[data-id="${id}"] [data-testid="${testid}"]`)?.focus();

  function row(u) {
    const self = u.id === session.user?.id;
    const check = h('input', { type: 'checkbox', testid: 'user-pick', disabled: self, checked: picked.has(u.id), title: self ? 'Własnego konta nie zmienisz zbiorczo' : null, 'aria-label': `Zaznacz: ${u.name}` });
    check.addEventListener('change', () => { if (check.checked) picked.add(u.id); else picked.delete(u.id); drawPicked(); });
    const manage = h('button.btn.sm', { type: 'button', testid: 'user-manage', text: 'Zarządzaj', 'aria-label': `Zarządzaj kontem: ${u.name}` });
    manage.addEventListener('click', () => manageDialog(u, { onChange: refresh, onExpired, onClose: () => focusRow(u.id, 'user-manage') }));
    const cell = (label, ...kids) => h('td', { role: 'cell', 'data-label': label }, h('div', kids));
    return h('tr', { role: 'row', testid: 'user-row', dataset: { id: u.id }, class: u.blocked ? 'blocked' : '' },
      h('td.u-check', { role: 'cell' }, h('label.u-pick', check)),
      h('td.u-who', { role: 'cell' }, h('div', avatar(u), h('div.t-text', h('span.t-title', { text: u.name, title: u.name }), h('div.t-sub', { text: u.email, title: u.email })))),
      cell('Rola', u.role === 'admin' || u.helper ? h('span.badge', { text: roleName(u) }) : roleName(u)),
      cell('Dostęp', accessName(u), u.group ? h('span.access-more', { testid: 'user-row-group', text: `grupa: ${u.group.name}` }) : null, accessNotes(u).map((text) => h('span.access-more', { text })), u.blocked ? h('span.badge.warn', { text: 'Zablokowane' }) : null),
      cell('Ostatnio aktywne', u.last_active ? h('span', { text: fmtAgo(u.last_active), title: fmtDate(u.last_active, true) }) : 'nigdy'),
      cell('Utworzone', h('span', { text: fmtDate(u.created_at), title: fmtDate(u.created_at, true) })),
      h('td.u-act', { role: 'cell' }, manage));
  }

  // --- zaznaczanie i zmiany zbiorcze ---
  const all = h('input', { type: 'checkbox', testid: 'users-pick-page' });
  const allRow = h('label.check-line', all, h('span', { text: 'Zaznacz wszystkie na tej stronie' }));
  all.addEventListener('change', () => {
    for (const box of rows.querySelectorAll('input:not(:disabled)')) {
      const id = Number(box.closest('tr').dataset.id);
      box.checked = all.checked;
      if (all.checked) picked.add(id); else picked.delete(id);
    }
    drawPicked();
  });
  function drawPicked() {
    const boxes = [...rows.querySelectorAll('input:not(:disabled)')], on = boxes.filter((b) => b.checked).length;
    for (const tr of rows.children) tr.classList.toggle('picked', tr.querySelector('input').checked);
    all.checked = on > 0 && on === boxes.length;
    all.indeterminate = on > 0 && on < boxes.length;
    allRow.hidden = !boxes.length;
    bar.hidden = !picked.size;
    sum.textContent = `Zaznaczono: ${fmtNum(picked.size)}`;
  }
  const result = h('div.users-result', { role: 'alert', testid: 'users-result', hidden: true });
  function report(r, done) {
    const text = `Zmieniono: ${fmtNum(r.changed)}.${r.unchanged ? ` Bez zmian, bo już tak było: ${fmtNum(r.unchanged)}.` : ''}`;
    result.hidden = !r.failed.length;
    if (!r.failed.length) { toast(`${done}. ${text}`, { type: 'ok' }); return; }
    result.replaceChildren(h('p', h('b', { text: `Nie udało się zmienić: ${fmtNum(r.failed.length)}. ` }), text),
      h('ul', r.failed.map((f) => h('li', h('b', { text: f.name || `Konto nr ${f.id}` }), `: ${f.reason}`))),
      h('button.btn.sm', { type: 'button', testid: 'users-result-close', text: 'Zamknij', on: { click: () => { result.hidden = true; } } }));
  }
  /** `ask()`: dodatkowe pola okna, {parts, change()}. */
  const bulk = (testid, label, change, text, done, ask = null) => h('button.btn', { type: 'button', testid, text: label, on: { click: () => {
    if (picked.size > BULK_MAX) { toast(`Naraz można zmienić najwyżej ${BULK_MAX} kont`, { type: 'error' }); return; }
    const more = ask?.();
    confirmDialog({ title: `${label}: ${nAccounts(picked.size)}${more ? '' : '?'}`, text, label, fields: more?.parts.map((p) => p.el), run: async () => {
      if (more && !valid(...more.parts)) return false;
      const r = await accounts.updateUsers([...picked], { ...change, ...more?.change() });
      picked.clear();
      report(r, done);
      await refresh();
      return true;
    } });
  } } });
  const askUntil = () => { const f = untilField('bulk-until'); return { parts: [f], change: () => ({ access_until: f.read() }) }; };
  const askLimit = () => { const f = limitField('bulk-limit-count'); return { parts: [f], change: () => ({ download_limit: f.read() }) }; };
  const askGroup = () => { const f = groupField('bulk-group-id', { hint: 'Konta wyjdą z grupy, ale zachowają obecny dostęp i limit.' }); f.set(groups); return { parts: [f], change: () => ({ group_id: f.read() }) }; };
  const groupBtn = bulk('bulk-group', 'Przypisz do grupy', {}, 'Zasady grupy zastąpią dotychczasowy dostęp, termin i limit zaznaczonych kont.', 'Zmieniono grupę', askGroup);
  groupBtn.hidden = filters.group.hidden = true;
  const sum = h('b', { role: 'status', testid: 'users-picked' });
  const bar = h('div.users-bulk', { role: 'group', 'aria-label': 'Zmiany zaznaczonych kont', testid: 'users-bulk', hidden: true }, sum,
    h('button.btn.ghost', { type: 'button', testid: 'users-pick-clear', text: 'Odznacz', on: { click: () => { picked.clear(); rows.querySelectorAll('input').forEach((b) => { b.checked = false; }); drawPicked(); } } }),
    h('div.users-bulk-actions', groupBtn,
      bulk('bulk-access-on', 'Daj pełny dostęp', { can_download: true }, 'Zaznaczone osoby będą mogły słuchać całych utworów i je pobierać. Ich dotychczasowy termin zastąpi ten.', 'Dano pełny dostęp', askUntil),
      bulk('bulk-access-off', 'Zabierz pełny dostęp', { can_download: false }, 'Zaznaczonym osobom zostaną krótkie fragmenty demo.', 'Zabrano pełny dostęp'),
      bulk('bulk-limit', 'Ustaw limit pobrań', {}, 'Ile utworów każda z zaznaczonych osób może pobrać. Puste pole zdejmuje limit.', 'Zapisano limit', askLimit),
      bulk('bulk-block', 'Zablokuj', { blocked: true }, 'Zaznaczone osoby zostaną od razu wylogowane i nie zalogują się, dopóki ich nie odblokujesz.', 'Konta zablokowane'),
      bulk('bulk-unblock', 'Odblokuj', { blocked: false }, 'Zaznaczone osoby będą mogły znowu się zalogować.', 'Konta odblokowane')));

  // --- strony ---
  const turn = (by) => async () => { offset += by; await load(); count.scrollIntoView({ block: 'start' }); };
  const prev = h('button.btn', { type: 'button', testid: 'users-prev', on: { click: turn(-PAGE) } }, icon('chevronLeft'), 'Poprzednia');
  const next = h('button.btn', { type: 'button', testid: 'users-next', on: { click: turn(PAGE) } }, 'Następna', icon('chevronRight'));
  const where = h('span', { testid: 'users-page' });
  const pager = h('nav.users-pager', { 'aria-label': 'Strony listy kont', hidden: true }, prev, where, next);

  // --- eksport i nowe konto ---
  const exportBtn = h('button.btn', { type: 'button', testid: 'users-export' }, icon('download'), 'Eksport CSV');
  exportBtn.addEventListener('click', async () => {
    exportBtn.disabled = true;
    try {
      const found = new Map(); // po id, bo konto usunięte w trakcie przesuwa strony
      for (let at = 0, total = 1; at < total; at += EXPORT_PAGE) {
        const r = await accounts.users({ ...query(), sort: 'oldest', limit: EXPORT_PAGE, offset: at }, signal);
        r.items.forEach((u) => found.set(u.id, u));
        total = r.total;
      }
      saveBlob(new Blob([usersCsv([...found.values()])], { type: 'text/csv;charset=utf-8' }), `melodex-konta-${stamp(new Date()).slice(0, 10)}.csv`);
      toast(`Zapisano ${nAccounts(found.size)}${filtered() ? ' (tylko pasujące do filtrów)' : ''}`, { type: 'ok' });
    } catch (e) { failed(e, 'Nie udało się przygotować pliku'); } finally { exportBtn.disabled = false; }
  });
  const add = h('button.btn.primary', { type: 'button', testid: 'user-create', on: { click: () => createDialog({ onChange: refresh, onExpired }) } }, icon('plus'), 'Dodaj konto');
  const many = h('button.btn', { type: 'button', testid: 'users-import-open', on: { click: () => importUsersDialog({ onChange: refresh, onExpired }) } }, icon('upload'), 'Dodaj z pliku');
  const clear = h('button.btn.ghost', { type: 'button', testid: 'users-clear', text: 'Wyczyść filtry', hidden: true, on: { click: () => { search.value = ''; Object.values(filters).forEach((f) => { f.value = ''; }); restart(); search.focus(); } } });

  search.addEventListener('input', debounce(restart, 250));
  for (const f of Object.values(filters)) f.addEventListener('change', restart);
  sort.addEventListener('change', () => { offset = 0; load(); });
  load();
  const el = h('section.card-panel', { testid: 'settings-users' },
    h('div.panel-head', h('h2', { text: 'Konta' }), h('div.actions-inline', exportBtn, many, add)),
    h('label.label', { for: 'users-search', text: 'Szukaj konta' }), search,
    h('div.users-filters', { role: 'group', 'aria-label': 'Filtry i kolejność' }, Object.values(filters), sort, clear),
    result, count, allRow, state, h('div.users-box', table), bar, pager);
  return { el, load, refresh, setGroups, showGroup };
}

// ---------- plik CSV ----------
/** „2026-12-27 10:00” w czasie przeglądarki; arkusze rozpoznają to jako datę. */
const stamp = (at) => (at ? new Date(at).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' }) : '');
function usersCsv(items) {
  const lines = items.map((u) => [u.name, u.email, roleName(u), u.group?.name || '', accessName(u), u.access_until || '', u.download_limit ? limitName(u.download_limit) : '', u.blocked ? 'tak' : 'nie', stamp(u.created_at), stamp(u.last_active)]);
  return '\ufeff' + [['Nazwa', 'E-mail', 'Rola', 'Grupa', 'Dostęp', 'Pełny dostęp do dnia', 'Limit pobrań', 'Zablokowane', 'Utworzone', 'Ostatnio aktywne'], ...lines].map((line) => `${line.map(csvCell).join(';')}\r\n`).join('');
}

// ---------- dziennik ----------
export const ACTIONS = {
  created: 'Utworzono konto', request_declined: 'Odmówiono pełnego dostępu', codes_created: 'Utworzono kody', code_used: 'Użyto kodu', group_on: 'Przypisano do grupy', group_off: 'Wypisano z grupy', group_created: 'Utworzono grupę', group_changed: 'Zmieniono grupę', group_deleted: 'Usunięto grupę', role_admin: 'Nadano rolę administratora', role_user: 'Odebrano rolę administratora', helper_on: 'Nadano rolę pomocnika', helper_off: 'Odebrano rolę pomocnika', access_on: 'Dano pełny dostęp', access_off: 'Zabrano pełny dostęp', limit_on: 'Ustawiono limit pobrań', limit_off: 'Zdjęto limit pobrań',
  blocked: 'Zablokowano konto', unblocked: 'Odblokowano konto', reset_link: 'Utworzono link do nowego hasła', sessions_ended: 'Wylogowano z urządzeń', deleted: 'Usunięto konto', comment_deleted: 'Usunięto komentarz', request_deleted: 'Usunięto zgłoszenie utworu',
};
function logCard(signal, failed) {
  const list = h('ul.users-log', { testid: 'users-log' }), empty = h('p.muted', { text: 'Nie ma jeszcze żadnych zmian.', hidden: true });
  const more = h('button.btn', { type: 'button', testid: 'users-log-more', text: 'Pokaż starsze', hidden: true });
  let items = [], seq = 0;
  async function load(older = false) {
    const my = ++seq;
    try {
      const r = await accounts.usersLog({ limit: LOG_PAGE, offset: older ? items.length : 0 }, signal);
      if (my !== seq) return;
      items = older ? [...items, ...r.items.filter((e) => !items.some((x) => x.id === e.id))] : r.items;
      list.replaceChildren(...items.map((e) => h('li', { testid: 'users-log-row' }, h('div', `${ACTIONS[e.action] || e.action}${e.detail ? ` ${e.detail}` : ''}: `, h('b', { text: e.target })),
        h('div.muted', { text: `${e.actor}, ${fmtDate(e.at, true)}` }))));
      empty.hidden = !!items.length;
      more.hidden = items.length >= r.total;
    } catch (e) { if (my === seq) failed(e, 'Nie udało się wczytać dziennika zmian'); }
  }
  more.addEventListener('click', () => load(true));
  load();
  return { load: () => load(), el: h('section.card-panel', { testid: 'settings-users-log' }, h('h2', { text: 'Zmiany na kontach' }),
    h('p.muted', { text: 'Co zrobili administratorzy i pomocnicy: zmiany na kontach, odmowy oraz usunięte komentarze i zgłoszenia utworów. Zostaje 1000 ostatnich wpisów. Inne zmiany w sklepie są w Systemie, w karcie „Dziennik zmian”.' }), empty, list, more) };
}
