// Podgląd sklepu jako klient (tylko administrator): wybór rodzaju klienta i pasek, który widać przez cały podgląd (docs/API.md, „Podgląd jako klient”).
// Rozpoczęcie, zmiana i koniec wczytują stronę od nowa: po zmianie osoby nic z poprzedniego widoku nie może zostać.
import { req } from '../api.js';
import { h } from '../util.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { toastError } from './toast.js';
import { session } from '../session.js';
import { groupField } from '../views/groups.js';

const KINDS = [
  ['guest', 'Gość', 'Osoba, która się nie zalogowała.'],
  ['demo', 'Konto z samym demem', 'Zalogowany klient bez pełnego dostępu.'],
  ['full', 'Konto z pełnym dostępem', 'Słucha całych utworów i może je pobierać, bez limitu.'],
  ['group', 'Członek grupy', 'Dostęp, limit i utwory wybranej grupy.'],
];
const nameOf = ({ kind, group }) => (kind === 'group' ? (group ? `grupa „${group.name}”` : 'grupa, której już nie ma') : { guest: 'gość', demo: 'konto z samym demem', full: 'konto z pełnym dostępem' }[kind]);

/** Ustawień klient nie ma, więc stamtąd podgląd zaczyna się na stronie głównej. */
function reload() {
  if (location.hash.startsWith('#/settings')) location.hash = '#/';
  location.reload();
}

export async function openPreview() {
  let state;
  try { state = await req('/api/preview'); } catch (e) { toastError(e, 'Nie udało się otworzyć podglądu'); return; }
  const now = state.preview, group = groupField('preview-group', { none: 'Wybierz grupę', hint: 'Podgląd zaczyna się tak, jakby klient wszedł do grupy dzisiaj.' });
  group.set(state.groups, now?.group?.id);
  const picked = () => form.querySelector('input:checked').value;
  const err = h('p.field-error', { role: 'alert', testid: 'preview-error' });
  const radios = KINDS.map(([kind, title, text]) => {
    const off = kind === 'group' && !state.groups.length;
    const input = h('input', { type: 'radio', name: 'preview-kind', value: kind, testid: `preview-${kind}`, checked: kind === (now?.kind || 'guest') && !off, disabled: off });
    return h('label.check-row', input, h('span', h('b', { text: title }), h('span.muted', { text: off ? 'Nie masz jeszcze żadnej grupy.' : text })));
  });
  const go = h('button.btn.primary', { type: 'submit', form: 'preview-form', testid: 'preview-start' }, icon('eye'), now ? 'Zmień widok' : 'Pokaż sklep');
  const form = h('form', { id: 'preview-form', testid: 'preview-form', novalidate: true }, h('fieldset.preview-kinds', h('legend.sr-only', { text: 'Rodzaj klienta' }), radios), group.el,
    h('p.muted', { text: 'Zobaczysz przykładowe, puste konto, a nie dane prawdziwej osoby. W podglądzie nic się nie zapisuje, a odtworzenia i pobrania się nie liczą. Podgląd obejmuje wszystkie karty tej przeglądarki, więc najpierw zapisz w nich zmiany.' }), err);
  if (!form.querySelector('input:checked')) form.querySelector('input').checked = true; // grupę usunięto w trakcie podglądu
  const sync = () => { group.el.hidden = picked() !== 'group'; err.textContent = ''; };
  form.addEventListener('change', sync);
  sync();
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (go.disabled) return;
    const kind = picked();
    if (kind === 'group' && !group.read()) { group.setError('Wybierz grupę.'); group.input.focus(); return; }
    go.disabled = true;
    try {
      await req('/api/preview', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ kind, ...(kind === 'group' && { group_id: group.read() }) }) });
      reload();
    } catch (ex) { go.disabled = false; err.textContent = ex.message; }
  });
  openModal({ title: 'Zobacz sklep jako klient', body: form, footer: go, testid: 'preview-dialog' });
}

/** Pasek nad całą stroną. */
export function initPreview() {
  const app = document.getElementById('app'), what = h('b', { testid: 'preview-name' });
  const change = h('button.btn.sm', { type: 'button', testid: 'preview-change', text: 'Zmień', 'aria-label': 'Zmień rodzaj klienta', on: { click: openPreview } });
  const stop = h('button.btn.sm.primary', { type: 'button', testid: 'preview-stop', text: 'Zakończ', 'aria-label': 'Zakończ podgląd' });
  stop.addEventListener('click', async () => {
    stop.disabled = true;
    try { await req('/api/preview', { method: 'DELETE' }); location.reload(); } catch (e) {
      stop.disabled = false;
      if (e.status === 401) location.reload(); // sesja wygasła, więc podglądu już nie ma
      else toastError(e, 'Nie udało się zakończyć podglądu');
    }
  });
  const bar = h('section.preview-bar', { 'aria-label': 'Podgląd jako klient', testid: 'preview-bar', hidden: true }, icon('eye'),
    h('p', h('span', { text: 'Podgląd: ' }), what, h('span.preview-note', { text: 'Nic się nie zapisuje.' })), change, stop);
  app.prepend(bar);
  const draw = () => {
    bar.hidden = !session.preview;
    app.classList.toggle('previewing', !!session.preview);
    if (session.preview) what.textContent = nameOf(session.preview);
  };
  session.addEventListener('change', draw);
  draw();
}

/** Karta w Ustawieniach → Użytkownicy. */
export const previewCard = () => h('section.card-panel.row', { testid: 'settings-preview' },
  h('div', h('h2', { text: 'Zobacz sklep jako klient' }), h('p.muted', { text: 'Sprawdź, co widzi gość, zwykłe konto, konto z pełnym dostępem albo członek grupy.' })),
  h('button.btn', { type: 'button', testid: 'preview-open', on: { click: openPreview } }, icon('eye'), 'Wybierz klienta'));
