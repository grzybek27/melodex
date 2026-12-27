// Własna podstrona sklepu, np. regulamin (#/strona/…).
import { api } from '../api.js';
import { h, fmtDate } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { markup } from '../markup.js';
import { setTitle } from '../brand.js';

export async function pageView(root, { params, signal }) {
  let page;
  try { page = await api.page(params.slug, signal); } catch (e) {
    if (e.status !== 404) throw e;
    root.append(emptyState('info', 'Nie ma takiej strony', 'Mogła zostać usunięta albo zmienił się jej adres.', h('a.btn', { href: '#/', text: 'Przeglądaj utwory' })));
    return;
  }
  setTitle(page.title);
  const hidden = !page.on ? 'Podstrony są wyłączone, więc klienci tego nie widzą.' : !page.visible ? 'To jest szkic. Klienci go nie widzą.' : null;
  root.append(h('article.text-page', { testid: 'text-page' },
    hidden ? h('p.note', { testid: 'page-hidden' }, icon('lock'), h('span', hidden, ' ', h('a', { href: '#/settings/sklep', text: 'Ustawienia' }))) : null,
    h('h1', { text: page.title }), h('div.text-body', { testid: 'page-body' }, markup(page.body)),
    h('p.muted.text-date', { text: `Ostatnia zmiana: ${fmtDate(page.updated_at)}` })));
}
