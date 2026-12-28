// Ustawienia → Użytkownicy: prośby o dostęp (tę kartę ma też pomocnik) i kody dostępu.
import { accounts } from '../accounts-api.js';
import { saveBlob } from '../api.js';
import { h, fmtAgo, fmtDate, fmtNum, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { openModal } from '../components/modal.js';
import { confirmDialog } from '../components/lists.js';
import { copyText, pageUrl } from '../components/copy-field.js';
import { csvCell } from '../components/list-files.js';
import { field, bindForm } from '../components/form.js';
import { dayName, daysField, limitField, limitName, untilField, valid } from '../components/access-fields.js';
import { toast, toastError } from '../components/toast.js';
import { session } from '../session.js';
import { groupField } from './groups.js';

const PAGE = 20, STATE = { active: 'Działa', off: 'Wyłączony', expired: 'Po terminie', used: 'Wykorzystany' };
const codeHref = (c) => pageUrl(`#/kod/${encodeURIComponent(c.code)}`);
const gives = (c) => (c.group ? `grupa: ${c.group.name}` : [c.days ? `pełny dostęp na ${plural(c.days, 'dzień', 'dni', 'dni')}` : 'pełny dostęp bez końca', c.download_limit ? limitName(c.download_limit) : 'bez limitu pobrań'].join(', '));
const useCount = (c) => (c.max_uses === null ? `Użycia: ${fmtNum(c.used)}, bez ograniczeń` : `Użycia: ${fmtNum(c.used)} z ${fmtNum(c.max_uses)}`);

/** Prośby o pełny dostęp. Kartę ma też pomocnik, więc grupy przychodzą razem z prośbami, a włącznik (`head`) dokłada tylko administrator. */
export function accessRequests(signal, failed, onChange, head = null) {
  let groups = []; // te, które dają pełny dostęp
  document.addEventListener('melodex:groups', (e) => { groups = e.detail.filter((g) => g.can_download); }, { signal });
  const asks = h('div', { testid: 'access-requests', tabindex: '-1' }, spinner('Wczytywanie…'));
  const drawAsks = ({ total, items, groups: found }) => {
    groups = found;
    asks.replaceChildren(...(items.length ? [h('p.muted', { role: 'status', text: total > items.length ? `Czeka: ${fmtNum(total)}, widać ${fmtNum(items.length)} najstarszych.` : `Czeka: ${fmtNum(total)}.` }),
      h('ul.groups-list', items.map((r) => h('li', { testid: 'access-request-row', dataset: { id: r.user.id } },
        h('div.t-text', h('span.t-title', { text: r.user.name }), h('div.t-sub', { text: [r.user.email, `prośba ${fmtAgo(r.created_at)}`].filter(Boolean).join(', ') }), r.note ? h('blockquote.access-quote', { text: r.note }) : null),
        r.user.id === session.user?.id ? h('p.muted', { testid: 'request-own', text: 'To Twoja prośba. Zdecyduje o niej administrator.' }) : h('div.actions-inline',
          h('button.btn.sm.primary', { type: 'button', testid: 'request-grant', text: 'Daj dostęp', 'aria-label': `Daj dostęp: ${r.user.name}`, on: { click: () => grant(r) } }),
          h('button.btn.sm', { type: 'button', testid: 'request-decline', text: 'Odmów', 'aria-label': `Odmów: ${r.user.name}`, on: { click: () => decline(r) } })))))]
      : [h('p.muted', { role: 'status', testid: 'access-requests-empty', text: 'Nikt teraz nie czeka na odpowiedź.' })]));
  };
  const loadAsks = async () => { try { drawAsks(await accounts.accessRequests(signal)); } catch (e) { failed(e, 'Nie udało się wczytać próśb'); if (!signal.aborted) asks.replaceChildren(h('p.field-error', { role: 'alert', text: e.message })); } };
  const decided = async (r, d, msg) => { drawAsks(await accounts.decideAccess(r.user.id, d)); toast(`${r.user.name}: ${msg}`, { type: 'ok' }); asks.focus({ preventScroll: true }); await onChange(); };
  const answerField = () => field('request-answer', 'Wiadomość do tej osoby (opcjonalnie)', { multiline: true, maxlength: 500 });

  function grant(r) {
    const group = groupField('grant-group', { none: 'Bez grupy, ustawię poniżej' }), until = untilField('grant-until'), limit = limitField('grant-limit'), answer = answerField();
    const own = h('div', until.el, limit.el);
    group.set(groups);
    group.el.hidden = !groups.length;
    group.input.addEventListener('change', () => { own.hidden = !!group.read(); });
    confirmDialog({ title: `Daj pełny dostęp: ${r.user.name}`, text: 'Osoba od razu będzie mogła słuchać całych utworów i je pobierać.', label: 'Daj dostęp', fields: [group.el, own, answer.el], run: async () => {
      if (!group.read() && !valid(until, limit)) return false;
      await decided(r, { decision: 'grant', answer: answer.value, ...(group.read() ? { group_id: group.read() } : { can_download: true, access_until: until.read(), download_limit: limit.read() }) }, 'ma pełny dostęp');
      return true;
    } });
  }
  function decline(r) {
    const answer = answerField();
    confirmDialog({ title: `Odmów: ${r.user.name}`, text: 'Osoba zobaczy odmowę i Twoją wiadomość. Ponownie poprosi najwcześniej za 7 dni.', label: 'Odmów', fields: [answer.el], run: async () => { await decided(r, { decision: 'decline', answer: answer.value }, 'odmówiono'); return true; } });
  }
  loadAsks();
  return h('section.card-panel', { testid: 'settings-access-requests' }, h('h2', { text: 'Prośby o dostęp' }),
    head || h('p.muted', { text: 'O pełny dostęp proszą klienci, którzy słuchają tylko demo.' }), asks);
}

export function joiningSettings(signal, onExpired, onChange) {
  const failed = (e, prefix) => { if (e.name === 'AbortError') return; if (e.status === 401) onExpired(); else toastError(e, prefix); };
  let groups = [];
  document.addEventListener('melodex:groups', (e) => { groups = e.detail; }, { signal });
  const full = () => groups.filter((g) => g.can_download);

  /** Włącznik z kartą pod spodem; po wyłączeniu dane zostają. */
  const toggle = (name, testid, title, text) => {
    const box = h('input', { type: 'checkbox', testid, disabled: true });
    box.addEventListener('change', async () => {
      box.disabled = true;
      try { await accounts.saveJoining({ [name]: box.checked }); toast(box.checked ? 'Włączono' : 'Wyłączono', { type: 'ok' }); } catch (e) { box.checked = !box.checked; failed(e, 'Nie udało się zapisać'); } finally { box.disabled = false; }
    });
    return { box, el: h('label.check-row', box, h('span', h('b', { text: title }), h('span.muted', { text }))) };
  };
  const reqOn = toggle('requests', 'joining-requests', 'Klienci mogą prosić o dostęp', 'Prośbę wysyła zalogowana osoba, która słucha tylko demo. Trafia tutaj i na Pulpit.');
  const codesOn = toggle('codes', 'joining-codes', 'Klienci mogą wpisywać kody', 'Po wyłączeniu żaden kod nie działa, ale dostęp już przyznany zostaje.');
  accounts.joining(signal).then((s) => { reqOn.box.checked = s.requests; codesOn.box.checked = s.codes; reqOn.box.disabled = codesOn.box.disabled = false; }).catch((e) => failed(e, 'Nie udało się wczytać ustawień dostępu'));

  // ---------- kody ----------
  const list = h('ul.groups-list', { testid: 'codes-list' }), info = h('p.muted', { role: 'status', testid: 'codes-count' });
  const more = h('button.btn', { type: 'button', testid: 'codes-more', text: 'Pokaż starsze', hidden: true });
  let items = [];
  const draw = (total) => {
    info.textContent = total ? `Kody: ${fmtNum(total)}` : 'Nie masz jeszcze żadnego kodu.';
    more.hidden = items.length >= total;
    list.replaceChildren(...items.map((c) => {
      const change = async (send, msg) => { try { await send(); toast(msg, { type: 'ok' }); await load(); } catch (e) { failed(e); } };
      return h('li', { testid: 'code-row', dataset: { id: c.id } },
        h('div.t-text', h('span.t-title.code-text', { text: c.code }), h('div.t-sub', { text: gives(c) }),
          h('div.t-sub', { text: [c.note, useCount(c), c.valid_until && `ważny do ${dayName(c.valid_until)}`].filter(Boolean).join(', ') })),
        h('span.badge', { class: c.state === 'active' ? '' : 'warn', testid: 'code-state', text: STATE[c.state] }),
        h('div.actions-inline',
          h('button.btn.sm', { type: 'button', testid: 'code-copy', text: 'Kopiuj link', 'aria-label': `Kopiuj link z kodem ${c.code}`, on: { click: async () => { toast(await copyText(codeHref(c)) ? 'Skopiowano link' : 'Nie udało się skopiować'); } } }),
          c.used ? h('button.btn.sm', { type: 'button', testid: 'code-uses', text: 'Kto użył', 'aria-label': `Kto użył kodu ${c.code}`, on: { click: () => uses(c) } }) : null,
          h('button.btn.sm', { type: 'button', testid: 'code-switch', text: c.active ? 'Wyłącz' : 'Włącz', 'aria-label': `${c.active ? 'Wyłącz' : 'Włącz'} kod ${c.code}`, on: { click: () => change(() => accounts.switchCode(c.id, !c.active), c.active ? 'Kod wyłączony' : 'Kod włączony') } }),
          h('button.btn.sm.ghost', { type: 'button', testid: 'code-delete', text: 'Usuń', 'aria-label': `Usuń kod ${c.code}`, on: { click: () => confirmDialog({ title: 'Usunąć kod?', text: `Kod ${c.code} przestanie działać. Kto już go użył, zachowa dostęp.`, label: 'Usuń', run: () => change(() => accounts.deleteCode(c.id), 'Usunięto kod') }) } })));
    }));
  };
  async function load(older = false) {
    try {
      const r = await accounts.codes({ limit: older ? PAGE : Math.max(PAGE, items.length), offset: older ? items.length : 0 }, signal);
      items = older ? [...items, ...r.items.filter((c) => !items.some((x) => x.id === c.id))] : r.items;
      draw(r.total);
    } catch (e) { failed(e, 'Nie udało się wczytać kodów'); }
  }
  more.addEventListener('click', () => load(true));
  async function uses(c) {
    const box = h('div', spinner('Wczytywanie…'));
    openModal({ title: `Kto użył kodu ${c.code}`, testid: 'code-uses-dialog', body: box });
    try { const r = await accounts.codeUses(c.id); box.replaceChildren(r.items.length ? h('ul.user-list', r.items.map((u) => h('li.user-row', h('b', { text: u.name }), h('span.muted', { text: fmtDate(u.at, true) })))) : h('p.muted', { text: 'Konta, które użyły tego kodu, zostały usunięte.' })); } catch (e) { box.replaceChildren(h('p.field-error', { role: 'alert', text: e.message })); }
  }

  function create() {
    const note = field('code-note', 'Opis (opcjonalnie)', { maxlength: 100, autocomplete: 'off', autofocus: true, hint: 'Widzisz go tylko Ty, na przykład „Promocja na wiosnę”.' });
    const group = groupField('code-group', { label: 'Co daje kod', none: 'Pełny dostęp, ustawię poniżej' }), days = daysField('code-days', 30, { hint: 'Puste: bez końca. Dni liczą się od użycia kodu.' }), limit = limitField('code-limit');
    const own = h('div', days.el, limit.el);
    const number = (id, label, value, max, hint) => field(id, label, { type: 'number', inputmode: 'numeric', min: 1, max, value, hint });
    const count = number('code-count', 'Ile różnych kodów', 1, 200), max = number('code-max', 'Ile osób może użyć jednego kodu', 1, 100000, 'Puste: bez ograniczeń.');
    const text = field('code-own', 'Własna treść (opcjonalnie)', { maxlength: 30, autocomplete: 'off', autocapitalize: 'characters', spellcheck: 'false', placeholder: 'np. WESELE2027', hint: 'Bez niej kod jest losowy i trudny do odgadnięcia.' });
    const until = field('code-until', 'Ważny do dnia (opcjonalnie)', { type: 'date', hint: 'Po tym dniu nikt już nie użyje kodu.' });
    const sync = () => { own.hidden = !!group.read(); text.el.hidden = Number(count.value) > 1; };
    group.set(full());
    group.el.hidden = !full().length;
    group.input.addEventListener('change', sync);
    count.input.addEventListener('input', sync);
    sync();
    const whole = (f, top, empty) => [f, !(f.value === '' && empty && !f.input.validity.badInput) && !(Number.isInteger(Number(f.value)) && Number(f.value) >= 1 && Number(f.value) <= top) && `Wpisz liczbę od 1 do ${fmtNum(top)}${empty ? ' albo zostaw puste' : ''}.`];
    const btn = h('button.btn.primary', { type: 'submit', testid: 'code-save' }, icon('check'), 'Utwórz');
    const form = h('form.dialog-form', { testid: 'code-create-form', novalidate: true }, note.el, group.el, own, h('div.home-two', count.el, max.el), text.el, until.el, btn);
    const box = h('div', form), m = openModal({ title: 'Nowe kody', testid: 'code-dialog', body: box });
    bindForm(form, btn, {
      check: () => [...(group.read() ? [] : [...days.check(), ...limit.check()]), whole(count, 200), whole(max, 100000, true)],
      send: async () => {
        const r = await accounts.createCodes({ note: note.value.trim(), count: Number(count.value), code: text.el.hidden ? '' : text.value.trim(), max_uses: max.value ? Number(max.value) : null, valid_until: until.value || null,
          ...(group.read() ? { group_id: group.read() } : { days: days.read(), download_limit: limit.read() }) });
        done(r.items, box, m);
        await load();
      },
      onError: (e) => { if (e.status === 401) { m.close(); onExpired(); } return /[Kk]od (musi|już)/.test(e.message) ? [text, e.message] : /dzień/.test(e.message) ? [until, e.message] : null; },
    });
  }
  function done(made, box, m) {
    const copy = h('button.btn.primary', { type: 'button', testid: 'codes-copy', text: made.length > 1 ? 'Kopiuj wszystkie' : 'Kopiuj kod' });
    copy.addEventListener('click', async () => { copy.textContent = await copyText(made.map((c) => c.code).join('\n')) ? 'Skopiowano' : 'Nie udało się skopiować'; });
    const csv = h('button.btn', { type: 'button', testid: 'codes-csv' }, icon('download'), 'Zapisz CSV');
    csv.addEventListener('click', () => saveBlob(new Blob([`\ufeff${[['Kod', 'Link', 'Co daje', 'Ważny do'], ...made.map((c) => [c.code, codeHref(c), gives(c), c.valid_until || ''])].map((l) => `${l.map(csvCell).join(';')}\r\n`).join('')}`], { type: 'text/csv;charset=utf-8' }), 'melodex-kody.csv'));
    box.replaceChildren(h('div.new-done', { testid: 'codes-done' }, h('p', { role: 'status', text: made.length > 1 ? `Utworzono kody: ${made.length}.` : 'Kod jest gotowy.' }),
      h('ul.codes-made', made.map((c) => h('li.code-text', { testid: 'code-made', text: c.code }))), h('p.muted', { text: 'Klient wpisuje kod na stronie „Pełny dostęp” albo otwiera link z listy kodów.' }),
      h('div.actions-inline', copy, csv, h('button.btn.ghost', { type: 'button', testid: 'codes-close', text: 'Gotowe', on: { click: () => m.close() } }))));
    copy.focus();
  }
  load();
  return [
    accessRequests(signal, failed, onChange, reqOn.el),
    h('section.card-panel', { testid: 'settings-codes' }, h('div.panel-head', h('h2', { text: 'Kody dostępu' }), h('button.btn', { type: 'button', testid: 'code-add', on: { click: create } }, icon('plus'), 'Utwórz kody')),
      h('p.muted', { text: 'Klient wpisuje kod i od razu dostaje dostęp. Przydatne przy sprzedaży poza stroną i w promocjach.' }), codesOn.el, info, list, more),
  ];
}
