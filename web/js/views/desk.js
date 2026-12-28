// „Obsługa” (#/obsluga): sprawy klientów, które administrator zostawił pomocnikom. Te same karty co w Ustawieniach, bez ustawień. docs/KONTA.md, „Pomocnik”.
import { h } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { toast, toastError } from '../components/toast.js';
import { loginHref } from '../components/track-actions.js';
import { setTitle } from '../brand.js';
import { navigate, render } from '../router.js';
import { session } from '../session.js';
import { supportCard } from './messages-settings.js';
import { requestsDesk } from './requests-settings.js';
import { accessRequests } from './joining-settings.js';
import { reportedDesk } from './comments-settings.js';

/** [adres, dział, nazwa, ikona, karty, odpowiednik w Ustawieniach] */
const DESKS = [
  ['wiadomosci', 'support', 'Wiadomości', 'message', (...a) => [supportCard(...a).el], 'wiadomosci'],
  ['zgloszenia', 'requests', 'Zgłoszenia', 'listAdd', requestsDesk, 'zgloszenia'],
  ['dostep', 'access', 'Dostęp', 'lock', (...a) => [accessRequests(...a)], 'uzytkownicy'],
  ['komentarze', 'comments', 'Komentarze', 'flag', (...a) => [reportedDesk(...a)], 'konto'],
];

export async function deskView(root, { params, signal }) {
  setTitle('Obsługa');
  if (session.isAdmin) { // ten sam link działa u administratora
    const to = DESKS.find(([id]) => id === params.cat);
    setTimeout(() => navigate(to ? `#/settings/${to[5]}` : '#/settings', { replace: true }));
    return undefined;
  }
  const mine = DESKS.filter(([, area]) => session.desk?.areas.includes(area));
  if (!mine.length) {
    root.append(emptyState('lock', 'Strona dla obsługi sklepu', session.user ? 'Twoje konto nie zajmuje się teraz sprawami klientów.' : 'Zaloguj się kontem, które dostało rolę pomocnika.',
      session.user ? null : h('a.btn.primary', { href: loginHref(), testid: 'desk-login', text: 'Zaloguj się' })));
    return undefined;
  }

  const [tab, , , , cards] = mine.find(([id]) => id === params.cat) || mine[0];
  const expired = () => { session.expire(); toast('Sesja wygasła. Zaloguj się ponownie.', { type: 'error' }); render(); };
  const failed = (e, prefix) => { if (e.name === 'AbortError') return; if (e.status === 401) expired(); else toastError(e, prefix); };
  const counts = new Map(mine.map(([id, area]) => [id, { area, el: h('b.news-badge', { testid: `desk-count-${area}`, hidden: true }) }]));
  const drawCounts = () => counts.forEach(({ area, el }) => {
    const n = session.desk?.waiting[area] || 0;
    el.hidden = !n;
    el.textContent = n > 99 ? '99+' : String(n);
    el.setAttribute('aria-label', `, czeka: ${n}`);
  });
  session.addEventListener('desk', drawCounts, { signal });
  drawCounts();

  root.append(h('div.page-head', h('div', h('h1', { text: 'Obsługa' }), h('div.sub', { text: 'Sprawy klientów, które możesz załatwić w imieniu sklepu.' }))),
    mine.length > 1 ? h('nav.tabs.desk-tabs', { 'aria-label': 'Obsługa' }, mine.map(([id, , label, ic]) => h('a.tab', { href: `#/obsluga/${id}`, testid: `desk-tab-${id}`, 'aria-current': id === tab ? 'page' : null }, icon(ic), h('span', { text: label }), counts.get(id).el))) : '',
    h('div.desk', { testid: `desk-${tab}` }, cards(signal, failed, () => session.syncNews().catch(() => {}))));
  return undefined;
}
