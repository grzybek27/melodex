// „Droga do…”: lista od wybranego utworu do innego, w której kolejne brzmią coraz bardziej jak cel (analiza z Navidrome).
// Wybór jest w adresie (#/path?from=&to=&count=), więc działa „Wstecz” i odświeżenie strony.
import { api } from '../api.js';
import { h, debounce, nTracks, trackLabel } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState, spinner } from '../components/ui.js';
import { trackCover } from '../components/cover.js';
import { trackRows } from '../components/track-rows.js';
import { addToListDialog } from '../components/lists.js';
import { navigate } from '../router.js';
import { session } from '../session.js';
import { setTitle } from '../brand.js';
import { listActions } from '../components/list-tools.js';
import { hiddenBadge } from '../components/visibility.js';
import { guest } from './me.js';

const COUNTS = [10, 25, 50];
const FOUND = 6;

const trackLine = (t) => [h('span.list-pick-cover', trackCover(t, 64)), h('span.t-text', h('span.t-title', { text: t.title }), h('span.t-sub', hiddenBadge(t), t.artist))];

/** Pole wyboru utworu: wyszukiwarka, a po wyborze utwór z przyciskiem „Zmień”. */
function trackPicker(id, label, start, signal, onChange) {
  const input = h('input.field', { type: 'search', id, testid: id, placeholder: 'Tytuł lub wykonawca', autocomplete: 'off', spellcheck: 'false', maxlength: '120', 'aria-describedby': `${id}-info` });
  const info = h('p.hint', { id: `${id}-info`, role: 'status' });
  const list = h('ul.list-picks');
  const search = h('div', h('label.label', { for: id, text: label }), input, info, list);
  const change = h('button.btn.sm', { type: 'button', testid: `${id}-change`, 'aria-label': `Zmień: ${label}`, text: 'Zmień' });
  const chosen = h('div');
  const el = h('div.path-pick', search, chosen);
  let track = start, turn = 0;

  function draw() {
    search.hidden = !!track;
    chosen.replaceChildren(...(track ? [h('span.label', { text: label }), h('div.path-chosen', { testid: `${id}-chosen` }, trackLine(track), change)] : []));
  }
  function pick(t) {
    turn++;
    track = t;
    draw();
    onChange();
  }
  async function find() {
    const q = input.value.trim(), mine = ++turn;
    if (!q) { list.replaceChildren(); info.textContent = ''; return; }
    try {
      const { items } = await api.tracks({ q, limit: FOUND }, signal);
      if (mine !== turn) return;
      info.textContent = items.length ? '' : 'Nic nie znaleziono.';
      list.replaceChildren(...items.map((t) => h('li', h('button.list-pick', { type: 'button', testid: `${id}-option`, 'aria-label': `Wybierz: ${trackLabel(t)}`, on: { click: () => { pick(t); change.focus(); } } }, trackLine(t)))));
    } catch (e) {
      if (e.name === 'AbortError' || mine !== turn) return;
      list.replaceChildren();
      info.textContent = e.message;
    }
  }
  const lazy = debounce(find, 200);
  input.addEventListener('input', lazy);
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); lazy.cancel(); find(); } });
  change.addEventListener('click', () => { pick(null); input.focus(); input.select(); });
  draw();
  return { el, get track() { return track; }, set(t) { input.value = ''; list.replaceChildren(); info.textContent = ''; pick(t); } };
}

const loadTrack = async (id, signal) => {
  if (!/^\d+$/.test(id || '')) return null;
  try { return await api.track(id, signal); } catch (e) { if (e.status === 404) return null; throw e; }
};

export async function pathView(root, { query, signal }) {
  setTitle('Droga do…');
  if (!session.user) { guest(root); return undefined; }
  if (!session.features.has('similar')) {
    root.append(emptyState('wave', 'Droga do… jest niedostępna', 'Potrzebuje analizy brzmienia z Navidrome z wtyczką AudioMuse-AI.', h('a.btn', { href: '#/me/listy', text: 'Moje listy' })));
    return undefined;
  }
  const [a, b] = await Promise.all([loadTrack(query.get('from'), signal), loadTrack(query.get('to'), signal)]);
  let count = COUNTS.find((n) => String(n) === query.get('count')) || 25;

  const make = h('button.btn.primary', { type: 'button', testid: 'path-make' }, icon('wave'), 'Ułóż drogę');
  const swap = h('button.btn', { type: 'button', testid: 'path-swap' }, icon('refresh'), 'Zamień miejscami');
  const note = h('p.hint', { testid: 'path-note' });
  const sync = () => {
    const same = from.track && from.track.id === to.track?.id;
    make.disabled = !from.track || !to.track || same;
    swap.disabled = !from.track && !to.track;
    note.textContent = same ? 'Wybierz dwa różne utwory.' : '';
  };
  const from = trackPicker('path-from', 'Od utworu', a, signal, () => sync());
  const to = trackPicker('path-to', 'Do utworu', b, signal, () => sync());
  const lengths = COUNTS.map((n) => {
    const x = h('button', { type: 'button', testid: `path-count-${n}`, 'aria-pressed': String(n === count), text: String(n) });
    x.addEventListener('click', () => { count = n; lengths.forEach((o) => o.setAttribute('aria-pressed', String(o === x))); });
    return x;
  });
  swap.addEventListener('click', () => { const [x, y] = [from.track, to.track]; from.set(y); to.set(x); });
  make.addEventListener('click', () => navigate(`#/path?from=${from.track.id}&to=${to.track.id}&count=${count}`));
  sync();

  const out = h('div', { testid: 'path-result' });
  let rows = null;
  root.append(
    h('a.back-link', { href: '#/me/listy', testid: 'path-back', text: '← Listy' }),
    h('header', h('h1', { text: 'Droga do…' }), h('p.muted', { text: 'Wybierz dwa utwory, a powstanie między nimi lista, w której brzmienie zmienia się stopniowo.' })),
    h('div.card-panel.path-form', { testid: 'path-form' }, h('div.path-picks', from.el, to.el),
      h('div', h('span.label', { id: 'path-len', text: 'Długość (najwyżej tyle utworów)' }), h('div.segmented', { role: 'group', 'aria-labelledby': 'path-len' }, lengths)),
      h('div.actions-inline', make, swap), note),
    out);

  async function run() {
    out.replaceChildren(spinner('Układam drogę…'));
    try {
      const { items, total } = await api.path(a.id, b.id, count, signal);
      const list = items.map((track) => ({ track, title: track.title, artist: track.artist }));
      rows = trackRows(list);
      const save = h('button.btn', { type: 'button', testid: 'path-save', on: { click: () => addToListDialog(items) } }, icon('listAdd'), 'Zapisz na liście');
      const missing = total - items.length;
      const text = [`${nTracks(items.length)}. Grają po kolei, dopóki jesteś na tej stronie.`,
        missing > 0 ? `Pominięto ${nTracks(missing)}, bo nie ma ich w tej bibliotece albo są inną wersją utworu z listy.` : ''].filter(Boolean).join(' ');
      out.replaceChildren(h('div.actions', listActions(rows).nodes, save), h('p.muted', { testid: 'path-count', role: 'status', text }), rows.el);
    } catch (e) {
      if (e.name === 'AbortError') return;
      if (e.status === 401) { session.expire(); root.replaceChildren(); guest(root); return; }
      out.replaceChildren(emptyState('info', 'Nie udało się ułożyć drogi', e.message, e.status === 409 ? null : h('button.btn', { type: 'button', testid: 'path-retry', text: 'Spróbuj ponownie', on: { click: run } })));
    }
  }
  if (a && b && a.id !== b.id) run();
  return () => rows?.destroy();
}
