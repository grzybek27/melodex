// Ustawienia → Użytkownicy → „Dodaj z pliku”: konta z arkusza CSV. Najpierw podgląd z błędami, potem wszystkie poprawne naraz (docs/API.md, „Zarządzanie kontami”).
import { saveBlob } from '../api.js';
import { accounts } from '../accounts-api.js';
import { h, fmtNum, plural } from '../util.js';
import { decode, readCsv } from '../csv.js';
import { icon } from '../components/icons.js';
import { openModal } from '../components/modal.js';
import { spinner } from '../components/ui.js';
import { csvCell } from '../components/list-files.js';

const MAX_ROWS = 500, MAX_BYTES = 1024 * 1024;
const HEADS = { name: ['nazwa', 'imie', 'imie i nazwisko', 'name', 'klient'], email: ['e-mail', 'email', 'mail', 'adres e-mail', 'adres email'], group: ['grupa', 'group'] };
const nAccounts = (n) => plural(n, 'konto', 'konta', 'kont');
const save = (rows, name) => saveBlob(new Blob([`\ufeff${rows.map((r) => `${r.map(csvCell).join(';')}\r\n`).join('')}`], { type: 'text/csv;charset=utf-8' }), name);

function parse(text) {
  const { has, rows } = readCsv(text, HEADS);
  if (!has('name') || !has('email')) throw new Error('Nie rozpoznano kolumn. Pierwszy wiersz musi zawierać nagłówki „Nazwa” i „E-mail”.');
  if (!rows.length) throw new Error('W tym pliku nie ma żadnych kont.');
  if (rows.length > MAX_ROWS) throw new Error(`Naraz można dodać najwyżej ${MAX_ROWS} kont, a w pliku jest ${fmtNum(rows.length)}. Podziel plik na części.`);
  return rows;
}

export function importUsersDialog({ onChange, onExpired }) {
  const file = h('input.field.file-field', { type: 'file', id: 'users-file', testid: 'users-file', accept: '.csv,.txt', autofocus: true, 'aria-describedby': 'users-file-hint users-file-error' });
  const err = h('p.field-error', { id: 'users-file-error', role: 'alert', testid: 'users-file-error' });
  const out = h('div', { 'aria-live': 'polite', testid: 'users-import-result' });
  const sample = h('button.btn.sm', { type: 'button', testid: 'users-sample', on: { click: () => save([['Nazwa', 'E-mail', 'Grupa'], ['Anna Kowalska', 'anna@example.com', '']], 'melodex-konta-wzor.csv') } }, icon('download'), 'Pobierz wzór');
  let turn = 0;
  const failed = (e) => { if (e.status === 401) { m.close(); onExpired(); } else { out.replaceChildren(); err.textContent = e.message; } };

  file.addEventListener('change', async () => {
    const f = file.files[0], mine = ++turn;
    err.textContent = '';
    out.replaceChildren();
    if (!f) return;
    if (f.size > MAX_BYTES) { err.textContent = 'Ten plik jest za duży jak na listę kont.'; return; }
    out.replaceChildren(spinner('Sprawdzam konta…'));
    try {
      const rows = parse(decode(await f.arrayBuffer()));
      const { items } = await accounts.checkUsers(rows.map(({ name, email, group }) => ({ name, email, group })));
      if (mine === turn) preview(items.map((x, i) => ({ ...x, line: rows[i].line })));
    } catch (e) { if (mine === turn) failed(e); }
  });

  function preview(items) {
    const good = items.filter((x) => !x.error), bad = items.filter((x) => x.error);
    const row = (x) => h('tr', { testid: 'import-row', class: x.error ? 'bad' : null }, h('td', { 'data-label': 'Wiersz', text: x.line }), h('td', { 'data-label': 'Nazwa', text: x.name || '–' }), h('td', { 'data-label': 'E-mail', text: x.email || '–' }),
      h('td', { 'data-label': 'Grupa', text: x.group || '–' }), h('td', { 'data-label': 'Wynik' }, x.error ? h('span.field-error', { text: x.error }) : 'Gotowe do dodania'));
    const go = good.length > 0 && h('button.btn.primary', { type: 'button', testid: 'users-import-save' }, icon('check'), `Dodaj ${nAccounts(good.length)}`);
    if (go) go.addEventListener('click', async () => {
      go.disabled = file.disabled = true;
      err.textContent = '';
      try { done((await accounts.importUsers(good.map(({ name, email, group }) => ({ name, email, group })))).items); } catch (e) {
        if (e.status === 401) failed(e); else err.textContent = e.message;
        go.disabled = file.disabled = false;
      }
    });
    out.replaceChildren(...[h('p', { testid: 'users-import-count' }, h('b', { text: `Do dodania: ${nAccounts(good.length)}.` }), bad.length ? ` Z błędem: ${fmtNum(bad.length)}. ${good.length ? 'Zostaną pominięte. Możesz też poprawić plik i wybrać go jeszcze raz.' : 'Popraw plik i wybierz go jeszcze raz.'}` : ''),
      h('div.import-table', { tabindex: '0', role: 'region', 'aria-label': 'Podgląd kont' }, h('table', h('thead', h('tr', ['Wiersz', 'Nazwa', 'E-mail', 'Grupa', 'Wynik'].map((t) => h('th', { scope: 'col', text: t })))), h('tbody', [...bad, ...good].map(row)))),
      good.some((x) => !x.group) && h('p.muted', { text: 'Konta bez grupy dostaną to, co ustawiono w „Dostęp nowych kont”.' }), go && h('div.actions-inline', go)].filter(Boolean));
  }

  /** Linki widać tylko teraz: serwer trzyma same skróty. Dlatego okno zamyka dopiero świadome kliknięcie. */
  function done(items) {
    m.close();
    const links = items.map((x) => [x.name, x.email, x.group || '', `${location.origin}${location.pathname}${x.path}`]);
    let saved = false;
    const get = h('button.btn.primary', { type: 'button', testid: 'users-links', on: { click: () => { save([['Nazwa', 'E-mail', 'Grupa', 'Link do ustawienia hasła'], ...links], 'melodex-linki-do-hasel.csv'); saved = true; note.textContent = 'Plik zapisany. Każdej osobie przekaż tylko jej link.'; } } }, icon('download'), 'Pobierz linki (CSV)');
    const note = h('p.field-error', { role: 'alert', testid: 'users-links-note' });
    const close = h('button.btn.ghost', { type: 'button', testid: 'users-import-close', text: 'Gotowe', on: { click: () => {
      if (saved || note.textContent) { end.close(); return; }
      note.textContent = 'Linki nie są jeszcze pobrane. Kliknij „Gotowe” jeszcze raz, jeśli ich nie potrzebujesz: później utworzysz je pojedynczo w „Zarządzaj”.';
    } } });
    const end = openModal({ title: 'Konta dodane', testid: 'users-import-done', locked: true, body: [h('p', { role: 'status' }, 'Dodano ', h('b', { text: nAccounts(items.length) }), '. Każda osoba ustawia hasło sama, swoim linkiem. Linki działają raz, przez 7 dni.'),
      h('p.muted', { text: 'Melodex nie wysyła ich sam. Pobierz plik i przekaż każdej osobie jej link.' }), note], footer: [close, get] });
    get.focus();
    onChange();
  }

  const m = openModal({ title: 'Dodaj konta z pliku', testid: 'users-import', wide: true, onClose: () => { turn++; }, body: [
    h('div.import-pick', h('label.label', { for: 'users-file', text: 'Plik CSV' }), file,
      h('p.hint', { id: 'users-file-hint', text: 'Kolumny „Nazwa”, „E-mail” i, jeśli chcesz, „Grupa”. Najpierw zobaczysz podgląd, nic nie zostanie od razu dodane.' }), err, sample), out,
  ] });
}
