// Ustawienia → Wygląd sklepu → „Własne podstrony”: regulamin, kontakt i inne strony z tekstem administratora.
import { api } from '../api.js';
import { h, fold, fmtDate, fmtNum, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toast, toastError } from '../components/toast.js';
import { field, bindForm, required } from '../components/form.js';
import { confirmDialog } from '../components/lists.js';
import { reorderable } from '../components/reorder.js';
import { showText } from '../components/consents.js';
import { openModal } from '../components/modal.js';
import { markup } from '../markup.js';
import { loadPages, pageHref } from '../pages.js';

/** Same tytuły: treści, zwłaszcza prawnej, nie podpowiadamy. */
const TEMPLATES = [['Regulamin', true], ['Polityka prywatności', true], ['Kontakt', false], ['O nas', false]];
const slugOf = (title) => fold(title).replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60).replace(/-$/, '');

export function pagesSettings(signal, onUnauthorized) {
  const body = h('div', spinner('Wczytywanie…'));
  const on = h('input', { type: 'checkbox', testid: 'pages-on', disabled: true });
  let state = null, order = null;
  signal.addEventListener('abort', () => order?.destroy());
  const failed = (e, msg) => { if (e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  const changed = (next) => { state = next; loadPages(true).catch(() => {}); };
  const focus = (testid) => body.querySelector(`[data-testid="${testid}"]`)?.focus({ preventScroll: true });

  on.addEventListener('change', async () => {
    on.disabled = true;
    try { changed(await api.savePages(on.checked)); toast(on.checked ? 'Podstrony są włączone' : 'Podstrony są wyłączone, ich treść czeka', { type: 'ok' }); } catch (e) { on.checked = !on.checked; failed(e, 'Nie udało się zapisać'); } finally { on.disabled = false; on.focus({ preventScroll: true }); }
  });

  // ---------- lista ----------
  function drawList() {
    order?.destroy();
    const list = h('ul.home-order', { testid: 'pages-list' });
    let turn = 0;
    order = reorderable(list, { onChange: async () => {
      const mine = ++turn;
      try { const next = await api.orderPages([...list.children].map((li) => Number(li.dataset.id))); if (mine === turn) changed(next); } catch (e) {
        failed(e, 'Nie udało się zapisać kolejności');
        if (mine === turn && !signal.aborted) load();
      }
    } });
    list.append(...state.items.map((p) => {
      const where = [p.footer && 'w stopce', p.signup && 'przy zakładaniu konta'].filter(Boolean).join(', ');
      const li = h('li', { dataset: { id: String(p.id) }, testid: 'page-row' });
      li.append(order.handle(li, p.title), h('div.row-name', h('a', { href: pageHref(p.slug), testid: 'page-open', text: p.title }), h('span.muted', { text: p.visible ? (where ? `Link ${where}` : 'Tylko pod swoim adresem') : 'Klienci jej nie widzą' })),
        p.consents && p.visible ? h('span.badge', { testid: 'page-consents', text: `Zgody: ${fmtNum(p.consents.accepted)} z ${fmtNum(p.consents.accounts)}` }) : '',
        p.visible ? '' : h('span.badge.warn', { text: 'Szkic' }), h('button.btn.sm', { type: 'button', testid: 'page-edit', 'aria-label': `Edytuj: ${p.title}`, on: { click: () => drawForm(p) } }, icon('edit'), h('span', { text: 'Edytuj' })));
      return li;
    }));
    const used = new Set(state.items.map((p) => p.slug));
    const ready = TEMPLATES.filter(([title]) => !used.has(slugOf(title)));
    body.replaceChildren(...[state.items.length ? [list, order.live] : h('p.muted', { testid: 'pages-empty', text: 'Nie masz jeszcze żadnej strony.' }),
      h('div.actions-inline.page-new', h('button.btn', { type: 'button', testid: 'page-new', on: { click: () => drawForm(null) } }, icon('plus'), 'Nowa strona'),
        ready.map(([title, signup]) => h('button.chip', { type: 'button', testid: 'page-template', 'aria-label': `Nowa strona: ${title}`, on: { click: () => drawForm(null, { title, slug: slugOf(title), signup }) } }, h('span', { text: title })))),
      ready.length ? h('p.hint', { text: 'Gotowe są tylko tytuły. Treść, zwłaszcza regulaminu i polityki prywatności, wpisujesz własną.' }) : null].flat().filter(Boolean));
  }

  // ---------- edytor ----------
  function drawForm(page, start = {}) {
    order?.destroy();
    order = null;
    const d = page || { title: '', slug: '', body: '', visible: false, footer: true, signup: false, consent: false, ...start };
    const title = field('page-title', 'Tytuł', { value: d.title, maxlength: 100, autocomplete: 'off' });
    const slug = field('page-slug', 'Adres', { value: d.slug, maxlength: 60, autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false', hint: `Koniec adresu strony: ${location.host}/#/strona/…` });
    const text = field('page-text', 'Treść', { multiline: true, value: d.body, maxlength: 50000, rows: 14 });
    let own = !!d.slug && d.slug !== slugOf(d.title); // adres wpisany ręcznie nie zmienia się już z tytułem
    if (page) own = true;
    title.input.addEventListener('input', () => { if (!own) { slug.input.value = slugOf(title.value); slug.setError(''); } });
    slug.input.addEventListener('input', () => { own = !!slug.value; });
    const check = (id, name, hint, value) => { const input = h('input', { type: 'checkbox', checked: value, testid: id }); return { input, el: h('label.check-row', input, h('span', h('b', { text: name }), h('span.muted', { text: hint }))) }; };
    const visible = check('page-visible', 'Pokaż w sklepie', 'Bez tego strona jest szkicem i widzi ją tylko administrator.', d.visible);
    const footer = check('page-footer', 'Link w stopce', 'Na dole każdej strony sklepu.', d.footer);
    const signup = check('page-signup', 'Link przy zakładaniu konta', 'Na przykład regulamin.', d.signup);

    const consent = check('page-consent', 'Wymagaj zgody', 'Bez niej nie da się założyć konta. Klienci, którzy już mają konto, zobaczą prośbę o zgodę przy następnym wejściu.', !!d.consent);
    const renew = check('page-renew', 'Poproś o zgodę jeszcze raz', 'Zostaw zaznaczone, gdy zmieniają się zasady. Odznacz przy poprawce literówki: wcześniejsze zgody pozostaną ważne.', true);
    const versions = page?.version > 0 && h('button.btn.ghost', { type: 'button', testid: 'page-versions', text: 'Poprzednie wersje', on: { click: () => versionsDialog(page) } });
    const syncConsent = () => { renew.el.hidden = !(page?.version > 0 && consent.input.checked && text.value.trim() !== page.body); };
    consent.input.addEventListener('change', syncConsent);
    text.input.addEventListener('input', syncConsent);
    syncConsent();

    const preview = h('div.text-body', { testid: 'page-preview' });
    const show = () => preview.replaceChildren(...(text.value.trim() ? markup(text.value) : [h('p.muted', { text: 'Tu pojawi się podgląd.' })]));
    text.input.addEventListener('input', show);
    show();

    /** Wstawia formatowanie w miejscu kursora; `line`: na początku wierszy. */
    const format = (change) => () => {
      const el = text.input, { selectionStart: a, selectionEnd: b, value } = el;
      const [from, to, put, at, len] = change(value, a, b);
      el.setRangeText(put, from, to, 'end');
      el.focus();
      el.setSelectionRange(from + at, from + at + len);
      el.dispatchEvent(new Event('input'));
    };
    const lines = (mark) => (v, a, b) => {
      const from = v.lastIndexOf('\n', a - 1) + 1, end = v.indexOf('\n', b), to = end < 0 ? v.length : end;
      const put = v.slice(from, to).split('\n').map((l) => mark + l.replace(/^(#{1,6}|[-*])\s+/, '')).join('\n');
      return [from, to, put, put.length, 0];
    };
    const wrap = (left, right, empty) => (v, a, b) => { const word = v.slice(a, b) || empty; return [a, b, `${left}${word}${right}`, left.length, word.length]; };
    const tool = (id, name, change) => h('button.btn.sm', { type: 'button', testid: `page-${id}`, text: name, on: { click: format(change) } });
    const tools = h('div.actions-inline.page-tools', { role: 'group', 'aria-label': 'Formatowanie' }, tool('heading', 'Nagłówek', lines('## ')), tool('bold', 'Pogrubienie', wrap('**', '**', 'tekst')), tool('list', 'Lista', lines('- ')),
      tool('link', 'Link', (v, a, b) => { const word = v.slice(a, b) || 'napis', put = `[${word}](https://)`; return [a, b, put, put.length - 1, 0]; }));
    text.input.before(tools);

    const draft = () => ({ title: title.value.trim(), slug: slug.value.trim(), body: text.value.trim(), visible: visible.input.checked, footer: footer.input.checked, signup: signup.input.checked, consent: consent.input.checked });
    const before = JSON.stringify(draft());
    const back = () => { drawList(); focus('page-new'); };
    const cancel = () => {
      if (JSON.stringify(draft()) === before) { back(); return; }
      confirmDialog({ title: 'Porzucić zmiany?', text: 'To, co zostało wpisane, nie jest jeszcze zapisane.', label: 'Porzuć', run: async () => { setTimeout(back); } });
    };
    const save = h('button.btn.primary', { type: 'submit', testid: 'page-save' }, icon('check'), 'Zapisz');
    const drop = page && h('button.btn.ghost', { type: 'button', testid: 'page-delete', on: { click: () => confirmDialog({
      title: 'Usunąć stronę?', text: `Strona „${page.title}” zniknie na stałe razem z treścią.`, label: 'Usuń stronę',
      run: async () => { changed(await api.deletePage(page.id)); toast('Usunięto stronę', { type: 'ok' }); setTimeout(back); },
    }) } }, icon('trash'), 'Usuń');
    const form = h('form.page-form', { testid: 'page-form', novalidate: true }, h('h3', { text: page ? 'Edycja strony' : 'Nowa strona' }), h('div.home-two', title.el, slug.el), h('div.page-write', text.el, h('div', h('span.label', { text: 'Podgląd' }), preview)),
      visible.el, footer.el, signup.el, consent.el, renew.el, h('div.actions-inline', save, h('button.btn.ghost', { type: 'button', testid: 'page-cancel', text: 'Anuluj', on: { click: cancel } }), versions, drop));
    bindForm(form, save, {
      check: () => [required(title, 'Wpisz tytuł.'), [slug, !/^[a-z0-9]+(-[a-z0-9]+)*$/.test(slug.value.trim()) && 'Użyj małych liter bez polskich znaków, cyfr i myślników, np. o-nas.'],
        [text, visible.input.checked && !text.value.trim() && 'Napisz treść, zanim pokażesz stronę.']],
      send: async () => {
        const next = await api.savePage(page?.id, { ...draft(), renew: renew.el.hidden || renew.input.checked });
        changed(next);
        toast(next.page.visible ? 'Zapisano stronę' : 'Zapisano szkic', { type: 'ok' });
        if (!signal.aborted) back();
      },
      onError: (e) => { if (e.status === 401) onUnauthorized(); return e.status === 409 ? [slug, 'Ten adres ma już inna strona.'] : null; },
    });
    body.replaceChildren(form);
    (d.title ? text : title).input.focus({ preventScroll: true });
    form.scrollIntoView({ block: 'nearest' });
  }

  /** Dowód, na co kto się zgodził: każda wersja z datą i liczbą zgód. */
  function versionsDialog(page) {
    const box = h('div', { testid: 'versions' }, spinner('Wczytywanie…'));
    openModal({ title: `${page.title}: wersje`, body: box, testid: 'versions-dialog', wide: true });
    api.pageVersions(page.id).then(({ items }) => box.replaceChildren(h('p.muted', { text: 'Każda zmiana treści to nowa wersja. Kto zgodził się na którą, zobaczysz w oknie konta, w Ustawieniach → Użytkownicy.' }), h('ul.user-list', items.map((v) => h('li.user-row', { testid: 'version-row' },
      h('div.t-text', h('span.t-title', { text: `Wersja ${v.version}` }), h('div.t-sub', { text: `${fmtDate(v.created_at, true)} · ${fmtNum(v.accepted)} ${plural(v.accepted, 'zgoda', 'zgody', 'zgód')}` })),
      h('button.btn.sm', { type: 'button', testid: 'version-open', 'aria-label': `Pokaż treść wersji ${v.version}`, text: 'Pokaż treść', on: { click: () => showText(`${v.title}, wersja ${v.version}`, async () => v) } }))))),
    (e) => { if (e.status === 401) onUnauthorized(); box.replaceChildren(h('p.field-error', { role: 'alert', text: e.message })); });
  }

  const load = () => api.pageSettings(signal).then((s) => { if (signal.aborted) return; state = s; on.checked = s.on; on.disabled = false; drawList(); }).catch((e) => {
    if (signal.aborted) return;
    if (e.status === 401) onUnauthorized();
    body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
  });
  load();
  return h('section.card-panel', { testid: 'settings-pages' }, h('h2', { text: 'Własne podstrony' }), h('p.muted', { text: 'Regulamin, kontakt i inne strony z Twoim tekstem. Widoczne trafiają do stopki sklepu.' }),
    h('label.check-row', on, h('span', h('b', { text: 'Podstrony w sklepie' }), h('span.muted', { text: 'Po wyłączeniu znikają ze sklepu, a ich treść zostaje tutaj.' }))), body);
}
