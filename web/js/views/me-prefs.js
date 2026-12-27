// „Moja muzyka” → Konto → Personalizacja: gatunki, układ strony głównej, wielkość kafli i strona startowa. Zapis na koncie, więc działa na każdym urządzeniu.
import { api } from '../api.js';
import { accounts } from '../accounts-api.js';
import { h, fold, debounce, nTracks } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { toast } from '../components/toast.js';
import { bindForm } from '../components/form.js';
import { confirmDialog } from '../components/lists.js';
import { reorderable } from '../components/reorder.js';
import { HOME_SECTIONS, loadHome } from '../home.js';
import { TILES, STARTS } from '../prefs.js';
import { render } from '../router.js';
import { session } from '../session.js';

export const PREFS_HREF = '#/me/personalizacja';
const MAX = 20, MANY = 24;

export async function personal(body, signal) {
  const [prefs, genres] = await Promise.all([accounts.prefs(signal), api.genres(signal)]);
  const back = h('a.btn.ghost.sm.back-konto', { href: '#/me/konto' }, icon('chevronLeft'), 'Konto');
  if (!Object.values(prefs.options).some(Boolean)) {
    body.append(back, emptyState('star', 'Personalizacja jest wyłączona', 'Administrator sklepu na razie jej nie udostępnia. Twoje wcześniejsze wybory czekają.'));
    return undefined;
  }
  const host = h('div');
  let form = draw(prefs);
  host.append(form.el);
  body.append(back, h('h2.prefs-title', { text: 'Personalizacja' }), h('p.muted', { text: 'Te ustawienia widzisz tylko Ty, na każdym urządzeniu, na którym się zalogujesz.' }), host);
  return () => form.destroy();

  function redraw(next, focus) {
    form.destroy();
    form = draw(next);
    host.replaceChildren(form.el);
    host.querySelector(`[data-testid="${focus}"]`)?.focus({ preventScroll: true });
  }

  function saved(next, msg) {
    session.setPrefs({ tiles: next.options.tiles ? next.tiles : 'normal', start: next.options.start ? next.start : 'home' });
    loadHome(true).catch(() => {});
    toast(msg, { type: 'ok' });
  }

  function draw(p) {
    const may = p.options, parts = [];
    const unsaved = h('p.hint', { role: 'status', testid: 'prefs-unsaved' });
    let layout = null, chips = null, look = null, touched = false;
    const draft = () => ({ ...(chips && { genres: chips.value() }), ...(layout && { sections: layout.value() }), ...look?.value() });
    const show = () => { unsaved.textContent = JSON.stringify(draft()) === before ? '' : 'Masz niezapisane zmiany.'; };

    if (may.genres) parts.push((chips = genrePicker(p.genres, genres.items, (n) => {
      if (!touched) layout?.set('mygenres', n > 0); // pierwszy gatunek od razu włącza swoją półkę
      show();
    })).el);
    if (may.layout) parts.push((layout = homeOrder(p, (id) => { if (id === 'mygenres') touched = true; show(); })).el);
    if (may.tiles || may.start) parts.push((look = lookCard(p, may, show)).el);
    const before = JSON.stringify(draft());

    const save = h('button.btn.primary', { type: 'submit', testid: 'prefs-save' }, icon('check'), 'Zapisz');
    const reset = h('button.btn.ghost', { type: 'button', testid: 'prefs-reset', on: { click: () => confirmDialog({
      title: 'Wrócić do ustawień sklepu?', text: 'Znikną wybrane gatunki, Twój układ strony głównej, wielkość kafli i strona startowa.', label: 'Jak w sklepie',
      run: async () => { const next = await accounts.resetPrefs(); saved(next, 'Wszystko jest znowu jak w sklepie'); redraw(next, 'prefs-reset'); },
    }) } }, icon('refresh'), 'Jak w sklepie');
    const el = h('form.prefs', { testid: 'prefs-form', novalidate: true }, parts, h('div.prefs-save', unsaved, h('div.actions-inline', save, reset, h('a.btn.ghost', { href: '#/', text: 'Zobacz stronę główną' }))));
    bindForm(el, save, {
      send: async () => { const next = await accounts.savePrefs(draft()); saved(next, 'Zapisano'); if (!signal.aborted) redraw(next, 'prefs-save'); },
      onError: (e) => { if (e.status === 401) { session.expire(); render(); } return null; },
    });
    return { el, destroy: () => layout?.destroy() };
  }
}

function genrePicker(chosen, all, onChange) {
  const picked = new Set(chosen);
  const names = [...new Set([...all.map((g) => g.name), ...chosen])], counts = new Map(all.map((g) => [g.name, g.track_count]));
  const count = h('p.hint', { role: 'status', testid: 'prefs-genres-count' });
  const tell = () => { count.textContent = picked.size ? `Wybrane: ${picked.size} z najwyżej ${MAX}.` : 'Jeszcze nic nie wybrano.'; };
  const buttons = new Map(names.map((name) => {
    const b = h('button.chip', { type: 'button', testid: 'prefs-genre', 'aria-pressed': String(picked.has(name)), title: counts.has(name) ? nTracks(counts.get(name)) : 'Teraz nie ma go w bibliotece' }, icon('check'), h('span', { text: name }));
    b.addEventListener('click', () => {
      if (!picked.has(name) && picked.size >= MAX) { count.textContent = `Możesz wybrać najwyżej ${MAX} gatunków. Odznacz któryś, żeby dodać nowy.`; return; }
      if (!picked.delete(name)) picked.add(name);
      b.setAttribute('aria-pressed', String(picked.has(name)));
      tell();
      onChange(picked.size);
    });
    return [name, b];
  }));
  tell();
  let filter = null;
  if (names.length > MANY) {
    filter = h('input.field', { type: 'search', testid: 'prefs-genre-filter', placeholder: 'Szukaj gatunku', 'aria-label': 'Szukaj gatunku', autocomplete: 'off' });
    filter.addEventListener('keydown', (e) => { if (e.key === 'Enter') e.preventDefault(); }); // Enter nie zapisuje formularza w trakcie szukania
    filter.addEventListener('input', debounce(() => { const q = fold(filter.value.trim()); for (const [name, b] of buttons) b.hidden = !fold(name).includes(q); }, 100));
  }
  return {
    value: () => names.filter((n) => picked.has(n)),
    el: h('section.card-panel', { testid: 'prefs-genres' }, h('h2', { text: 'Ulubione gatunki' }),
      h('p.muted', { text: 'Dobieramy według nich „Dla Ciebie” i półkę „Twoje gatunki” na stronie głównej.' }), filter,
      names.length ? h('div.genre-pick', { role: 'group', 'aria-label': 'Gatunki' }, [...buttons.values()]) : h('p.muted', { text: 'W bibliotece nie ma jeszcze utworów z gatunkiem.' }), count),
  };
}

function homeOrder(p, onChange) {
  const list = h('ul.home-order', { testid: 'prefs-order' });
  const order = reorderable(list, { onChange: () => onChange(null) });
  const mark = (li) => li.classList.toggle('off', !li.querySelector('input').checked);
  list.append(...p.sections.filter((s) => HOME_SECTIONS[s.id]).map(({ id, on }) => {
    const [shop, , mine] = HOME_SECTIONS[id], name = id === 'picked' ? p.picked_title : shop;
    const li = h('li', { dataset: { id }, testid: `prefs-row-${id}` });
    const box = h('input', { type: 'checkbox', checked: on, testid: `prefs-on-${id}`, on: { change: () => { mark(li); onChange(id); } } });
    li.append(order.handle(li, name), h('label.check-row', box, h('span', h('b', { text: name }), h('span.muted', { text: mine }))));
    mark(li);
    return li;
  }));
  return {
    value: () => [...list.children].map((li) => ({ id: li.dataset.id, on: li.querySelector('input').checked })),
    set: (id, on) => { const li = [...list.children].find((x) => x.dataset.id === id); if (li) { li.querySelector('input').checked = on; mark(li); } },
    destroy: () => order.destroy(),
    el: h('section.card-panel', { testid: 'prefs-home' }, h('h2', { text: 'Twoja strona główna' }),
      h('p.muted', { text: 'Przeciągnij sekcje w dowolnej kolejności i odznacz te, których nie chcesz widzieć.' }), list, order.live),
  };
}

function lookCard(p, may, onChange) {
  const pick = (id, label, items, value, hint) => {
    const input = h('select.field', { id, testid: id, 'aria-describedby': `${id}-hint`, on: { change: onChange } }, items.map(([v, text]) => h('option', { value: v, text })));
    input.value = value;
    return { input, el: h('div.form-field', h('label.label', { for: id, text: label }), input, h('p.hint', { id: `${id}-hint`, text: hint })) };
  };
  const tiles = may.tiles && pick('prefs-tiles', 'Wielkość kafli z utworami', Object.entries(TILES), p.tiles, 'Mniejsze mieszczą więcej utworów, większe lepiej pokazują okładki.');
  const start = may.start && pick('prefs-start', 'Co otworzyć na początek', Object.entries(STARTS).map(([k, [name]]) => [k, name]), p.start, 'Gdy wchodzisz na adres sklepu albo się logujesz.');
  return {
    value: () => ({ ...(tiles && { tiles: tiles.input.value }), ...(start && { start: start.input.value }) }),
    el: h('section.card-panel', { testid: 'prefs-look' }, h('h2', { text: 'Kafle i start' }), h('div.home-two', tiles && tiles.el, start && start.el),
      h('p.muted', { text: 'Jasność i kontrast zmienisz ikoną na górze strony, obok konta.' })),
  };
}

/** Karta w zakładce „Konto”, która tu prowadzi. */
export const prefsCard = () => h('section.card-panel.row', { testid: 'prefs-card' }, h('div', h('h2', { text: 'Personalizacja' }), h('p.muted', { text: 'Ulubione gatunki, układ strony głównej, wielkość kafli i strona startowa.' })),
  h('a.btn', { href: PREFS_HREF, testid: 'prefs-open' }, icon('star'), 'Dostosuj'));

/** Zachęta na stronie głównej: raz, dopóki ktoś jej nie zamknie albo czegoś nie wybierze. */
export function prefsHint() {
  const close = h('button.icon-btn', { type: 'button', testid: 'prefs-hint-close', 'aria-label': 'Nie teraz, zamknij', title: 'Zamknij' }, icon('close'));
  const el = h('aside.prefs-hint', { testid: 'prefs-hint', 'aria-label': 'Personalizacja' }, icon('star'),
    h('p', h('b', { text: 'Dopasuj sklep do siebie. ' }), 'Wybierz ulubione gatunki i to, co widzisz na początku.'),
    h('a.btn.sm', { href: PREFS_HREF, testid: 'prefs-hint-open', text: 'Dostosuj' }), close);
  close.addEventListener('click', () => {
    el.remove();
    document.getElementById('main').focus({ preventScroll: true });
    accounts.closePrefsHint().catch(() => {}); // najwyżej pokaże się jeszcze raz
  });
  return el;
}
