// Zgody na regulamin i inne podstrony (docs/API.md, „Zgody”): okno, które zasłania sklep do czasu zgody, pola przy zakładaniu konta i lista na koncie.
import { accounts } from '../accounts-api.js';
import { api } from '../api.js';
import { h, fmtDate } from '../util.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { spinner } from './ui.js';
import { toastError } from './toast.js';
import { bindForm } from './form.js';
import { markup } from '../markup.js';
import { onRoute, parseHash, navigate } from '../router.js';
import { session } from '../session.js';

const pageHref = (slug) => `#/strona/${slug}`;

/** Pole „Akceptuję: …” w kształcie, który rozumie bindForm. */
function agree(page, name, link) {
  const id = `consent-${page.id}`;
  const input = h('input', { type: 'checkbox', id, testid: 'consent-check', 'aria-describedby': `${id}-err` });
  const err = h('p.field-error', { id: `${id}-err`, role: 'alert', testid: 'consent-error' });
  const setError = (msg) => { err.textContent = msg || ''; if (msg) input.setAttribute('aria-invalid', 'true'); else input.removeAttribute('aria-invalid'); };
  input.addEventListener('change', () => setError(''));
  return { page, input, setError, el: h('div.consent', h('label.check-row', input, h('span', name, link ? h('a', { href: pageHref(page.slug), target: '_blank', rel: 'noopener', title: 'Otwiera się w nowej karcie', text: page.title }) : h('b', { text: page.title }))), err) };
}
const missing = (f) => [f, !f.input.checked && 'Bez tej zgody nie przejdziesz dalej.'];
const accepted = (fields) => fields.map(({ page }) => ({ id: page.id, version: page.version }));

/** Pola przy zakładaniu konta. `load()` pobiera aktualne wersje: zawsze świeże, bo treść mogła się właśnie zmienić. */
export function signupConsents() {
  const el = h('div.consents', { testid: 'register-consents', hidden: true });
  let fields = [];
  return {
    el,
    load: async () => {
      const { consents = [] } = await api.pages();
      fields = consents.map((p) => agree(p, 'Akceptuję: ', true));
      el.hidden = !fields.length;
      el.replaceChildren(...fields.map((f) => f.el));
    },
    check: () => fields.map((f) => [f, !f.input.checked && 'Zaakceptuj, aby założyć konto.']),
    read: () => accepted(fields),
  };
}

// ---------- okno ----------
let gate = null;
/** Bez zgody można przeczytać dokument, wejść na swoje konto (pobrać dane albo je usunąć) i się wylogować. */
const free = () => /^\/(strona\/|me\/konto|login|register|forgot|reset\/|unsubscribe\/)/.test(parseHash().path);
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

function draw() {
  const due = session.consentsDue;
  if (gate && (!due.length || free() || !same(due, gate.due))) { const { m } = gate; gate = null; m.close(); }
  if (!gate && due.length && !free()) open(due);
}

function open(due) {
  const fields = due.map((p) => agree(p, 'Akceptuję: ', false));
  const changed = due.some((p) => p.again);
  const docs = due.map((p, i) => {
    const text = h('div.text-body.consent-text', { tabindex: '0', role: 'region', 'aria-label': p.title, testid: 'consent-text' }, spinner('Wczytywanie…'));
    api.page(p.slug).then((x) => text.replaceChildren(...markup(x.body)), (e) => text.replaceChildren(h('p.field-error', { text: `Nie udało się wczytać treści: ${e.message}` })));
    return h('section', { testid: 'consent-doc' }, h('h3', { text: p.title }), text, fields[i].el);
  });
  const go = h('button.btn.primary', { type: 'submit', testid: 'consent-accept' }, icon('check'), 'Akceptuję i przechodzę dalej');
  const out = h('button.btn.ghost', { type: 'button', testid: 'consent-logout', text: 'Wyloguj się' });
  out.addEventListener('click', async () => { out.disabled = true; try { await session.logout(); navigate('#/'); } catch (e) { out.disabled = false; toastError(e); } });
  const form = h('form.consents', { testid: 'consent-form', novalidate: true },
    h('p', { text: changed ? 'Treść zmieniła się od Twojej ostatniej zgody. Przeczytaj ją i zaakceptuj, żeby dalej korzystać ze sklepu.' : 'Przeczytaj i zaakceptuj, żeby dalej korzystać ze sklepu.' }), docs,
    h('p.muted', 'Nie zgadzasz się? ', h('a', { href: '#/me/konto', testid: 'consent-account', text: 'Przejdź do swojego konta' }), session.features.has('my-data') ? ', gdzie możesz pobrać swoje dane i usunąć konto.' : ', gdzie możesz je usunąć.'), h('div.actions-inline', go, out));
  bindForm(form, go, {
    check: () => fields.map(missing),
    send: async () => {
      try { await accounts.acceptConsents(accepted(fields)); } catch (e) {
        if (e.status === 401) { session.expire(); return; }
        if (e.status !== 409) throw e;
      }
      await session.refresh(); // po 409 okno pokaże nową treść
    },
  });
  gate = { due, m: openModal({ title: changed ? 'Zmieniły się zasady' : 'Zanim przejdziesz dalej', body: form, testid: 'consent-dialog', wide: true, locked: true }) };
}

export function initConsents() {
  session.addEventListener('change', draw);
  onRoute(() => draw());
}

// ---------- lista ----------
/** Okno z zapisaną treścią; `load` zwraca {title, version, body}. */
export function showText(title, load) {
  const box = h('div.text-body', { testid: 'version-text' }, spinner('Wczytywanie…'));
  openModal({ title, body: box, testid: 'version-dialog', wide: true });
  load().then((x) => box.replaceChildren(...markup(x.body)), (e) => box.replaceChildren(h('p.field-error', { role: 'alert', text: e.message })));
}
const line = (c, button) => h('li.user-row', { testid: 'consent-row' }, h('div.t-text', h('span.t-title', { text: c.title }), h('div.t-sub', { text: `wersja ${c.version} · ${fmtDate(c.at, true)}` })), button);
export const consentRows = (items) => h('ul.user-list', items.map((c) => line(c, null)));

/** Karta na koncie; pokazuje się dopiero, gdy jest na co patrzeć. */
export function consentsCard(signal) {
  const list = h('ul.user-list');
  const card = h('section.card-panel', { testid: 'consents-card', hidden: true }, h('h2', { text: 'Twoje zgody' }), h('p.muted', { text: 'Na co się zgadzasz i od kiedy. Każdą treść możesz otworzyć w wersji, którą zaakceptowano.' }), list);
  accounts.consents(signal).then(({ items }) => {
    card.hidden = !items.length;
    list.replaceChildren(...items.map((c) => line(c, h('button.btn.sm', { type: 'button', testid: 'consent-open', 'aria-label': `Pokaż treść: ${c.title}, wersja ${c.version}`, text: 'Pokaż treść',
      on: { click: () => showText(`${c.title}, wersja ${c.version}`, () => accounts.consentText(c.page_id, c.version)) } }))));
  }).catch(() => {}); // dodatek: bez niego konto działa dalej
  return card;
}
