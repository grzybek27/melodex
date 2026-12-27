// Ustawienia → Wygląd sklepu: układ strony głównej i ogłoszenie dla odwiedzających.
import { api } from '../api.js';
import { h, nTracks } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toast } from '../components/toast.js';
import { field, bindForm, required } from '../components/form.js';
import { confirmDialog } from '../components/lists.js';
import { reorderable } from '../components/reorder.js';
import { noticeBox } from '../components/notice.js';
import { accounts } from '../accounts-api.js';
import { groupField } from './groups.js';
import { HOME_SECTIONS, loadHome } from '../home.js';

const AUDIENCE = [['all', 'Wszyscy'], ['guests', 'Goście bez konta'], ['users', 'Zalogowani'], ['limited', 'Zalogowani bez pełnego dostępu'], ['group', 'Jedna grupa kont']];
const select = (id, label, options, value) => {
  const input = h('select.field', { id, testid: id }, options.map(([v, text]) => h('option', { value: String(v), text })));
  input.value = String(value);
  return { input, el: h('div.form-field', h('label.label', { for: id, text: label }), input) };
};

/** Dwie karty z jednym zapytaniem do serwera. */
export function homeSettings(signal, onUnauthorized) {
  const layoutBody = h('div', spinner('Wczytywanie…')), noticeBody = h('div', spinner('Wczytywanie…'));
  const stop = (e) => { if (e.status === 401) onUnauthorized(); };
  const saved = (msg) => { toast(msg, { type: 'ok' }); loadHome(true).catch(() => {}); };
  let order = null, groups = [], groupsChanged = () => {};
  document.addEventListener('melodex:groups', (e) => { groups = e.detail; groupsChanged(); }, { signal });
  signal.addEventListener('abort', () => order?.destroy());

  // ---------- układ ----------
  function drawLayout(s) {
    order?.destroy();
    const list = h('ul.home-order', { testid: 'home-order' });
    const unsaved = h('p.hint', { role: 'status', testid: 'home-unsaved' });
    const title = field('home-title', 'Tytuł półki „Wybrane przez sklep”', { value: s.title, maxlength: 60, autocomplete: 'off' });
    const which = select('home-list', 'Lista z utworami', [['', s.lists.length ? 'Wybierz listę' : 'Nie masz jeszcze żadnej listy'], ...s.lists.map((l) => [l.id, `${l.name} (${nTracks(l.count)})`])], s.list_id ?? '');
    const listErr = h('p.field-error', { role: 'alert', testid: 'home-list-error', id: 'home-list-err' });
    which.input.setAttribute('aria-describedby', 'home-list-err');
    which.el.append(h('p.hint', { text: 'Pokazujemy 12 pierwszych utworów, w kolejności z listy. Zmiany na liście od razu widać w sklepie, a jej nazwy i autora nie.' }), listErr);
    const picked = h('div.home-picked', { testid: 'home-picked-box' }, which.el, title.el);

    const draft = () => ({ sections: [...list.children].map((li) => ({ id: li.dataset.id, on: li.querySelector('input').checked })), list_id: which.input.value ? Number(which.input.value) : null, title: title.value.trim() });
    const before = JSON.stringify({ sections: s.sections, list_id: s.list_id, title: s.title });
    const show = () => {
      const d = draft();
      picked.hidden = !d.sections.find((x) => x.id === 'picked').on;
      for (const li of list.children) li.classList.toggle('off', !li.querySelector('input').checked);
      unsaved.textContent = JSON.stringify(d) === before ? '' : 'Masz niezapisane zmiany.';
    };
    order = reorderable(list, { onChange: show });
    list.append(...s.sections.filter((x) => HOME_SECTIONS[x.id]).map(({ id, on }) => {
      const [name, text] = HOME_SECTIONS[id];
      const li = h('li', { dataset: { id }, testid: `home-row-${id}` });
      const box = h('input', { type: 'checkbox', checked: on, testid: `home-${id}`, on: { change: () => { listErr.textContent = ''; show(); } } });
      li.append(order.handle(li, name), h('label.check-row', box, h('span', h('b', { text: name }), h('span.muted', { text }))));
      return li;
    }));
    which.input.addEventListener('change', () => { listErr.textContent = ''; show(); });
    title.input.addEventListener('input', show);

    const save = h('button.btn.primary', { type: 'submit', testid: 'home-save' }, icon('check'), 'Zapisz układ');
    const form = h('form', { testid: 'home-form', novalidate: true }, list, order.live, picked, unsaved, h('div.actions-inline', save, h('a.btn.ghost', { href: '#/', text: 'Zobacz stronę główną' })));
    const pickedError = (msg) => { listErr.textContent = msg; which.input.focus(); };
    bindForm(form, save, {
      send: async () => {
        const d = draft();
        if (!d.list_id && d.sections.find((x) => x.id === 'picked').on) { pickedError(s.lists.length ? 'Wybierz listę.' : 'Najpierw utwórz listę w „Moja muzyka” i dodaj do niej utwory.'); return; }
        const next = await api.saveHome(d);
        saved('Zapisano układ strony głównej');
        if (signal.aborted) return;
        drawLayout(next);
        layoutBody.querySelector('[data-testid="home-save"]').focus({ preventScroll: true });
      },
      onError: (e) => { stop(e); return null; },
    });
    show();
    layoutBody.replaceChildren(form);
  }

  // ---------- ogłoszenie ----------
  function drawNotice(s) {
    const n = s.notice || { text: '', kind: 'info', link: '', label: '', audience: 'all', until: null };
    const text = field('notice-text', 'Treść', { multiline: true, value: n.text, maxlength: 300 });
    const link = field('notice-url', 'Adres przycisku (opcjonalnie)', { value: n.link, maxlength: 500, inputmode: 'url', autocapitalize: 'none', spellcheck: 'false', autocomplete: 'off', placeholder: 'https://…', hint: 'Może to być też strona w sklepie, na przykład #/lists albo #/c/new.' });
    const label = field('notice-label', 'Napis na przycisku', { value: n.label, maxlength: 30, placeholder: 'Zobacz', autocomplete: 'off' });
    const until = field('notice-until', 'Ostatni dzień (opcjonalnie)', { type: 'date', value: n.until || '', hint: 'Bez daty ogłoszenie zostaje, dopóki go nie usuniesz.' });
    const who = select('notice-audience', 'Kto je zobaczy', AUDIENCE, n.audience);
    const group = groupField('notice-group', { label: 'Która grupa', none: 'Wybierz grupę', hint: 'Grupy tworzysz w zakładce „Użytkownicy”.' });
    group.set(groups, n.group_id ?? null);
    groupsChanged = () => group.set(groups);
    const pickGroup = () => { group.el.hidden = who.input.value !== 'group'; };
    who.input.addEventListener('change', pickGroup);
    pickGroup();
    const important = h('input', { type: 'checkbox', checked: n.kind === 'important', testid: 'notice-important' });
    const preview = h('div', { testid: 'notice-preview' });
    const draft = () => ({ text: text.value.trim(), kind: important.checked ? 'important' : 'info', link: link.value.trim(), label: label.value.trim(), audience: who.input.value, until: until.value || null, group_id: who.input.value === 'group' ? group.read() : null });
    const show = () => {
      const d = draft();
      label.el.hidden = !d.link;
      preview.replaceChildren(...(d.text ? [h('span.label', { text: 'Podgląd' }), noticeBox(d)] : []));
    };
    for (const f of [text, link, label]) f.input.addEventListener('input', show);
    important.addEventListener('change', show);

    const state = !s.notice ? 'Teraz nie ma żadnego ogłoszenia.' : s.notice_active ? 'Ogłoszenie jest widoczne na stronie.' : 'Termin minął, więc nikt już go nie widzi.';
    const save = h('button.btn.primary', { type: 'submit', testid: 'notice-save' }, icon('check'), s.notice ? 'Zapisz zmiany' : 'Opublikuj');
    const drop = h('button.btn.ghost', { type: 'button', testid: 'notice-delete', hidden: !s.notice, on: { click: () => confirmDialog({
      title: 'Usunąć ogłoszenie?', text: 'Zniknie ze strony, a jego treści nie da się przywrócić.', label: 'Usuń',
      run: async () => { const next = await api.dropNotice(); saved('Usunięto ogłoszenie'); if (!signal.aborted) drawNotice(next); },
    }) } }, icon('trash'), 'Usuń');
    const form = h('form', { testid: 'notice-form', novalidate: true }, h('p.muted', { testid: 'notice-state', role: 'status', text: state }), text.el,
      h('label.check-row', important, h('span', h('b', { text: 'Ważne' }), h('span.muted', { text: 'Mocniejszy kolor, na przykład przy przerwie w działaniu sklepu.' }))),
      h('div.home-two', link.el, label.el, who.el, group.el, until.el), preview, h('div.actions-inline', save, drop));
    bindForm(form, save, {
      check: () => [required(text, 'Wpisz treść ogłoszenia.')],
      send: async () => {
        const next = await api.saveNotice(draft());
        saved(s.notice ? 'Zapisano ogłoszenie' : 'Opublikowano ogłoszenie');
        if (signal.aborted) return;
        drawNotice(next);
        noticeBody.querySelector('[data-testid="notice-save"]').focus({ preventScroll: true });
      },
      onError: (e) => { stop(e); return e.status !== 422 ? null : /^Adres/.test(e.message) ? [link, e.message] : /dat/i.test(e.message) ? [until, e.message] : /grup/.test(e.message) ? [group, e.message] : /^Treść/.test(e.message) ? [text, e.message] : null; },
    });
    show();
    noticeBody.replaceChildren(form);
  }

  Promise.all([api.homeSettings(signal), accounts.groups(signal)]).then(([s, g]) => { if (!signal.aborted) { groups = g.items; drawLayout(s); drawNotice(s); } }).catch((e) => {
    if (signal.aborted) return;
    stop(e);
    for (const box of [layoutBody, noticeBody]) box.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
  });
  return [
    h('section.card-panel', { testid: 'settings-home' }, h('h2', { text: 'Strona główna' }), h('p.muted', { text: 'Przeciągnij sekcje w dowolnej kolejności i odznacz te, których nie chcesz pokazywać.' }), layoutBody),
    h('section.card-panel', { testid: 'settings-notice' }, h('h2', { text: 'Ogłoszenie' }), h('p.muted', { text: 'Pasek na górze sklepu: promocja, nowość albo przerwa w działaniu. Każdy może go u siebie zamknąć.' }), noticeBody),
  ];
}
