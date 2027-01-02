// Zaznaczanie wielu utworów na siatkach i listach: przycisk „Zaznacz”, pola na kaflach lub wierszach i pasek akcji na dole.
import { h, nTracks, trackLabel } from '../util.js';
import { icon } from './icons.js';
import { toast, toastError } from './toast.js';
import { session } from '../session.js';
import { onRoute, render } from '../router.js';
import { addToListDialog } from './lists.js';
import { downloadZip } from './actions.js';
import { addToPackDialog } from './packs.js';
import { bulkEditDialog } from './bulk-edit.js';
import { labelsDialog } from './labels.js';
import { visibilityDialog } from './visibility.js';
import { trashTracks } from './file-tools.js';

/** Tyle utworów przyjmuje jedno dodanie do listy. */
const MAX = 500;
const picked = new Map(); // id -> utwór albo pozycja listy {item_id, track, title, artist}
const cards = new WeakMap(); // kafel lub wiersz -> to samo
let bar = null; // istnieje tylko w trakcie zaznaczania
let path = '';

const idOf = (t) => t.item_id ?? t.id;
/** Zaznaczone utwory; pozycja bez pliku w bibliotece ma track = null i da się ją tylko usunąć. */
const pickedTracks = () => [...picked.values()].map((t) => ('item_id' in t ? t.track : t)).filter(Boolean);
const canSelect = () => !!session.user || session.canDownload;

/** Kafel zgłasza się przy budowie, więc doładowane w trakcie zaznaczania też mają pole wyboru. */
export function selectable(card, t) {
  cards.set(card, t);
  if (bar) addBox(card);
  return card;
}

/**
 * Przycisk trybu zaznaczania; `loadAll(max)` zwraca utwory całej kategorii, także jeszcze niewczytane. null, gdy nie ma co z nimi zrobić.
 * Na liście: remove(pozycje) -> czy się udało, removeLabel to napis przycisku, skip to id tej listy.
 * redraw(): co odświeżyć po zmianie widoczności albo opisów, gdy nie całą stronę.
 */
export function selectButton(loadAll, opts = {}) {
  if (!canSelect()) return null;
  const b = h('button.btn.select-start', { type: 'button', testid: 'select-start' }, icon('check'), 'Zaznacz');
  b.addEventListener('click', () => (bar ? stop() : begin(loadAll, b, opts)));
  return b;
}

function addBox(card) {
  if (card.querySelector('.pc-select')) return;
  const t = cards.get(card);
  const box = h('button.pc-select', { type: 'button', role: 'checkbox', testid: 'select-box', 'aria-label': `Zaznacz: ${trackLabel(t)}` }, h('span.pc-check', icon('check')));
  box.addEventListener('click', () => {
    if (picked.has(idOf(t))) { picked.delete(idOf(t)); bar.full = false; }
    else if (picked.size >= MAX) { toast(`Naraz można zaznaczyć najwyżej ${nTracks(MAX)}.`); return; }
    else picked.set(idOf(t), t);
    paint('item_id' in t ? [card] : undefined); // lista ma tysiące wierszy, a na siatce ten sam utwór może być dwa razy
  });
  card.append(box);
  paintBox(card);
}

function paintBox(card) {
  const on = picked.has(idOf(cards.get(card)));
  card.classList.toggle('is-picked', on);
  card.querySelector('.pc-select').setAttribute('aria-checked', String(on));
}

const visible = () => [...document.querySelectorAll('#view :is([data-testid="product-card"], [data-testid="track-row"])')].filter((c) => cards.has(c));

function paint(changed = visible()) {
  changed.forEach((c) => c.querySelector('.pc-select') && paintBox(c));
  const away = document.querySelectorAll('#view .is-picked[hidden]').length; // wybrane przed wpisaniem filtra też się liczą
  bar.count.textContent = picked.size ? `Zaznaczono ${nTracks(picked.size)}${away ? ` (poza filtrem: ${away})` : ''}` : 'Wybierz utwory';
  const none = !pickedTracks().length;
  bar.needTracks.forEach((b) => { b.disabled = none; });
  if (bar.del) bar.del.disabled = !picked.size;
  bar.all.hidden = bar.full; // jeden przycisk na zmianę: „Wszystkie” albo „Odznacz”
  bar.none.hidden = !bar.full;
}

/** Filtr listy pokazał inne wiersze: „Wszystkie” znów ma co dodać. */
export function selectionChanged() {
  if (!bar) return;
  bar.full = false;
  paint();
}

async function refreshPage() {
  await render();
  document.querySelector('#view [data-testid="select-start"]')?.focus({ preventScroll: true });
}

function begin(loadAll, opener, { remove = null, removeLabel = 'Usuń z listy', skip = null, redraw = refreshPage }) {
  const many = !!remove || session.isAdmin; // co najmniej trzy przyciski: na telefonie mieszczą się tylko z krótkimi napisami
  const count = h('span.sb-count', { role: 'status', testid: 'select-count' });
  const btn = (cls, testid, ic, text, click, short = text) => h(`button.btn${cls}`, { type: 'button', testid, 'aria-label': many && short !== text ? text : null, on: { click } }, ic && icon(ic),
    many && short !== text ? [h('span.sb-long', { text }), h('span.sb-short', { text: short })] : text);
  const add = session.user && btn('.primary', 'select-add', 'listAdd', 'Dodaj do listy', () => addToListDialog(pickedTracks(), { onAdded: stop, skip }), 'Dodaj');
  const pack = session.isAdmin && btn('', 'select-pack', 'library', 'Do paczki', () => addToPackDialog(pickedTracks(), { onAdded: stop }), 'Paczka');
  const zip = session.canDownload && btn(session.user ? '' : '.primary', 'select-zip', 'zip', 'Pobierz (ZIP)', async () => {
    zip.disabled = true;
    const ok = await downloadZip(pickedTracks());
    if (ok) stop(); else if (bar) paint();
  }, 'ZIP');
  const edit = session.isAdmin && btn('', 'select-edit', 'edit', 'Popraw opisy', async () => {
    edit.disabled = true;
    try { await bulkEditDialog(pickedTracks(), { opener: edit, onSaved: stop, redraw }); } finally { if (bar) paint(); }
  }, 'Popraw');
  const tags = session.isAdmin && btn('', 'select-labels', 'tag', 'Etykiety', async () => {
    tags.disabled = true;
    try { await labelsDialog(pickedTracks(), { opener: tags, onSaved: stop, redraw }); } finally { if (bar) paint(); }
  });
  const seen = session.isAdmin && btn('', 'select-visibility', 'eye', 'Widoczność', () => visibilityDialog(pickedTracks(), { onSaved: stop, redraw }));
  const bin = session.features.has('file_tools') && btn('', 'select-trash', 'trash', 'Do kosza', () => trashTracks(pickedTracks(), { done: () => { stop(); redraw(); } }), 'Kosz');
  const del = remove && btn('', 'select-remove', 'trash', removeLabel, async () => {
    const mine = bar;
    el.inert = true;
    const ok = await remove([...picked.values()]);
    if (bar !== mine) return;
    if (ok) { stop(); return; }
    el.inert = false;
    paint();
  }, 'Usuń');
  const all = btn('.ghost', 'select-all', null, 'Wszystkie', async () => {
    const mine = bar;
    all.disabled = true;
    try {
      const tracks = await loadAll(MAX + 1);
      if (bar !== mine) return; // w międzyczasie wyszedł z zaznaczania
      for (const t of tracks) if (picked.size < MAX) picked.set(idOf(t), t);
      if (tracks.some((t) => !picked.has(idOf(t)))) toast(`Naraz można zaznaczyć najwyżej ${nTracks(MAX)}, wybrano pierwsze.`, { timeout: 6000 });
      bar.full = true;
      const focused = document.activeElement === all || document.activeElement === document.body;
      paint();
      if (focused) none.focus();
    } catch (e) { toastError(e, 'Nie udało się wczytać utworów'); } finally { all.disabled = false; }
  });
  all.setAttribute('aria-label', 'Zaznacz wszystkie');
  const none = btn('.ghost', 'select-none', null, 'Odznacz', () => { picked.clear(); bar.full = false; paint(); all.focus(); });
  const close = h('button.icon-btn', { type: 'button', testid: 'select-cancel', title: 'Zakończ zaznaczanie', 'aria-label': 'Zakończ zaznaczanie', on: { click: stop } }, icon('close'));
  const el = h('div.select-bar', { role: 'toolbar', testid: 'select-bar', 'aria-label': 'Zaznaczone utwory' }, close, count, all, none, h('div.sb-main', add, pack, zip, edit, tags, seen, bin, del));
  el.classList.toggle('has-remove', many);
  bar = { el, count, all, none, full: false, opener, del, needTracks: [add, pack, zip, edit, tags, seen, bin].filter(Boolean) };
  path = location.hash;
  opener.setAttribute('aria-pressed', 'true');
  document.body.classList.add('selecting');
  document.body.append(el);
  visible().forEach(addBox);
  document.addEventListener('keydown', onKey);
  paint();
}

export function stop() {
  if (!bar) return;
  const { el, opener } = bar;
  bar = null;
  picked.clear();
  document.removeEventListener('keydown', onKey);
  document.body.classList.remove('selecting');
  document.querySelectorAll('.pc-select').forEach((b) => b.remove());
  document.querySelectorAll('.is-picked').forEach((c) => c.classList.remove('is-picked'));
  opener.removeAttribute('aria-pressed');
  el.remove();
  if (opener.isConnected) opener.focus({ preventScroll: true }); // z dołu długiej listy strona nie skacze na górę
}

const onKey = (e) => { if (e.key === 'Escape' && !e.defaultPrevented && e.target.type !== 'search' && !document.querySelector('.backdrop')) stop(); };
// Inna strona, fraza albo sortowanie: zaznaczenie dotyczyło poprzedniej listy.
onRoute(() => { if (bar && (location.hash !== path || !canSelect())) stop(); });
