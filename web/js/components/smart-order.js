// Okno „Najlepsza kolejność” na stronie listy: podgląd ułożenia według tonacji i tempa. Zapisuje dopiero przycisk, a zapis można cofnąć.
import { accounts } from '../accounts-api.js';
import { h, fmtNum } from '../util.js';
import { session } from '../session.js';
import { keyName } from '../views/pitch.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';

const POLL_MS = 4000;
const PACES = [['even', 'Płynnie, bez dużych skoków'], ['rising', 'Coraz szybciej'], ['falling', 'Coraz wolniej']];
export const MAX_ITEMS = 500;

/** smartOrderDialog(list, items(), save(items) -> bool): `items()` to obecna kolejność na stronie, `save` ta sama droga co przy ręcznym układaniu. */
export function smartOrderDialog(list, items, save) {
  const pace = h('select.field', { id: 'order-pace', testid: 'order-pace' }, PACES.filter(([v]) => v === 'even' || session.features.has('bpm')).map(([value, text]) => h('option', { value, text })));
  const first = h('input', { type: 'checkbox', testid: 'order-first' });
  const summary = h('p.order-summary', { role: 'status', testid: 'order-summary' }), note = h('p.muted', { testid: 'order-note', hidden: true });
  const rows = h('ol.paste-rows.order-rows', { testid: 'order-rows', tabindex: '0', 'aria-label': 'Nowa kolejność' });
  const apply = h('button.btn.primary', { type: 'button', testid: 'order-save', disabled: true }, icon('check'), 'Zapisz tę kolejność');
  const hint = h('p.muted', { testid: 'order-waiting', role: 'status', hidden: true });
  let seq = 0, next = null, timer = 0;

  /** `again`: ciche odświeżenie, gdy serwer rozpoznaje brakujące tonacje. */
  async function propose(again = false) {
    const my = ++seq;
    clearTimeout(timer);
    if (!again) { next = null; apply.disabled = true; rows.setAttribute('aria-busy', 'true'); }
    let r;
    try { r = await accounts.smartOrder(list.id, { pace: pace.value, keep_first: first.checked }); } catch (e) {
      if (my !== seq || again) return;
      rows.replaceChildren();
      rows.hidden = note.hidden = hint.hidden = true;
      summary.textContent = e.message;
      return;
    } finally { if (my === seq) rows.removeAttribute('aria-busy'); }
    if (my !== seq) return;
    const have = new Map(items().map((i) => [i.item_id, i]));
    next = r.items.map((x) => have.get(x.item_id)).filter(Boolean);
    const stale = next.length !== have.size || r.items.length !== have.size; // ktoś w tym czasie zmienił listę
    rows.hidden = false;
    rows.replaceChildren(...r.items.map((x, n) => row(x, have.get(x.item_id), n)));
    if (!again) rows.scrollTop = 0;
    summary.replaceChildren(...(stale ? ['Ta lista zmieniła się w międzyczasie. Zamknij okno i odśwież stronę.']
      : !r.changed ? ['Lepszej kolejności nie ma: zostaje tak, jak jest. ', h('b', { text: `Pasujące przejścia: ${r.after} z ${r.of}.` })]
        : [h('b', { text: `Pasujące przejścia: ${r.after} z ${r.of}` }), ` (teraz ${r.before}).`]));
    note.hidden = !r.unknown;
    note.textContent = `Na końcu stoją utwory bez rozpoznanego tempa${pace.value === 'even' ? ' i tonacji' : ''}: ${r.unknown}.`;
    apply.disabled = stale || !r.changed;
    hint.hidden = !r.waiting;
    hint.textContent = r.waiting ? `Rozpoznaję tonacje, zostało: ${r.waiting}. Kolejność sama się jeszcze poprawi.` : '';
    if (r.waiting && !stale) timer = setTimeout(() => propose(true), POLL_MS);
  }
  function row(x, item, n) {
    const facts = [x.key && keyName(x.key), x.bpm && `${fmtNum(Math.round(x.bpm))} BPM`].filter(Boolean).map((f) => f.replaceAll(' ', '\u00a0')).join(' · '); // łamie się tylko między tonacją a tempem
    return h('li.paste-row', { testid: 'order-row' }, h('span.order-no', { text: String(n + 1) }),
      h('span.paste-what', h('span.t-title', { text: item?.track?.title || item?.title || 'Utwór' }), h('span.t-sub', { text: item?.track?.artist || item?.artist || '' })),
      h('span.order-facts', { testid: 'order-facts', text: facts ? `${x.sure ? '' : 'ok. '}${facts}` : 'brak danych' }));
  }

  pace.addEventListener('change', () => propose());
  first.addEventListener('change', () => propose());
  apply.addEventListener('click', async () => {
    apply.disabled = true;
    seq++;
    clearTimeout(timer);
    if (await save(next)) modal.close(); else apply.disabled = false;
  });
  const modal = openModal({
    title: 'Najlepsza kolejność', testid: 'order-dialog', onClose: () => { seq++; clearTimeout(timer); },
    body: [h('p.muted', { text: 'Sąsiednie utwory będą pasować do siebie tonacją i tempem. Nic się nie zmieni, dopóki nie zapiszesz.' }),
      h('div.order-options', h('div', h('label.label', { for: 'order-pace', text: 'Przebieg' }), pace), h('label.check-line', first, h('span', { text: 'Pierwszy utwór zostaje pierwszy' }))),
      summary, hint, rows, note, h('div.actions', apply)],
  });
  propose();
  return modal;
}
