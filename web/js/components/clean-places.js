// Strona utworu, tylko administrator: wyciszane miejsca z odsłuchem i ręczną poprawką. Zapisujemy zawsze całość poprawek.
import { api } from '../api.js';
import { h, plural } from '../util.js';
import { icon } from './icons.js';
import { toast } from './toast.js';
import { actionFailed } from './track-actions.js';
import { field, bindForm } from './form.js';
import { parseTime } from './demo-panel.js';
import { KINDS } from './content-mark.js';
import { player } from '../player.js';

export const SOURCE = { word: 'słowo', line: 'cały wers, bo nie wiadomo, kiedy pada samo słowo', manual: 'dodane ręcznie' };
export const stamp = (sec) => { const n = Math.round(sec * 100), s = (n % 6000) / 100; return `${Math.floor(n / 6000)}:${s < 10 ? '0' : ''}${s.toFixed(2).replace('.', ',')}`; };
const same = (a, b) => a.start === b.start && a.end === b.end && a.kind === b.kind;
export const bare = ({ start, end, kind }) => ({ start, end, kind });

export function cleanPlaces(t, signal, onChange) {
  const summary = h('summary', { text: 'Wyciszane miejsca' }), body = h('div', { testid: 'clean-places' });
  const root = h('details.clean-places', { testid: 'clean-places-box' }, summary, body);
  let info = null;
  root.addEventListener('toggle', () => { if (root.open) load(); });

  async function load() {
    try { info = await api.cleanPlaces(t.id, signal); draw(); } catch (e) { if (e.name !== 'AbortError') body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message })); }
  }
  async function save(change, msg) {
    try {
      const next = await api.saveCleanPlaces(t.id, { ...info.edits, ...change });
      if (signal.aborted) return;
      info = next;
      draw();
      summary.focus({ preventScroll: true });
      toast(msg, { type: 'ok' });
      onChange();
    } catch (e) { if (!signal.aborted) actionFailed(e, 'Nie udało się zapisać'); throw e; }
  }
  const quiet = (change, msg) => save(change, msg).catch(() => {});
  /** Poprawki bez tego miejsca: ręczne znika, miejsce automatu trafia do pominiętych. */
  const without = (p) => (p.source === 'manual' ? { add: info.edits.add.filter((x) => !same(x, p)) } : { skip: [...info.edits.skip, bare(p)] });

  /** Oryginał od chwili tuż przed miejscem, także przy włączonym odsłuchu bez niepożądanych treści. */
  const listen = (p) => player.playTrack(t, Math.max(0, p.start - 2), { anyway: true, whole: true, preview: true });

  function editor({ place = null, kind = 'vulgar', done = null, onClose }) {
    const time = (id, label, v) => field(id, label, { value: v == null ? '' : stamp(v), autocomplete: 'off', maxlength: 10 });
    const from = time('clean-from', 'Od (min:sek)', place?.start), to = time('clean-to', 'Do (min:sek)', place?.end);
    const what = h('select.field', { id: 'clean-what', testid: 'clean-what' }, Object.entries(KINDS).map(([v, text]) => h('option', { value: v, text })));
    what.value = place?.kind || kind;
    const here = (f) => () => { if (player.current?.id === t.id && !player.demo) { f.input.value = stamp(player.time); f.setError(''); } else f.setError('Najpierw włącz utwór.'); };
    const ok = h('button.btn.primary', { type: 'submit', testid: 'clean-place-save', text: 'Zapisz miejsce' });
    const form = h('form.clean-form', { testid: 'clean-form', novalidate: true, on: { keydown: (e) => { if (e.key === 'Escape') { e.stopPropagation(); onClose(); } } } },
      from.el, to.el, h('div.form-field', h('label.label', { for: 'clean-what', text: 'Rodzaj' }), what),
      h('div.actions-inline', h('button.btn', { type: 'button', testid: 'clean-from-here', text: 'Początek: teraz', on: { click: here(from) } }), h('button.btn', { type: 'button', testid: 'clean-to-here', text: 'Koniec: teraz', on: { click: here(to) } }),
        ok, h('button.btn.ghost', { type: 'button', text: 'Anuluj', on: { click: onClose } })));
    bindForm(form, ok, {
      check: () => {
        const a = parseTime(from.value), b = parseTime(to.value);
        return [[from, !Number.isFinite(a) ? 'Wpisz czas, np. 1:05,20.' : a >= (info.length || t.duration || Infinity) && 'To już po końcu utworu.'], [to, !Number.isFinite(b) ? 'Wpisz czas, np. 1:05,80.' : b <= a && 'Koniec musi być po początku.']];
      },
      send: async () => {
        const base = place ? without(place) : {};
        const add = [...(base.add || info.edits.add), { start: parseTime(from.value), end: parseTime(to.value), kind: what.value }];
        await save({ ...base, add, ...(done ? { done: [...info.edits.done, done] } : {}) }, 'Zapisano miejsce');
      },
      onError: () => null,
    });
    return { el: form, focus: () => from.input.focus() };
  }

  const act = (name, text, testid, run, cls = '') => h(`button.btn.sm${cls}`, { type: 'button', testid, 'aria-label': `${text}: ${name}`, text, on: { click: run } });
  /** Formularz otwiera się pod wierszem i zamyka poprzedni. */
  function openForm(row, back, opts) {
    body.querySelector('.clean-form')?.remove();
    const form = editor({ ...opts, onClose: () => { form.el.remove(); back().focus(); } });
    row.append(form.el);
    form.focus();
  }

  function row(p) {
    const name = `${stamp(p.start)}–${stamp(p.end)}`;
    const edit = act(name, 'Przesuń', 'clean-edit', () => openForm(el, () => edit, { place: p }));
    const el = h('li.clean-row', { testid: 'clean-place' },
      h('button.icon-btn', { type: 'button', testid: 'clean-listen', 'aria-label': `Posłuchaj oryginału: ${name}`, on: { click: () => listen(p) } }, icon('play')),
      h('div.clean-what', h('b', { text: name }), h('span.muted', { text: ` · ${KINDS[p.kind]} · ${SOURCE[p.source]}` }), p.text ? h('div', { text: p.text }) : null),
      h('div.actions-inline', edit, act(name, 'Usuń', 'clean-remove', () => quiet(without(p), 'Usunięto miejsce'))));
    return el;
  }

  function draw() {
    const { places, skipped, unplaced, edits } = info;
    summary.textContent = `Wyciszane miejsca (${places.length}${unplaced.length ? `, bez czasu: ${unplaced.length}` : ''})`;
    const plus = h('button.btn', { type: 'button', testid: 'clean-add', on: { click: () => openForm(foot, () => plus, {}) } }, icon('plus'), 'Dodaj miejsce');
    const foot = h('div.clean-foot', plus);
    const lost = (x) => {
      const add = act(x.text || KINDS[x.kind], 'Podaj czas', 'clean-place-lost', () => openForm(el, () => add, { kind: x.kind, done: x }));
      const el = h('li.clean-row', { testid: 'clean-lost' }, h('div.clean-what', h('b', { text: KINDS[x.kind] }), h('div', { text: x.text || 'Tak oznaczył administrator, ale w tekście tego nie widać.' })),
        h('div.actions-inline', add, act(x.text || KINDS[x.kind], 'Pomiń', 'clean-skip-lost', () => quiet({ done: [...edits.done, x] }, 'Pominięto'))));
      return el;
    };
    const back = (p) => h('li.clean-row', { testid: 'clean-skipped' }, h('div.clean-what', h('b', { text: `${stamp(p.start)}–${stamp(p.end)}` }), h('span.muted', { text: ` · ${KINDS[p.kind]}` }), h('div', { text: p.text })),
      act(stamp(p.start), 'Przywróć', 'clean-restore', () => quiet({ skip: edits.skip.filter((x) => Math.min(x.end, p.end) <= Math.max(x.start, p.start) || x.kind !== p.kind) }, 'Przywrócono miejsce')));
    body.replaceChildren(
      h('p.muted', { text: info.timed ? 'Cytaty widzi tylko administrator. Ręczne poprawki zostają także po ponownym rozpoznaniu.' : 'Utwór nie ma jeszcze czasów słów. Powstaną przy przygotowaniu wersji. Ręczne poprawki zostają.' }),
      places.length ? h('ul.clean-list', places.map(row)) : h('p', { testid: 'clean-none', text: 'Nie ma czego wyciszać.' }), foot,
      ...(unplaced.length ? [h('h3', { text: `Bez czasu w nagraniu: ${unplaced.length}` }), h('p.muted', { text: 'Te treści są w tekście, ale nie wiadomo, kiedy padają. Zostaną słyszalne, dopóki nie podasz czasu.' }), h('ul.clean-list', unplaced.map(lost))] : []),
      ...(skipped.length ? [h('h3', { text: `Pominięte: ${plural(skipped.length, 'miejsce', 'miejsca', 'miejsc')}` }), h('ul.clean-list', skipped.map(back))] : []));
  }
  /** Zmienił się tekst albo oznaczenie. Nie w trakcie wpisywania czasu. */
  const refresh = () => { if (info && !body.querySelector('.clean-form')) load(); };
  return { el: root, refresh };
}
