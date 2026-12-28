// „Moja muzyka” → Listy → Usunięte listy: kosz, z którego właściciel może przywrócić listę (docs/KONTA.md).
import { accounts } from '../accounts-api.js';
import { h, fmtAgo, fmtDate, nTracks, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { toast } from '../components/toast.js';
import { confirmDialog } from '../components/lists.js';
import { listRestored } from '../components/list-trash.js';
import { actionFailed } from '../components/track-actions.js';

const note = (testid, text) => h('p.note', { testid }, icon('info'), text);

export async function trash(body, signal) {
  let { on, days, items, nearly_full: full } = await accounts.deletedLists(signal);
  const title = h('h2', { tabindex: '-1', text: 'Usunięte listy' }), rest = h('div'), rows = h('ul.requests', { testid: 'trash-lists' });
  const clear = h('button.btn.sm.ghost', { type: 'button', testid: 'trash-clear', on: { click: clearAll } }, icon('trash'), 'Opróżnij kosz');

  function draw() {
    rows.replaceChildren(...items.map(row));
    rows.hidden = clear.hidden = !items.length;
    rest.replaceChildren(...(items.length ? [h('p.muted', { text: `Listę można przywrócić przez ${days} dni od usunięcia. Wraca z utworami, notatkami i współtwórcami, a dawny link znów działa. Kosz widzisz tylko Ty.` }),
      ...(!on ? [note('trash-off', 'Kosz jest teraz wyłączony. Te listy nadal możesz przywrócić, ale kolejne usunięte znikną od razu na stałe.')]
        : full ? [note('trash-full', 'Kosz jest prawie pełny. Gdy usuniesz następne listy, najstarsze mogą zniknąć z niego przed terminem.')] : [])]
      : [emptyState('trash', 'Kosz jest pusty', on ? `Lista, którą usuniesz, poczeka tu ${days} dni. Przez ten czas można ją przywrócić.` : 'Kosz jest teraz wyłączony, więc usunięte listy znikają od razu na stałe.', h('a.btn', { href: '#/me/listy', text: 'Moje listy' }))]));
  }
  const row = (l) => {
    const err = h('p.field-error', { role: 'alert', testid: 'trash-error' });
    const button = (testid, label, cls, click, ic = null) => h(`button.btn.sm${cls}`, { type: 'button', testid, 'aria-label': `${label}: ${l.name}`, on: { click } }, ic && icon(ic), label);
    return h('li.request', { testid: 'trash-list' },
      h('div.request-main', h('div.request-name', h('b', { text: l.name }), l.shared ? h('span.badge', { text: 'Wspólna' }) : null, l.live ? h('span.badge', { text: 'Sama się uzupełnia' }) : null),
        h('div.muted', { title: fmtDate(l.deleted_at, true), text: `${nTracks(l.track_count)} · usunięta ${fmtAgo(l.deleted_at)} · zniknie za ${plural(l.days_left, 'dzień', 'dni', 'dni')}` }), err),
      h('div.request-actions', button('trash-restore', 'Przywróć', '', (e) => restore(l, e.currentTarget, err), 'refresh'), button('trash-purge', 'Usuń na stałe', '.ghost', () => purge(l))));
  };
  /** Wiersz znika, więc fokus przechodzi na następny, a z pustego kosza na nagłówek. */
  function drop(l) {
    const at = items.indexOf(l);
    items = items.filter((x) => x !== l);
    draw();
    (rows.children[Math.min(at, items.length - 1)]?.querySelector('button') || title).focus();
  }
  const closed = (fn) => { setTimeout(fn); }; // po zamknięciu okna, bo pod nim strona nie przyjmuje fokusu

  async function restore(l, btn, err) {
    btn.disabled = true;
    err.textContent = '';
    try {
      const list = await accounts.restoreList(l.id);
      drop(l);
      listRestored(list);
    } catch (e) {
      btn.disabled = false;
      btn.focus({ preventScroll: true });
      if (e.status === 422) err.textContent = e.message; // brak miejsca na koncie: lista czeka, a obok jest napisane, co zrobić
      else if (e.status === 409) withoutFull(l, e.message);
      else { actionFailed(e, 'Nie udało się przywrócić'); if (e.status === 404) reload(); }
    }
  }
  const withoutFull = (l, text) => confirmDialog({
    title: 'Nie wszyscy mogą wrócić', text, label: 'Przywróć bez nich', fields: [],
    run: async () => { const list = await accounts.restoreList(l.id, true); closed(() => { drop(l); listRestored(list); }); },
  });
  const purge = (l) => confirmDialog({
    title: 'Usunąć na stałe?', text: `Listy „${l.name}” nie da się potem przywrócić. Utwory zostaną w bibliotece.`, label: 'Usuń na stałe',
    run: async () => { await accounts.purgeList(l.id); closed(() => { drop(l); toast(`Usunięto na stałe listę „${l.name}”`, { type: 'ok' }); }); },
  });
  function clearAll() {
    const one = items.length === 1;
    confirmDialog({
      title: 'Opróżnić kosz?', label: 'Opróżnij kosz',
      text: `${one ? `Lista „${items[0].name}” zniknie` : `Wszystkie listy z kosza (${items.length}) znikną`} na stałe i nie da się ${one ? 'jej' : 'ich'} przywrócić. Utwory zostaną w bibliotece.`,
      run: async () => { await accounts.emptyTrash(); closed(() => { items = []; draw(); title.focus(); toast('Kosz jest pusty', { type: 'ok' }); }); },
    });
  }
  async function reload() {
    try { ({ on, items, nearly_full: full } = await accounts.deletedLists(signal)); draw(); title.focus(); } catch { /* zostaje to, co widać */ }
  }

  draw();
  body.append(h('a.btn.ghost.sm.back-konto', { href: '#/me/listy', testid: 'trash-back' }, icon('chevronLeft'), 'Listy'),
    h('section.section.my-requests', h('div.section-head', title, clear), rest, rows));
}
