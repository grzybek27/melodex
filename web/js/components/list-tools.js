// Długie listy i ulubione: „Odtwórz” i „ZIP”, filtr, sortowanie, zaznaczanie. Sortowanie zmienia tylko widok; kolejność zapisuje dopiero przycisk.
import { h, fold, fmtNum, debounce } from '../util.js';
import { icon } from './icons.js';
import { downloadZip } from './actions.js';
import { selectButton, selectionChanged, stop as stopSelecting } from './select.js';
import { session } from '../session.js';

const MIN = 8; // do tylu utworów wszystko widać bez szukania
const collator = new Intl.Collator('pl', { numeric: true, sensitivity: 'base' });
export const compare = (a, b) => collator.compare(a || '', b || '');

/** Wszystkie słowa w dowolnej kolejności, w tekście po fold(); null, gdy nic nie wpisano. */
export function matcher(q) {
  const words = fold(q).split(/\s+/).filter(Boolean);
  return words.length ? (text) => words.every((w) => text.includes(w)) : null;
}

/** Pole filtra i wybór sortowania; sorts: [[wartość, nazwa]]. */
export function toolFields(id, label, sorts) {
  return {
    filter: h('input.field', { type: 'search', testid: `${id}-filter`, placeholder: label, 'aria-label': label, autocomplete: 'off' }),
    sort: h('select.field', { testid: `${id}-sort`, 'aria-label': 'Sortowanie' }, sorts.map(([v, text]) => h('option', { value: v, text }))),
  };
}

/** Pasek „Odtwórz” i „ZIP” wspólny dla ulubionych, list i paczek. Obejmuje to, co widać; z `whole` ZIP ma zawsze wszystko. */
export function listActions(rows, { zipLabel = 'Pobierz (ZIP)', whole = false } = {}) {
  let busy = false;
  const play = h('button.btn.primary', { type: 'button', testid: 'play-all', on: { click: () => rows.play() } }, icon('play'), 'Odtwórz');
  const zip = h('button.btn', { type: 'button', testid: 'list-zip' }, icon('zip'), zipLabel);
  const sync = () => {
    play.hidden = !rows.items.some((i) => i.track);
    zip.hidden = play.hidden || !session.canDownload;
    play.disabled = !rows.visible.some((i) => i.track);
    zip.disabled = busy || (whole ? play.hidden : play.disabled);
  };
  zip.addEventListener('click', async () => {
    busy = true;
    sync();
    try { await downloadZip((whole ? rows.items : rows.visible).filter((i) => i.track).map((i) => i.track)); } finally { busy = false; sync(); }
  });
  sync();
  return { nodes: [play, zip], sync };
}

const title = (i) => i.track?.title ?? i.title, artist = (i) => i.track?.artist ?? i.artist;
const SORTS = {
  title: ['Tytuł (A–Z)', (a, b) => compare(title(a), title(b)) || compare(artist(a), artist(b))],
  artist: ['Wykonawca (A–Z)', (a, b) => compare(artist(a), artist(b)) || compare(title(a), title(b))],
  added: ['Ostatnio dodane', (a, b) => (Date.parse(b.added_at) || 0) - (Date.parse(a.added_at) || 0) || b.item_id - a.item_id],
  longest: ['Najdłuższe', (a, b) => (b.track?.duration || 0) - (a.track?.duration || 0)],
  shortest: ['Najkrótsze', (a, b) => (a.track?.duration || 1e9) - (b.track?.duration || 1e9)], // bez pliku na końcu
};

/**
 * trackTools(rows, {label, first, sorts, onSave, onSync, remove, removeLabel, skip}) -> {el, sync, destroy}
 * first: nazwa zwykłej kolejności; onSave(pozycje) zapisuje posortowaną listę i zwraca, czy się udało (podaje go tylko lista, którą można przestawiać);
 * remove, removeLabel, skip: patrz selectButton. sync() trzeba wołać po każdym rows.draw(); onSync odświeża resztę strony.
 */
export function trackTools(rows, { label = 'Szukaj na tej liście', first = 'Kolejność listy', sorts = Object.keys(SORTS), onSave = null, onSync, ...select }) {
  const texts = new WeakMap();
  const textOf = (i) => {
    if (!texts.has(i)) texts.set(i, fold(`${title(i)} ${artist(i)} ${i.track?.album || ''}`));
    return texts.get(i);
  };
  const { filter, sort } = toolFields('list', label, [['', first], ...sorts.map((k) => [k, SORTS[k][0]])]);
  const pick = selectButton(async (max) => rows.visible.filter(rows.canPick).slice(0, max), select);
  const row = h('div.list-tools-row', filter, sort, pick);
  const count = h('span', { role: 'status', testid: 'list-count' });
  const why = onSave && h('span', { testid: 'list-locked', text: 'Wiersze można przeciągać tylko w kolejności listy i bez filtra.' });
  const save = onSave && h('button.btn', { type: 'button', testid: 'list-save-order' }, icon('check'), 'Zapisz tę kolejność');
  const reset = h('button.btn.ghost', { type: 'button', testid: 'list-reset', text: 'Wyczyść', 'aria-label': 'Wyczyść filtr i sortowanie' });
  const none = h('p.muted', { testid: 'list-none', text: 'Żaden utwór nie pasuje. Spróbuj krótszej frazy.' });
  const el = h('div.list-tools', { testid: 'list-tools' }, row, h('div.list-note.muted', count, why, save, reset), none);
  let match = null;

  function sync() {
    const all = rows.items.length, seen = rows.visible.length, active = !!match || !!sort.value;
    filter.hidden = sort.hidden = all <= MIN && !active;
    row.hidden = !all || (filter.hidden && !pick);
    count.textContent = match ? `${fmtNum(seen)} z ${fmtNum(all)} ${all === 1 ? 'utworu' : 'utworów'}` : '';
    if (onSave) { why.hidden = !active; save.hidden = !sort.value || !!match; } // z filtrem nie widać całej kolejności, którą by się zapisało
    reset.hidden = !active;
    none.hidden = !match || !!seen || !all;
    selectionChanged();
    onSync();
  }
  function apply() {
    later.cancel();
    match = matcher(filter.value);
    const by = SORTS[sort.value]?.[1], fits = match;
    rows.arrange(by || fits ? (items) => ({ order: by ? [...items].sort(by) : items, match: fits && ((i) => fits(textOf(i))) }) : null);
    sync();
  }
  const later = debounce(apply, 120);
  filter.addEventListener('input', later);
  sort.addEventListener('change', apply);
  reset.addEventListener('click', () => { filter.value = sort.value = ''; apply(); sort.focus({ preventScroll: true }); });
  save?.addEventListener('click', async () => {
    const next = rows.visible, was = sort.value;
    save.disabled = true;
    sort.value = '';
    apply();
    sort.focus({ preventScroll: true }); // przycisk właśnie zniknął
    const ok = await onSave(next);
    save.disabled = false;
    if (!ok && !sort.value) { sort.value = was; apply(); }
  });
  sync();
  return { el, sync, destroy() { later.cancel(); stopSelecting(); } };
}

/** Po usunięciu i ponownym dodaniu utwór ma nowe item_id, więc utwory poznajemy po id z biblioteki. */
export const itemKey = (i) => (i.track ? `t${i.track.id}` : `i${i.item_id}`);

/**
 * Kolejność po cofnięciu usunięcia: `now` to pozycje z serwera (przywrócone są na końcu), `before` kolejność sprzed usunięcia.
 * Każdy przywrócony utwór staje za tym samym utworem co wcześniej; zmiany innych osób zostają.
 */
export function putBack(now, back, before) {
  const returned = new Set(back.map(itemKey)), found = new Map(now.map((i) => [itemKey(i), i]));
  const after = new Map([[null, []]]);
  let anchor = null;
  for (const i of before) {
    const key = itemKey(i);
    if (!found.has(key)) continue;
    if (returned.has(key)) after.get(anchor).push(found.get(key));
    else { anchor = key; after.set(key, []); }
  }
  return [...after.get(null), ...now.filter((i) => !returned.has(itemKey(i))).flatMap((i) => [i, ...(after.get(itemKey(i)) || [])])];
}

/** Świeże dane z serwera, ale z dotychczasowymi obiektami: ich wiersze już istnieją. */
export function reuse(rows, items) {
  const old = new Map(rows.items.map((i) => [i.item_id, i]));
  return items.map((i) => old.get(i.item_id) || i);
}

/** Tyle czasu jest na „Cofnij”. */
export const UNDO_MS = 10_000;
