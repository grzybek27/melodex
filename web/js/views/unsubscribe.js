// Strona z linku „Wypisz się” w e-mailu z nowościami. Działa bez logowania i wypisuje dopiero po kliknięciu, bo programy pocztowe same otwierają linki.
import { accounts } from '../accounts-api.js';
import { h } from '../util.js';
import { setTitle } from '../brand.js';

export async function unsubscribeView(root, { params }) {
  setTitle('Wypisanie z e-maili');
  const title = h('h1', { tabindex: '-1', text: 'Wypisać Cię z e-maili z nowościami?' });
  const text = h('p.muted', { text: 'Konto, ulubione i listy zostają bez zmian. Zapiszesz się znowu w każdej chwili.' });
  const err = h('p.field-error', { role: 'alert', testid: 'unsubscribe-error' });
  const btn = h('button.btn.primary', { type: 'button', testid: 'unsubscribe', text: 'Wypisz mnie' });
  const stay = h('a.btn.ghost', { href: '#/', testid: 'unsubscribe-stay', text: 'Zostaję' });
  btn.addEventListener('click', async () => {
    btn.disabled = true;
    err.textContent = '';
    try {
      await accounts.unsubscribe(params.token);
      title.textContent = 'Gotowe, nie będziemy już pisać';
      text.textContent = 'Jeśli zmienisz zdanie, włącz e-maile z powrotem: Moja muzyka, Konto, Powiadomienia.';
      btn.remove();
      stay.textContent = 'Przejdź do sklepu';
      title.focus();
    } catch (e) { err.textContent = e.message; btn.disabled = false; }
  });
  root.append(h('section.login.unsubscribe', { testid: 'unsubscribe-card' }, title, text, err, h('div.actions-inline', btn, stay)));
}
