// Ogłoszenie sklepu nad treścią strony. Zamknięte nie wraca w tej przeglądarce, dopóki administrator go nie zmieni.
import { h, store } from '../util.js';
import { icon } from './icons.js';
import { loadHome } from '../home.js';
import { onRoute } from '../router.js';
import { session } from '../session.js';

const CLOSED = 'notice.closed', EVERY = 5 * 60_000;

export function noticeBox({ text, kind, link, label }, onClose) {
  const out = /^https?:/i.test(link);
  return h('section.shop-notice', { class: kind === 'important' ? 'important' : '', 'aria-label': 'Ogłoszenie', testid: 'notice' },
    icon(kind === 'important' ? 'error' : 'info'), h('p', { text }),
    link ? h('a.btn.sm', { href: link, testid: 'notice-link', text: label || 'Zobacz', ...(out ? { target: '_blank', rel: 'noopener noreferrer' } : {}) }) : null,
    onClose ? h('button.icon-btn', { type: 'button', testid: 'notice-close', 'aria-label': 'Zamknij ogłoszenie', title: 'Zamknij', on: { click: onClose } }, icon('close')) : null);
}

export function initNotice() {
  const host = h('div', { hidden: true }), main = document.getElementById('main');
  document.getElementById('view').before(host);
  let at = 0, shown = null;
  const refresh = (fresh) => { at = Date.now(); loadHome(fresh).catch(() => {}); }; // ogłoszenie to dodatek
  document.addEventListener('melodex:home', ({ detail: { notice } }) => {
    at = Date.now();
    const next = notice && store.get(CLOSED, null) !== notice.id ? notice : null;
    if ((next?.id || null) === shown) return;
    shown = next?.id || null;
    host.replaceChildren(...(next ? [noticeBox(next, () => {
      store.set(CLOSED, next.id);
      shown = null;
      host.replaceChildren();
      main.focus({ preventScroll: true }); // zamknięty przycisk nie może zabrać fokusu na początek strony
    })] : []));
  });
  onRoute((name) => {
    host.hidden = name === 'settings';
    if (Date.now() - at > EVERY) refresh();
  });
  session.addEventListener('change', () => refresh(true)); // inna treść dla gościa, a inna dla zalogowanego
}
