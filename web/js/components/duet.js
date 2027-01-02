// Podział piosenki na dwie osoby: kto śpiewa który wers w karaoke (docs/API.md, „Podział na głosy”). Każdy ma swój.
import { accounts } from '../accounts-api.js';
import { h } from '../util.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { toast } from './toast.js';
import { field } from './form.js';

const NAME_MAX = 30;
export const BOTH = 3;
/** Podpis wersu: 0 = nikt, 1 i 2 = osoby, 3 = razem. */
export const singer = (duet, part) => (part === BOTH ? 'Razem' : part ? duet.names[part - 1] || `Osoba ${part}` : '');

/** duetButton(t, lines, duet, onChange) → przycisk obok „Karaoke”; `onChange(duet|null)` po zapisaniu. */
export function duetButton(t, lines, duet, onChange) {
  const label = h('span'), b = h('button.btn', { type: 'button', testid: 'duet-open' }, icon('user'), label);
  const paint = () => { label.textContent = duet ? 'Zmień podział na głosy' : 'Podziel na głosy'; };
  b.addEventListener('click', () => openDuet(t, lines, duet, (d) => { duet = d; paint(); onChange(d); }));
  paint();
  return b;
}

function openDuet(t, lines, before, done) {
  const parts = before ? [...before.parts] : lines.map(() => 0);
  let brush = 1;
  const person = (n) => field(`duet-name-${n}`, n === 1 ? 'Pierwsza osoba' : 'Druga osoba', { maxlength: NAME_MAX, autocomplete: 'off', placeholder: `Osoba ${n}`, value: before?.names[n - 1] || '' });
  const people = [person(1), person(2)];
  const now = () => ({ names: people.map((p) => p.value.trim()), parts });
  const who = (part) => singer(now(), part);

  const brushes = [1, 2, BOTH, 0].map((part) => {
    const b = h('button.duet-brush', { type: 'button', testid: `duet-brush-${part}`, dataset: { part } }, h('i', { 'aria-hidden': 'true' }), h('span'));
    b.addEventListener('click', () => { brush = part; paint(); });
    return b;
  });
  const rows = lines.map((x, i) => {
    const b = h('button.duet-line', { type: 'button', testid: 'duet-line' }, h('span', { text: x.text }), h('b'));
    b.addEventListener('click', () => { parts[i] = parts[i] === brush ? 0 : brush; paint(); });
    return b;
  });
  const fill = (part) => { lines.forEach((_, i) => { parts[i] = part(i); }); paint(); };
  const quick = (text, testid, part) => h('button.btn.sm', { type: 'button', testid, text, on: { click: () => fill(part) } });
  const count = h('p.muted', { role: 'status', testid: 'duet-count' });
  const err = h('p.field-error', { role: 'alert', testid: 'duet-error' });

  function paint() {
    for (const b of brushes) {
      const part = Number(b.dataset.part);
      b.lastChild.textContent = who(part) || 'Nikt';
      b.setAttribute('aria-pressed', String(part === brush));
    }
    rows.forEach((r, i) => {
      r.dataset.part = parts[i];
      r.lastChild.textContent = who(parts[i]);
      r.setAttribute('aria-label', `${lines[i].text}. Śpiewa: ${who(parts[i]) || 'nikt'}`);
    });
    const n = (part) => parts.filter((p) => p === part).length;
    count.textContent = `${who(1)}: ${n(1)}, ${who(2)}: ${n(2)}, razem: ${n(BOTH)}, bez podpisu: ${n(0)}`;
    save.disabled = !before && !parts.some(Boolean);
  }
  people.forEach((p) => p.input.addEventListener('input', paint));

  const save = h('button.btn.primary', { type: 'button', testid: 'duet-save', text: 'Zapisz podział' });
  const drop = before ? h('button.btn.ghost', { type: 'button', testid: 'duet-delete' }, icon('trash'), 'Usuń podział') : null;
  async function run(work, text) {
    save.disabled = true;
    if (drop) drop.disabled = true;
    err.textContent = '';
    try {
      const d = await work();
      m.close();
      done(d);
      toast(text(d), { type: 'ok' });
    } catch (e) { err.textContent = e.message; if (drop) drop.disabled = false; save.disabled = false; }
  }
  const gone = () => 'Usunięto podział na głosy';
  save.addEventListener('click', () => run(async () => (await accounts.saveDuet(t.id, now())).duet || null, (d) => (d ? 'Podział zapisany. Zobaczysz go w karaoke.' : gone())));
  drop?.addEventListener('click', () => run(() => accounts.deleteDuet(t.id).then(() => null), gone));

  const m = openModal({ title: `Podział na głosy: ${t.title}`, testid: 'duet', wide: true,
    body: h('div.duet', h('div.duet-names', people.map((p) => p.el)),
      h('p.muted', { text: 'Wybierz, kto śpiewa, a potem dotykaj wersów. Podział widzisz tylko Ty, w karaoke i na telewizorze.' }),
      h('div.duet-brushes', { role: 'group', 'aria-label': 'Kto śpiewa' }, brushes),
      h('div.duet-quick', quick('Na zmianę co wers', 'duet-turns', (i) => 1 + (i % 2)), quick('Na zmianę co 4 wersy', 'duet-turns-4', (i) => 1 + (Math.floor(i / 4) % 2)), quick('Wyczyść', 'duet-clear', () => 0)),
      count, h('div.duet-lines', { testid: 'duet-lines' }, rows), err),
    footer: [drop, h('button.btn.ghost', { type: 'button', testid: 'duet-cancel', text: 'Anuluj', on: { click: () => m.close() } }), save].filter(Boolean) });
  paint();
}
