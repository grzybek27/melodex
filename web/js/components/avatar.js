// Znak użytkownika i przycisk konta w górnym pasku.
import { h, initials } from '../util.js';
import { icon } from './icons.js';
import { applyGradient } from './cover.js';
import { session } from '../session.js';

export function avatar(user, cls = '') {
  const el = h('span.avatar', { class: cls, 'aria-hidden': 'true', text: initials(user.name) });
  applyGradient(el, user.name);
  // Obraz leży na inicjałach, więc gdy się nie wczyta, zostają one.
  if (user.avatar_url) el.append(h('img', { src: user.avatar_url, alt: '', loading: 'lazy', on: { error: (e) => e.target.remove() } }));
  return el;
}

/** Zalogowany: znak z linkiem do panelu. Gość: „Zaloguj się”. */
export function accountButton() {
  const host = h('div.account-btn');
  let shown;
  const draw = () => {
    if (shown === session.user) return;
    shown = session.user;
    host.replaceChildren(shown
      ? h('a.account-link', { href: '#/me', testid: 'account-link', title: shown.name, 'aria-label': `Moja muzyka: ${shown.name}` }, avatar(shown))
      : h('a.btn', { href: '#/login', testid: 'login-link', 'aria-label': 'Zaloguj się' }, icon('user'), h('span', { text: 'Zaloguj się' })));
  };
  session.addEventListener('change', draw);
  draw();
  return host;
}
