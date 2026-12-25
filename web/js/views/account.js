// Konto administratora: ekran pierwszej konfiguracji (gdy hasło nie jest jeszcze ustawione) i zmiana hasła w Ustawieniach.
import { api } from '../api.js';
import { h } from '../util.js';
import { icon } from '../components/icons.js';
import { toast } from '../components/toast.js';

const MIN = 6; // tyle samo wymaga backend i melodex-cli

export function passField(id, label, autocomplete, hint) {
  const input = h('input.field', { type: 'password', id, name: id, autocomplete, required: true, testid: id, 'aria-describedby': `${id}-err${hint ? ` ${id}-hint` : ''}` });
  const err = h('p.field-error', { id: `${id}-err`, role: 'alert', testid: `${id}-error` });
  const el = h('div.pass-field', h('label.label', { for: id, text: label }), input,
    hint ? h('p.hint', { id: `${id}-hint`, text: hint }) : null, err);
  const setError = (msg) => {
    err.textContent = msg;
    if (msg) input.setAttribute('aria-invalid', 'true'); else input.removeAttribute('aria-invalid');
  };
  input.addEventListener('input', () => setError(''));
  return { el, input, setError };
}

/** Menedżery haseł potrzebują nazwy użytkownika, choć konto administratora jest jedno. */
export const username = () => h('input', { type: 'text', name: 'username', autocomplete: 'username', value: 'admin', hidden: true, 'aria-hidden': 'true', tabindex: '-1' });

/** Pokazuje błędy przy polach; zwraca true, gdy nowe hasło można wysłać. */
function validateNew(pass, repeat) {
  const short = [...pass.input.value].length < MIN;
  const differs = pass.input.value !== repeat.input.value;
  pass.setError(short ? `Hasło musi mieć co najmniej ${MIN} znaków.` : '');
  repeat.setError(!short && differs ? 'Hasła się różnią.' : '');
  if (short) pass.input.focus(); else if (differs) repeat.input.focus();
  return !short && !differs;
}

// ---------- pierwsza konfiguracja ----------
/** Zasłania całą stronę do czasu ustawienia hasła. Obietnica spełnia się, gdy można uruchomić aplikację. */
export function setupScreen() {
  const pass = passField('setup-password', 'Hasło', 'new-password', `Co najmniej ${MIN} znaków.`);
  const repeat = passField('setup-repeat', 'Powtórz hasło', 'new-password');
  const err = h('p.field-error', { role: 'alert', testid: 'setup-error' });
  const btn = h('button.btn.primary', { type: 'submit', testid: 'setup-submit' }, icon('check'), 'Utwórz konto');
  const form = h('form.card-panel.login', { testid: 'setup-form', novalidate: true },
    h('div.panel-icon', icon('lock')),
    h('h1', { text: 'Witaj w Melodex' }),
    h('p.muted', { text: 'Ustaw hasło administratora. Chroni ono ustawienia: foldery z muzyką i skanowanie. Słuchanie i pobieranie działa bez hasła.' }),
    username(), pass.el, repeat.el, err, btn);
  const screen = h('main.setup-screen', { testid: 'setup-screen' }, form);
  const shell = document.querySelectorAll('#app, .skip-link');
  shell.forEach((el) => { el.hidden = true; });
  document.body.prepend(screen);
  pass.input.focus();

  return new Promise((resolve) => {
    const done = (msg, type) => {
      screen.remove();
      shell.forEach((el) => { el.hidden = false; });
      toast(msg, { type, timeout: 8000 });
      resolve();
    };
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      err.textContent = '';
      if (btn.disabled || !validateNew(pass, repeat)) return;
      btn.disabled = true;
      try {
        await api.setup(pass.input.value);
        done('Konto administratora gotowe. Wybierz teraz foldery z muzyką.', 'ok');
      } catch (ex) {
        // Ktoś ustawił hasło w międzyczasie (np. w drugiej karcie): dalej prowadzi zwykłe logowanie.
        if (ex.status === 409) { done('Hasło administratora jest już ustawione. Zaloguj się.', 'info'); return; }
        if (ex.status === 422) { pass.setError(ex.message); pass.input.focus(); } else err.textContent = ex.message;
      } finally { btn.disabled = false; }
    });
  });
}

// ---------- zmiana hasła (Ustawienia) ----------
export function passwordSettings(onExpired) {
  const current = passField('password-current', 'Obecne hasło', 'current-password');
  const pass = passField('password-new', 'Nowe hasło', 'new-password', `Co najmniej ${MIN} znaków.`);
  const repeat = passField('password-repeat', 'Powtórz nowe hasło', 'new-password');
  const err = h('p.field-error', { role: 'alert', testid: 'password-error' });
  const btn = h('button.btn', { type: 'submit', testid: 'password-save' }, icon('lock'), 'Zmień hasło');
  const form = h('form.pass-form', { testid: 'password-form', novalidate: true }, username(), current.el, pass.el, repeat.el, err, btn);
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    err.textContent = '';
    if (btn.disabled) return;
    if (!current.input.value) { current.setError('Wpisz obecne hasło.'); current.input.focus(); return; }
    if (!validateNew(pass, repeat)) return;
    btn.disabled = true;
    try {
      await api.changePassword(current.input.value, pass.input.value);
      form.reset();
      toast('Hasło zmienione. Inne urządzenia zostały wylogowane.', { type: 'ok', timeout: 6000 });
    } catch (ex) {
      if (ex.status === 401) onExpired();
      else if (ex.status === 403) { current.setError('Nieprawidłowe obecne hasło.'); current.input.select(); }
      else if (ex.status === 422) { pass.setError(ex.message); pass.input.focus(); }
      else err.textContent = ex.message;
    } finally { btn.disabled = false; }
  });
  return h('section.card-panel', { testid: 'settings-password' },
    h('h2', { text: 'Hasło administratora' }),
    h('p.muted', { text: 'Po zmianie trzeba zalogować się ponownie na pozostałych urządzeniach.' }), form);
}
