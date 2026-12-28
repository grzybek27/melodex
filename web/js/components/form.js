// Pola i formularze kont oraz list: etykieta, podpowiedź i błąd powiązane z kontrolką, blokada podwójnego wysłania.
import { h } from '../util.js';

export const PASSWORD_MIN = 6; // tyle samo wymaga backend i melodex-cli

/** field('id', 'Etykieta', {type, hint, multiline, …atrybuty}) -> {el, input, value, setError} */
export function field(id, label, { hint, multiline = false, value, ...attrs } = {}) {
  const input = h(multiline ? 'textarea.field' : 'input.field', {
    id, name: id, testid: id, type: multiline ? null : 'text', rows: multiline ? 3 : null,
    'aria-describedby': `${id}-err${hint ? ` ${id}-hint` : ''}`, ...attrs,
  });
  if (value != null) input.value = value; // właściwość, nie atrybut: textarea nie ma atrybutu value
  const err = h('p.field-error', { id: `${id}-err`, role: 'alert', testid: `${id}-error` });
  const el = h('div.form-field', h('label.label', { for: id, text: label }), input,
    hint ? h('p.hint', { id: `${id}-hint`, text: hint }) : null, err);
  const setError = (msg) => {
    err.textContent = msg || '';
    if (msg) input.setAttribute('aria-invalid', 'true'); else input.removeAttribute('aria-invalid');
  };
  input.addEventListener('input', () => setError(''));
  return { el, input, setError, get value() { return input.value; } };
}

export const emailField = (id, opts = {}) => field(id, 'E-mail', { type: 'email', inputmode: 'email', autocomplete: 'username', autocapitalize: 'none', spellcheck: 'false', maxlength: 254, ...opts });
export const nameField = (id, opts = {}) => field(id, 'Nazwa', { autocomplete: 'nickname', maxlength: 40, hint: 'Tak podpisane będą Twoje listy i komentarze. E-mail widzi tylko obsługa sklepu.', ...opts });
export const currentPassword = (id, label = 'Hasło') => field(id, label, { type: 'password', autocomplete: 'current-password' });
export const newPassword = (id, label = 'Hasło') => field(id, label, { type: 'password', autocomplete: 'new-password', hint: `Co najmniej ${PASSWORD_MIN} znaków.` });

export const required = (f, msg) => [f, !f.value.trim() && msg];
export const validEmail = (f) => [f, !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(f.value.trim()) && 'Wpisz poprawny adres e-mail.'];
export const validNew = (f) => [f, [...f.value].length < PASSWORD_MIN && `Hasło musi mieć co najmniej ${PASSWORD_MIN} znaków.`];
export const same = (f, other) => [f, f.value !== other.value && 'Hasła się różnią.'];

/**
 * bindForm(form, btn, {check: () => [[pole, błąd|false], …], send, onError})
 * onError(e) zwraca [pole, komunikat], gdy błąd serwera dotyczy konkretnego pola; pozostałe trafiają nad przycisk.
 */
export function bindForm(form, btn, { check = () => [], send, onError = () => null }) {
  const general = h('p.field-error', { role: 'alert', testid: `${form.dataset.testid}-error` });
  btn.before(general);
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (btn.disabled) return;
    general.textContent = '';
    const results = check();
    for (const [f, msg] of results) f.setError(msg);
    const first = results.find(([, msg]) => msg);
    if (first) { first[0].input.focus(); return; }
    btn.disabled = true;
    try { await send(); } catch (ex) {
      const at = onError(ex);
      if (at) { at[0].setError(at[1]); at[0].input.focus(); } else general.textContent = ex.message;
    } finally { btn.disabled = false; }
  });
}
