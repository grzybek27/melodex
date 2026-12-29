// Zapisane fragmenty na stronie utworu: pętle z nazwą i tempem, zapisane na koncie (docs/API.md, „Zapisane fragmenty”).
import { h, fmtTime } from '../util.js';
import { icon } from './icons.js';
import { toast, toastError } from './toast.js';
import { accounts } from '../accounts-api.js';

const NAME_MAX = 60, UNDO_MS = 15000;
const inOrder = (a, b) => a.start - b.start || a.end - b.end || a.id - b.id;
const details = (l) => `${fmtTime(l.start)}–${fmtTime(l.end)}${l.tempo === 100 ? '' : ` · ${l.tempo}%`}`;

/** savedLoops(t, signal, {now() -> {start, end, tempo}|null, use(fragment), rest()}) -> {el, refresh()}. `rest` przenosi fokus, gdy nie ma już żadnego fragmentu. */
export function savedLoops(t, signal, { now, use, rest }) {
  let items = null, active = null, naming = null, busy = false; // naming: null | 'new' | 'rename'
  const button = (label, testid, onClick, name) => {
    const b = h('button.btn.sm', { type: 'button', testid }, name ? icon(name) : null, label);
    b.addEventListener('click', onClick);
    return b;
  };
  const chips = h('div.loop-chips', { testid: 'loops-list' });
  const save = button('Zapisz fragment', 'loops-save', () => ask('new'), 'plus');
  const update = button('Zapisz zmiany', 'loops-update', () => run(() => accounts.changeLoop(t.id, active.id, { name: active.name, ...now() }), 'Zapisano zmiany we fragmencie'), 'check');
  const copy = button('Zapisz jako nowy', 'loops-copy', () => ask('new'), 'plus');
  const rename = button('Zmień nazwę', 'loops-rename', () => ask('rename'), 'edit');
  const remove = button('Usuń', 'loops-delete', () => drop(active), 'trash');

  const name = h('input.field', { type: 'text', maxlength: String(NAME_MAX), required: true, autocomplete: 'off', testid: 'loops-name', 'aria-label': 'Nazwa fragmentu', placeholder: 'np. Refren' });
  const ok = h('button.btn.sm.primary', { type: 'submit', testid: 'loops-ok', text: 'Zapisz' });
  const form = h('form.loop-form', { testid: 'loops-form' }, name, ok, button('Anuluj', 'loops-cancel', () => close(true)));
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const value = name.value.trim(), what = naming;
    if (!value) { name.focus(); return; }
    const loop = what === 'new' ? now() : active;
    if (!loop) { close(false); return; }
    const body = { name: value, start: loop.start, end: loop.end, tempo: loop.tempo };
    run(() => (what === 'new' ? accounts.addLoop(t.id, body) : accounts.changeLoop(t.id, active.id, body)), what === 'new' ? 'Zapisano fragment' : 'Zmieniono nazwę na');
  });
  form.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(true); } });

  const el = h('div.practice-group.saved-loops', { testid: 'loops', role: 'group', 'aria-label': 'Zapisane fragmenty' },
    h('span.label', { text: 'Fragmenty' }), chips, save, update, copy, rename, remove, form);

  const changed = (loop) => active && loop && ['start', 'end', 'tempo'].some((k) => Math.abs(loop[k] - active[k]) > 0.001);
  const chipOf = (id) => chips.querySelector(`[data-loop="${id}"]`);

  function ask(what) {
    naming = what;
    name.value = what === 'rename' ? active.name : `Fragment ${items.length + 1}`;
    refresh();
    name.focus(); name.select();
  }
  function close(back) {
    const from = naming === 'rename' ? rename : active ? copy : save;
    naming = null;
    refresh();
    if (back) from.focus();
  }

  /** Zapis na serwerze: w odpowiedzi jest fragment, który od razu staje się wybranym. */
  async function run(call, done) {
    if (busy) return;
    busy = true; refresh();
    try {
      const l = await call();
      items = [...items.filter((x) => x.id !== l.id), l].sort(inOrder);
      active = now() ? l : null; // w tym czasie ktoś mógł wyłączyć pętlę
      naming = null; busy = false;
      draw(); refresh();
      chipOf(l.id)?.focus();
      toast(`${done} „${l.name}”`, { type: 'ok' });
    } catch (e) {
      busy = false; refresh();
      if (signal.aborted) return;
      toastError(e);
      if (e.status === 404) load();
    }
  }

  async function drop(loop) {
    if (busy) return;
    busy = true; refresh();
    try { await accounts.removeLoop(t.id, loop.id); } catch (e) { busy = false; refresh(); if (!signal.aborted) toastError(e); return; }
    const at = items.findIndex((x) => x.id === loop.id);
    items = items.filter((x) => x.id !== loop.id);
    busy = false; active = null;
    draw(); refresh();
    const next = items[Math.min(at, items.length - 1)];
    if (next) chipOf(next.id).focus(); else if (!save.hidden) save.focus(); else rest();
    const { id, ...body } = loop;
    toast(`Usunięto fragment „${loop.name}”`, { type: 'ok', timeout: UNDO_MS, action: { label: 'Cofnij', run: async () => {
      try {
        const back = await accounts.addLoop(t.id, body);
        items = [...items, back].sort(inOrder);
        draw(); refresh();
        chipOf(back.id)?.focus();
      } catch (e) { toastError(e); }
    } } });
  }

  function draw() {
    chips.replaceChildren(...items.map((l) => {
      const b = h('button.chip', { type: 'button', testid: 'loops-item', 'data-loop': String(l.id), title: l.name }, h('span', { text: l.name }), h('span.loop-when', { text: details(l) }));
      b.addEventListener('click', () => { active = l; naming = null; use(l); refresh(); });
      return b;
    }));
  }

  function refresh() {
    const loop = now();
    if (!loop) { active = null; naming = null; }
    if (naming === 'rename' && changed(loop)) naming = null;
    const idle = items && !naming, moved = changed(loop);
    el.hidden = !items || (!items.length && !loop);
    chips.hidden = !items?.length;
    save.hidden = !(idle && loop && !active);
    update.hidden = copy.hidden = !(idle && moved);
    rename.hidden = remove.hidden = !(idle && active && !moved);
    form.hidden = !naming;
    for (const b of [save, update, copy, rename, remove, ok]) b.disabled = busy;
    for (const b of chips.children) b.setAttribute('aria-pressed', String(Number(b.dataset.loop) === active?.id));
  }

  async function load() {
    try { items = (await accounts.loops(t.id, signal)).items; } catch (e) {
      if (signal.aborted) return;
      items ||= [];
      toastError(e, 'Zapisane fragmenty');
    }
    active = items.find((x) => x.id === active?.id) || null;
    draw(); refresh();
  }
  refresh();
  load();
  return { el, refresh };
}
