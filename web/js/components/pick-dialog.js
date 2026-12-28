// Okno z wyszukiwarką: wybór jednej rzeczy z listy (utwór, zgłoszenie, konto).
import { h, debounce } from '../util.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { field } from './form.js';

/** load(q) -> [{name, sub, value}], wybór woła run(value). `extra`: przycisk bez wyboru, woła run(null); `footer`: własny przycisk. */
export function pickDialog({ title, text, q = '', load, run, extra = null, footer = null }) {
  const input = field('pick-search', 'Szukaj', { type: 'search', value: q, autocomplete: 'off', autofocus: true });
  const list = h('ul.list-picks', { testid: 'pick-list' }), info = h('p.muted', { role: 'status' }), err = h('p.field-error', { role: 'alert' });
  let turn = 0;
  const choose = async (b, value) => {
    b.disabled = true;
    err.textContent = '';
    try { await run(value); m.close(); } catch (e) { b.disabled = false; err.textContent = e.message; }
  };
  const look = async () => {
    const my = ++turn;
    try {
      const items = await load(input.value.trim());
      if (my !== turn) return;
      info.textContent = items.length ? '' : 'Nic nie znaleziono.';
      list.replaceChildren(...items.map((i) => {
        const b = h('button.list-pick', { type: 'button', testid: 'pick-item' }, h('span.t-text', h('span.t-title', { text: i.name }), h('span.t-sub', { text: i.sub })), icon('check'));
        b.addEventListener('click', () => choose(b, i.value));
        return h('li', b);
      }));
    } catch (e) { if (my === turn) info.textContent = e.message; }
  };
  input.input.addEventListener('input', debounce(look, 300));
  const skip = extra && h('button.btn', { type: 'button', testid: 'pick-skip', text: extra });
  skip?.addEventListener('click', () => choose(skip, null));
  const m = openModal({ title, body: [h('p.muted', { text }), input.el, info, list, err], footer: skip || footer, testid: 'pick-dialog' });
  look();
  return m;
}
