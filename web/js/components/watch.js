// Obserwowanie gatunku, dekady, kolekcji albo wyszukiwania: nazwa, adresy i przycisk „Obserwuj” z „Cofnij” po rezygnacji.
import { accounts } from '../accounts-api.js';
import { h, fold } from '../util.js';
import { conditions, tokenize } from '../query.js';
import { icon, setIcon } from './icons.js';
import { categoryHref, categoryIcon, kindLabel } from './product.js';
import { filtersOf } from './quick-filters.js';
import { toast, toastError } from './toast.js';
import { signedIn, actionFailed } from './track-actions.js';
import { session } from '../session.js';

export const canWatch = () => session.features.has('watches');

// ---------- nazwa i adresy; `w` to {q, category, category_name} ----------
const KINDS = { genre: 'genre', decade: 'decade', folder: 'collection' };
/** Rodzaj kategorii z jej id. '' dla „Nowości” i innych układanych przez sklep: zmieniają się same, więc nie ma czego obserwować. */
export const watchKind = (category) => KINDS[(category || '').split(':')[0]] || '';
const categoryName = (w) => w.category_name || (w.category.startsWith('genre:') ? w.category.slice(6) : kindLabel(watchKind(w.category)));

export const watchName = (w) => [...(w.category ? [categoryName(w)] : []), ...conditions(w.q)].join(', ');
export const watchIcon = (w) => (w.category ? categoryIcon({ id: w.category, kind: watchKind(w.category) }) : 'search');
export const watchType = (w) => (w.category ? kindLabel(watchKind(w.category)) : 'Wyszukiwanie');
/** Razem z rodzajem, gdy nie widać go obok; „Lata 1990.” mówią same za siebie. */
export const watchTitle = (w) => (watchKind(w.category) === 'decade' ? watchName(w) : `${watchType(w)}: ${watchName(w)}`);
/** O kategorii, której utwory zniknęły ze sklepu; obserwowanie zostaje. */
export const goneText = (w) => ({ genre: 'Tego gatunku nie ma teraz w sklepie. Damy znać, gdy wróci.', decade: 'Utworów z tych lat nie ma teraz w sklepie. Damy znać, gdy wrócą.',
  collection: 'Tej kolekcji nie ma teraz w sklepie. Damy znać, gdy wróci.' }[watchKind(w.category)]);
/** Same nowe utwory. `after`: od kiedy, dzięki temu po obejrzeniu i powrocie dalej widać te same. */
export const watchHref = (id, after) => `#/me/dla-ciebie/${id}?${new URLSearchParams({ od: after })}`;
/** Wszystkie pasujące, w kategorii najnowsze pierwsze. */
export function watchAllHref(w) {
  if (!w.category) return `#/?${new URLSearchParams({ q: w.q })}`;
  const filters = Object.entries(filtersOf(w.q) || {}).filter(([, v]) => v);
  return `${categoryHref(w.category)}?${new URLSearchParams([...filters, ['sort', 'added'], ['order', 'desc']])}`;
}

// ---------- przycisk ----------
/** Jak na serwerze: wielkość liter nie ma znaczenia, poza operatorem „LUB”. */
const keyOf = ({ q = '', category }) => `${category || ''}\n${tokenize(q).map((t) => (t.op ? t.raw : fold(t.raw))).join(' ')}`;
const mine = (w) => session.watches.find((x) => keyOf(x) === keyOf(w));
/** Świeżo z serwera: na innym urządzeniu mogło się to zmienić po wczytaniu strony. */
export const remember = (w) => session.setWatches([...session.watches.filter((x) => keyOf(x) !== keyOf(w)), w]);

/** `w`: {q, category} albo to, co zwróciła rezygnacja (wtedy nowe dalej są nowe). */
async function start(w) {
  const { q = '', category = null, category_name, since, seen } = w;
  const saved = await accounts.addWatch({ q, category, ...(seen && { category_name, since, seen }) });
  remember(saved);
  session.syncNews().catch(() => {});
  return saved;
}
async function stop({ id }) {
  const removed = await accounts.removeWatch(id);
  session.setWatches(session.watches.filter((x) => x.id !== id));
  session.syncNews().catch(() => {}); // jego powiadomienie znika spod dzwonka
  return removed;
}
function failed(e) {
  if (e.status === 404 || e.status === 409) session.load().catch(() => {}); // zmienione na innym urządzeniu albo wyłączone przez administratora
  if ([404, 409, 422].includes(e.status)) toastError(e); else actionFailed(e, 'Nie udało się zapisać');
}

/**
 * Przycisk przełączający; `get()` zwraca {q, category, category_name} z tego, co widać teraz. `labels`: napis przed obserwowaniem i w trakcie.
 * `onChange(zapisane | null)` po każdej zmianie, także po „Cofnij”.
 */
export function watchButton(get, { cls = '', labels = ['Obserwuj', 'Obserwujesz'], onChange = () => {} } = {}) {
  const text = h('span'), b = h(`button.btn.watch-btn${cls}`, { type: 'button', testid: 'watch' }, icon('plus'), text);
  let busy = false, removed = null; // zdjęte tym przyciskiem: ponowne kliknięcie nie gubi tego, co było nowe
  b.paint = () => {
    const w = get(), on = !!mine(w);
    b.hidden = !canWatch();
    setIcon(b, on ? 'check' : 'plus');
    text.textContent = labels[Number(on)];
    b.setAttribute('aria-pressed', String(on));
    b.setAttribute('aria-label', `${text.textContent}: ${watchName(w)}`);
    b.title = on ? 'Przestań obserwować' : 'Damy znać, gdy pojawi się coś nowego';
  };
  const undo = async (gone) => { try { onChange(await start(gone)); } catch (e) { failed(e); } };
  b.addEventListener('click', async () => {
    if (!signedIn('obserwować gatunki i wyszukiwania') || busy) return;
    const w = get(), had = mine(w), name = watchName(w);
    busy = true;
    try {
      if (had) {
        const gone = removed = await stop(had);
        onChange(null);
        toast(`Nie obserwujesz już: ${name}.`, { timeout: 8000, action: { label: 'Cofnij', run: () => undo(gone) } });
      } else {
        onChange(await start(removed && keyOf(removed) === keyOf(w) ? removed : w));
        toast(`Obserwujesz: ${name}. ${session.inbox?.kinds.includes('watched') ? 'Damy znać pod dzwonkiem, gdy pojawi się coś nowego.' : 'Nowe utwory pokażemy w „Mojej muzyce”, w zakładce „Dla Ciebie”.'}`, { type: 'ok', timeout: 6000 });
      }
    } catch (e) { failed(e); } finally { busy = false; }
  });
  b.paint();
  return b;
}
session.addEventListener('change', () => document.querySelectorAll('button[data-testid="watch"]').forEach((b) => b.paint?.()));
