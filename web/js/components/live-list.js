// Listy, które same się uzupełniają: okno z warunkami i podglądem, opis warunków, zamiana na zwykłą listę.
import { api } from '../api.js';
import { accounts } from '../accounts-api.js';
import { h, nTracks, fmtNum, debounce } from '../util.js';
import { conditions, readField, writeField } from '../query.js';
import { icon } from './icons.js';
import { trackCover } from './cover.js';
import { openModal } from './modal.js';
import { field, bindForm, required } from './form.js';
import { hiddenBadge } from './visibility.js';
import { session } from '../session.js';

export const canMakeLive = () => !!session.user && session.features.has('live-lists');

const SORTS = { new: ['Najnowsze', 'najnowsze pierwsze'], title: ['Według tytułu', 'według tytułu'], artist: ['Według wykonawcy', 'według wykonawcy'], popular: ['Najczęściej pobierane', 'najczęściej pobierane pierwsze'] };
const LIMITS = [25, 50, 100, 200, 500];
const KINDS = { featured: 'Polecane', label: 'Etykiety', collection: 'Kolekcje', genre: 'Gatunki', decade: 'Dekady' };
const GONE = 'Kategoria, której nie ma już w katalogu';
const EMPTY = { q: '', category: null, sort: 'new', limit: 100 };

/** Warunki jako krótkie zdania; ostatnie mówi o kolejności i limicie. */
export function ruleTexts(rule) {
  const what = [...(rule.category ? [rule.category_name || GONE] : []), ...conditions(rule.q)];
  return [...(what.length ? what : ['Cały katalog']), `Do ${fmtNum(rule.limit)} ${rule.limit === 1 ? 'utworu' : 'utworów'}, ${SORTS[rule.sort][1]}`];
}
export const ruleTags = (rule) => h('ul.live-tags', { testid: 'live-rules', 'aria-label': 'Warunki' }, ruleTexts(rule).map((text) => h('li', { text })));

/** Sortowanie strony kategorii -> kolejność listy. */
const fromSort = (sort, category) => ({ title: 'title', artist: 'artist', plays: 'popular', downloads: 'popular' }[sort] || (!sort && category === 'popular' ? 'popular' : 'new'));

/** Przycisk przy wynikach. `get()` zwraca {q, category, sort, name} z tego, co widać teraz; null, gdy ta osoba nie może mieć takich list. */
export function saveLiveButton(get, onSaved) {
  if (!canMakeLive()) return null;
  const open = () => {
    const { q = '', category = null, sort = '', name = '' } = get();
    liveDialog({ rule: { q, category, sort: fromSort(sort, category) }, name: name || conditions(q).join(', '), onSaved });
  };
  return h('button.btn', { type: 'button', testid: 'live-save-as', title: 'Lista, która sama dobiera utwory według tych warunków', on: { click: open } }, icon('listAdd'), 'Zapisz jako listę');
}

function select(id, label, options, value) {
  const input = h('select.field', { id, testid: id }, options.map(([v, text]) => h('option', { value: v, text })));
  input.value = String(value);
  return { el: h('div.form-field', h('label.label', { for: id, text: label }), input), input };
}

/** Tworzy listę albo, gdy podano `list`, zmienia jej warunki, nazwę i opis. */
export function liveDialog({ list = null, rule = {}, name = '', onSaved }) {
  const start = { ...EMPTY, ...(list?.rule || rule) };
  const title = field('live-name', 'Nazwa listy', { maxlength: 80, autocomplete: 'off', value: list?.name ?? [...name].slice(0, 80).join('') });
  if (!title.value) title.input.autofocus = true;
  const q = field('live-q', 'Szukane słowa i filtry', { maxlength: 500, autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false', value: start.q,
    hint: 'Tak samo jak w wyszukiwarce, na przykład: remix -live rok:2010-2020. Puste pole to cały katalog albo cała kategoria.' });
  const artist = field('live-artist', 'Wykonawca', { maxlength: 100, autocomplete: 'off' });
  const from = field('live-from', 'Rok od', { inputmode: 'numeric', maxlength: 4, autocomplete: 'off' }), to = field('live-to', 'Rok do', { inputmode: 'numeric', maxlength: 4, autocomplete: 'off' });
  const category = select('live-category', 'Kategoria', [['', 'Każda'], ...(start.category ? [[start.category, start.category_name || '…']] : [])], start.category || '');
  const sort = select('live-sort', 'Kolejność', Object.entries(SORTS).map(([v, [text]]) => [v, text]), start.sort);
  const limit = select('live-limit', 'Najwięcej utworów', [...new Set([...LIMITS, start.limit])].sort((a, b) => a - b).map((n) => [n, fmtNum(n)]), start.limit);
  const desc = field('live-description', 'Opis (opcjonalnie)', { multiline: true, rows: 2, maxlength: 300, value: list?.description || '' });
  const save = h('button.btn.primary', { type: 'submit', testid: 'live-save' }, icon('check'), list ? 'Zapisz' : 'Utwórz listę');
  const total = h('b'), body = h('div'), seen = h('div.live-preview', { testid: 'live-preview' }, h('div', { role: 'status', testid: 'live-total' }, total), body);

  const read = () => ({ q: q.value.trim(), category: category.input.value || null, sort: sort.input.value, limit: Number(limit.input.value) });
  /** Pola obok są częścią zapytania, więc pokazują to, co w nim stoi. */
  const spread = () => { artist.input.value = readField(q.value, 'artist'); const y = readField(q.value, 'year'); from.input.value = y.from; to.input.value = y.to; };
  let ctrl = null, closed = false;
  async function look() {
    ctrl?.abort();
    const mine = ctrl = new AbortController();
    seen.setAttribute('aria-busy', 'true');
    try {
      const p = await accounts.livePreview({ rule: read(), ...(list && { list_id: list.id }) }, mine.signal);
      if (mine !== ctrl || closed) return;
      q.setError('');
      total.textContent = !p.total ? 'Teraz nic nie pasuje. Utwory pojawią się na liście, gdy trafią do katalogu.'
        : p.total > p.track_count ? `Pasujące utwory: ${fmtNum(p.total)}. Na liście będzie ${fmtNum(p.track_count)}.` : `Teraz na liście: ${nTracks(p.total)}`;
      body.replaceChildren(ruleTags(p.rule), ...p.notes.map((text) => h('p.search-note', icon('info'), h('span', { text }))), p.items.length ? h('ul.live-sample', { 'aria-label': 'Pierwsze utwory' }, p.items.map((t) => h('li',
        h('span.list-pick-cover', trackCover(t, 64)), h('span.t-text', h('span.t-title', { text: t.title }), h('span.t-sub', hiddenBadge(t), t.artist))))) : '');
    } catch (e) {
      if (e.name === 'AbortError' || mine !== ctrl || closed) return;
      total.textContent = '';
      body.replaceChildren();
      if (e.status === 422) q.setError(e.message); else total.textContent = e.message;
    } finally { if (mine === ctrl) seen.removeAttribute('aria-busy'); }
  }
  const soon = debounce(look, 350);
  q.input.addEventListener('input', () => { spread(); soon(); });
  const put = (key, value) => { q.input.value = writeField(q.value, key, value); soon(); };
  artist.input.addEventListener('input', () => put('artist', artist.value));
  for (const f of [from, to]) f.input.addEventListener('input', () => put('year', { from: from.value, to: to.value }));
  for (const s of [category, sort, limit]) s.input.addEventListener('change', look);

  api.categories().then(({ items }) => {
    const chosen = category.input.value, known = items.some((c) => c.id === chosen);
    category.input.replaceChildren(h('option', { value: '', text: 'Każda' }), chosen && !known ? h('option', { value: chosen, text: start.category_name || (chosen.startsWith('genre:') ? chosen.slice(6) : GONE) }) : '',
      ...Object.entries(KINDS).map(([kind, label]) => [label, items.filter((c) => c.kind === kind)]).filter(([, all]) => all.length)
        .map(([label, all]) => h('optgroup', { label }, all.map((c) => h('option', { value: c.id, text: c.name })))));
    category.input.value = chosen;
  }).catch(() => {}); // bez spisu kategorii okno działa dalej, z samymi słowami

  const form = h('form.dialog-form.live-form', { testid: 'live-form', novalidate: true },
    h('p.muted', { text: 'Utwory dobierają się same: nowe, które spełnią warunki, od razu są na liście.' }),
    title.el, q.el, h('div.live-row', category.el, artist.el), h('div.live-row.four', from.el, to.el, sort.el, limit.el), desc.el, seen, h('div.live-save', save));
  bindForm(form, save, {
    check: () => [required(title, 'Wpisz nazwę listy.')],
    onError: (e) => (e.status === 422 && /tekstu|warunk/i.test(e.message) && !/limit/i.test(e.message) ? [q, e.message] : null),
    send: async () => {
      const d = { name: title.value.trim(), description: desc.value.trim(), rule: read() };
      const saved = await (list ? accounts.updateLive(list.id, d) : accounts.createLive(d));
      m.close();
      await session.refreshLibrary();
      onSaved(saved);
    },
  });
  spread();
  const m = openModal({ title: list ? 'Edytuj listę' : 'Lista, która sama się uzupełnia', body: form, testid: 'live-dialog', wide: true, onClose: () => { closed = true; ctrl?.abort(); } });
  look();
}

/** Oznaczenie na stronie listy: czym ta lista jest i dlaczego nie da się w niej nic przestawić. */
export function liveNote(list) {
  const owner = list.role === 'owner';
  const text = !owner ? 'Utwory dobierają się same z katalogu, więc lista zmienia się razem z nim.'
    : `Utwory dobierają się same, więc nie dodaje się ich ręcznie ani nie przestawia. Jeśli wolisz to robić, zamień ją na zwykłą listę.${canMakeLive() ? '' : ' Zmiana warunków jest teraz wyłączona przez administratora; lista działa dalej.'}`;
  return h('section.live-note', { testid: 'live-note', 'aria-label': 'Ta lista sama się uzupełnia' }, icon('refresh'),
    h('div', h('b', { text: 'Ta lista sama się uzupełnia' }), h('p', { text }), list.rule ? ruleTags(list.rule) : null));
}
